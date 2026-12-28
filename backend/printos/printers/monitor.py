"""Printer monitor: one worker thread per connected printer.

Keeps the latest normalised status in memory, pushes it to the UI over SSE,
records state transitions in the printer history and creates/closes print
records automatically when the protocol exposes a job identifier.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Protocol

import httpx

from ..core.db import now
from ..core.events import bus
from ..core.secrets import secrets_store
from ..modules import registry, services
from .adapters import AdapterError, BaseAdapter, offline_status, secret_name
from ..core.i18n import tr

log = logging.getLogger("printos.monitor")
NEVER_SEEN = 180.0        # seconds after a start before a machine that does nothing is believed


class _Worker:
    def __init__(self, printer: dict[str, Any], adapter: BaseAdapter) -> None:
        self.printer = printer
        self.adapter = adapter
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.status: dict[str, Any] = offline_status(tr("Connexion en cours…"))
        self.status["state"] = "connecting"
        self.status["state_label"] = tr("Connexion…")
        self.was_online: bool | None = None
        self.last_state: str | None = None
        self.current_print_id: int | None = None
        self.current_task: str | None = None
        self.max_layer: int = 0          # highest layer seen during the current job (maintenance counters)
        self.layer_total: int | None = None
        self.last_progress: float | None = None
        self.caught_up = False           # prints left open by an earlier session have been dealt with


class RemoteWorkshop(Protocol):
    """Printers that this process cannot reach itself: PRINT OS Cloud talks to them through a Bridge."""
    def status(self, printer_id: int) -> dict[str, Any]: ...
    def all_status(self) -> dict[int, dict[str, Any]]: ...
    def command(self, printer_id: int, name: str) -> dict[str, Any]: ...
    def refresh(self, printer_id: int) -> None: ...
    def file_ops(self, printer_id: int) -> Any: ...                                     # what the machine accepts
    def send_print(self, item: dict[str, Any], print_id: int, printer_id: int) -> dict[str, Any]: ...
    def cancel_print(self, print_id: int) -> None: ...
    def sending(self, print_id: int) -> dict[str, Any] | None: ...
    def controls(self, printer_id: int) -> dict[str, Any]: ...


class Monitor:
    def __init__(self) -> None:
        self._workers: dict[int, _Worker] = {}
        self._lock = threading.Lock()
        self.enabled = True
        self.remote: RemoteWorkshop | None = None     # set by PRINT OS Cloud: no local connection at all

    # ---------------------------------------------------------------- lifecycle
    def start_all(self) -> None:
        for p in registry.printers.list(limit=1000):
            self.sync(p["id"])

    def stop_all(self, timeout: float = 5.0) -> None:
        """Stop every worker and wait for it to exit (no thread left holding the database)."""
        with self._lock:
            workers = list(self._workers.values())
            for w in workers:
                w.stop.set()
            self._workers.clear()
        import time
        deadline = time.monotonic() + timeout
        for w in workers:
            if w.thread and w.thread is not threading.current_thread():
                w.thread.join(max(0.0, deadline - time.monotonic()))

    def sync(self, printer_id: int) -> None:
        """(Re)start or stop the worker for a printer after it was created/edited/deleted."""
        if self.remote is not None:
            return self.remote.refresh(printer_id)
        with self._lock:
            old = self._workers.pop(printer_id, None)
            if old:
                old.stop.set()
            if not self.enabled:
                return
            p = registry.printers.find(printer_id)
            if not p:
                return
            from . import drivers
            adapter = drivers.adapter_for(p, secrets_store.get(secret_name(printer_id)))
            if not adapter:
                return
            w = _Worker(p, adapter)
            w.thread = threading.Thread(target=adapter.run, args=(w.stop, lambda s, w=w: self._publish(w, s)),
                                        name=f"printer-{printer_id}", daemon=True)
            self._workers[printer_id] = w
            w.thread.start()

    # ---------------------------------------------------------------- queries
    def status(self, printer_id: int) -> dict[str, Any]:
        if self.remote is not None:
            return self.remote.status(printer_id)
        w = self._workers.get(printer_id)
        if not w:
            p = registry.printers.find(printer_id)
            ctype = ((p or {}).get("connection") or {}).get("type", "none")
            return {"online": None, "state": "unmonitored", "state_label": tr("Non connectée"),
                    "connection": ctype, "commands": []}
        s = dict(w.status)
        s.pop("raw", None)
        s["connection"] = w.adapter.protocol
        s["commands"] = w.adapter.supported_commands(w.status)
        return s

    def raw(self, printer_id: int) -> dict[str, Any]:
        w = self._workers.get(printer_id)
        return (w.status.get("raw") if w else None) or {}

    def all_status(self) -> dict[int, dict[str, Any]]:
        if self.remote is not None:
            return self.remote.all_status()
        return {pid: self.status(pid) for pid in list(self._workers)}

    def file_ops(self, printer_id: int):
        """File operations (upload / list / delete / start) for a connected printer."""
        if self.remote is not None:
            return self.remote.file_ops(printer_id)
        from .files import ops_for
        w = self._workers.get(printer_id)
        if not w:
            raise AdapterError(tr("Imprimante non connectée à PRINT OS (aucune connexion configurée)"))
        if not w.status.get("online"):
            raise AdapterError(tr("Imprimante hors ligne"))
        return ops_for(w.adapter, w.status)

    def command(self, printer_id: int, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.remote is not None:
            return self.remote.command(printer_id, name)
        w = self._workers.get(printer_id)
        if not w:
            raise AdapterError(tr("Imprimante non connectée à PRINT OS"))
        if name not in w.adapter.supported_commands(w.status):
            raise AdapterError(tr("Commande « {0} » indisponible dans l'état actuel", name))
        try:
            return w.adapter.command(name, args)
        except AdapterError:
            raise
        except (httpx.HTTPError, OSError) as e:   # network / serial failure (SerialException is an OSError)
            raise AdapterError(tr("Injoignable : {0}", e)) from e

    # ---------------------------------------------------------------- machine control
    def controls(self, printer_id: int) -> dict[str, Any]:
        """What this machine offers right now (axes, heaters, fans, lights, calibrations, macros)."""
        if self.remote is not None:
            return self.remote.controls(printer_id)
        from . import control
        w = self._workers.get(printer_id)
        if not w:
            return control.unavailable(tr("Imprimante non connectée à PRINT OS (aucune connexion configurée)"))
        return control.describe(w.adapter, w.status)

    def control(self, printer_id: int, action: str, args: dict[str, Any] | None = None,
                desc: dict[str, Any] | None = None) -> dict[str, Any]:
        """Checks the command against what the machine announced, then sends it."""
        from . import control
        w = self._workers.get(printer_id)
        if not w:
            raise AdapterError(tr("Imprimante non connectée à PRINT OS"))
        d = desc or control.describe(w.adapter, w.status)
        return control.execute(w.adapter, d, action, args or {})

    def refresh_printer(self, printer: dict[str, Any]) -> None:
        """Printer edited without touching its connection: keep the worker (and the open link)."""
        w = self._workers.get(printer["id"])
        if w:
            w.printer = printer

    # ---------------------------------------------------------------- transitions
    def _remember_detected(self, w: _Worker, det: dict[str, Any]) -> None:
        """Stores what the machine reports; a firmware or protocol change is written to its log."""
        prev = w.printer.get("detected") or {}
        keys = ("firmware", "protocol_version", "model", "server", "features")
        if all(prev.get(k) == det.get(k) for k in keys):
            return
        record = {k: det.get(k) for k in keys if det.get(k) is not None} | {"at": time.time()}
        for k in ("firmware", "protocol_version"):
            if prev.get(k) and det.get(k) and prev[k] != det[k]:
                label = tr("Firmware") if k == "firmware" else tr("Version du protocole")
                self._event(w, "firmware", tr("{0} : {1} → {2}", label, prev[k], det[k]), {"field": k, "from": prev[k], "to": det[k]})
                record["history"] = (prev.get("history") or [])[-19:] + [{"field": k, "from": prev[k], "to": det[k], "at": time.time()}]
        if "history" not in record and prev.get("history"):
            record["history"] = prev["history"]
        w.printer = registry.printers.update(w.printer["id"], {"detected": record})

    def _publish(self, w: _Worker, s: dict[str, Any]) -> None:
        pid = w.printer["id"]
        if s.get("detected"):
            try:
                self._remember_detected(w, s["detected"])
            except Exception:  # noqa: BLE001
                log.exception("could not store detected info for printer %s", pid)
        w.status = s
        public = dict(s)
        public.pop("raw", None)
        public["commands"] = w.adapter.supported_commands(s)
        bus.broadcast({"type": "printer", "printer_id": pid, "status": public})
        try:
            self._transitions(w, s)
        except Exception:  # noqa: BLE001
            log.exception("transition handling failed for printer %s", pid)
        try:
            from ..camera.timelapse import timelapses
            timelapses.on_status(pid, s)  # layer-based timelapse capture
        except Exception:  # noqa: BLE001
            log.exception("timelapse hook failed for printer %s", pid)
        try:
            from ..camera.watch import watch
            watch.on_status(pid, s)       # camera failure watch
        except Exception:  # noqa: BLE001
            log.exception("watch hook failed for printer %s", pid)

    def _event(self, w: _Worker, kind: str, message: str, data: dict[str, Any] | None = None) -> None:
        registry.printer_events.create({"printer_id": w.printer["id"], "ts": now(), "kind": kind,
                                        "message": message, "data": data or {}})

    def _transitions(self, w: _Worker, s: dict[str, Any]) -> None:
        p = w.printer
        online = bool(s.get("online"))
        if w.was_online is not None and online != w.was_online:
            name = "printer.online" if online else "printer.offline"
            self._event(w, name, tr("Connectée") if online else tr("Injoignable : {0}", s.get('error') or ''))
            bus.emit(name, {"printer_id": p["id"], "printer_name": p["name"], "error": s.get("error")})
        elif w.was_online is None and online:
            self._event(w, "printer.online", tr("Connectée"))
        w.was_online = online
        if not online:
            return
        state = s.get("state")
        if s.get("error") and w.last_state != "error" and state == "error":
            self._event(w, "printer.error", s["error"])
            bus.emit("printer.error", {"printer_id": p["id"], "printer_name": p["name"], "error": s["error"]})

        task = s.get("task_id") or s.get("filename")
        if not w.caught_up and state in ("printing", "paused", "finished", "idle", "error"):
            w.caught_up = True
            try:
                self._catch_up(w, s, str(task) if task and state in ("printing", "paused") else None)
            except Exception:  # noqa: BLE001
                log.exception("prints left open on printer %s could not be closed", p["id"])
        if state in ("printing", "paused") and task:
            if w.current_print_id and w.current_task not in (None, task):
                # straight from one job to the next (job queue, end state shorter than a poll):
                # close the previous record first, its outcome taken from history / last progress
                self._close(w, {"online": True, "state": "idle"})
            if s.get("progress") is not None:
                w.last_progress = float(s["progress"])
            if w.current_task == task:
                w.max_layer = max(w.max_layer, int(s.get("layer_current") or 0))
                w.layer_total = s.get("layer_total") or w.layer_total
            if w.current_task != task:
                w.current_task = task
                w.max_layer = int(s.get("layer_current") or 0)
                w.layer_total = s.get("layer_total")
                existing = registry.prints.list(where={"printer_id": p["id"], "external_task_id": str(task)},
                                                limit=1)
                latest = existing[0] if existing else None
                job_start = now() - (s.get("elapsed_s") or 0)
                if latest and latest["status"] in ("printing", "planned"):
                    w.current_print_id = latest["id"]
                    if latest["status"] == "planned":
                        services.update_print(latest["id"], {"status": "printing"}, actor="monitor")
                elif latest and (latest.get("ended_at") or 0) > job_start + 5:
                    # record closed during this very run (edited by hand, or a transient state): leave it
                    pass
                elif adopted := self._adopt_planned(p["id"], s, str(task), w.adapter.protocol):
                    # a new run (same task id / file name as an earlier, finished one is a new job)
                    w.current_print_id = adopted
                else:
                    started = job_start
                    rec = services.create_print({
                        "name": s.get("filename") or tr("Tâche {0}", task), "printer_id": p["id"],
                        "status": "printing", "started_at": started, "source": w.adapter.protocol,
                        "external_task_id": str(task),
                        "params": {"auto": True, "layer_total": s.get("layer_total")},
                    }, actor="monitor")
                    w.current_print_id = rec["id"]
        elif state in ("finished", "idle", "error"):
            if w.current_print_id:
                self._close(w, s)
            self._never_seen(w, s)
        if state != w.last_state:
            if w.last_state is not None:
                self._event(w, "state", f"{w.last_state} → {state}", {"label": s.get("state_label")})
            w.last_state = state

    def _catch_up(self, w: _Worker, s: dict[str, Any], running: str | None) -> None:
        """First status of a connection: prints recorded as under way that the machine is no longer doing
        ended while PRINT OS was closed (or the printer unreachable). Close them with what is known."""
        from pathlib import PurePosixPath
        pid = w.printer["id"]
        left = [r for r in registry.prints.list(where={"printer_id": pid, "status": "printing"}, limit=50)
                if r.get("external_task_id")]
        # sent and started from PRINT OS, which was closed before the monitor saw the job
        left += [r for r in registry.prints.list(where={"printer_id": pid, "status": "planned"}, limit=50)
                 if (r.get("params") or {}).get("sent_file") and (services.told_to_start(r, NEVER_SEEN) or now() - r["created_at"] > 600
                 and registry.queue_items.count("current_print_id = ? AND status = 'printing'", (r["id"],)))]
        for r in left:
            task = str(r.get("external_task_id") or r["params"]["sent_file"])
            begun = r.get("started_at") or services.told_to_start(r) or r["created_at"]
            if running is not None and PurePosixPath(task).name == PurePosixPath(running).name:
                elapsed = s.get("elapsed_s")
                # same file: the same run, unless this one began long after (pauses and heating included)
                if elapsed is None or now() - elapsed - begun < 12 * 3600:
                    continue
            self._close_missed(w, s, r, task, begun)

    def _never_seen(self, w: _Worker, s: dict[str, Any]) -> None:
        """Started from PRINT OS a while ago and not seen on the machine, which does nothing: stopped between two polls,
        or a start it ignored. Left open, such a print would hold the queue and the machine for good."""
        for r in registry.prints.list(where={"printer_id": w.printer["id"], "status": "planned"}, limit=50):
            begun = services.told_to_start(r, NEVER_SEEN)
            if begun and r["params"].get("sent_file"):
                self._close_missed(w, s, r, str(r["params"]["sent_file"]), begun, watched=True)

    def _close_missed(self, w: _Worker, s: dict[str, Any], r: dict[str, Any], task: str, begun: float, *, watched: bool = False) -> None:
        """`watched`: PRINT OS was there. What the machine still shows can be the previous copy of the same file, and
        time spent proves nothing: only its history, with a date, says how the print ended."""
        from pathlib import PurePosixPath
        shown = s.get("task_id") or s.get("filename")
        same = not watched and bool(shown) and PurePosixPath(str(shown)).name == PurePosixPath(task).name
        rec: dict[str, Any] | None = None
        if same and s.get("state") in ("finished", "error"):
            rec = {"result": "success" if s["state"] == "finished" else "failed", "duration_s": s.get("elapsed_s")}
        else:
            try:
                rec = w.adapter.job_record(task)
            except Exception as e:  # noqa: BLE001
                log.warning("job history unavailable for %s: %s", w.printer["name"], e)
            if rec and (rec.get("ended_at") or (0 if watched else begun)) < begun - 60:
                rec = None          # an earlier run of the same file
        params = r.get("params") or {}
        estimate = params.get("duration_estimate_s")
        data: dict[str, Any] = {}
        if rec:
            data["status"] = rec["result"]
            if rec.get("duration_s"):
                data["duration_s"] = rec["duration_s"]
            data["ended_at"] = rec.get("ended_at") or (begun + rec["duration_s"] if rec.get("duration_s") else None)
            if rec["result"] == "failed":
                data["failure_reason"] = (s.get("error") if same else None) or tr("Erreur signalée par l'imprimante")
            elif rec["result"] == "cancelled":
                data["failure_reason"] = tr("Annulée sur la machine")
        elif not watched and estimate and now() - begun >= 0.9 * estimate:
            # the machine keeps no history, but there was time to finish
            data = {"status": "success", "duration_s": estimate, "ended_at": min(now(), begun + estimate),
                    "result_notes": tr("Fin non observée (PRINT OS était fermé) : durée estimée.")}
        else:
            data = {"status": "cancelled", "ended_at": None,
                    "failure_reason": tr("Jamais vue en cours sur la machine : résultat à vérifier") if watched
                    else tr("Fin non observée (PRINT OS était fermé) : résultat à vérifier")}
        if r["status"] == "planned":
            data |= {"started_at": begun, "external_task_id": task}
        from ..modules import autostart
        if not rec and data["status"] == "cancelled" and autostart.mode_of(w.printer["id"]) == "auto":
            autostart.set_mode(w.printer["id"], "off", actor="autostart")   # never reprint a part that may be done
        services.update_print(r["id"], data, actor="monitor")
        if not rec:
            from ..core.notify import notify
            notify(tr("Résultat à vérifier : {0}", r["name"]),
                   tr("{0} n'a pas été vue en train d'imprimer après le lancement. Vérifiez la machine et son plateau avant de relancer.",
                      w.printer["name"]) if watched else
                   tr("L'impression sur {0} s'est terminée pendant que PRINT OS était fermé et la machine ne dit pas comment. "
                      "Enregistrée comme « {1} » : corrigez la fiche si besoin.", w.printer["name"],
                      tr("Réussie") if data["status"] == "success" else tr("Annulée")),
                   "warning", "monitor", {"print_id": r["id"], "printer_id": w.printer["id"]})

    def _close(self, w: _Worker, s: dict[str, Any]) -> None:
        """Ends the current print record with the outcome the machine reports."""
        status, reason = self._outcome(w, s)
        data: dict[str, Any] = {"status": status, "ended_at": now()}
        if reason:
            data["failure_reason"] = reason
        if s.get("elapsed_s"):
            data["duration_s"] = s["elapsed_s"]
        layers = w.max_layer
        if status == "success" and w.layer_total:
            layers = max(layers, int(w.layer_total))
        if layers:
            prev = registry.prints.find(w.current_print_id)
            data["params"] = {**((prev or {}).get("params") or {}), "layers_printed": layers}
        services.update_print(w.current_print_id, data, actor="monitor")
        w.current_print_id, w.current_task = None, None
        w.max_layer, w.layer_total, w.last_progress = 0, None, None


    @staticmethod
    def _outcome(w: _Worker, s: dict[str, Any]) -> tuple[str, str | None]:
        state, code = s.get("state"), s.get("print_status_code")
        if state == "finished" or code == 9:
            return "success", None
        if state == "error":
            return "failed", s.get("error")
        if s.get("state_label") == "cancelled":
            return "cancelled", tr("Annulée sur la machine")
        # back to idle without a visible end state: ask the printer's job history
        try:
            res = w.adapter.job_result(str(w.current_task or ""))
        except Exception as e:  # noqa: BLE001
            log.warning("job history unavailable for %s: %s", w.printer["name"], e)
            res = None
        if res == "success":
            return "success", None
        if res == "failed":
            return "failed", tr("Erreur signalée par l'imprimante")
        if res == "cancelled":
            return "cancelled", tr("Annulée sur la machine")
        if w.last_progress is not None and w.last_progress >= 0.995:
            # no history: the job had reached the end of the file
            return "success", None
        return "cancelled", tr("Arrêtée sur la machine")

    @staticmethod
    def _adopt_planned(printer_id: int, s: dict[str, Any], task: str, protocol: str) -> int | None:
        """A print prepared in PRINT OS was recorded as 'planned' (model, material, estimate):
        attach it to the job the printer just started instead of creating a new record."""
        found = services.announced_print(printer_id, s.get("filename"))
        if not found:
            return None
        print_id, params = found
        services.update_print(print_id, {"status": "printing", "external_task_id": task, "source": protocol,
                                         "started_at": now() - (s.get("elapsed_s") or 0), "params": params}, actor="monitor")
        return print_id


monitor = Monitor()
