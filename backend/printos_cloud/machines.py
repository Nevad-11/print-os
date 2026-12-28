"""The machines of the workshop handled from the browser, through their Bridge: the commands of the machine page and the
files kept on a printer. What the machine offers, and whether a command may be carried out now, is decided there
(bridge/machines.py), by the engine and under the owner's permissions; this side says who may ask.

What is only read is shared for a moment between the people who look at the same machine. A long command (homing,
calibration, macro) is followed by asking the Bridge how it ends: nothing waits here, and a restart loses nothing.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from printos.api import printfiles
from printos.bridge import protocol as p
from printos.core import tenancy
from printos.core.db import audit
from printos.core.i18n import N_, tr
from printos.modules import registry
from printos.printers import control
from printos.printers.adapters import AdapterError
from printos.printers.files import SLOW_START

from .access import COMMAND, READ, Access
from .context import Service, service

if TYPE_CHECKING:
    from .bridges import Entry, Hub, Link

FRESH = 1.5                     # seconds an answer is shared
NO_CONTROL = N_("Les commandes de la machine ne sont pas autorisées par « {0} » : à activer dans l'atelier, sur cet ordinateur")
NO_FILES = N_("Les fichiers des imprimantes ne sont pas partagés par « {0} » : à activer dans l'atelier, sur cet ordinateur")
NO_PRINTS = N_("L'envoi d'impressions n'est pas autorisé par « {0} » : à activer dans l'atelier, sur cet ordinateur")
_TASK = re.compile(r"machine-(\d{1,18})-([0-9A-Za-z]{1,40})")


class Machines:
    def __init__(self, hub: "Hub") -> None:
        self.hub = hub
        self._lock = threading.Lock()
        self._asking: dict[tuple[str, ...], threading.Lock] = {}
        self._said: dict[tuple[str, ...], tuple[float, Any]] = {}

    def _reach(self, printer_id: int, permission: str, refusal: str) -> tuple["Entry", "Link"]:
        e, link = self.hub.reach(printer_id, permission, refusal)
        if not e.live.get("online"):
            raise AdapterError(tr("Imprimante hors ligne"))
        return e, link

    def _ask(self, e: "Entry", name: str, args: dict[str, Any], timeout: float = 15.0) -> p.Result:
        t = tenancy.current()
        assert t
        return self.hub.ask(t.id, e.device_id, name, {"printer": e.local_id} | args, t.user_id, timeout)

    def _shared(self, e: "Entry", name: str, args: dict[str, Any]) -> p.Result:
        """One question at a time for each machine, whoever asks."""
        key = (e.device_id, e.local_id, name, *map(str, args.values()))
        with self._lock:
            now = time.monotonic()
            self._said = {k: v for k, v in self._said.items() if now - v[0] < FRESH}
            for k in [k for k, x in self._asking.items() if k != key and not x.locked() and k not in self._said]:
                del self._asking[k]
            mine = self._asking.setdefault(key, threading.Lock())
        with mine:
            said = self._said.get(key)
            if not said or time.monotonic() - said[0] > FRESH:
                said = self._said[key] = (time.monotonic(), self._ask(e, name, args))
        return said[1]

    # ---------------------------------------------------------------- commands of the machine
    def controls(self, printer_id: int) -> dict[str, Any]:
        try:
            e, _ = self._reach(printer_id, "manual_control", NO_CONTROL)
            m = self._shared(e, "machine.describe", {}).machine
        except AdapterError as err:
            return control.unavailable(str(err))
        if m is None or not m.available:
            return control.unavailable((m.reason if m else None) or tr("Commande machine indisponible"))
        return m.model_dump() | {"console": None}                 # typed in the workshop only

    def control(self, printer_id: int, action: str, args: dict[str, Any]) -> dict[str, Any]:
        e, _ = self._reach(printer_id, "manual_control", NO_CONTROL)
        try:
            wanted = p.ControlArgs.model_validate(args | {"printer": e.local_id, "action": action}).model_dump(exclude={"printer"}, exclude_none=True)
        except ValidationError as err:
            raise HTTPException(422, tr("Valeur invalide pour {0}", ".".join(map(str, err.errors()[0]["loc"])) or action)) from None
        r = self._ask(e, "machine.control", wanted, 30.0)
        with self._lock:                                           # what was said before the command is over
            self._said = {k: v for k, v in self._said.items() if k[:2] != (e.device_id, e.local_id)}
        audit("user", "printer.control", {"id": printer_id, "action": action, "args": {k: v for k, v in wanted.items() if k != "action"}})
        if not r.started:
            return {"ok": True}
        return {"ok": True, "job": self._job(printer_id, r.started, action, p.Task(status="running"))}

    @staticmethod
    def _job(printer_id: int, task: str, action: str | None, t: p.Task) -> dict[str, Any]:
        name = registry.printers.get(printer_id)["name"]
        error = {"failed": t.message or tr("Commande refusée par le Bridge"),
                 "unknown": tr("L'issue de cette commande n'est pas connue : vérifiez la machine.")}.get(t.status)
        return {"id": f"machine-{printer_id}-{task}", "kind": "printer", "label": f"{name} : {action}" if action else name,
                "status": {"running": "running", "done": "done"}.get(t.status, "error"), "progress": 0.1 if t.status == "running" else 1.0,
                "message": tr("Commande envoyée à {0}…", name) if t.status == "running" else "", "result": {"responses": t.responses} if t.status == "done" else None,
                "error": error, "created_at": time.time(), "finished_at": None if t.status == "running" else time.time()}

    def job(self, job_id: str) -> dict[str, Any] | None:
        """A long command, as the engine's own jobs. None: not one of these."""
        m = _TASK.fullmatch(job_id)
        if not m:
            return None
        printer_id = int(m[1])
        e, _ = self.hub.reach(printer_id, "manual_control", NO_CONTROL)
        return self._job(printer_id, m[2], None, self._shared(e, "machine.task", {"task": m[2]}).task or p.Task(status="unknown"))

    # ---------------------------------------------------------------- files kept on the machine
    def capabilities(self, printer_id: int) -> dict[str, Any]:
        """What the queue asks (send and start), and what the page of the files asks beside it."""
        out = printfiles.capabilities(printer_id)
        try:
            e, link = self._reach(printer_id, "printer_files", NO_FILES)
        except AdapterError as err:
            return out | {"list": False, "delete": False, "stored": {"available": False, "reason": str(err)}}
        has = e.live.get("storage") or {}
        return out | {"list": bool(has.get("list")), "delete": bool(has.get("delete")), "locations": list(has.get("locations") or ["local"]),
                      "stored": {"available": True, "start": bool(has.get("start") and link.policy.get("remote_prints"))}}

    def files(self, printer_id: int, location: str) -> list[dict[str, Any]]:
        e, _ = self._reach(printer_id, "printer_files", NO_FILES)
        return [f.model_dump() for f in self._shared(e, "files.list", {"location": location}).files or []]

    def delete(self, printer_id: int, paths: list[str]) -> dict[str, Any]:
        e, _ = self._reach(printer_id, "printer_files", NO_FILES)
        failed = self._ask(e, "files.delete", {"paths": paths}, 40.0).failed or []
        with self._lock:
            self._said = {k: v for k, v in self._said.items() if k[:3] != (e.device_id, e.local_id, "files.list")}
        audit("user", "printer.files.delete", {"printer_id": printer_id, "paths": paths, "failed": failed})
        return {"deleted": [x for x in paths if x not in failed], "failed": failed}

    def start(self, printer_id: int, body: printfiles.StartIn) -> dict[str, Any]:
        e, _ = self._reach(printer_id, "remote_prints", NO_PRINTS)
        job, name = str(uuid.uuid4()), registry.printers.get(printer_id)["name"]
        planned = printfiles._planned(printer_id, body.path, body.name, body.model_id, body.material_id, body.material_used)
        self.hub.prints.stored(job, e.device_id, printer_id, planned["id"], name, planned["params"]["sent_file"])
        audit("user", "printer.print.start", {"printer_id": printer_id, "path": body.path})
        try:
            self._ask(e, "files.start", {"job": job, "path": body.path, "name": planned["name"][:300]}, SLOW_START + 15)
        except AdapterError as err:
            self.hub.prints.stored_ended(job, planned["id"], err)
            raise
        self.hub.prints.stored_ended(job, planned["id"], None)
        return {"started": True, "print_id": planned["id"]}


