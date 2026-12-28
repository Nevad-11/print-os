"""Slicing engines: the interface every engine implements (SlicerAdapter) and their registry.

An engine is an external program (OrcaSlicer today) driven in the background. PRINT OS never
links its code: it writes preset files, runs the program with an argument list (no shell) and
reads back the files it produces. Adding another engine (FDM or resin) means writing one
adapter and registering it; the managers, the API and the interface do not change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

PRESET_TYPES = ("machine", "process", "filament")

Progress = Callable[[float, str], None]


class SlicerError(Exception):
    """A failure explained to the user. `code` is the engine's own error code when it gave one."""

    def __init__(self, message: str, code: int | None = None, details: str | None = None) -> None:
        super().__init__(message)
        self.code, self.details = code, details


class SlicerCancelled(SlicerError):
    pass


@dataclass
class EngineStatus:
    id: str
    name: str
    technology: str                      # fdm | resin
    available: bool = False              # executable found and runs
    compatible: bool = False             # version supported by PRINT OS
    path: str | None = None
    version: str | None = None
    profiles_dir: str | None = None
    tested_versions: list[str] = field(default_factory=list)
    min_version: str | None = None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    install_url: str | None = None
    license: str | None = None
    source: str | None = None            # settings | environment | default location

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnginePreset:
    """A preset handed to the engine: a system preset it knows (`inherits`) plus changed values."""
    type: str
    name: str
    inherits: str | None = None
    values: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelInput:
    path: Path
    copies: int = 1


@dataclass
class SliceRequest:
    models: list[ModelInput]
    machine: EnginePreset
    process: EnginePreset
    filament: EnginePreset
    work_dir: Path                       # private folder of this job; outputs go to work_dir / "out"
    timeout_s: int = 1800
    orient: bool = False
    allow_rotations: bool = False
    export_3mf: bool = True


@dataclass
class SliceResult:
    plates: list[dict[str, Any]]         # [{"index", "gcode", "statistics" (file name or None), "summary"}]
    project_3mf: str | None
    warnings: list[str]
    log_tail: str = ""


class SlicerAdapter(ABC):
    id: str = ""
    name: str = ""
    technology: str = "fdm"
    model_formats: tuple[str, ...] = ()  # model files the engine reads
    output_formats: tuple[str, ...] = ()

    @abstractmethod
    def status(self, refresh: bool = False) -> EngineStatus:
        """Find the engine, read its version, say whether PRINT OS supports it."""

    @abstractmethod
    def catalog(self, refresh: bool = False) -> dict[str, Any]:
        """System presets shipped with the engine: {"version", "presets": [{"type", "name", "vendor"}], "vendors"}."""

    @abstractmethod
    def setting_type(self, key: str) -> str | None:
        """Preset type a setting belongs to (machine / process / filament), None when unknown."""

    def setting_keys(self, preset_type: str) -> list[str]:
        """Every setting of one preset type (for the advanced settings editor)."""
        return []

    @abstractmethod
    def resolve(self, machine: EnginePreset, process: EnginePreset, filament: EnginePreset,
                work_dir: Path) -> dict[str, Any]:
        """Every setting the engine would use for this combination (inheritance resolved)."""

    @abstractmethod
    def slice(self, req: SliceRequest, progress: Progress, cancelled: Callable[[], bool]) -> SliceResult:
        """Run the engine. Raises SlicerError (explained) or SlicerCancelled."""

    def blocked_keys(self) -> set[str]:
        """Settings PRINT OS never passes to the engine (they would run programs or rename outputs)."""
        return set()

    def reserved_keys(self) -> set[str]:
        """Bookkeeping fields of a preset file, written by PRINT OS itself."""
        return set()

    def encode(self, values: dict[str, Any], keytypes: dict[str, bool]) -> dict[str, Any]:
        """PRINT OS values -> the engine's preset file values."""
        return dict(values)


def totals(plates: list[dict[str, Any]]) -> dict[str, Any]:
    """Over the plates of a job; None for what one of them does not say."""
    def total(key: str) -> float | None:
        vals = [p["summary"].get(key) for p in plates]
        return None if any(v is None for v in vals) else sum(vals)
    return {"plates": len(plates), "time_s": total("time_s"), "weight_g": total("weight_g"),
            "length_mm": total("length_mm"), "cost": total("cost"),
            "layers": max((p["summary"].get("layers") or 0 for p in plates), default=None) or None}


_ENGINES: dict[str, SlicerAdapter] = {}


def register(adapter: SlicerAdapter) -> SlicerAdapter:
    _ENGINES[adapter.id] = adapter
    return adapter


def get(engine_id: str) -> SlicerAdapter:
    from ..core.i18n import tr
    if engine_id not in _ENGINES:
        raise ValueError(tr("Moteur de tranchage inconnu : {0}", engine_id))
    return _ENGINES[engine_id]


def all_engines() -> list[SlicerAdapter]:
    return list(_ENGINES.values())
