"""How the cameras of the workshops film and watch, and what their failure watch sees.

The Bridge says how each camera is used (kept in `printers.camera`, without which camera it is) and changes it when
asked. The checks are made in the workshop; they come through its journal, and an alert comes with its picture. That
picture stays behind the permission to see the cameras: unlike on the desktop, it is not added to the print, which
everyone in the workspace can read.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import time
from typing import TYPE_CHECKING, Any

from printos.bridge import protocol as p
from printos.camera.settings import load
from printos.camera.watch import alert, image_key
from printos.core import db as engine_db
from printos.core import files as engine_files
from printos.core import tenancy
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.modules import registry
from printos.printers.adapters import AdapterError

from .entitlements import LimitReached, hold_local_rows

if TYPE_CHECKING:
    from .bridges import Hub, Link

log = logging.getLogger("printos.cloud.watch")
KEEP = 100                     # checks without an alert kept for each printer
TEST_TIMEOUT = 40.0            # the camera may have to be opened first
STILL_NEWS = 900.0             # seconds after which an alert that a cut delayed is history: written down, not announced

NOT_SHARED = N_("La surveillance des échecs n'est pas partagée par « {0} » : à autoriser dans l'atelier, sur cet ordinateur.")


class Watch:
    def __init__(self, hub: "Hub") -> None:
        self.hub = hub

    # ---------------------------------------------------------------- for the engine (camera.watch.watch.remote)
    def active(self, printer_id: int) -> dict[str, Any] | None:
        """Whether the print under way is being watched."""
        s = self.hub.status(printer_id)
        if s.get("state") not in ("printing", "paused") or s.get("watch_locked") or not load(registry.printers.get(printer_id)).watch.enabled:
            return None
        under_way = registry.prints.list(where={"printer_id": printer_id, "status": "printing"}, limit=1)
        print_id = under_way[0]["id"] if under_way else None
        last = registry.watch_checks.list(where={"printer_id": printer_id, "print_id": print_id, "method": "local"}, limit=1) if print_id else []
        return {"print_id": print_id, "last_check_at": last[0]["ts"] if last else None, "still_count": last[0]["metrics"].get("still", 0) if last else 0}

    def test(self, printer_id: int, ai: bool) -> list[dict[str, Any]]:
        """What it sees comes back through the journal, like any check."""
        if ai:
            raise AdapterError(tr("L'avis de l'IA se demande dans l'atelier."))
        self._ask(printer_id, "failure_watch", "watch.test", {}, TEST_TIMEOUT)
        return []

    def dismiss(self, check_id: int) -> dict[str, Any]:
        row = registry.watch_checks.get(check_id)
        with engine_db.connect() as c:
            r = c.execute("SELECT ref FROM local_rows WHERE kind = 'check' AND row_id = ?", (check_id,)).fetchone()
        if r is None:
            raise ValueError(tr("Ce contrôle n'a pas donné d'alerte."))
        e, link = self.hub.reach(row["printer_id"], "failure_watch", NOT_SHARED)
        self.hub.ask(link.workspace_id, link.device_id, "watch.dismiss", {"check": r["ref"]}, self._person())
        return registry.watch_checks.update(check_id, {"dismissed": 1})

    def setup(self, printer_id: int, use: p.CameraUse) -> None:
        """Each part is asked with its own permission; the first refusal stops there."""
        for part, permission, name in (("timelapse", "timelapses", "timelapse.setup"), ("watch", "failure_watch", "watch.setup")):
            if (settings := getattr(use, part)) is not None:
                self._ask(printer_id, permission, name, {"settings": settings.model_dump()})
                with engine_db.transaction() as c:           # the Bridge will say the same in a moment
                    known = registry.printers.get(printer_id, c).get("camera") or {}
                    self.kept(c, printer_id, known | {part: settings.model_dump()})

    def _ask(self, printer_id: int, permission: str, name: str, args: dict[str, Any], timeout: float = 15.0) -> None:
        from .films import NOT_SHARED as FILMS_NOT_SHARED
        e, link = self.hub.reach(printer_id, permission, FILMS_NOT_SHARED if permission == "timelapses" else NOT_SHARED)
        self.hub.ask(link.workspace_id, link.device_id, name, {"printer": e.local_id} | args, self._person(), timeout)

    @staticmethod
    def _person() -> str | None:
        t = tenancy.current()
        return t.user_id if t else None

    # ---------------------------------------------------------------- what the Bridge reports
    @staticmethod
    def kept(c: Any, printer_id: int, use: dict[str, Any] | None) -> None:
        said = json.dumps(use or {}, sort_keys=True)
        c.execute("UPDATE printers SET camera = ? WHERE id = ? AND camera <> ?", (said, printer_id, said))

    def record(self, c: Any, link: "Link", d: p.WatchRecord, at: float) -> None:
        """In the caller's transaction."""
        r = c.execute("SELECT printer_id FROM device_printers WHERE device_id = ? AND local_id = ?", (link.device_id, d.printer)).fetchone()
        if r is None:
            return
        pid = r["printer_id"]
        told = d.kind is not None or d.dismissed
        if told:
            hold_local_rows(c.raw)
            seen = c.execute("SELECT t.id FROM local_rows l JOIN watch_checks t ON t.id = l.row_id WHERE l.kind = 'check' AND l.ref = ? AND t.printer_id = ?",
                             (d.id, pid)).fetchone()
            if seen:
                if d.dismissed:
                    registry.watch_checks.update(seen["id"], {"dismissed": 1}, c)
                    self._told(pid)
                return
            if d.kind is None:
                return                                       # an alert this workspace was never told about
        row = registry.watch_checks.create({
            "printer_id": pid, "print_id": self.hub._known(c, "print", d.print, link.device_id) if d.print else None, "ts": at, "layer": d.layer,
            "method": d.method, "verdict": d.verdict, "confidence": d.confidence, "reason": d.reason, "metrics": {"still": d.still}, "image": None,
            "alerted": d.kind is not None, "dismissed": d.dismissed}, c)
        if d.kind is None:
            c.execute("DELETE FROM watch_checks WHERE printer_id = ? AND alerted = 0 AND id NOT IN "
                      "(SELECT id FROM watch_checks WHERE printer_id = ? AND alerted = 0 ORDER BY ts DESC, id DESC LIMIT ?)", (pid, pid, KEEP))
        else:
            self.hub._remember(c, "check", d.id, row["id"])
            self._keep(c, row, d)
            if not d.dismissed and time.time() - at < STILL_NEWS:
                alert(registry.printers.get(pid, c), row, d.kind, None)
        self._told(pid)

    @staticmethod
    def _keep(c: Any, row: dict[str, Any], d: p.WatchRecord) -> None:
        """The picture of an alert, if there is one and room for it: the alert matters more than its picture."""
        try:
            data = base64.b64decode(d.picture or "", validate=True)
        except binascii.Error:
            data = b""
        if len(data) > p.MAX_WATCH_PICTURE or not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
            if d.picture:
                log.warning("picture of check %s refused", row["id"])
            return
        rel = f"{row['printer_id']}/{row['id']}.jpg"
        try:
            with engine_db.transaction():
                engine_files.store().put(image_key(rel), data)
                registry.watch_checks.update(row["id"], {"image": rel}, c)
        except LimitReached:
            log.info("no room for the picture of check %s", row["id"])

    @staticmethod
    def _told(printer_id: int) -> None:
        bus.broadcast({"type": "watch", "printer_id": printer_id})
