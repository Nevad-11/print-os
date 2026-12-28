"""Analysis and repair of library models."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from ..core import files
from ..core.config import get_settings
from ..core.db import audit, transaction
from ..core.events import bus
from ..core.jobs import JobContext, jobs
from ..modules import library, registry
from ..core.i18n import tr

Progress = Callable[[float, str], None]



class InProcess:
    """Where the geometry is computed: here on the desktop, elsewhere on a server (`set_engine`)."""

    def analyze(self, path: Path, min_wall_mm: float, progress: Progress, cancelled: Callable[[], bool]) -> dict[str, Any]:
        from .analysis import analyze
        return analyze(path, min_wall_mm=min_wall_mm, progress=progress)

    def repair(self, path: Path, out: Path, options: Any, progress: Progress, cancelled: Callable[[], bool]) -> dict[str, Any]:
        from .repair import repair_file
        return repair_file(str(path), str(out), options, progress)


_engine: Any = InProcess()


def set_engine(e: Any) -> None:
    global _engine
    _engine = e or InProcess()


def abs_file(rel: str) -> Path:
    """The desktop's own file, for what runs programs on it (slicing, simulation)."""
    base = get_settings().files_dir.resolve()
    p = (base / rel).resolve()
    if base not in p.parents:
        raise FileNotFoundError(rel)
    return p


def overlays(key: str) -> bytes:
    """What the viewer draws over a model. Those of an attachment belong to its conversation."""
    kind, _, n = key.partition("-")
    if kind == "att" and n.isdigit():
        registry.attachments.get(int(n))
    elif kind != "model" or not n.isdigit():
        raise ValueError(tr("clé invalide"))
    with files.store().open(f"analysis/{key}.json") as f:
        return f.read()


def run_analysis(source: str, key: str, min_wall_mm: float, ctx: JobContext | None = None,
                 model_id: int | None = None) -> dict[str, Any]:
    """`source`: the file, `key`: name of what the viewer will draw, both for core.files."""
    with files.store().local(source) as path:
        rep = _engine.analyze(path, min_wall_mm, ctx.progress if ctx else (lambda *_: None), lambda: bool(ctx and ctx.cancelled))
    rep["file"] = source.rpartition("/")[2]
    drawn = json.dumps(rep.pop("_overlays")).encode("utf-8")
    rep["overlay_key"] = key
    with transaction() as c:
        if model_id:                       # deleted meanwhile: nothing is left behind
            registry.models.get(model_id, c)
            registry.models.update(model_id, {"analysis": rep, "stats": {
                "dimensions_mm": rep["metrics"]["dimensions_mm"], "volume_cm3": rep["metrics"]["volume_cm3"],
                "triangles": rep["metrics"]["triangles"], "score": rep["score"], "printable": rep["printable"]}}, conn=c)
        files.store().put(f"analysis/{key}.json", drawn)
    bus.emit("analysis.completed", {"model_id": model_id, "file": rep["file"], "score": rep["score"],
                                    "issues": len(rep["issues"])})
    return rep


def analyze_model_job(model_id: int, min_wall_mm: float = 0.8):
    m = registry.models.get(model_id)
    return jobs.submit("analysis", tr("Analyse de {0}", m['name']),
                       lambda ctx: run_analysis(f"files/{m['file_path']}", f"model-{model_id}", min_wall_mm, ctx, model_id))


def attachment_path(att_id: int) -> Path:
    a = registry.attachments.get(att_id)
    base = get_settings().attachments_dir.resolve()
    p = (base / a["path"]).resolve()
    if base not in p.parents:
        raise FileNotFoundError(a["path"])
    return p


def repair_model_job(model_id: int, opts: Any = None, actor: str = "user"):
    m = registry.models.get(model_id)
    return jobs.submit("repair", tr("Réparation de {0}", m['name']), lambda ctx: repair_model(model_id, opts, ctx, actor))


def repair_model(model_id: int, opts: Any = None, ctx: JobContext | None = None,
                 actor: str = "user") -> dict[str, Any]:
    """Repair a library model into a NEW model (the original is kept), then analyse both."""
    import tempfile
    from .repair import RepairOptions

    m = registry.models.get(model_id)
    src = f"files/{m['file_path']}"
    o = opts if isinstance(opts, RepairOptions) else RepairOptions.model_validate(opts or {})
    progress = ctx.progress if ctx else (lambda *_: None)

    before = m.get("analysis")
    if not before or before.get("file") is None:
        progress(0.02, tr("Analyse du modèle d'origine…"))
        before = run_analysis(src, f"model-{model_id}", 0.8, None, model_id)
    with tempfile.TemporaryDirectory(dir=files.store().incoming()) as td, files.store().local(src) as path:
        out = Path(td) / "repaired.stl"
        rep = _engine.repair(path, out, o, lambda p, msg: progress(0.05 + 0.6 * p, msg), lambda: bool(ctx and ctx.cancelled))
        base = m["file_name"].rsplit(".", 1)[0] if m.get("file_name") else m["name"]
        with open(out, "rb") as fh:
            new = library.add_model(fh, f"{base}-repare.stl", {
                "name": tr("{0} (réparé)", m['name']), "category": m.get("category"), "source": m.get("source"),
                "source_url": m.get("source_url"), "license": m.get("license"),
                "description": tr("Réparé automatiquement depuis le modèle #{0} « {1} ».", model_id, m['name']),
                "tags": sorted(set((m.get("tags") or []) + [tr("réparé")]))}, actor)
    progress(0.7, tr("Analyse du modèle réparé…"))
    after = run_analysis(f"files/{new['file_path']}", f"model-{new['id']}", 0.8, None, new["id"])
    summary = {
        "from_model_id": model_id, "operations": rep["operations"], "warnings": rep["warnings"],
        "options": o.model_dump(),
        "before": _brief(before), "after": _brief(after),
    }
    vb, va = summary["before"]["volume_cm3"], summary["after"]["volume_cm3"]
    if vb and summary["before"]["volume_reliable"] and va:
        summary["volume_change_pct"] = round((va - vb) / vb * 100, 2)
        if abs(summary["volume_change_pct"]) > 5:
            summary["warnings"].append(tr("Le volume a changé de {0:+.1f} % : comparez les deux modèles avant d'imprimer.", summary['volume_change_pct']))
    cur = registry.models.get(new["id"])
    registry.models.update(new["id"], {"stats": {**(cur.get("stats") or {}), "repair": summary}})
    audit(actor, "model.repair", {"from": model_id, "to": new["id"]})
    bus.emit("analysis.completed", {"model_id": new["id"], "file": new["file_name"],
                                    "score": after["score"], "issues": len(after["issues"])})
    progress(1.0, tr("Terminé"))
    return {"model_id": new["id"], **summary}


def _brief(rep: dict[str, Any]) -> dict[str, Any]:
    return {"score": rep.get("score"), "printable": rep.get("printable"),
            "issues": [{"type": i["type"], "severity": i["severity"], "count": i["count"]} for i in rep.get("issues", [])],
            "triangles": rep["metrics"]["triangles"], "shells": rep["metrics"]["shells"],
            "volume_cm3": rep["metrics"]["volume_cm3"], "volume_reliable": rep["metrics"]["volume_reliable"],
            "watertight": rep["checks"]["watertight"]}
