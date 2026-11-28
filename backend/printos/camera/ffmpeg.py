"""FFmpeg discovery and subprocess helpers.

Order: path set in Settings › Caméra, then the FFmpeg bundled with the app
(imageio-ffmpeg), then `ffmpeg` on the PATH.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from typing import Any

from ..core.db import get_setting
from ..core.i18n import tr


def ffmpeg_exe() -> str | None:
    try:
        custom = (get_setting("camera", {}) or {}).get("ffmpeg_path")
    except Exception:  # noqa: BLE001 — database not ready: fall back to the bundled binary
        custom = None
    if custom and os.path.exists(custom):
        return custom
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:  # noqa: BLE001
        pass
    return shutil.which("ffmpeg")


def popen_kwargs() -> dict[str, Any]:
    """No console window for child processes in the packaged Windows app."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


@lru_cache(maxsize=4)
def _capabilities(exe: str) -> dict[str, Any]:
    def run(*args: str) -> str:
        try:
            p = subprocess.run([exe, "-hide_banner", *args], capture_output=True, text=True, timeout=15,
                               **popen_kwargs())
            return p.stdout + p.stderr
        except (OSError, subprocess.TimeoutExpired):
            return ""
    version = run("-version").splitlines()[0] if run("-version") else ""
    demuxers = run("-demuxers")
    encoders = run("-encoders")
    return {
        "version": version.replace("ffmpeg version ", "").split(" Copyright")[0],
        # flag columns look like " D  rtsp" or " D d dshow" (d = device)
        "rtsp": bool(re.search(r"^\s*D[ dE.]*\s(rtsp)\b", demuxers, re.M)),
        "dshow": bool(re.search(r"^\s*D[ dE.]*\s(dshow)\b", demuxers, re.M)),
        "v4l2": bool(re.search(r"^\s*D[ dE.]*\s(video4linux2|v4l2)\b", demuxers, re.M)),
        "libx264": "libx264" in encoders,
    }


def status() -> dict[str, Any]:
    exe = ffmpeg_exe()
    if not exe:
        return {"available": False, "path": None,
                "help": tr("FFmpeg introuvable : la caméra RTSP/USB et l'encodage des timelapses sont indisponibles.")}
    return {"available": True, "path": exe, **_capabilities(exe)}


def list_devices() -> list[dict[str, str]]:
    """Local cameras FFmpeg can open (DirectShow on Windows, V4L2 on Linux, AVFoundation on macOS)."""
    exe = ffmpeg_exe()
    if sys.platform == "win32":
        if not exe:
            return []
        p = subprocess.run([exe, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                           capture_output=True, text=True, timeout=15, **popen_kwargs())
        out = []
        for line in (p.stderr or "").splitlines():
            m = re.search(r'"([^"]+)"\s*\(video\)', line)
            if m:
                out.append({"id": f"video={m.group(1)}", "label": m.group(1)})
        return out
    if sys.platform.startswith("linux"):
        import glob
        return [{"id": d, "label": d} for d in sorted(glob.glob("/dev/video*"))]
    if sys.platform == "darwin":
        if not exe:
            return []
        p = subprocess.run([exe, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                           capture_output=True, text=True, timeout=15)
        return parse_avfoundation(p.stderr or "")
    return []


def parse_avfoundation(text: str) -> list[dict[str, str]]:
    """Video devices of `ffmpeg -f avfoundation -list_devices true -i ""` (the audio ones are skipped)."""
    out, video = [], False
    for line in text.splitlines():
        if "video devices" in line:
            video = True
        elif "audio devices" in line:
            video = False
        elif video:
            m = re.search(r"\[(\d+)\]\s+(.+)$", line)
            if m and not m.group(2).lower().startswith("capture screen"):
                out.append({"id": m.group(1), "label": m.group(2).strip()})
    return out


def device_input_args() -> list[str]:
    if sys.platform == "win32":
        return ["-f", "dshow"]
    if sys.platform == "darwin":
        return ["-f", "avfoundation"]
    return ["-f", "v4l2"]
