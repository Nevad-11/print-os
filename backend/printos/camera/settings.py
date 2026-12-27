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


class WatchSettings(BaseModel):
    """Failure watch: camera checks during a print. Alerts only — never pauses by itself."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    local: bool = True                         # image checks on this PC (black, frozen, no visible change)
    ai: bool = False                           # ask the configured AI provider to look at the image
    every_n_layers: int = Field(default=20, ge=1, le=2000)   # printers that report layers
    interval_s: float = Field(default=300, ge=30, le=7200)   # others (and minimum spacing of AI checks)
    delay_s: float = Field(default=3, ge=0, le=30)            # after a layer change (plate up on resin)
    start_layer: int = Field(default=10, ge=1, le=5000)       # nothing meaningful to see before
    still_checks: int = Field(default=4, ge=2, le=50)         # "no visible change" after N checks in a row
    ai_min_confidence: float = Field(default=0.7, ge=0.3, le=1.0)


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
    watch: WatchSettings = Field(default_factory=WatchSettings)


def declared(printer: dict[str, Any]) -> bool:
    """A camera of its own was chosen for this printer (the one of its connection is told by its state)."""
    s = load(printer)
    return bool(s.url if s.source == "url" else s.device if s.source == "device" else None)


def change(printer_id: int, **parts: BaseModel) -> None:
    """Replaces the settings of the timelapses or of the failure watch; the camera itself is left as it is."""
    from ..modules import registry
    s = load(registry.printers.get(printer_id)).model_copy(update=parts)
    registry.printers.update(printer_id, {"camera": s.model_dump()})


def load(printer: dict[str, Any]) -> CameraSettings:
    raw = printer.get("camera") or {}
    try:
        return CameraSettings.model_validate(raw)
    except Exception:  # noqa: BLE001 — never fail on stale settings
        return CameraSettings()
