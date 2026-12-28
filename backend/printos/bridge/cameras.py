"""Cameras shown to the cloud, only while someone there is watching.

Refused unless the permission "cameras" was given on this Bridge. Each camera watched has an outgoing link of its own,
opened for that time only: the cloud asks for a picture, the Bridge answers with one. Pictures come from the engine's
camera hub, which keeps a single connection per camera, shared with the screens, timelapses and failure watch of the
workshop. They are made smaller and rebuilt before they leave, so nothing the camera wrote beside the image (address,
serial number, position) goes with them. The address of the camera and its password stay here.
"""
from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect as ws_connect

from ..camera.hub import CameraStream, Frame, hub, upright
from ..core.config import APP_VERSION
from ..core.i18n import tr
from . import protocol as p
from .pairing import sign, tls
from .prints import Refused
from .store import BridgeStore

log = logging.getLogger("printos.bridge")
SIDE = 960                    # longest side of a picture, in pixels
PATIENCE = 5                  # seconds spent on one request before saying that there is no new picture
SILENT = 30.0                 # seconds without a request after which the camera is let go
RECENT = 2.0                  # seconds during which the last picture still counts as now


def light(data: bytes, rotate: int = 0, side: int = SIDE, most: int = p.MAX_PICTURE) -> bytes:
    """The picture as it leaves: upright, small, and nothing but the picture."""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as original:
        original.draft("RGB", (side, side))
        im = original.convert("RGB")
    im.thumbnail((side, side))
    im = upright(im, rotate)
    return jpeg(im, most)


def jpeg(im: Any, most: int, qualities: tuple[int, ...] = (70, 45, 20)) -> bytes:
    """Nothing of what came with the picture, and no more than `most` bytes if one of the qualities allows it."""
    im.info.clear()                          # a comment, a place, a date would be written again
    for quality in qualities:
        out = io.BytesIO()
        im.save(out, "JPEG", quality=quality)
        if out.tell() <= most:
            break
    return out.getvalue()


@dataclass
class _Watched:
    stream: str
    printer: dict[str, Any]
    link: dict[str, Any]
    done: threading.Event = field(default_factory=threading.Event)


class Cameras:
    def __init__(self, store: BridgeStore) -> None:
        self.store = store
        self._on: dict[str, _Watched] = {}
        self._lock = threading.Lock()

    def watch(self, stream: str, printer: dict[str, Any]) -> None:
        link = self.store.link
        if not link:
            raise Refused(tr("Non associé"))
        x = _Watched(stream, printer, link)
        with self._lock:
            for old in self._on.values():
                if old.printer["id"] == printer["id"]:
                    old.done.set()           # the cloud asks again only when it has lost the previous link
            if sum(not o.done.is_set() for o in self._on.values()) >= p.CAMERAS_AT_ONCE:
                raise Refused(tr("Trop de caméras sont regardées en même temps sur ce Bridge."))
            self._on[stream] = x
        threading.Thread(target=self._run, args=(x,), name=f"bridge-camera-{printer['id']}", daemon=True).start()

    def watched(self) -> list[str]:
        """Printers whose camera is being shown right now, for the person in the workshop."""
        with self._lock:
            return sorted({x.printer["name"] for x in self._on.values() if not x.done.is_set()})

    def stop(self) -> None:
        with self._lock:
            for x in self._on.values():
                x.done.set()

    def _allowed(self, x: _Watched) -> bool:
        link = self.store.link
        return bool(not x.done.is_set() and link and link["device_id"] == x.link["device_id"] and self.store.policy["cameras"])

    def _run(self, x: _Watched) -> None:
        camera = hub.get(x.printer["id"])
        camera.acquire()
        cloud, device = x.link["cloud"], x.link["device_id"]
        try:
            url = cloud.replace("http", "ws", 1) + p.CAMERA_PATH.format(stream=x.stream)
            with ws_connect(url, ssl=tls() if url.startswith("wss") else None, max_size=1024, open_timeout=10, close_timeout=3, compression=None,
                            user_agent_header=f"PrintOS-Bridge/{APP_VERSION}", additional_headers={
                                "X-Bridge": device, "X-Bridge-Signature": sign(p.signed_camera(cloud, device, x.stream))}) as ws:
                self._show(ws, x, camera)
        except (OSError, TimeoutError, ConnectionClosed, InvalidHandshake, ValidationError) as e:
            log.info("camera of printer %s: %s", x.printer["id"], type(e).__name__)
        except Exception:  # noqa: BLE001 - a camera must never take the rest down
            log.exception("camera of printer %s", x.printer["id"])
        finally:
            camera.release()
            x.done.set()
            with self._lock:
                self._on.pop(x.stream, None)

    def _show(self, ws: Any, x: _Watched, camera: CameraStream) -> None:
        last = camera.frame
        seq = last.seq - 1 if last and time.time() - last.ts < RECENT else camera.seq      # never an old picture as if it were now
        asked, sent = time.monotonic(), 0.0
        while self._allowed(x):
            try:
                p.PictureAsk.model_validate_json(ws.recv(timeout=1.0))
            except TimeoutError:
                if time.monotonic() - asked > SILENT:
                    return
                continue
            x.done.wait(max(0.0, sent + p.PICTURE_EVERY - time.monotonic()))
            answer: bytes | str | None = None
            if frame := self._next(x, camera, seq):
                seq = frame.seq
                try:
                    answer = light(frame.data, camera.settings.rotate if camera.settings and not frame.rotated else 0)
                except Exception as e:  # noqa: BLE001 - a damaged image
                    log.info("camera of printer %s: unreadable image (%s)", x.printer["id"], type(e).__name__)
            if not self._allowed(x):
                return                       # withdrawn while the picture was being prepared
            if answer is None:
                over = not camera.status()["running"]
                why = camera.reason or (tr("La caméra ne répond pas : vérifiez-la dans l'atelier.") if camera.error or over else None)
                answer = p.dump(p.NoPicture(message=why and why[:500], over=over))
            ws.send(answer)
            asked = sent = time.monotonic()

    def _next(self, x: _Watched, camera: CameraStream, seq: int) -> Frame | None:
        for _ in range(PATIENCE):
            frame = camera.wait_frame(seq, 1.0)
            if frame or camera.error or not self._allowed(x) or not camera.status()["running"]:
                return frame
        return None
