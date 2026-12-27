"""Live camera (MJPEG relay), snapshots and timelapses."""
from __future__ import annotations

from typing import Any, AsyncGenerator, AsyncIterator

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .download import attachment
from ..camera import ffmpeg
from ..camera.hub import CameraError, hub
from ..camera.settings import CameraSettings, TimelapseDefaults, load
from ..camera.timelapse import timelapses, tl_dir
from ..core.config import get_settings
from ..core.db import audit, set_setting, get_setting
from ..modules import library, registry
from ..core.i18n import tr

router = APIRouter()

BOUNDARY = "printosframe"


@router.get("/camera/ffmpeg")
def ffmpeg_status() -> dict[str, Any]:
    return ffmpeg.status() | {"ffmpeg_path_setting": (get_setting("camera", {}) or {}).get("ffmpeg_path")}


class FfmpegPath(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ffmpeg_path: str | None = None


@router.put("/camera/ffmpeg")
def set_ffmpeg(body: FfmpegPath) -> dict[str, Any]:
    import os
    if body.ffmpeg_path and not os.path.exists(body.ffmpeg_path):
        raise HTTPException(400, tr("Fichier introuvable : {0}", body.ffmpeg_path))
    set_setting("camera", {"ffmpeg_path": body.ffmpeg_path or None})
    ffmpeg._capabilities.cache_clear()
    return ffmpeg_status()


@router.get("/camera/devices")
def devices() -> list[dict[str, str]]:
    try:
        return ffmpeg.list_devices()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, tr("Liste des webcams impossible : {0}", e)) from e


# ------------------------------------------------------------------ per printer

@router.get("/printers/{pid}/camera")
def camera_info(pid: int) -> dict[str, Any]:
    p = registry.printers.get(pid)
    return {"settings": load(p).model_dump(), "stream": hub.status(pid),
            "timelapse": timelapses.active(pid)}


@router.put("/printers/{pid}/camera")
def camera_settings(pid: int, body: CameraSettings) -> dict[str, Any]:
    before = load(registry.printers.get(pid)).model_dump(exclude={"timelapse", "watch"})
    registry.printers.update(pid, {"camera": body.model_dump()})
    if body.model_dump(exclude={"timelapse", "watch"}) != before:
        hub.reset(pid)   # reconnect only when the source changed (printer stream slots are scarce)
    audit("user", "camera.settings", {"printer_id": pid, "source": body.source})
    return camera_info(pid)


