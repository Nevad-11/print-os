"""The Bridge inside the desktop application: the same link, on the engine that already follows the printers.

Off until this computer is associated with a workspace: nothing is loaded, written or sent before that. The
application's own data stays the reference; the cloud receives the state of the printers and their prints.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
from typing import TYPE_CHECKING, Any

from ..core.config import get_settings
from ..core.db import audit

if TYPE_CHECKING:
    from .link import BridgeLink
    from .store import BridgeStore

log = logging.getLogger("printos.bridge")


class DesktopBridge:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store: BridgeStore | None = None
        self._link: BridgeLink | None = None
        self._fingerprint: tuple[str, str] = ("", "")       # (device, its fingerprint)

    def _open(self, create: bool = False) -> BridgeStore | None:
        if self._store is None and (create or (get_settings().data_dir / "bridge.db").exists()):
            from .store import BridgeStore
            self._store = BridgeStore()
        return self._store

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        with self._lock:
            store = self._open()
            if store and store.link:
                self._run(store)

    def _run(self, store: BridgeStore) -> None:
        if self._link is None and get_settings().start_background:
            from .link import BridgeLink
            self._link = BridgeLink(store, alone=False)
            self._link.start()
        elif self._link:
            self._link.changed()

    def stop(self) -> None:
        with self._lock:
            if self._link:
                self._link.stop(3.0)
                self._link = None
            if self._store:
                self._store.close()
                self._store = None

    # ---------------------------------------------------------------- from the settings page
    def status(self) -> dict[str, Any]:
        with self._lock:
            store = self._open()
            link = store.link if store else None
            base = {"linked": False, "cloud": os.environ.get("PRINTOS_BRIDGE_CLOUD", ""), "name": socket.gethostname()[:80]}
            if not store or not link:
                return base
            state, detail = (self._link.state, self._link.detail) if self._link else ("stopped", "")
            return base | {"linked": True, "state": state, "detail": detail if state == "offline" else "",
                           "cloud": link["cloud"], "workspace": link["workspace"], "organization": link["organization"],
                           "name": link.get("name") or base["name"], "fingerprint": self._own_fingerprint(link["device_id"]),
                           "waiting": store.count(), "permissions": store.policy,
                           "watched": self._link.cameras.watched() if self._link else [],
                           "films": self._link.films.status() if self._link else {"waiting": 0, "sending": None, "progress": None, "full": False},
                           "works": self._link.works.status() if self._link else {"running": None, "progress": None, "waiting": 0},
                           "library": self._link.library.status() if self._link else {"running": False, "progress": None},
                           "answers": self._link.models.running() if self._link else 0}

    def _own_fingerprint(self, device_id: str) -> str | None:
        if self._fingerprint[0] != device_id:
            from .pairing import PairingError, own_fingerprint
            try:
                self._fingerprint = (device_id, own_fingerprint())
            except PairingError:
                return None                 # the key is gone (data folder moved to another computer): associate again
        return self._fingerprint[1]

    @staticmethod
    def check(cloud: str, code: str) -> dict[str, Any]:
        """Whose workspace this code opens, before accepting."""
        from .pairing import check_code, cloud_origin
        origin = cloud_origin(cloud)
        return check_code(origin, code) | {"cloud": origin}

    def pair(self, cloud: str, code: str, name: str) -> dict[str, Any]:
        from .pairing import cloud_origin, pair
        with self._lock:
            store = self._open(create=True)
            assert store
            pair(store, cloud_origin(cloud), code, name)
            self._run(store)
            return self.status()

    def unpair(self) -> dict[str, Any]:
        from .pairing import unpair
        with self._lock:
            store = self._open()
            if store:
                unpair(store)
                if self._link:
                    self._link.changed()
            return self.status()

    def allow(self, what: str, yes: bool) -> dict[str, Any]:
        with self._lock:
            store = self._open()
            if store and store.link:
                store.allow(what, yes)
                audit("user", f"bridge.{'allow' if yes else 'deny'}", {"what": what})
                if self._link:
                    self._link.changed()
            return self.status()


bridge = DesktopBridge()
