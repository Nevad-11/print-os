"""The workshop of a workspace: the engine's own routes, on the list of modules.py, behind the workspace's door."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from printos.api import camera, library, planning, printfiles, slicing, studio, system, workshop
from printos.api import schemas as sc
from printos.bridge.protocol import CameraUse
from printos.core import db as engine_db
from printos.core.config import APP_VERSION
from printos.core.db import audit, transaction
from printos.core.events import bus
from printos.core.i18n import tr
from printos.modules import autostart
from printos.printers.monitor import monitor

from . import cameras, machines, prints
from .access import ASSISTANT, CAMERAS, PRINTERS, READ, Access
from .accounts import still_allowed
from .context import Service, require, service
from .entitlements import require_room
from .held import Held
from .modules import policy

PREFIX = "/api/w/{workspace_id}"
SEEN = ("cameras", "timelapses", "failure watch")          # modules that show the workshop: asked for on top of the rest
router = APIRouter()


def needs(module: str, permission: str) -> Any:
    allowed = require(permission)

    def check(request: Request) -> Access:
        a = allowed(request)
        if not request.app.state.service.offers(module):
            raise HTTPException(404, tr("Introuvable"))
        if not a.plan.includes(module):
            raise HTTPException(402, tr("Ce module n'est pas compris dans la formule « {0} ».", a.plan.name))
        return a
    return check


def mount(app: Any) -> None:
    """Only the listed routes exist here; the others of the engine are not even mounted."""
    allowed = policy()
    found = set()
    for source in (system.router, workshop.router, library.router, planning.router, printfiles.router, studio.router, camera.router, slicing.router):
        for r in source.routes:
            for method in sorted(r.methods):  # type: ignore[attr-defined]
                key = (method, r.path)  # type: ignore[attr-defined]
                if key in allowed:
                    one = APIRouter()
                    one.routes.append(r)
                    module, permission = allowed[key]
                    doors = [needs(module, permission)] + ([needs(module, CAMERAS)] if module in SEEN else [])
                    app.include_router(one, prefix=PREFIX, dependencies=[Depends(x) for x in doors])
                    found.add(key)
    missing = set(allowed) - found
    if missing:
        raise RuntimeError(f"routes listed in modules.py but unknown to the engine: {sorted(missing)}")
    app.include_router(router, prefix=PREFIX)
    app.include_router(prints.workspace, prefix=PREFIX)
    app.include_router(machines.routes(needs), prefix=PREFIX)
    app.include_router(cameras.workspace, prefix=PREFIX, dependencies=[Depends(needs("cameras", CAMERAS))])


# ------------------------------------------------------------------ same paths as the engine, answered here

class PrinterIn(sc.PrinterIn):
    """A printer entered by hand, to keep its history. How to reach a machine is only ever set on a Bridge."""
    connection: None = None  # type: ignore[assignment]


class PrinterPatch(sc.PrinterPatch):
    connection: None = None  # type: ignore[assignment]


@router.post("/printers", status_code=201)
def create_printer(body: PrinterIn, a: Access = Depends(needs("printers", PRINTERS))) -> dict[str, Any]:
    data = body.model_dump(exclude={"connection"})
    with transaction() as c:
        require_room(c.raw, a.plan, "printers", a.organization_id)  # type: ignore[attr-defined]
        return workshop.create_printer(sc.PrinterIn(**data))


@router.patch("/printers/{pid}")
def update_printer(pid: int, body: PrinterPatch, a: Access = Depends(needs("printers", PRINTERS))) -> dict[str, Any]:
    return workshop.update_printer(pid, sc.PrinterPatch(**body.model_dump(exclude_unset=True, exclude={"connection"})))


@router.delete("/printers/{pid}")
def delete_printer(pid: int, a: Access = Depends(needs("printers", PRINTERS))) -> dict[str, Any]:
    if monitor.status(pid).get("connection") == "bridge":
        raise HTTPException(409, tr("Cette imprimante est suivie par un Bridge : retirez-la d'abord du Bridge, sinon elle reviendrait."))
    with autostart.locked(), transaction():        # its films and the room they take go with it, or nothing does
        return workshop.delete_printer(pid)


@router.put("/printers/{pid}/camera", dependencies=[Depends(needs("camera setup", CAMERAS))])
def set_camera(pid: int, body: CameraUse, a: Access = Depends(needs("camera setup", PRINTERS)), s: Service = Depends(service)) -> dict[str, Any]:
    """How it films and watches. Which camera it is, is chosen in the workshop."""
    s.hub.watch.setup(pid, body)
    audit("user", "camera.settings", {"printer_id": pid, "parts": sorted(body.model_dump(exclude_none=True))})
    return camera.camera_info(pid)


@router.get("/planner/plan")
def plan(a: Access = Depends(needs("planner", READ)), s: Service = Depends(service)) -> dict[str, Any]:
    return s.workshop_plans.get()


@router.get("/settings")
def settings(a: Access = Depends(require(READ)), s: Service = Depends(service)) -> dict[str, Any]:
    out = {"general": sc.GeneralSettings().model_dump(),
           "costs": engine_db.get_setting("costs", sc.CostSettings().model_dump()), "about": {"version": APP_VERSION}}
    if s.offers("assistant") and a.plan.includes("assistant") and ASSISTANT in a.permissions:
        from . import assistant
        out["ai"] = assistant.shown(a)
    return out


# ------------------------------------------------------------------ live messages

class _Screen:
    """Receives the engine's live messages from any thread, for one open page."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop, self.q = loop, asyncio.Queue(maxsize=500)

    def put_nowait(self, message: dict[str, Any]) -> None:
        self.loop.call_soon_threadsafe(self._put, message)

    def _put(self, message: dict[str, Any]) -> None:
        if not self.q.full():           # a page that no longer reads: drop rather than fill the memory
            self.q.put_nowait(message)


@router.get("/events")
async def events(request: Request, a: Access = Depends(require(READ)), s: Service = Depends(service)) -> Response:
    screen = _Screen(asyncio.get_running_loop())
    first = await run_in_threadpool(monitor.all_status)
    leave = s.opened.enter(request.state.user.id)
    bus.open_stream(screen)             # for the workspace of this request
    token = request.cookies.get(s.settings.cookie_name)

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        yield f"data: {json.dumps({'type': 'hello', 'printers': first}, default=str)}\n\n"
        loop = asyncio.get_running_loop()
        check_at = loop.time() + 20
        while True:
            try:
                m = await asyncio.wait_for(screen.q.get(), max(0.1, check_at - loop.time()))
                yield f"data: {json.dumps(m, default=str)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
            if loop.time() >= check_at:       # signed out, removed from the workspace: the stream ends too
                check_at = loop.time() + 20
                if not await run_in_threadpool(still_allowed, s, token, a.workspace_id, READ):
                    return

    return Held(StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}),
                lambda: bus.close_stream(screen), leave)
