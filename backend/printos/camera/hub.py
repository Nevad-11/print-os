"""Camera hub: one shared connection per printer camera, fanned out to every viewer
and to the timelapse recorder.

Many printer cameras accept very few simultaneous clients (Elegoo printers
limit video streams), so PRINT OS opens the camera once and redistributes
JPEG frames internally. The connection opens on first use and closes
automatically ~15 s after the last viewer/recorder leaves.

Sources
  rtsp:// (and other video URLs) and local webcams -> FFmpeg -> MJPEG frames
  http(s) MJPEG stream (multipart/x-mixed-replace) -> parsed natively
  http(s) JPEG snapshot URL                        -> polled
"""
from __future__ import annotations

import io
import logging
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol

import httpx

from ..modules import registry
from . import ffmpeg
from .settings import CameraSettings, load
from ..core.i18n import N_, tr

log = logging.getLogger("printos.camera")

IDLE_TIMEOUT_S = 15.0
STALL_TIMEOUT_S = 20.0
SOI, EOI = b"\xff\xd8", b"\xff\xd9"


class CameraError(Exception):
    pass


class NoCamera(CameraError):
    """Said by PRINT OS itself, not by the network, FFmpeg or the camera: never quotes an address, so it may be
    shown outside the workshop."""


@dataclass
class Frame:
    data: bytes
    ts: float
    seq: int
    rotated: bool  # True when the configured rotation is already applied


def upright(im: Any, rotate: int) -> Any:
    """A picture (Pillow) turned as chosen in the camera's settings."""
    from PIL import Image
    turn = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}
    return im.transpose(turn[rotate]) if rotate else im


def upright_jpeg(f: Frame, settings: CameraSettings | None) -> bytes:
    """The picture as it is looked at. Left alone when there is nothing to turn, or when it cannot be read."""
    if f.rotated or not settings or not settings.rotate:
        return f.data
    from PIL import Image
    try:
        with Image.open(io.BytesIO(f.data)) as im:
            out = io.BytesIO()
            upright(im.convert("RGB"), settings.rotate).save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return f.data


@dataclass
class Source:
    kind: str                      # ffmpeg | mjpeg | snapshot | http
    url: str
    label: str
    input_args: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ JPEG stream parsing

def extract_jpegs(buf: bytearray) -> list[bytes]:
    """Pull complete JPEG images out of a byte stream (MJPEG over HTTP or FFmpeg pipe).

    Walks JPEG segments instead of searching for the first FFD9, so EXIF
    thumbnails embedded in a frame do not split it. Consumed bytes are removed
    from `buf`; an incomplete trailing frame is kept for the next call.
    """
    frames: list[bytes] = []
    n = len(buf)
    i = buf.find(SOI)
    if i < 0:
        del buf[: max(0, n - 1)]
        return frames
    while i >= 0:
        j, end = i + 2, -1
        while True:
            if j + 2 > n:
                break
            if buf[j] != 0xFF:            # lost sync: look for the next SOI
                j = -1
                break
            marker = buf[j + 1]
            if marker == 0xFF:            # fill byte
                j += 1
                continue
            if marker == 0xD9:            # EOI
                end = j + 2
                break
            if 0xD0 <= marker <= 0xD7 or marker == 0x01:
                j += 2
                continue
            if j + 4 > n:
                break
            seglen = (buf[j + 2] << 8) | buf[j + 3]
            if marker == 0xDA:            # start of scan: skip entropy-coded data
                k = j + 2 + seglen
                while True:
                    k = buf.find(b"\xff", k)
                    if k < 0 or k + 1 >= n:
                        k = -1
                        break
                    nb = buf[k + 1]
                    if nb == 0x00 or 0xD0 <= nb <= 0xD7:
                        k += 2
                        continue
                    if nb == 0xFF:
                        k += 1
                        continue
                    break
                if k < 0:
                    break                 # incomplete scan data
                j = k
                continue
            j += 2 + seglen
        if end > 0:
            frames.append(bytes(buf[i:end]))
            i = buf.find(SOI, end)
            if i < 0:
                del buf[:end]
                return frames
            continue
        if j == -1:                       # corrupted frame: resync
            nxt = buf.find(SOI, i + 2)
            if nxt < 0:
                del buf[: max(i, n - 1)]
                return frames
            i = nxt
            continue
        del buf[:i]                       # incomplete: keep from SOI
        if len(buf) > 32 * 1024 * 1024:   # runaway garbage protection
            buf.clear()
        return frames
    return frames


