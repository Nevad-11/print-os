"""What this computer computes for the workspace, with its own engines: slicing with OrcaSlicer, simulation with gmsh
and CalculiX.

The cloud gives typed values, never a command line, a path or a file of settings. They are checked here as those typed
in the workshop (slicing/profiles.py): a setting that would run a program, rename a file, or name a file or a server of
this network is refused. What the engines say is told without the folders of this computer.
"""
from __future__ import annotations

import logging
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from ..core.config import get_settings
from ..core.i18n import tr
from ..slicing import profiles
from ..simulation import fea, field
from ..slicing.base import PRESET_TYPES, EnginePreset, Progress, SlicerCancelled, SlicerError
from ..slicing.jobs import Order, Source, build_preview, carry_out
from ..slicing.orca import LOCAL_KEYS, orca
from . import protocol as p

log = logging.getLogger("printos.bridge")
_PATH = re.compile(r"""(?<![\w.:/\\])(?:[A-Za-z]:[\\/]|[\\/]+(?=[^\s\\/]+[\\/]))[^\s"'«»<>|*?;,]*""")


def without_paths(text: str) -> str:
    """Only the name of a file leaves, not where it is on this computer."""
    for folder in {str(get_settings().data_dir), str(Path.home())}:
        if len(folder) > 3:
            for x in (folder, folder.replace("\\", "/")):
                text = re.sub(re.escape(x) + r"(?=[\\/])", "/…", text, flags=re.I)
    return _PATH.sub(lambda m: re.split(r"[\\/]", m.group().rstrip("\\/"))[-1] or "…", text)


def _lines(texts: list[str], most: int) -> list[str]:
    return [without_paths(x)[:500] for x in texts[:most]]


# ------------------------------------------------------------------ what it can do
def warm() -> None:
    """Reads the presets once, so that the first page that asks for them does not wait."""
    try:
        if orca.status().compatible:
            orca.catalog()
    except SlicerError as e:
        log.info("slicer: %s", e)


def describe(refresh: bool = False) -> p.Computer:
    st, sim = orca.status(refresh), fea.tools_status()
    return p.Computer(simulator=p.Simulator(gmsh=str(sim["gmsh"]["version"])[:40] if sim["gmsh"]["available"] else None, ccx=sim["ccx"]["available"], threads=sim["threads"]),
                      slicer=p.Slicer(available=st.available, compatible=st.compatible, version=st.version, min_version=st.min_version, tested_versions=st.tested_versions,
                                      problems=_lines(st.problems, 10), warnings=_lines(st.warnings, 10)))


def catalog(refresh: bool = False) -> str:
    c = orca.catalog(refresh)
    return p.pack({k: c.get(k) for k in ("version", "presets", "vendors")} | {"keytypes": c.get("keytypes") or {}})


def _presets(a: p.PresetsArgs) -> dict[str, EnginePreset]:
    out = {}
    for t in PRESET_TYPES:
        w: p.WorkPreset = getattr(a, t)
        if refused := sorted(LOCAL_KEYS & w.values.keys()):
            raise ValueError(tr("« {0} » ne se règle pas depuis le cloud", refused[0]))
        out[t] = EnginePreset(t, w.name, w.inherits, profiles.validate_values(orca.id, t, w.values)[0])
    return out


def resolve(a: p.PresetsArgs) -> str:
    presets = _presets(a)
    work = get_settings().slicing_dir / "tmp" / f"resolve-{uuid.uuid4().hex[:10]}"
    work.mkdir(parents=True)
    try:
        return p.pack(orca.resolve(presets["machine"], presets["process"], presets["filament"], work))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------ works
def check(spec: p.SliceSpec | p.SimulateSpec) -> None:
    """What can be said before anything is fetched."""
    if isinstance(spec, p.SimulateSpec):
        if not fea.tools_status()["ready"]:
            raise SlicerError(tr("gmsh ou CalculiX manque sur cet ordinateur."))
        return
    st = orca.status()
    if not st.compatible:
        raise SlicerError(st.problems[0] if st.problems else tr("{0} n'est pas utilisable", orca.name))
    _presets(spec)


def run(spec: p.SliceSpec | p.SimulateSpec, models: list[Path], work: Path, progress: Progress, cancelled: Callable[[], bool]) -> p.SliceOutcome | p.SimulateOutcome:
    """Its files are then in `work`/out. For a slicing, the caller holds the engine's slot."""
    if isinstance(spec, p.SimulateSpec):
        return _simulate(spec, models[0], work, progress, cancelled)
    order = Order(_presets(spec), {"orient": spec.orient, "allow_rotations": spec.allow_rotations, "export_3mf": spec.export_3mf})
    result, settings = carry_out(orca, order, [Source(path, m.format, m.copies, m.name) for path, m in zip(models, spec.models)], work, progress, cancelled)
    progress(0.97, tr("Préparation de l'aperçu…"))
    for plate in result.plates:
        try:
            build_preview(work / "out", plate, settings)
        except Exception:  # noqa: BLE001 - the G-code is good without it
            log.exception("no preview for plate %s", plate["index"])
    return p.SliceOutcome(engine_version=orca.status().version, warnings=_lines(result.warnings, 100),
                          plates=[p.Plate(index=x["index"], summary=_summary(x["summary"])) for x in result.plates])


def _simulate(spec: p.SimulateSpec, model: Path, work: Path, progress: Progress, cancelled: Callable[[], bool]) -> p.SimulateOutcome:
    (work / "out").mkdir(parents=True)
    try:
        r = fea.run_static(model, fea.SimParams(**spec.params.model_dump()), progress, cancelled=cancelled, folder=work / "run")
    except fea.SimCancelled as e:
        raise SlicerCancelled(str(e)) from None
    except RuntimeError as e:                    # said for the person: no closed surface, solver that gives up…
        raise ValueError(str(e)) from e
    (work / "out" / "field.bin").write_bytes(field.pack(r["field"]))
    return p.SimulateOutcome(**{k: r[k] for k in ("mesh", "results", "solver", "reuse", "timings", "elapsed_s")})


def _summary(s: dict[str, Any]) -> p.PlateSummary:
    """As written by the engine: a value that is not a number is left out."""
    def number(v: Any) -> float | None:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < float("inf") else None
    layers = number(s.get("layers"))
    return p.PlateSummary(source=s["source"], layers=int(layers) if layers is not None else None,
                          **{k: number(s.get(k)) for k in ("time_s", "prepare_time_s", "weight_g", "volume_mm3", "cost", "length_mm")},
                          features={str(k)[:80]: p.PlateFeature(time_s=number(v.get("time_s")), weight_g=number(v.get("weight_g")))
                                    for k, v in list((s.get("features") or {}).items())[:80]})
