"""Per-printer camera and timelapse settings (stored in printers.camera)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TimelapseDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto: bool = False                       # start/stop with each print
    mode: Literal["interval", "layer"] = "interval"
    interval_s: float = Field(default=10, ge=1, le=3600)
    every_n_layers: int = Field(default=1, ge=1, le=1000)
    delay_s: float = Field(default=0, ge=0, le=30)   # wait after a layer change (plate lifted)
    fps: int = Field(default=30, ge=1, le=60)
    keep_frames: bool = False


class CameraSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # auto: use the camera exposed by the printer connection (SDCP / OctoPrint / Moonraker)
    # url:  any RTSP or HTTP(S) camera (MJPEG stream or JPEG snapshot), e.g. an IP camera
    # device: a camera plugged into this PC (USB webcam)
    source: Literal["auto", "url", "device"] = "auto"
    url: str | None = None
    url_kind: Literal["auto", "stream", "snapshot"] = "auto"
    device: str | None = None
    max_fps: int = Field(default=10, ge=1, le=30)
    max_height: int | None = Field(default=720, ge=120, le=2160)
    rotate: Literal[0, 90, 180, 270] = 0
    rtsp_transport: Literal["tcp", "udp"] = "tcp"
    timelapse: TimelapseDefaults = Field(default_factory=TimelapseDefaults)


def load(printer: dict[str, Any]) -> CameraSettings:
    raw = printer.get("camera") or {}
    try:
        return CameraSettings.model_validate(raw)
    except Exception:  # noqa: BLE001 — never fail on stale settings
        return CameraSettings()