# ------------------------------------------------------------------ source resolution

def _vf(cs: CameraSettings) -> str:
    parts = [f"fps={cs.max_fps}"]
    if cs.max_height:
        parts.append(f"scale=-2:'min({cs.max_height},ih)'")
    parts += {90: ["transpose=1"], 180: ["transpose=1", "transpose=1"], 270: ["transpose=2"]}.get(cs.rotate, [])
    return ",".join(parts)


def source_for_url(url: str, kind: str = "auto", label: str = N_("Caméra réseau")) -> Source:
    low = url.lower()
    if low.startswith(("rtsp://", "rtsps://")):
        return Source("ffmpeg", url, label, ["-rtsp_transport", "tcp", "-timeout", "10000000",
                                             "-fflags", "nobuffer", "-flags", "low_delay"])
    if low.startswith(("rtmp://", "rtp://", "udp://", "srt://")):
        return Source("ffmpeg", url, label, ["-fflags", "nobuffer"])
    if low.startswith(("http://", "https://")):
        return Source({"stream": "mjpeg", "snapshot": "snapshot"}.get(kind, "http"), url, label)
    raise CameraError(tr("Type d'URL non pris en charge : {0}", url.split(':', 1)[0]))


def _explain(msg: str, src: Source | None) -> str:
    if src and src.label == SDCP_LABEL and "Invalid data found" in msg:
        return (tr("La caméra de l'imprimante refuse le flux (« Invalid data found »). Sur la Saturn 4 Ultra, cela arrive surtout quand ses 2 emplacements de flux vidéo sont occupés par des connexions mal fermées : éteignez puis rallumez l'imprimante pour les libérer, puis réessayez. Détail : {0}", msg))
    return msg


def resolve(printer_id: int) -> tuple[Source, CameraSettings]:
    p = registry.printers.get(printer_id)
    cs = load(p)
    if cs.source == "url":
        if not cs.url:
            raise NoCamera(tr("Aucune URL de caméra renseignée (réglages caméra)."))
        return source_for_url(cs.url, cs.url_kind, N_("Caméra réseau")), cs
    if cs.source == "device":
        if not cs.device:
            raise NoCamera(tr("Aucune webcam sélectionnée (réglages caméra)."))
        return Source("ffmpeg", cs.device, N_("Webcam locale"), ffmpeg.device_input_args()), cs
    from ..printers.monitor import monitor
    ctype = (p.get("connection") or {}).get("type", "none")
    if ctype == "sdcp":
        st = monitor.status(printer_id)
        if not st.get("online"):
            raise NoCamera(tr("Imprimante hors ligne : caméra indisponible."))
        if st.get("state") in ("printing", "paused") and (st.get("layer_current") or 0) < 3:
            # owners report the stream wedging when it is opened during the first layers
            raise NoCamera(tr("Caméra disponible à partir de la couche 3 (le flux se bloque s'il est ouvert "
                              "pendant les premières couches)."))
        cam = st.get("camera") or {}
        url = cam.get("url")
        if not url:
            if "camera_on" not in (st.get("commands") or []):
                raise NoCamera(tr("L'imprimante n'annonce pas de caméra (capacité VIDEO_STREAM absente "
                                  "ou caméra déconnectée)."))
            url = (monitor.command(printer_id, "camera_on") or {}).get("video_url")
        if not url:
            raise NoCamera(tr("L'imprimante n'a pas renvoyé d'adresse de flux vidéo."))
        return source_for_url(url, "auto", SDCP_LABEL), cs
    if ctype in ("octoprint", "moonraker"):
        cam = monitor.status(printer_id).get("camera") or {}
        if cam.get("url"):
            return source_for_url(cam["url"], "stream", tr("Webcam {0}", ctype)), cs
        if cam.get("snapshot_url"):
            return source_for_url(cam["snapshot_url"], "snapshot", tr("Webcam {0}", ctype)), cs
        raise NoCamera(tr("Aucune webcam déclarée par la connexion : renseignez une URL dans les réglages caméra."))
    raise NoCamera(tr("Aucune caméra : choisissez une caméra réseau ou une webcam locale dans les réglages caméra."))


