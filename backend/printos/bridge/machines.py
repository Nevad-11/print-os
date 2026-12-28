"""Machines handled from the cloud, under the rules of this workshop: the commands of the machine page (axes, heaters,
fans, lights, calibrations, macros) and the files kept on a printer.

Refused unless allowed on this Bridge: "manual_control" for the first; "printer_files" to see and delete the second,
"remote_prints" to start one. Only what the
machine announces can be asked for, checked by the engine as for the workshop's own page. There is no G-code console:
no text from the cloud is ever run. A file is one that the machine lists itself, never a path written elsewhere.

Nobody may be there: what was heated from the cloud is switched off after HEAT_FOR unless a print uses it, Internet
connection or not, and after a restart too (the deadline is written down).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Any

import httpx

from ..api.printfiles import OPS_ERRORS, _planned
from ..core.db import audit
from ..core.i18n import tr
from ..core.jobs import Job, jobs
from ..modules import autostart, registry
from ..printers import control
from ..printers.adapters import AdapterError
from ..printers.monitor import monitor
from . import protocol as p
from .prints import Refused, without_address
from .store import BridgeStore

log = logging.getLogger("printos.bridge")
HEAT_FOR = 30 * 60.0
LOOK_EVERY = 10.0
_KEPT = 50                      # long commands whose outcome can still be asked
_ROOM = 300 * 1024              # of a list of files, in one message (protocol.MAX_MESSAGE)


class Machines:
    def __init__(self, store: BridgeStore) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._tasks: OrderedDict[str, tuple[int, Job]] = OrderedDict()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------------------------------------------------------------- commands of the machine
    def describe(self, printer: dict[str, Any]) -> p.Machine:
        d = monitor.controls(printer["id"])
        if not d.get("available"):
            return p.Machine(available=False, reason=without_address(str(d.get("reason") or ""), printer)[:500])
        m = p.public_machine(d)
        now, heat = time.time(), self.store.get("heat", {})
        for h in m.heaters:
            left = heat.get(self._key(printer["id"], h.id))
            if left and h.target:
                h.off_in = max(0, round(left["until"] - now))
        return m

    def run(self, printer: dict[str, Any], a: p.ControlArgs) -> str | None:
        """Carries out one command. The reference of a long one, which goes on: ask `task` how it ends."""
        pid, args = printer["id"], a.model_dump(exclude={"printer", "action"}, exclude_none=True)
        d = monitor.controls(pid)
        control.check(d, a.action, args)
        if a.action in control.LONG:
            with self._lock:
                if any(n == pid and j.status in ("queued", "running") for n, j in self._tasks.values()):
                    raise Refused(tr("Une commande est déjà en cours sur « {0} ».", printer["name"]))
                job = jobs.submit("printer", tr("PRINT OS Cloud : {0} sur {1}", a.action, printer["name"]), lambda ctx: self._long(pid, a.action, args, d))
                self._tasks[job.id] = (pid, job)
                while len(self._tasks) > _KEPT:
                    self._tasks.popitem(last=False)
            return job.id
        monitor.control(pid, a.action, args, d)
        if a.action == "set_temp":
            self._heated(pid, str(a.heater), float(a.target or 0))
        elif a.action == "emergency_stop":
            self.store.update("heat", lambda heat: {k: v for k, v in heat.items() if not k.startswith(f"{pid}|")})
        return None

    def _long(self, pid: int, action: str, args: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
        try:
            return monitor.control(pid, action, args, d)
        finally:
            before = {h["id"] for h in d["heaters"] if h.get("target")}
            for h in monitor.controls(pid).get("heaters") or []:       # a macro may leave something hot
                if h.get("target") and h["id"] not in before:
                    self._heated(pid, h["id"], float(h["target"]))

    def task(self, printer: dict[str, Any], ref: str) -> p.Task:
        pid, job = self._tasks.get(ref, (0, None))
        if job is None or pid != printer["id"]:
            return p.Task(status="unknown")
        if job.status in ("queued", "running"):
            return p.Task(status="running")
        said = (job.result or {}).get("responses") or [] if isinstance(job.result, dict) else []
        return p.Task(status="done" if job.status == "done" else "failed", message=without_address(job.error or "", printer)[:500] or None,
                      responses=[without_address(str(x), printer)[:300] for x in said[-20:]])

    # ---------------------------------------------------------------- what was heated from afar
    @staticmethod
    def _key(pid: int, heater: str) -> str:
        return f"{pid}|{heater}"

    def _heated(self, pid: int, heater: str, target: float) -> None:
        def change(heat: dict[str, Any]) -> dict[str, Any]:
            heat.pop(self._key(pid, heater), None)
            return heat | ({self._key(pid, heater): {"until": time.time() + HEAT_FOR, "target": target}} if target else {})
        self.store.update("heat", change)

    def cool(self) -> None:
        """Switches off what has been hot for too long without a print."""
        for key, x in self.store.get("heat", {}).items():
            pid, heater = int(key.split("|", 1)[0]), key.split("|", 1)[1]
            printer = registry.printers.find(pid)
            busy = monitor.status(pid).get("state") in ("printing", "paused") if printer else False
            if printer and not busy and time.time() < x["until"]:
                continue
            if printer and not busy:
                d = monitor.controls(pid)
                if not d.get("available"):
                    continue                       # out of reach: again in a moment
                h = next((h for h in d["heaters"] if h["id"] == heater), None)
                # another target: someone took over, in the workshop or on the machine
                if h and h.get("target") is not None and abs(h["target"] - x["target"]) > 0.6:
                    h = None
                if h:
                    try:
                        monitor.control(pid, "set_temp", {"heater": heater, "target": 0}, d)
                    except OPS_ERRORS as e:
                        log.warning("heater not switched off, trying again: %s", e)
                        continue
                    audit("bridge", "bridge.heat.off", {"printer_id": pid, "heater": heater})
                    self.store.add_log({"printer": p.ref(printer), "kind": "printer.error", "message": tr(
                        "{0} : coupé après {1} min, aucune impression n'a commencé.", h["label"], round(HEAT_FOR / 60))[:500]})
            self.store.update("heat", lambda heat, key=key, x=x: {k: v for k, v in heat.items() if k != key or v != x})

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="bridge-heat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def _watch(self) -> None:
        while not self._stop.wait(LOOK_EVERY):
            try:
                self.cool()
            except Exception:  # noqa: BLE001 - this must go on
                log.exception("heat watch failed")

    # ---------------------------------------------------------------- files kept on the machine
    def files(self, printer: dict[str, Any], location: str) -> list[p.StoredFile]:
        ops = monitor.file_ops(printer["id"])
        if not ops.can_list:
            raise AdapterError(tr("L'imprimante n'annonce pas l'accès à ses fichiers"))
        found = self._list(ops, location)
        found.sort(key=lambda f: f.get("modified") or 0, reverse=True)
        out, room = [], _ROOM
        for f in found:
            if not f.get("path") or len(str(f["path"])) > 500:
                continue
            one = p.StoredFile(path=str(f["path"]), name=str(f["name"])[:300], kind=f["kind"], size=f.get("size"), modified=f.get("modified"), location=location)
            room -= len(one.model_dump_json().encode())
            if room < 0 or len(out) == p.MAX_FILES:
                break                              # the oldest ones: still seen on the machine and in the workshop
            out.append(one)
        return out

    @staticmethod
    def _list(ops: Any, location: str) -> list[dict[str, Any]]:
        try:
            return list(ops.list(location))
        except (httpx.HTTPError, OSError) as e:
            raise AdapterError(tr("Imprimante injoignable")) from e

    def _there(self, ops: Any, paths: list[str]) -> None:
        known = {str(f["path"]) for place in ops.locations() for f in self._list(ops, place) if f["kind"] == "file"} if ops.can_list else set()
        if missing := [x for x in paths if x not in known]:
            raise AdapterError(tr("Ce fichier n'est plus sur l'imprimante : {0}", missing[0]))

    def delete(self, printer: dict[str, Any], paths: list[str]) -> list[str]:
        """Those that the machine kept."""
        ops = monitor.file_ops(printer["id"])
        if not ops.can_delete:
            raise AdapterError(tr("Suppression non disponible sur cette imprimante"))
        self._there(ops, paths)
        try:
            return [str(x)[:500] for x in ops.delete(paths)["failed"]]
        except (httpx.HTTPError, OSError) as e:
            raise AdapterError(tr("Imprimante injoignable")) from e

    def print(self, printer: dict[str, Any], a: p.StartFileArgs) -> None:
        pid = printer["id"]
        with autostart.locked():
            free, why = autostart.printer_free(pid)
            if not free:
                raise Refused(tr("« {0} » n'est pas libre ({1})", printer["name"], why))
            ops = monitor.file_ops(pid)
            if not ops.can_start:
                raise Refused(tr("L'imprimante n'accepte pas le lancement à distance"))
            self._there(ops, [a.path])
            planned = _planned(pid, a.path, a.name, None, None, None, {"cloud_job": a.job}, source="cloud")
            # written before the machine is told, and reported through the journal too: the answer may be lost
            self.store.add_print_job(a.job, planned["id"])
            self.store.print_starts(a.job)
            try:
                ops.start(a.path)
            except OPS_ERRORS as e:
                registry.prints.delete(planned["id"])
                said = without_address(str(e), printer)[:1000]
                self.store.end_print_job(a.job, {"job": a.job, "status": "failed", "message": said})
                raise AdapterError(said) from e
            self.store.end_print_job(a.job, {"job": a.job, "status": "started"})
