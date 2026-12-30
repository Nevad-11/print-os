"""Notifications of a workspace pushed to the browsers that asked for them, telephone in the pocket included.

The browser gives an address at its maker's own service (Google, Mozilla, Apple, Microsoft) and a key: what is sent is
encrypted for that browser alone (RFC 8291), so the service in between carries it without reading it, and signed with
the key of this one (RFC 8292, PRINTOS_CLOUD_PUSH_KEY). A database trigger writes one line per device with each
notification, in the same transaction; a worker sends it. That address is chosen by a browser, hence by a person: the
same guard as for webhooks. A device belongs to a session: signed out, or removed from the workspace, it gets nothing.
"""
from __future__ import annotations

import binascii
import json
import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from printos.core.i18n import tr

from . import security, webhooks
from .access import READ, Access, workspaces_of
from .context import Service, User, current_user, limit, require, service
from .webpush import b64, check_browser_key, point, read_key, sealed, unb64, vapid

log = logging.getLogger("printos.cloud.push")
workspace = APIRouter()
PER_DAY = 1000                    # per workspace: against a scenario that runs wild, not an offer
RETRIES = (30.0, 300.0, 1200.0)   # seconds before the 2nd, 3rd and 4th attempts
LEASE = 60.0
MOST = 3800                       # bytes of a message, once encrypted: 4096
KEPT = 4 * 3600                   # seconds a push service waits for a telephone that is switched off
_GONE = (404, 410)                # that browser took its permission back