# ------------------------------------------------------------------ stream

def stop_process(proc: subprocess.Popen[bytes] | None, timeout: float = 5.0) -> None:
    """Stop FFmpeg cleanly so that it closes its RTSP session (TEARDOWN).

    A killed FFmpeg sends nothing and some cameras keep the session open: the
    Saturn 4 Ultra allows 2 video streams and only frees a leaked one when the
    printer is power-cycled. 'q' on stdin is FFmpeg's own quit key and works on
    Windows too; terminate() then kill() are the fallbacks."""
    if not proc or proc.poll() is not None:
        return
    try:
        if proc.stdin:
            proc.stdin.write(b"q")
            proc.stdin.flush()
            proc.stdin.close()
        proc.wait(timeout)
        return
    except Exception:  # noqa: BLE001 — pipe already closed or no answer
        pass
    try:
        proc.terminate()
        proc.wait(3)
    except Exception:  # noqa: BLE001
        proc.kill()


SDCP_LABEL = N_("Caméra de l'imprimante (SDCP)")
SDCP_MAX_FAILURES = 3


class CameraStream:
    def __init__(self, printer_id: int) -> None:
        self.printer_id = printer_id
        self.cond = threading.Condition()
        self.frame: Frame | None = None
        self.seq = 0
        self.holders = 0
        self.last_release = time.time()
        self.thread: threading.Thread | None = None
        self.stop_evt = threading.Event()
        self.error: str | None = None
        self.reason: str | None = None            # the same when it is a NoCamera
        self.source: Source | None = None
        self.settings: CameraSettings | None = None
        self.proc: subprocess.Popen[bytes] | None = None
        self.started_at: float | None = None
        self._times: deque[float] = deque(maxlen=30)
        self._last_frame_at = 0.0
        self._restart = threading.Event()

    # -- lifecycle
    def acquire(self) -> None:
        with self.cond:
            self.holders += 1
            if not (self.thread and self.thread.is_alive()):
                self.stop_evt.clear()
                self.error = self.reason = None
                self.thread = threading.Thread(target=self._run, name=f"camera-{self.printer_id}", daemon=True)
                self.thread.start()

    def release(self) -> None:
        with self.cond:
            self.holders = max(0, self.holders - 1)
            self.last_release = time.time()

    def stop(self) -> None:
        self.stop_evt.set()
        stop_process(self.proc)
        with self.cond:
            self.cond.notify_all()

    def restart(self) -> None:
        """Re-resolve the source (settings changed) without dropping viewers."""
        self._restart.set()
        p = self.proc
        threading.Thread(target=stop_process, args=(p,), daemon=True).start()

    def _should_stop(self) -> bool:
        return self.stop_evt.is_set() or (self.holders == 0 and time.time() - self.last_release > IDLE_TIMEOUT_S)

    def _interrupted(self) -> bool:
        return self._should_stop() or self._restart.is_set()

    # -- frames
    def _publish(self, data: bytes, rotated: bool) -> None:
        now = time.time()
        with self.cond:
            self.seq += 1
            self.frame = Frame(data, now, self.seq, rotated)
            self._times.append(now)
            self._last_frame_at = now
            self.error = self.reason = None
            self.cond.notify_all()

    def wait_frame(self, after_seq: int, timeout: float) -> Frame | None:
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after_seq or self.stop_evt.is_set(), timeout)
            return self.frame if self.frame and self.frame.seq > after_seq else None

    def status(self) -> dict[str, Any]:
        t = list(self._times)
        fps = (len(t) - 1) / (t[-1] - t[0]) if len(t) > 2 and t[-1] > t[0] else None
        return {"running": bool(self.thread and self.thread.is_alive()), "viewers": self.holders,
                "source": tr(self.source.label) if self.source else None,
                "source_kind": self.source.kind if self.source else None,
                "fps": round(fps, 1) if fps else None, "error": self.error,
                "last_frame_at": self.frame.ts if self.frame else None}

    # -- worker
    def _run(self) -> None:
        backoff = 2.0
        failures = 0
        try:
            while not self._should_stop():
                self._restart.clear()
                try:
                    self.source, self.settings = resolve(self.printer_id)
                    self.started_at = time.time()
                    self._last_frame_at = time.time()
                    {"ffmpeg": self._read_ffmpeg, "mjpeg": self._read_mjpeg, "snapshot": self._read_snapshot,
                     "http": self._read_http_auto}[self.source.kind](self.source, self.settings)
                    backoff = 2.0
                    failures = 0
                except Exception as e:  # noqa: BLE001
                    if not self._restart.is_set():
                        self.error = _explain(str(e) or type(e).__name__, self.source)
                        self.reason = str(e) if isinstance(e, NoCamera) else None
                        log.info("camera %s: %s", self.printer_id, self.error)
                        failures += 1
                if self._should_stop():
                    break
                sdcp = bool(self.source and self.source.label == SDCP_LABEL)
                if sdcp and failures >= SDCP_MAX_FAILURES and not self._restart.is_set():
                    # every new attempt may take one of the printer's 2 stream slots: stop retrying
                    self.error = (self.error or "") + tr(" — Nouvelles tentatives suspendues : cliquez sur Réessayer.")
                    break
                if sdcp:
                    backoff = max(backoff, 15.0)
                if self._restart.is_set():
                    self._restart.clear()
                    backoff = 2.0
                    continue
                end = time.time() + backoff
                while time.time() < end and not self._interrupted():
                    time.sleep(0.2)
                backoff = min(backoff * 2, 30)
        finally:
            self.proc = None
            if self.source and self.source.label.startswith("Caméra de l'imprimante"):
                # free the printer's limited video-stream slot (SDCP Cmd 386, Enable=0)
                try:
                    from ..printers.monitor import monitor
                    if "camera_off" in (monitor.status(self.printer_id).get("commands") or []):
                        monitor.command(self.printer_id, "camera_off")
                except Exception:  # noqa: BLE001
                    log.debug("camera_off failed", exc_info=True)
            with self.cond:
                self.cond.notify_all()

    def _read_ffmpeg(self, src: Source, cs: CameraSettings) -> None:
        exe = ffmpeg.ffmpeg_exe()
        if not exe:
            raise NoCamera(tr("FFmpeg introuvable : nécessaire pour les flux RTSP et les webcams locales."))
        args = list(src.input_args)
        if "-rtsp_transport" in args:
            args[args.index("-rtsp_transport") + 1] = cs.rtsp_transport
        # stdin stays open: 'q' is how stop_process() asks FFmpeg to quit cleanly
        cmd = [exe, "-hide_banner", "-loglevel", "error", *args, "-i", src.url,
               "-an", "-vf", _vf(cs), "-f", "mjpeg", "-q:v", "5", "pipe:1"]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                **ffmpeg.popen_kwargs())
        self.proc = proc
        errors: deque[str] = deque(maxlen=6)

        def drain_stderr() -> None:
            assert proc.stderr is not None
            for line in iter(proc.stderr.readline, b""):
                errors.append(line.decode("utf-8", "replace").strip())

        def watchdog() -> None:
            while proc.poll() is None:
                if self._interrupted() or time.time() - self._last_frame_at > STALL_TIMEOUT_S:
                    stop_process(proc)
                    return
                time.sleep(0.5)

        threading.Thread(target=drain_stderr, daemon=True).start()
        threading.Thread(target=watchdog, daemon=True).start()
        buf = bytearray()
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read1(256 * 1024) if hasattr(proc.stdout, "read1") else proc.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            for f in extract_jpegs(buf):
                self._publish(f, rotated=True)
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            stop_process(proc)
        if self._interrupted():
            return
        msg = " ".join(errors) or f"code {proc.returncode}"
        if time.time() - self._last_frame_at > STALL_TIMEOUT_S:
            msg = tr("Flux interrompu (aucune image reçue)") + (f" : {msg}" if errors else "")
        raise CameraError(f"FFmpeg : {msg}")

    def _http_stream(self, url: str) -> Iterator[httpx.Response]:
        with httpx.Client(timeout=httpx.Timeout(10.0, read=STALL_TIMEOUT_S), follow_redirects=True) as c:
            with c.stream("GET", url) as r:
                if r.status_code >= 400:
                    raise NoCamera(tr("La caméra a répondu HTTP {0}", r.status_code))
                yield r

    def _consume_mjpeg(self, r: httpx.Response, cs: CameraSettings) -> None:
        buf = bytearray()
        min_gap = 1.0 / cs.max_fps
        last = 0.0
        for chunk in r.iter_bytes(65536):
            if self._interrupted():
                return
            buf += chunk
            for f in extract_jpegs(buf):
                now = time.time()
                if now - last >= min_gap * 0.9:   # limit to max_fps, drop extra frames
                    last = now
                    self._publish(f, rotated=cs.rotate == 0)
        raise CameraError(tr("Le flux MJPEG s'est terminé"))

    def _read_mjpeg(self, src: Source, cs: CameraSettings) -> None:
        for r in self._http_stream(src.url):
            self._consume_mjpeg(r, cs)

    def _read_http_auto(self, src: Source, cs: CameraSettings) -> None:
        for r in self._http_stream(src.url):
            ctype = r.headers.get("content-type", "").lower()
            if "multipart" in ctype:
                self.source = Source("mjpeg", src.url, src.label)
                self._consume_mjpeg(r, cs)
                return
            if ctype.startswith("image/"):
                self.source = Source("snapshot", src.url, src.label)
                self._publish(r.read(), rotated=cs.rotate == 0)
                break
            raise CameraError(tr("Contenu non reconnu à cette URL ({0}) : attendu un flux MJPEG ou une image JPEG", ctype or 'type inconnu'))
        self._read_snapshot(self.source, cs)

    def _read_snapshot(self, src: Source, cs: CameraSettings) -> None:
        period = max(0.5, 1.0 / cs.max_fps)
        with httpx.Client(timeout=10.0, follow_redirects=True) as c:
            while not self._interrupted():
                t0 = time.time()
                r = c.get(src.url)
                if r.status_code >= 400:
                    raise NoCamera(tr("La caméra a répondu HTTP {0}", r.status_code))
                if not r.content.startswith(SOI):
                    raise CameraError(tr("L'URL d'instantané ne renvoie pas une image JPEG"))
                self._publish(r.content, rotated=cs.rotate == 0)
                time.sleep(max(0.0, period - (time.time() - t0)))