class _ClosingStream(StreamingResponse):
    """Always close the frame generator when the response ends (client gone or error),
    so the camera is released even if the ASGI server stops iterating silently."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose:
                await aclose()


def mjpeg(pictures: AsyncGenerator[bytes, None]) -> StreamingResponse:
    """JPEG images as one endless picture, the way browsers show it. The generator is closed with the response."""
    async def parts() -> AsyncIterator[bytes]:
        try:
            async for data in pictures:
                yield f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data + b"\r\n"
        finally:
            await pictures.aclose()

    return _ClosingStream(parts(), media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
                          headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"})


@router.get("/printers/{pid}/camera/stream")
async def camera_stream(pid: int, request: Request) -> StreamingResponse:
    registry.printers.get(pid)
    stream = hub.get(pid)

    async def pictures() -> AsyncGenerator[bytes, None]:
        stream.acquire()
        try:
            seq = 0
            while not await request.is_disconnected() and not stream.stop_evt.is_set():
                frame = await anyio.to_thread.run_sync(stream.wait_frame, seq, 2.0)
                if frame is None:
                    continue
                seq = frame.seq
                yield frame.data
        finally:
            stream.release()

    return mjpeg(pictures())


@router.get("/printers/{pid}/camera/snapshot")
def camera_snapshot(pid: int) -> Response:
    registry.printers.get(pid)
    try:
        f = hub.snapshot(pid)
    except CameraError as e:
        raise HTTPException(503, str(e)) from e
    return Response(f.data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/printers/{pid}/camera/snapshot/save", status_code=201)
def save_snapshot(pid: int, print_id: int | None = None) -> dict[str, Any]:
    """Attach the current camera image to a print record (the running one by default)."""
    registry.printers.get(pid)
    if print_id is None:
        running = registry.prints.list(where={"printer_id": pid, "status": "printing"}, limit=1)
        if not running:
            raise HTTPException(409, tr("Aucune impression en cours sur cette imprimante."))
        print_id = running[0]["id"]
    registry.prints.get(print_id)
    try:
        f = hub.snapshot(pid)
    except CameraError as e:
        raise HTTPException(503, str(e)) from e
    return library.add_photo(print_id, f.data, tr("Capture caméra"), origin="cam")


# ------------------------------------------------------------------ timelapses

class TimelapseStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    print_id: int | None = None
    mode: str | None = Field(default=None, pattern="^(interval|layer)$")
    interval_s: float | None = Field(default=None, ge=1, le=3600)
    every_n_layers: int | None = Field(default=None, ge=1, le=1000)
    delay_s: float | None = Field(default=None, ge=0, le=30)
    fps: int | None = Field(default=None, ge=1, le=60)
    keep_frames: bool | None = None


@router.post("/printers/{pid}/timelapses", status_code=201)
def start_timelapse(pid: int, body: TimelapseStart) -> dict[str, Any]:
    data = body.model_dump(exclude_none=True)
    print_id = data.pop("print_id", None)
    if print_id is None:
        running = registry.prints.list(where={"printer_id": pid, "status": "printing"}, limit=1)
        print_id = running[0]["id"] if running else None
    TimelapseDefaults.model_validate(data | {})  # validates partial overrides
    try:
        return timelapses.start(pid, print_id, data)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/timelapses")
def list_timelapses(printer_id: int | None = None, print_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    where = {k: v for k, v in (("printer_id", printer_id), ("print_id", print_id)) if v is not None}
    rows = registry.timelapses.list(where=where or None, limit=limit)
    for r in rows:
        if r["status"] == "recording":
            act = timelapses.active(r["printer_id"]) if r["printer_id"] else None
            if act and act["id"] == r["id"]:
                r["frames"] = act["frames"]
    return rows


@router.post("/timelapses/{tid}/stop")
def stop_timelapse(tid: int, cancel: bool = False) -> dict[str, Any]:
    try:
        return timelapses.stop(tid, cancel=cancel)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.delete("/timelapses/{tid}")
def delete_timelapse(tid: int) -> dict[str, Any]:
    try:
        timelapses.delete(tid)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"deleted": tid}


def _tl_file(tid: int, key: str) -> Any:
    row = registry.timelapses.get(tid)
    rel = row.get(key)
    if not rel:
        raise HTTPException(404, tr("Fichier indisponible"))
    base = get_settings().timelapses_dir.resolve()
    p = (base / rel).resolve()
    if base not in p.parents or not p.exists():
        raise HTTPException(404, tr("Fichier introuvable"))
    return p, row


@router.get("/timelapses/{tid}/video")
def timelapse_video(tid: int, download: bool = False) -> FileResponse:
    p, row = _tl_file(tid, "video_path")
    name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in row["name"])[:80].strip() or f"timelapse-{tid}"
    return FileResponse(p, media_type="video/mp4", headers=attachment(f"{name}.mp4") if download else None)


@router.get("/timelapses/{tid}/poster")
def timelapse_poster(tid: int) -> FileResponse:
    p, _ = _tl_file(tid, "poster_path")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@router.get("/timelapses/{tid}/frame")
def timelapse_last_frame(tid: int) -> Response:
    """Latest captured frame of a recording in progress (preview)."""
    frames = sorted((tl_dir(tid) / "frames").glob("*.jpg"))
    if not frames:
        raise HTTPException(404, tr("Aucune image"))
    return Response(frames[-1].read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ failure watch

@router.get("/printers/{pid}/watch")
def watch_info(pid: int, limit: int = 30) -> dict[str, Any]:
    from ..camera.watch import watch
    p = registry.printers.get(pid)
    return {"settings": load(p).watch.model_dump(), "active": watch.active(pid),
            "checks": registry.watch_checks.list(where={"printer_id": pid}, limit=min(max(limit, 1), 200))}


@router.post("/printers/{pid}/watch/test")
def watch_test(pid: int, ai: bool = False) -> list[dict[str, Any]]:
    from ..camera.watch import watch
    try:
        return watch.test_now(pid, ai)
    except CameraError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/watch/checks/{cid}/dismiss")
def watch_dismiss(cid: int) -> dict[str, Any]:
    from ..camera.watch import watch
    audit("user", "watch.dismiss", {"check_id": cid})
    return watch.dismiss(cid)


@router.get("/watch/checks/{cid}/image")
def watch_image(cid: int) -> FileResponse:
    row = registry.watch_checks.get(cid)
    if not row.get("image"):
        raise HTTPException(404, tr("Image non conservée"))
    base = get_settings().sub("watch").resolve()
    path = (base / row["image"]).resolve()
    if base not in path.parents or not path.exists():
        raise HTTPException(404, tr("Image introuvable"))
    return FileResponse(path, media_type="image/jpeg")
