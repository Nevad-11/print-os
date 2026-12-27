"""Timelapse recording.

Modes
  interval  one frame every N seconds (any camera)
  layer     one frame every N layers, optionally after a delay (needs layer data
            from the printer: SDCP, Bambu Lab, or Moonraker when the slicer reports layers)

A recording can be started manually or automatically when a print starts
(per-printer setting); it stops with the print. Frames are written as JPEG,
then encoded to MP4 (H.264) with FFmpeg in a background job. Recordings left
unfinished by a crash are encoded (or marked failed) at the next start.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from ..core import files
from ..core.config import get_settings
from ..core.db import now, transaction
from ..core.events import bus
from ..core.jobs import jobs
from ..core.notify import notify
from ..modules import registry
from . import ffmpeg
from .hub import CameraStream, hub, upright
from .settings import TimelapseDefaults, load
from ..core.i18n import tr

log = logging.getLogger("printos.timelapse")


def tl_dir(tid: int) -> Path:
    return get_settings().timelapses_dir / str(tid)


def film_key(rel: str) -> str:
    """Where a film or its cover is in the store of files, from `video_path` or `poster_path`."""
    return f"timelapses/{rel}"


def ready(row: dict[str, Any]) -> None:
    """Tells that a film can be watched."""
    notify(tr("Timelapse prêt"), f"{row['name']} — {row['frames']} images, {row['duration_s'] or 0:.1f} s",
           "success", "timelapse", {"timelapse_id": row["id"], "printer_id": row["printer_id"]})


class Recorder:
    def __init__(self, row: dict[str, Any], stream: CameraStream) -> None:
        self.row = row
        self.id: int = row["id"]
        self.printer_id: int = row["printer_id"]
        self.stream = stream
        self.frames_dir = tl_dir(self.id) / "frames"
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.count = row.get("frames") or 0
        self.stop_evt = threading.Event()
        self.lock = threading.Lock()
        self.last_seq = 0
        self.last_layer: int | None = None
        self.rotate_at_encode: int | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.stream.acquire()
        if self.row["mode"] == "interval":
            self.thread = threading.Thread(target=self._interval_loop, name=f"timelapse-{self.id}", daemon=True)
            self.thread.start()

    def _save(self, frame_wait: float) -> bool:
        f = self.stream.wait_frame(self.last_seq, frame_wait)
        if f is None:
            return False
        with self.lock:
            if self.stop_evt.is_set():
                return False
            self.count += 1
            self.last_seq = f.seq
            (self.frames_dir / f"{self.count:06d}.jpg").write_bytes(f.data)
            if self.rotate_at_encode is None:
                cs = self.stream.settings
                self.rotate_at_encode = 0 if f.rotated or not cs else cs.rotate
            n = self.count
        if n == 1 or n % 5 == 0:
            registry.timelapses.update(self.id, {"frames": n})
            bus.broadcast({"type": "timelapse", "timelapse": {"id": self.id, "printer_id": self.printer_id,
                                                              "status": "recording", "frames": n}})
        return True

    def _interval_loop(self) -> None:
        interval = float(self.row["interval_s"] or 10)
        next_t = time.time()
        while not self.stop_evt.is_set():
            self._save(frame_wait=min(15.0, max(2.0, interval)))
            next_t += interval
            delay = next_t - time.time()
            if delay < 0:            # camera slower than the interval: do not try to catch up
                next_t = time.time()
                delay = 0
            self.stop_evt.wait(delay)

    def on_layer(self, layer: int | None) -> None:
        if self.row["mode"] != "layer" or layer is None or layer == self.last_layer:
            return
        self.last_layer = layer
        every = int(self.row["every_n_layers"] or 1)
        if layer % every:
            return
        delay = float(self.row["delay_s"] or 0)

        def capture() -> None:
            if not self.stop_evt.is_set():
                self._save(frame_wait=5.0)
        threading.Timer(delay, capture).start() if delay else threading.Thread(target=capture, daemon=True).start()

    def stop(self) -> int:
        self.stop_evt.set()
        with self.lock:
            n = self.count
        self.stream.release()
        return n


class TimelapseManager:
    def __init__(self) -> None:
        self._active: dict[int, Recorder] = {}   # printer_id -> recorder
        self._lock = threading.Lock()
        self.remote: Any = None                  # PRINT OS Cloud: recordings are made in the workshop (printos_cloud/films.py)

    # ------------------------------------------------------------- lifecycle
    def start_listening(self) -> None:
        bus.subscribe("print.started", self._on_print_started)
        bus.subscribe("print.finished", self._on_print_ended)
        bus.subscribe("print.failed", self._on_print_ended)
        self.recover()

    def recover(self) -> None:
        """Finish recordings interrupted by a crash or a forced shutdown."""
        for row in registry.timelapses.list(extra_sql="status IN ('recording','encoding')", limit=100):
            frames = sorted((tl_dir(row["id"]) / "frames").glob("*.jpg"))
            if len(frames) >= 2:
                registry.timelapses.update(row["id"], {"frames": len(frames), "ended_at": row.get("ended_at") or now(),
                                                       "error": tr("Enregistrement interrompu, vidéo reconstituée")})
                self._encode_async(row["id"])
            else:
                registry.timelapses.update(row["id"], {"status": "failed", "error": tr("Enregistrement interrompu")})

    def active(self, printer_id: int) -> dict[str, Any] | None:
        if self.remote:
            return self.remote.active(printer_id)
        r = self._active.get(printer_id)
        return {"id": r.id, "frames": r.count, "mode": r.row["mode"], "print_id": r.row.get("print_id")} if r else None

    def current(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Records completed with what is only known now."""
        if self.remote:
            return self.remote.current(rows)
        for r in rows:
            act = self.active(r["printer_id"]) if r["status"] == "recording" and r["printer_id"] else None
            if act and act["id"] == r["id"]:
                r["frames"] = act["frames"]
        return rows

    def start(self, printer_id: int, print_id: int | None = None, overrides: dict[str, Any] | None = None,
              auto: bool = False) -> dict[str, Any]:
        """Without a print, the one under way on this printer is meant, if any."""
        if self.remote:
            return self.remote.start(printer_id, overrides or {})
        p = registry.printers.get(printer_id)
        if print_id is None:
            running = registry.prints.list(where={"printer_id": printer_id, "status": "printing"}, limit=1)
            print_id = running[0]["id"] if running else None
        cs = load(p)
        opts = TimelapseDefaults.model_validate(cs.timelapse.model_dump() | (overrides or {}))
        with self._lock:
            if printer_id in self._active:
                raise ValueError(tr("Un timelapse est déjà en cours d'enregistrement sur cette imprimante."))
            if not ffmpeg.ffmpeg_exe():
                raise ValueError(tr("FFmpeg introuvable : impossible d'encoder un timelapse."))
            label = time.strftime("%d/%m/%Y %H:%M")
            name = f"{p['name']} — {label}"
            if print_id:
                pr = registry.prints.find(print_id)
                if pr:
                    name = f"{pr['name']} — {label}"
            row = registry.timelapses.create({
                "printer_id": printer_id, "print_id": print_id, "name": name, "status": "recording",
                "mode": opts.mode, "interval_s": opts.interval_s, "every_n_layers": opts.every_n_layers,
                "delay_s": opts.delay_s, "fps": opts.fps, "keep_frames": opts.keep_frames, "rotate": cs.rotate,
                "frames": 0, "started_at": now()})
            rec = Recorder(row, hub.get(printer_id))
            self._active[printer_id] = rec
        rec.start()
        bus.broadcast({"type": "timelapse", "timelapse": {"id": row["id"], "printer_id": printer_id,
                                                          "status": "recording", "frames": 0}})
        log.info("timelapse %s started (%s, auto=%s)", row["id"], opts.mode, auto)
        return registry.timelapses.get(row["id"])

    def stop(self, timelapse_id: int, cancel: bool = False) -> dict[str, Any]:
        if self.remote:
            return self.remote.stop(registry.timelapses.get(timelapse_id), cancel)
        rec = next((r for r in self._active.values() if r.id == timelapse_id), None)
        if not rec:
            raise ValueError(tr("Ce timelapse n'est pas en cours d'enregistrement."))
        with self._lock:
            self._active.pop(rec.printer_id, None)
        n = rec.stop()
        if cancel:
            shutil.rmtree(tl_dir(timelapse_id), ignore_errors=True)
            return registry.timelapses.update(timelapse_id, {"status": "cancelled", "frames": n, "ended_at": now()})
        rotate = rec.rotate_at_encode if rec.rotate_at_encode is not None else 0
        registry.timelapses.update(timelapse_id, {"frames": n, "ended_at": now(), "rotate": rotate})
        if n < 2:
            shutil.rmtree(tl_dir(timelapse_id), ignore_errors=True)
            row = registry.timelapses.update(timelapse_id, {"status": "failed",
                                                            "error": tr("Moins de 2 images capturées (caméra indisponible ?)")})
            self._broadcast(row)
            return row
        return self._encode_async(timelapse_id)

    def on_status(self, printer_id: int, status: dict[str, Any]) -> None:
        rec = self._active.get(printer_id)
        if rec:
            rec.on_layer(status.get("layer_current"))

    def shutdown(self) -> None:
        """App exit: stop capturing; rows stay 'recording' and are encoded by recover() next time."""
        with self._lock:
            recs = list(self._active.values())
            self._active.clear()
        for rec in recs:
            n = rec.stop()
            registry.timelapses.update(rec.id, {"frames": n})

    def stop_for_printer(self, printer_id: int) -> None:
        rec = self._active.get(printer_id)
        if rec:
            self.stop(rec.id, cancel=True)

    # ------------------------------------------------------------- automatic start/stop
    def _on_print_started(self, _name: str, payload: dict[str, Any]) -> None:
        pid = payload.get("printer_id")
        if not pid or pid in self._active:
            return
        p = registry.printers.find(pid)
        if p and load(p).timelapse.auto:
            try:
                self.start(pid, payload.get("print_id"), auto=True)
            except Exception as e:  # noqa: BLE001
                notify(tr("Timelapse non démarré"), f"{p['name']} : {e}", "warning", "timelapse")

    def _on_print_ended(self, _name: str, payload: dict[str, Any]) -> None:
        rec = self._active.get(payload.get("printer_id"))
        if rec and (rec.row.get("print_id") in (None, payload.get("print_id"))):
            try:
                self.stop(rec.id)
            except Exception:  # noqa: BLE001
                log.exception("auto stop timelapse")

    # ------------------------------------------------------------- encoding
    def _broadcast(self, row: dict[str, Any]) -> None:
        bus.broadcast({"type": "timelapse", "timelapse": {k: row.get(k) for k in
                                                          ("id", "printer_id", "status", "frames", "error")}})

    def _encode_async(self, timelapse_id: int) -> dict[str, Any]:
        row = registry.timelapses.update(timelapse_id, {"status": "encoding"})
        self._broadcast(row)
        jobs.submit("timelapse", tr("Encodage du timelapse « {0} »", row['name']), lambda ctx: self.encode(timelapse_id, ctx),
                    on_cancelled=lambda: self._broadcast(registry.timelapses.update(
                        timelapse_id, {"status": "failed", "error": tr("Encodage annulé")})))
        return row

    def encode(self, timelapse_id: int, ctx: Any = None) -> dict[str, Any]:
        row = registry.timelapses.get(timelapse_id)
        d = tl_dir(timelapse_id)
        frames = sorted((d / "frames").glob("*.jpg"))
        try:
            if len(frames) < 2:
                raise RuntimeError(tr("Pas assez d'images"))
            # renumber defensively (gaps if a write failed)
            for i, f in enumerate(frames, start=1):
                target = f.with_name(f"{i:06d}.jpg")
                if f != target:
                    f.rename(target)
            exe = ffmpeg.ffmpeg_exe()
            if not exe:
                raise RuntimeError(tr("FFmpeg introuvable"))
            vf = {90: "transpose=1,", 180: "transpose=1,transpose=1,", 270: "transpose=2,"}.get(row["rotate"] or 0, "")
            vf += "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            out = d / "timelapse.mp4"
            caps = ffmpeg.status()
            codec = ["-c:v", "libx264", "-preset", "medium", "-crf", "23"] if caps.get("libx264") else ["-c:v", "mpeg4", "-q:v", "3"]
            cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-nostdin", "-framerate", str(row["fps"]),
                   "-i", str(d / "frames" / "%06d.jpg"), "-vf", vf, *codec, "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", str(out)]
            if ctx:
                ctx.progress(0.1, tr("Encodage de {0} images…", len(frames)))
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, **ffmpeg.popen_kwargs())
            if p.returncode != 0 or not out.exists():
                raise RuntimeError("FFmpeg : " + " ".join((p.stderr or "").strip().splitlines()[-4:]))
            self._cover(d / "frames" / f"{len(frames):06d}.jpg", d / "poster.jpg", row["rotate"] or 0)
            if not row["keep_frames"]:
                shutil.rmtree(d / "frames", ignore_errors=True)
            row = registry.timelapses.update(timelapse_id, {
                "status": "done", "video_path": f"{timelapse_id}/timelapse.mp4", "poster_path": f"{timelapse_id}/poster.jpg",
                "size": out.stat().st_size, "duration_s": len(frames) / row["fps"], "frames": len(frames)})
            ready(row)
        except Exception as e:  # noqa: BLE001
            log.exception("timelapse %s encoding failed", timelapse_id)
            row = registry.timelapses.update(timelapse_id, {"status": "failed", "error": str(e)[:500]})
            notify(tr("Échec du timelapse"), f"{row['name']} : {e}", "error", "timelapse")
        self._broadcast(row)
        return row

    @staticmethod
    def _cover(last: Path, out: Path, rotate: int) -> None:
        """The last picture, which shows the finished part, turned like the film."""
        if not rotate:
            shutil.copyfile(last, out)
            return
        from PIL import Image
        with Image.open(last) as im:
            upright(im.convert("RGB"), rotate).save(out, "JPEG", quality=90)

    # ------------------------------------------------------------- deletion
    def delete(self, timelapse_id: int) -> None:
        recording = registry.timelapses.get(timelapse_id)["status"] == "recording" if self.remote else \
            any(r.id == timelapse_id for r in self._active.values())
        if recording:
            raise ValueError(tr("Arrêtez l'enregistrement avant de supprimer."))
        with transaction() as c:
            self.forget_files(registry.timelapses.delete(timelapse_id, c))

    def forget_files(self, row: dict[str, Any]) -> None:
        """The film, its cover and the pictures it was made of. The record is already deleted."""
        for k in ("video_path", "poster_path"):
            if row[k]:
                files.store().delete(film_key(row[k]))
        if not self.remote:
            shutil.rmtree(tl_dir(row["id"]), ignore_errors=True)


timelapses = TimelapseManager()