class RemoteCameras(Protocol):
    """Cameras reached otherwise than from this computer (PRINT OS Cloud: through a Bridge)."""
    def status(self, printer_id: int) -> dict[str, Any]: ...
    def snapshot(self, printer_id: int, timeout: float) -> Frame: ...


class CameraHub:
    remote: RemoteCameras | None = None

    def __init__(self) -> None:
        self._streams: dict[int, CameraStream] = {}
        self._lock = threading.Lock()

    def get(self, printer_id: int) -> CameraStream:
        with self._lock:
            s = self._streams.get(printer_id)
            if s is None:
                s = self._streams[printer_id] = CameraStream(printer_id)
            return s

    def status(self, printer_id: int) -> dict[str, Any]:
        return self.remote.status(printer_id) if self.remote else self.get(printer_id).status()

    def reset(self, printer_id: int) -> None:
        """Apply new settings: reconnect in place if someone is watching."""
        with self._lock:
            st = self._streams.get(printer_id)
        if st:
            st.restart()

    def forget(self, printer_id: int) -> None:
        """Printer deleted: stop its camera and end the streams open on it."""
        with self._lock:
            st = self._streams.pop(printer_id, None)
        if st:
            st.stop()

    def stop_all(self) -> None:
        with self._lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for s in streams:
            s.stop()

    def snapshot(self, printer_id: int, timeout: float = 15.0) -> Frame:
        if self.remote:
            return self.remote.snapshot(printer_id, timeout)
        s = self.get(printer_id)
        s.acquire()
        try:
            f = s.frame if s.frame and time.time() - s.frame.ts < 2 else s.wait_frame(s.seq, timeout)
            if not f:
                raise CameraError(s.error or tr("Aucune image reçue de la caméra"))
            return f
        finally:
            s.release()


hub = CameraHub()