class Push:
    IDLE = 2.0

    def __init__(self, s: Service) -> None:
        self.s = s
        self.key = read_key(s.settings.push_key)
        self.public = b64(point(self.key.public_key()))
        self._stop, self._wake = threading.Event(), threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self._threads = [threading.Thread(target=self._run, name=f"cloud-push-{i}", daemon=True) for i in range(4)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        for t in self._threads:
            t.join(webhooks.WHOLE + 5)

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.work():
                    continue
            except Exception:  # noqa: BLE001 - tried again when the lease ends
                log.exception("a notification could not be handled")
            self._wake.wait(self.IDLE)
            if not self._stop.is_set():
                self._wake.clear()

    def work(self) -> bool:
        """Sends the next one. False when nothing is waiting."""
        with self.s.db.tx() as c:
            n = c.execute("SELECT id, user_id::text, workspace_id::text FROM cloud.next_push(%s)", (LEASE,)).fetchone()
        if n is None:
            return False
        with self.s.db.tx(user=n["user_id"]) as c:
            m = c.execute("SELECT p.id, p.attempts, p.content, d.id AS device, d.endpoint, d.key, d.auth FROM cloud.pushes p JOIN cloud.push_devices d ON d.id = p.device_id "
                          "JOIN cloud.sessions x ON x.id = d.session_id AND x.expires_at > now() JOIN cloud.users u ON u.id = d.user_id AND u.disabled_at IS NULL "
                          "WHERE p.id = %s", (n["id"],)).fetchone()
            mine = {a.workspace_id: a for a in workspaces_of(c, n["user_id"], self.s.plans)} if m else {}
            a = mine.get(n["workspace_id"])
            if m and not a:                       # removed from the workspace: that device is told nothing more of it
                c.execute("DELETE FROM cloud.push_devices WHERE id = %s", (m["device"],))
                return True
            if a and a.locked:
                a = None
            if a:
                try:
                    security.hit(c, f"pushes:{a.workspace_id}", PER_DAY, 86400)
                except security.TooMany:
                    a = None
            if not a:                             # signed out, without the second factor asked for, or far too many today
                c.execute("DELETE FROM cloud.pushes WHERE id = %s", (n["id"],))
                return True
        again = False
        try:
            status = self._send(m, a, len(mine) > 1)
            if status in _GONE:
                with self.s.db.tx(user=n["user_id"]) as c:
                    c.execute("DELETE FROM cloud.push_devices WHERE id = %s", (m["device"],))
                return True
            if not 200 <= status < 300:
                log.warning("a push service answered %s", status)
                again = status >= 500 or status in webhooks.AGAIN
        except webhooks.Failed as e:
            again = not e.for_good
        with self.s.db.tx(user=n["user_id"]) as c:
            if again and m["attempts"] <= len(RETRIES):
                c.execute("UPDATE cloud.pushes SET working_until = NULL, next_at = now() + make_interval(secs => %s) WHERE id = %s", (RETRIES[m["attempts"] - 1], m["id"]))
            else:
                c.execute("DELETE FROM cloud.pushes WHERE id = %s", (m["id"],))
        return True

    def _send(self, m: dict[str, Any], a: Access, several: bool) -> int:
        x = m["content"]
        told = {"title": x["title"], "body": x["body"], "id": x.get("id"), "space": a.workspace_id} | ({"name": a.workspace} if several else {})
        text = json.dumps(told, ensure_ascii=False).encode()
        if len(text) > MOST:                      # what every push service accepts
            text = json.dumps(told | {"body": ""}, ensure_ascii=False).encode()
        return webhooks.send(m["endpoint"], sealed(text, bytes(m["key"]), bytes(m["auth"])), {
            "Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm", "TTL": str(KEPT),
            "Urgency": "high" if x.get("level") in ("warning", "error") else "normal",
            "Authorization": vapid(self.key, m["endpoint"], self.s.settings.public_url, time.time())}, self.s.settings.private_webhooks)


# ------------------------------------------------------------------ the page of the workspace

class Keys(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p256dh: str = Field(max_length=100)
    auth: str = Field(max_length=40)


class DeviceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(max_length=2000)
    keys: Keys
    alerts_only: bool = False


def _state(s: Service, a: Access, u: User) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        d = c.execute("SELECT endpoint, alerts_only FROM cloud.push_devices WHERE session_id = %s AND workspace_id = %s", (u.session_id, a.workspace_id)).fetchone()
    return {"key": s.push.public if s.push else None, "endpoint": d["endpoint"] if d else None, "alerts_only": bool(d and d["alerts_only"])}


@workspace.get("/push")
def state(a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """`endpoint`: this browser's, given back to the browser itself so that it knows whether it still is the one."""
    return _state(s, a, u)


@workspace.put("/push")
def turn_on(body: DeviceIn, a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    if not s.push:
        raise HTTPException(404, tr("Introuvable"))
    limit(s, f"push:{u.id}", 60, 3600)
    try:
        webhooks.split(body.endpoint, s.settings.private_webhooks)
        key, auth = unb64(body.keys.p256dh), unb64(body.keys.auth)
        check_browser_key(key, auth)
    except (ValueError, binascii.Error):
        raise HTTPException(400, tr("Ce navigateur a donné une adresse de notification inutilisable.")) from None
    with s.db.tx(user=u.id) as c:
        c.execute("SELECT cloud.take_push_endpoint(%s, %s)", (body.endpoint, u.session_id))
        d = c.execute("INSERT INTO cloud.push_devices(workspace_id, user_id, session_id, endpoint, key, auth, alerts_only) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                      "ON CONFLICT (session_id, workspace_id) DO UPDATE SET endpoint = excluded.endpoint, key = excluded.key, auth = excluded.auth, "
                      "alerts_only = excluded.alerts_only RETURNING id, xmax = 0 AS new",
                      (a.workspace_id, u.id, u.session_id, body.endpoint, key, auth, body.alerts_only)).fetchone()
        if d["new"]:                              # the first one says that it works
            c.execute("INSERT INTO cloud.pushes(device_id, workspace_id, user_id, content) VALUES (%s, %s, %s, %s)", (
                d["id"], a.workspace_id, u.id, Jsonb({"title": tr("Notifications activées"), "body": tr("Cet appareil sera prévenu pour « {0} ».", a.workspace), "level": "info"})))
    s.push.wake()
    return _state(s, a, u)


@workspace.delete("/push")
def turn_off(a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        c.execute("DELETE FROM cloud.push_devices WHERE session_id = %s AND workspace_id = %s", (u.session_id, a.workspace_id))
    return _state(s, a, u)
