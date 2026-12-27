"""The failure watch shared with the workspace: what it sees goes there, and its members can set it.

The checks are made here by the engine (camera/watch.py), with or without the Internet, and nothing here ever pauses
a printer. Refused unless the permission "failure_watch" was given on this Bridge. A check leaves as a verdict; only the
one that raised an alert takes its picture with it, small and rebuilt. Which camera it is, and whether an AI provider
looks at its pictures (it costs money, and shows the workshop to someone else), are decided here.
"""
from __future__ import annotations

import base64
import logging
from typing import Any

from ..camera.hub import CameraError, NoCamera
from ..camera.settings import TimelapseDefaults, WatchSettings, change, load
from ..camera.watch import image_path, watch
from ..core.i18n import tr
from ..modules import registry
from ..modules.repo import NotFound
from . import protocol as p
from .cameras import light
from .prints import Refused
from .store import BridgeStore

log = logging.getLogger("printos.bridge")
SIDE = 640                    # longest side of the picture of an alert, in pixels


def camera_use(policy: dict[str, bool], printer: dict[str, Any]) -> p.CameraUse:
    s = load(printer)
    return p.CameraUse(timelapse=s.timelapse if policy["timelapses"] else None, watch=s.watch if policy["failure_watch"] else None)


def set_films(printer: dict[str, Any], s: TimelapseDefaults) -> None:
    change(printer["id"], timelapse=s)


class FailureWatch:
    def __init__(self, store: BridgeStore) -> None:
        self.store = store

    # ---------------------------------------------------------------- what the engine says (link.py), from its threads
    def heard(self, message: dict[str, Any]) -> None:
        if not self.store.link or not self.store.policy["failure_watch"]:
            return
        try:
            self.store.add_check(self._record(message["check"], message["kind"]).model_dump(exclude_none=True))
        except Exception:  # noqa: BLE001 - the watch itself goes on
            log.exception("check of printer %s", message.get("printer_id"))

    @staticmethod
    def _ref(row: dict[str, Any]) -> str:
        return p.ref({"id": row["id"], "created_at": row["ts"]})

    def _record(self, row: dict[str, Any], kind: str | None) -> p.WatchRecord:
        pr = registry.prints.find(row["print_id"]) if row["print_id"] else None
        reason = row["reason"] or ""
        if row["verdict"] == "error":              # the camera or the provider answered this: it may quote an address
            reason = tr("Le fournisseur d'IA n'a pas répondu : voir ce contrôle dans l'atelier.") if row["method"] == "ai" else tr("La caméra ne répond pas : vérifiez-la dans l'atelier.")
        return p.WatchRecord(
            id=self._ref(row), printer=p.ref(registry.printers.get(row["printer_id"])), print=p.ref(pr) if pr else None, layer=row["layer"],
            method=row["method"], verdict=row["verdict"], confidence=row["confidence"], reason=reason[:500], still=(row["metrics"] or {}).get("still") or 0,
            kind=kind, dismissed=bool(row["dismissed"]), picture=self._picture(row) if kind else None)

    @staticmethod
    def _picture(row: dict[str, Any]) -> str | None:
        try:
            return base64.b64encode(light(image_path(row["image"]).read_bytes(), side=SIDE, most=p.MAX_WATCH_PICTURE)).decode()
        except Exception as e:  # noqa: BLE001 - the alert goes without
            log.info("check %s has no picture (%s)", row["id"], type(e).__name__)
            return None

    # ---------------------------------------------------------------- commands
    def set(self, printer: dict[str, Any], s: WatchSettings) -> None:
        now = load(printer).watch
        if s.ai and not now.ai:
            raise Refused(tr("L'avis de l'IA s'active dans l'atelier : il envoie des images à un fournisseur et peut coûter."))
        change(printer["id"], watch=s)

    def test(self, printer: dict[str, Any]) -> None:
        """Its result comes back like that of any check."""
        try:
            watch.test_now(printer["id"], ai=False)
        except NoCamera as e:
            raise ValueError(str(e)) from e
        except CameraError as e:
            log.info("camera of printer %s: %s", printer["id"], e)
            raise ValueError(tr("La caméra ne répond pas : vérifiez-la dans l'atelier.")) from e

    def dismiss(self, check: str) -> None:
        row = registry.watch_checks.find(int(check.split("-")[0]))
        if row is None or self._ref(row) != check or not row["alerted"]:
            raise NotFound(tr("Alerte introuvable dans l'atelier"))
        watch.dismiss(row["id"])