# ------------------------------------------------------------------ called by the interface

class ControlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["jog", "home", "motors_off", "set_temp", "set_fan", "set_light", "calibrate", "macro", "save_config", "emergency_stop"]
    args: dict[str, Any] = Field(default_factory=dict, max_length=5)


def routes(needs: Any) -> APIRouter:
    r = APIRouter()

    @r.post("/printers/{pid}/control")
    def control_machine(pid: int, body: ControlIn, a: Access = Depends(needs("machine", COMMAND)), s: Service = Depends(service)) -> dict[str, Any]:
        return s.hub.machines.control(pid, body.action, body.args)

    @r.get("/printers/{pid}/files/capabilities")
    def capabilities(pid: int, a: Access = Depends(needs("queue", READ)), s: Service = Depends(service)) -> dict[str, Any]:
        return s.hub.machines.capabilities(pid)

    @r.get("/printers/{pid}/files")
    def files(pid: int, location: Literal["local", "usb"] = "local", a: Access = Depends(needs("storage", COMMAND)), s: Service = Depends(service)) -> list[dict[str, Any]]:
        return s.hub.machines.files(pid, location)

    @r.post("/printers/{pid}/files/delete")
    def delete_files(pid: int, body: printfiles.DeleteIn, a: Access = Depends(needs("storage", COMMAND)), s: Service = Depends(service)) -> dict[str, Any]:
        return s.hub.machines.delete(pid, body.paths)

    @r.post("/printers/{pid}/print")
    def start_stored(pid: int, body: printfiles.StartIn, a: Access = Depends(needs("storage", COMMAND)), s: Service = Depends(service)) -> dict[str, Any]:
        return s.hub.machines.start(pid, body)
    return r
