"""Phone access: the interface and the API on the local network, for a phone or a tablet.

Off by default. When the user turns it on (Settings › General › Phone), a second HTTP listener opens on all
interfaces (0.0.0.0:<port>, 8770 by default) next to the desktop app's loopback one. It serves the built
interface and the same API, behind its own access key:

- the key is random (256 bits), kept in the system credential store, and stays the same across restarts
  so that a paired phone keeps working; "revoke" replaces it and every paired device has to scan again;
- requests that come through this listener are marked (scope["printos.remote"]): only the access key is
  accepted there (not the desktop's per-launch token), and phone access cannot be managed from a phone;
- the desktop shares the key as a QR code: http://<PC address>:<port>/?k=<key>.

Plain HTTP on the local network: anyone on the same network who gets the key can drive the workshop.
Keep it for a home or workshop network. From anywhere: the built-in Tailscale helper (core/tailnet.py) puts
this listener on the user's private tailnet; never open the port on the internet router.
"""
from __future__ import annotations

import ipaddress
import logging
import secrets
import socket
import threading
from typing import Any

from .db import get_setting, set_setting

log = logging.getLogger("printos.remote")

SECRET_NAME = "remote_access_key"
DEFAULT_PORT = 8770
SCOPE_FLAG = "printos.remote"


def load_settings() -> dict[str, Any]:
    s = {"enabled": False, "port": DEFAULT_PORT, "tailscale": False}
    s.update(get_setting("remote") or {})
    return s


def lan_addresses() -> list[str]:
    """IPv4 addresses of this computer that a phone on the same network (or VPN) can reach, best first."""
    found: list[str] = []
    try:   # the interface used to reach the internet (no packet is sent by a UDP connect)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out: list[str] = []
    for a in found:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        # private networks and VPNs such as Tailscale (100.64.0.0/10); never loopback or link-local
        if ip.is_loopback or ip.is_link_local or not (ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")):
            continue
        if a not in out:
            out.append(a)
    return out


class RemoteAccess:
    def __init__(self) -> None:
        self.app: Any = None
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._key: str | None = None
        self.error: str | None = None
        self.port: int | None = None

    # ---------------------------------------------------------------- access key
    def key(self) -> str:
        if self._key is None:
            from .secrets import secrets_store
            k = secrets_store.get(SECRET_NAME)
            if not k:
                k = secrets.token_urlsafe(32)
                secrets_store.set(SECRET_NAME, k)
            self._key = k
        return self._key

    def check(self, supplied: str) -> bool:
        return bool(supplied) and secrets.compare_digest(supplied.encode(), self.key().encode())

    def revoke(self) -> str:
        from .secrets import secrets_store
        k = secrets.token_urlsafe(32)
        secrets_store.set(SECRET_NAME, k)
        self._key = k
        return k

    # ---------------------------------------------------------------- listener
    @property
    def running(self) -> bool:
        return bool(self._server and getattr(self._server, "started", False) and self._thread and self._thread.is_alive())

    async def _remote_app(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope = dict(scope)
        scope[SCOPE_FLAG] = True
        await self.app(scope, receive, send)

    def start(self, port: int) -> None:
        import time
        import uvicorn
        with self._lock:
            self._stop_locked()
            self.error, self.port = None, port
            self.key()
            config = uvicorn.Config(self._remote_app, host="0.0.0.0", port=port, lifespan="off", interface="asgi3",
                                    log_level="warning", access_log=False)
            server = uvicorn.Server(config)
            err: list[str] = []

            def run() -> None:
                try:
                    server.run()
                except SystemExit:   # uvicorn exits when the port cannot be bound
                    err.append("bind")
                except Exception as e:  # noqa: BLE001
                    err.append(str(e))

            self._server = server
            self._thread = threading.Thread(target=run, name="remote-access", daemon=True)
            self._thread.start()
            t0 = time.time()
            while time.time() - t0 < 5 and not server.started and self._thread.is_alive():
                time.sleep(0.02)
            if not server.started:
                from .i18n import tr
                self.error = tr("Le port {0} est déjà utilisé ou refusé : choisissez-en un autre.", port)
                log.warning("phone access: cannot listen on port %s (%s)", port, err or "timeout")
                self._stop_locked()
                return
            log.info("phone access on port %s", port)

    def _stop_locked(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server, self._thread = None, None

    def stop(self) -> None:
        from .tailnet import tailnet
        tailnet.stop()
        with self._lock:
            self._stop_locked()

    def apply(self, settings: dict[str, Any] | None = None) -> None:
        """Opens or closes the listener (and the Tailscale helper) as the settings say."""
        from .tailnet import tailnet
        s = settings or load_settings()
        if s.get("enabled") and self.app is not None:
            if not (self.running and self.port == int(s["port"])):
                self.start(int(s["port"]))
            if s.get("tailscale") and self.running:
                tailnet.start(int(s["port"]))
            else:
                tailnet.stop()
        else:
            self.stop()
            self.error = None

    def retry(self) -> None:
        """The port was busy (another program, the previous PRINT OS still closing): try again now and then."""
        s = load_settings()
        if self.error and s.get("enabled") and not self.running:
            self.apply(s)

    def check_key_expiry(self) -> None:
        """Tailscale asks to sign in again after some months: say so a week ahead, once per expiry date."""
        import time
        from .tailnet import tailnet
        from .i18n import tr
        from .notify import notify
        exp = tailnet.status().get("key_expiry")
        if not exp or exp - time.time() > 7 * 86400 or get_setting("tailscale_expiry_notified") == exp:
            return
        set_setting("tailscale_expiry_notified", exp)
        notify(tr("Connexion Tailscale à renouveler"),
               tr("La connexion de cet ordinateur à Tailscale expire le {0}. Pour garder l'accès hors du Wi-Fi, prolongez-la dans "
                  "la console Tailscale (page Machines) ou reconnectez-vous dans Paramètres › Général › Téléphone.",
                  time.strftime("%d/%m/%Y", time.localtime(exp))), "warning", "remote")

    def status(self) -> dict[str, Any]:
        s = load_settings()
        addrs = lan_addresses()
        port = int(s["port"])
        urls = [f"http://{a}:{port}/" for a in addrs]
        from .tailnet import tailnet
        ts = tailnet.status()
        ts["enabled"] = bool(s.get("tailscale"))
        ts["pair_url"] = f"{ts['url']}?k={self.key()}" if s["enabled"] and ts.get("state") == "Running" and ts.get("url") else None
        return {"enabled": bool(s["enabled"]), "port": port, "running": self.running, "error": self.error,
                "addresses": addrs, "urls": urls,
                "pair_url": f"{urls[0]}?k={self.key()}" if urls and s["enabled"] else None,
                "pair_urls": [f"{u}?k={self.key()}" for u in urls] if s["enabled"] else [],
                "tailscale": ts}

    def save(self, enabled: bool, port: int, tailscale: bool | None = None) -> dict[str, Any]:
        s = load_settings()
        s.update({"enabled": bool(enabled), "port": int(port)})
        if tailscale is not None:
            s["tailscale"] = bool(tailscale)
        set_setting("remote", s)
        self.apply(s)
        return self.status()

    def tailscale_logout(self) -> dict[str, Any]:
        from .tailnet import tailnet
        tailnet.logout()
        s = load_settings()
        s["tailscale"] = False
        set_setting("remote", s)
        return self.status()


remote = RemoteAccess()
