"""Printer monitor: one worker thread per connected printer.

Keeps the latest normalised status in memory, pushes it to the UI over SSE,
records state transitions in the printer history and creates/closes print
records automatically when the protocol exposes a job identifier.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..core.db import now
from ..core.events import bus
from ..core.secrets import secrets_store
from ..modules import registry, services
from .adapters import ADAPTERS, AdapterError, BaseAdapter, offline_status, secret_name

log = logging.getLogger("printos.monitor")


class _Worker:
    def __init__(self, printer: dict[str, Any], adapter: BaseAdapter) -> None:
        self.printer = printer
        self.adapter = adapter
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.status: dict[str, Any] = offline_status("Connexion en cours…")
        self.status["state"] = "connecting"
        self.status["state_label"] = "Connexion…"
        self.was_online: bool | None = None
        self.last_state: str | None = None
        self.current_print_id: int | None = None
        self.current_task: str | None = None


class Monitor:
    def __init__(self) -> None:
        self._workers: dict[int, _Worker] = {}
        self._lock = threading.Lock()
        self.enabled = True

    # ---------------------------------------------------------------- lifecycle
    def start_all(self) -> None:
        for p in registry.printers.list(limit=1000):
            self.sync(p["id"])

    def stop_all(self) -> None:
        with self._lock:
            for w in self._workers.values():
                w.stop.set()
            self._workers.clear()

    def sync(self, printer_id: int) -> None:
        """(Re)start or stop the worker for a printer after it was created/edited/deleted."""
        with self._lock:
            old = self._workers.pop(printer_id, None)
            if old:
                old.stop.set()
            if not self.enabled:
                return
            p = registry.printers.find(printer_id)
            if not p:
                return
            ctype = (p.get("connection") or {}).get("type", "none")
            cls = ADAPTERS.get(ctype)
            if not cls:
                return
            adapter = cls(p, secrets_store.get(secret_name(printer_id)))
            w = _Worker(p, adapter)
            w.thread = threading.Thread(target=adapter.run, args=(w.stop, lambda s, w=w: self._publish(w, s)),
                                        name=f"printer-{printer_id}", daemon=True)
            self._workers[printer_id] = w
            w.thread.start()

    # ---------------------------------------------------------------- queries
    def status(self, printer_id: int) -> dict[str, Any]:
        w = self._workers.get(printer_id)
        if not w:
            p = registry.printers.find(printer_id)
            ctype = ((p or {}).get("connection") or {}).get("type", "none")
            return {"online": None, "state": "unmonitored", "state_label": "Non connectée",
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
        return {pid: self.status(pid) for pid in list(self._workers)}

    def file_ops(self, printer_id: int):
        """File operations (upload / list / delete / start) for a connected printer."""
        from .files import ops_for
        w = self._workers.get(printer_id)
        if not w:
            raise AdapterError("Imprimante non connectée à PRINT OS (aucune connexion configurée)")
        if not w.status.get("online"):
            raise AdapterError("Imprimante hors ligne")
        return ops_for(w.adapter, w.status)

    def command(self, printer_id: int, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        w = self._workers.get(printer_id)
        if not w:
            raise AdapterError("Imprimante non connectée à PRINT OS")
        if name not in w.adapter.supported_commands(w.status):
            raise AdapterError(f"Commande « {name} » indisponible dans l'état actuel")
        return w.adapter.command(name, args)

    # ---------------------------------------------------------------- transitions
    def _publish(self, w: _Worker, s: dict[str, Any]) -> None:
        pid = w.printer["id"]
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

    def _event(self, w: _Worker, kind: str, message: str, data: dict[str, Any] | None = None) -> None:
        registry.printer_events.create({"printer_id": w.printer["id"], "ts": now(), "kind": kind,
                                        "message": message, "data": data or {}})

    def _transitions(self, w: _Worker, s: dict[str, Any]) -> None:
        p = w.printer
        online = bool(s.get("online"))
        if w.was_online is not None and online != w.was_online:
            name = "printer.online" if online else "printer.offline"
            self._event(w, name, "Connectée" if online else f"Injoignable : {s.get('error') or ''}")
            bus.emit(name, {"printer_id": p["id"], "printer_name": p["name"], "error": s.get("error")})
        elif w.was_online is None and online:
            self._event(w, "printer.online", "Connectée")
        w.was_online = online
        if not online:
            return
        state = s.get("state")
        if s.get("error") and w.last_state != "error" and state == "error":
            self._event(w, "printer.error", s["error"])
            bus.emit("printer.error", {"printer_id": p["id"], "printer_name": p["name"], "error": s["error"]})

        task = s.get("task_id") or s.get("filename")
        if state in ("printing", "paused") and task:
            if w.current_task != task:
                w.current_task = task
                existing = registry.prints.list(where={"printer_id": p["id"], "external_task_id": str(task)},
                                                limit=1)
                if existing and existing[0]["status"] in ("printing", "planned"):
                    w.current_print_id = existing[0]["id"]
                    if existing[0]["status"] == "planned":
                        services.update_print(existing[0]["id"], {"status": "printing"}, actor="monitor")
                elif not existing and (adopted := self._adopt_planned(p["id"], s, str(task), w.adapter.protocol)):
                    w.current_print_id = adopted
                elif not existing:
                    started = now() - (s.get("elapsed_s") or 0)
                    rec = services.create_print({
                        "name": s.get("filename") or f"Tâche {task}", "printer_id": p["id"],
                        "status": "printing", "started_at": started, "source": w.adapter.protocol,
                        "external_task_id": str(task),
                        "params": {"auto": True, "layer_total": s.get("layer_total")},
                    }, actor="monitor")
                    w.current_print_id = rec["id"]
        elif w.current_print_id and state in ("finished", "idle", "error"):
            code = s.get("print_status_code")
            if state == "finished" or code == 9:
                status, reason = "success", None
            elif state == "error":
                status, reason = "failed", s.get("error")
            else:
                status, reason = "cancelled", "Arrêtée sur la machine"
            data: dict[str, Any] = {"status": status, "ended_at": now()}
            if reason:
                data["failure_reason"] = reason
            if s.get("elapsed_s"):
                data["duration_s"] = s["elapsed_s"]
            services.update_print(w.current_print_id, data, actor="monitor")
            w.current_print_id, w.current_task = None, None
        if state != w.last_state:
            if w.last_state is not None:
                self._event(w, "state", f"{w.last_state} → {state}", {"label": s.get("state_label")})
            w.last_state = state


    @staticmethod
    def _adopt_planned(printer_id: int, s: dict[str, Any], task: str, protocol: str) -> int | None:
        """A print sent from PRINT OS was recorded as 'planned' (model, material, estimate):
        attach it to the job the printer just started instead of creating a new record."""
        from pathlib import PurePosixPath
        fname = PurePosixPath(str(s.get("filename") or "")).name
        if not fname:
            return None
        for cand in registry.prints.list(where={"printer_id": printer_id, "status": "planned"}, limit=20):
            sent = (cand.get("params") or {}).get("sent_file")
            if sent and PurePosixPath(sent).name == fname and now() - cand["created_at"] < 6 * 3600:
                services.update_print(cand["id"], {"status": "printing", "external_task_id": task,
                                                   "source": protocol,
                                                   "started_at": now() - (s.get("elapsed_s") or 0)}, actor="monitor")
                return int(cand["id"])
        return None


monitor = Monitor()
