"""Cameras of a workshop, seen from its workspace while someone watches.

One relay per camera: opened by the first person who watches, shared by the others, closed shortly after the last one
leaves. The Bridge opens the link (/api/bridge/cameras/{stream}), named by a random identifier given to it alone, used
once. The service asks for one picture after another and keeps only the last, in memory; nothing is written. A picture
stays only when someone adds it to a print, which goes through the library like any photo.

Everything here runs in the event loop, except what is marked otherwise: a person who watches holds no thread.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from typing import TYPE_CHECKING, Any, AsyncGenerator, Awaitable, Callable

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from printos.api.camera import mjpeg
from printos.bridge import protocol as p
from printos.camera.hub import CameraError, Frame
from printos.core import tenancy
from printos.core.i18n import N_, tr
from printos.modules import registry
from printos.printers.adapters import AdapterError

from .access import CAMERAS
from .accounts import limit, still_allowed
from .context import Service, User, current_user, service
from .prints import known_bridge
from .security import TooMany

if TYPE_CHECKING:
    from .bridges import Entry, Hub

log = logging.getLogger("printos.cloud.cameras")
WATCH_FOR = 20 * 60.0        # seconds after which someone watching is asked whether they still are
LINGER = 5.0                 # seconds a camera stays open after the last person left (a page reloaded)
STALLED = 30.0               # someone who has taken no picture for this long no longer counts
FIRST = 20.0                 # patience for the first picture
ANSWER = 15.0                # patience for the Bridge: to join, then to answer each request
CHECK_EVERY = 20.0           # is this person still a member, still signed in?
WATCHERS = 12                # at once in one workspace

public = APIRouter()         # /api/bridge/cameras/…            called by the Bridge itself
workspace = APIRouter()      # /api/w/{id}/printers/{pid}/camera  the engine's own path

NOT_SENT = N_("Le Bridge n'a pas envoyé d'image.")
CUT = N_("La liaison avec la caméra a été coupée.")


class Relay:
    def __init__(self, workspace_id: str, printer_id: int, e: "Entry") -> None:
        self.id = str(uuid.uuid4())
        self.workspace_id, self.printer_id, self.device_id, self.local_id = workspace_id, printer_id, e.device_id, e.local_id
        self.picture: bytes | None = None
        self.seq, self.at = 0, 0.0
        self.message: str | None = None                # why there is no picture
        self.watchers: dict[object, float] = {}        # person -> when they last took a picture, or waited for one
        self.left = time.monotonic()
        self.linked, self.over = asyncio.Event(), asyncio.Event()
        self.times: deque[float] = deque(maxlen=10)
        self._news = asyncio.Event()

    def here(self, who: object) -> None:
        self.watchers[who] = self.left = time.monotonic()

    def watched(self) -> int:
        now = time.monotonic()
        for who, at in list(self.watchers.items()):
            if now - at > STALLED:
                self.watchers.pop(who, None)
        return len(self.watchers)

    def show(self, picture: bytes) -> None:
        self.picture, self.message, self.at = picture, None, time.time()
        self.seq += 1
        self.times.append(self.at)
        self._told()

    def end(self, message: str | None = None) -> None:
        if not self.over.is_set():
            self.message = message or self.message
            self.over.set()
            self.picture = None
            self._told()

    def _told(self) -> None:
        self._news.set()
        self._news = asyncio.Event()

    async def after(self, seq: int, timeout: float) -> bytes | None:
        """The picture that follows this one, or None: nothing new in time, or the relay is over."""
        until = time.monotonic() + timeout
        while self.seq <= seq and not self.over.is_set():
            news = self._news
            try:
                await asyncio.wait_for(news.wait(), max(0.0, until - time.monotonic()))
            except asyncio.TimeoutError:
                return None
        return None if self.over.is_set() else self.picture


class Cameras:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._relays: dict[int, Relay] = {}            # printer -> its last relay, over or not
        self._expected: dict[str, Relay] = {}          # stream -> relay the Bridge has not joined yet
        self._tasks: set[asyncio.Task[None]] = set()

    # ---------------------------------------------------------------- for the engine (camera.hub.remote), from any thread
    def status(self, printer_id: int) -> dict[str, Any]:
        out = {"running": False, "viewers": 0, "source": None, "source_kind": "bridge", "fps": None, "error": None, "last_frame_at": None, "watch_for": WATCH_FOR}
        r = self._relays.get(printer_id)
        if r and r.workspace_id == tenancy.current_id():
            t = list(r.times)
            if not r.over.is_set():
                return out | {"running": True, "viewers": len(r.watchers), "last_frame_at": r.at or None, "error": tr(r.message) if r.message else None,
                              "fps": round((len(t) - 1) / (t[-1] - t[0]), 1) if len(t) > 2 and t[-1] > t[0] else None}
            out["error"] = tr(r.message) if r.message else None
        try:
            self.camera_of(printer_id)
        except AdapterError as err:                    # what prevents it now matters more than how it ended before
            out["error"] = str(err)
        return out

    def snapshot(self, printer_id: int, timeout: float = FIRST) -> Frame:
        """One picture taken now (called from a worker thread)."""
        t = tenancy.current()
        assert t and self.hub.loop
        limit(self.s, f"camera:{t.user_id}", 60, 60)
        try:
            e = self.camera_of(printer_id)
            return asyncio.run_coroutine_threadsafe(self._one(t.id, printer_id, e, t.user_id, timeout), self.hub.loop).result()
        except AdapterError as err:
            raise CameraError(str(err)) from err

    def camera_of(self, printer_id: int) -> "Entry":
        """Reads the database: from a worker thread."""
        registry.printers.get(printer_id)              # of this workspace, or not found
        e = self.hub.entry(printer_id)
        link = self.hub.links.get(e.device_id) if e else None
        if e is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        if link is None:
            raise AdapterError(tr("Bridge hors ligne"))
        if not e.live.get("has_camera"):
            raise AdapterError(tr("Cette imprimante n'a pas de caméra connue du Bridge."))
        if not link.policy.get("cameras"):
            raise AdapterError(tr("Les caméras ne sont pas partagées par « {0} » : à autoriser dans l'atelier, sur cet ordinateur.", link.name))
        return e

    # ---------------------------------------------------------------- people
    def _open(self, workspace_id: str, printer_id: int, e: "Entry", user_id: str | None, who: object) -> Relay:
        if sum(r.watched() for r in self._relays.values() if r.workspace_id == workspace_id and not r.over.is_set()) >= WATCHERS:
            raise AdapterError(tr("Trop de personnes regardent les caméras de cet espace en même temps."))
        r = self._relays.get(printer_id)
        if r is None or r.over.is_set() or r.device_id != e.device_id:
            if r:
                r.end()
            r = self._relays[printer_id] = Relay(workspace_id, printer_id, e)
            task = asyncio.create_task(self._ask(r, user_id))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        r.here(who)
        return r

    async def _ask(self, r: Relay, user_id: str | None) -> None:
        self._expected[r.id] = r
        try:
            await run_in_threadpool(self.hub.ask, r.workspace_id, r.device_id, "camera.watch", {"printer": r.local_id, "stream": r.id}, user_id)
            await asyncio.wait_for(r.linked.wait(), ANSWER)
        except AdapterError as err:
            r.end(str(err))
        except asyncio.TimeoutError:
            r.end(NOT_SENT)
        except Exception:
            r.end(CUT)
            raise
        finally:
            self._expected.pop(r.id, None)

    async def _first(self, r: Relay, who: object, seq: int, timeout: float) -> bytes:
        until = time.monotonic() + timeout
        while not (picture := await r.after(seq, 1.0)):
            if r.over.is_set() or time.monotonic() > until:
                raise AdapterError(tr(r.message or NOT_SENT))
            r.here(who)
        return picture

    async def _one(self, workspace_id: str, printer_id: int, e: "Entry", user_id: str | None, timeout: float) -> Frame:
        who = object()
        r = self._open(workspace_id, printer_id, e, user_id, who)
        try:
            data = await self._first(r, who, r.seq - 1 if r.seq and time.time() - r.at < 2 else r.seq, timeout)
            return Frame(data, r.at, r.seq, True)
        finally:
            r.watchers.pop(who, None)

    async def watch(self, workspace_id: str, printer_id: int, e: "Entry", user_id: str, allowed: Callable[[], Awaitable[bool]]) -> AsyncGenerator[bytes, None]:
        """The pictures for one person. Raises before the first one if there is none."""
        who = object()
        r = self._open(workspace_id, printer_id, e, user_id, who)
        try:
            picture: bytes | None = await self._first(r, who, 0, FIRST)
            until = time.monotonic() + WATCH_FOR
            check = time.monotonic() + CHECK_EVERY
            while not r.over.is_set() and time.monotonic() < until:
                seq = r.seq
                if picture:
                    yield picture
                r.here(who)
                if time.monotonic() >= check:
                    check = time.monotonic() + CHECK_EVERY
                    if not await allowed():
                        return
                picture = await r.after(seq, 5.0)
        finally:
            r.watchers.pop(who, None)

    # ---------------------------------------------------------------- the Bridge
    def bridge_gone(self, device_id: str) -> None:
        """Disconnected, revoked, or its owner no longer shares the cameras (from any thread)."""
        def end() -> None:
            for r in self._relays.values():
                if r.device_id == device_id:
                    r.end(N_("Bridge hors ligne"))
        if self.hub.loop:
            self.hub.loop.call_soon_threadsafe(end)

    def join(self, stream: str, device_id: str) -> Relay | None:
        """The relay this Bridge was asked to feed: once, and by it alone."""
        r = self._expected.get(stream)
        if r is None or r.device_id != device_id or r.over.is_set():
            return None
        del self._expected[stream]
        r.linked.set()
        return r

    async def feed(self, ws: WebSocket, r: Relay) -> None:
        """One picture asked after another, for as long as someone takes them."""
        while not r.over.is_set():
            if not r.watched():
                if time.monotonic() - r.left > LINGER:
                    return
                await asyncio.sleep(0.2)
                continue
            asked = time.monotonic()
            await ws.send_text(p.dump(p.PictureAsk()))
            m = await asyncio.wait_for(ws.receive(), ANSWER)
            if m["type"] != "websocket.receive":
                return
            if (data := m.get("bytes")) is not None:
                if len(data) > p.MAX_PICTURE or not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
                    raise ValueError("not a picture")
                r.show(data)
            else:
                said = p.NoPicture.model_validate_json(m.get("text") or "")
                r.message = said.message
                if said.over:
                    return r.end()
            await asyncio.sleep(max(0.0, asked + p.PICTURE_EVERY - time.monotonic()))


@public.websocket("/cameras/{stream}")
async def pictures(ws: WebSocket, stream: str) -> None:
    s: Service = ws.app.state.service
    device = ws.headers.get("x-bridge", "")

    def known() -> bool:
        limit(s, f"link:{ws.client.host if ws.client else '?'}", 120, 60)
        return known_bridge(s, device, ws.headers.get("x-bridge-signature", ""), p.signed_camera(s.settings.public_url, device, stream)) is not None
    try:
        r = s.cameras.join(stream, device) if await run_in_threadpool(known) else None
    except TooMany:
        r = None
    if r is None:
        return await ws.close(p.CLOSE_REFUSED)               # before accepting: the door stays shut
    await ws.accept()
    feed, over = asyncio.create_task(s.cameras.feed(ws, r)), asyncio.create_task(r.over.wait())
    code = 1000
    try:
        await asyncio.wait((feed, over), return_when=asyncio.FIRST_COMPLETED)
        if feed.done() and (e := feed.exception()):
            if isinstance(e, (ValueError, ValidationError)):
                log.warning("bridge %s: what it sent for a camera is refused", device)
                code = p.CLOSE_BAD
            elif not isinstance(e, (WebSocketDisconnect, RuntimeError, asyncio.TimeoutError)):
                log.error("bridge %s: camera link failed", device, exc_info=e)
    finally:
        feed.cancel()
        over.cancel()
        r.end(CUT if r.watchers else None)
        try:
            await ws.close(code)
        except (RuntimeError, WebSocketDisconnect):
            pass                                             # already closed by the other side


@workspace.get("/printers/{pid}/camera/stream")
async def camera_stream(pid: int, request: Request, u: User = Depends(current_user), s: Service = Depends(service)) -> StreamingResponse:
    t = tenancy.current()
    assert t
    await run_in_threadpool(limit, s, f"camera:{u.id}", 60, 60)
    e = await run_in_threadpool(s.cameras.camera_of, pid)
    token = request.cookies.get(s.settings.cookie_name)

    async def allowed() -> bool:
        return not await request.is_disconnected() and await run_in_threadpool(still_allowed, s, token, t.id, CAMERAS)
    rest = s.cameras.watch(t.id, pid, e, u.id, allowed)
    first = await anext(rest)

    async def all_of_them() -> AsyncGenerator[bytes, None]:
        try:
            yield first
            async for picture in rest:
                yield picture
        finally:
            await rest.aclose()
    return mjpeg(all_of_them())
