"""Library file storage + analysis orchestration."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, BinaryIO

from ..core.config import get_settings
from ..core.events import bus
from ..core.jobs import JobContext, jobs
from ..modules import registry
from .analysis import analyze
from ..core.i18n import tr

ALLOWED_3D = {"stl", "obj", "3mf"}
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GiB


def store_file(src: BinaryIO, filename: str) -> dict[str, Any]:
    """Copy an uploaded stream into content-addressed storage (dedup by sha256)."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in ALLOWED_3D:
        raise ValueError(tr("Formats acceptés : STL, OBJ, 3MF"))
    tmp = get_settings().files_dir / f".upload-{hashlib.md5(filename.encode()).hexdigest()}"
    h = hashlib.sha256()
    size = 0
    with open(tmp, "wb") as out:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            size += len(chunk)
            if size > MAX_UPLOAD:
                out.close()
                tmp.unlink(missing_ok=True)
                raise ValueError(tr("Fichier trop volumineux (max 1 Go)"))
            h.update(chunk)
            out.write(chunk)
    digest = h.hexdigest()
    rel = Path(digest[:2]) / f"{digest}.{ext}"
    dest = get_settings().files_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        tmp.unlink(missing_ok=True)
    else:
        shutil.move(str(tmp), dest)
    return {"file_path": rel.as_posix(), "sha256": digest, "file_size": size, "file_format": ext,
            "file_name": Path(filename).name}


def abs_file(rel: str) -> Path:
    base = get_settings().files_dir.resolve()
    p = (base / rel).resolve()
    if base not in p.parents:
        raise FileNotFoundError(rel)
    return p


def overlay_path(key: str) -> Path:
    return get_settings().analysis_dir / f"{key}.json"


def run_analysis(path: Path, key: str, min_wall_mm: float, ctx: JobContext | None = None,
                 model_id: int | None = None) -> dict[str, Any]:
    rep = analyze(path, min_wall_mm=min_wall_mm, progress=(ctx.progress if ctx else None))
    overlays = rep.pop("_overlays")
    overlay_path(key).write_text(json.dumps(overlays), encoding="utf-8")
    rep["overlay_key"] = key
    if model_id:
        registry.models.update(model_id, {"analysis": rep, "stats": {
            "dimensions_mm": rep["metrics"]["dimensions_mm"], "volume_cm3": rep["metrics"]["volume_cm3"],
            "triangles": rep["metrics"]["triangles"], "score": rep["score"], "printable": rep["printable"]}})
    bus.emit("analysis.completed", {"model_id": model_id, "file": rep["file"], "score": rep["score"],
                                    "issues": len(rep["issues"])})
    return rep


def analyze_model_job(model_id: int, min_wall_mm: float = 0.8):
    m = registry.models.get(model_id)
    path = abs_file(m["file_path"])
    return jobs.submit("analysis", tr("Analyse de {0}", m['name']),
                       lambda ctx: run_analysis(path, f"model-{model_id}", min_wall_mm, ctx, model_id))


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
    from ..core.db import audit
    from .repair import RepairOptions, repair_file

    m = registry.models.get(model_id)
    src = abs_file(m["file_path"])
    o = opts if isinstance(opts, RepairOptions) else RepairOptions.model_validate(opts or {})
    progress = ctx.progress if ctx else (lambda *_: None)

    before = m.get("analysis")
    if not before or before.get("file") is None:
        progress(0.02, tr("Analyse du modèle d'origine…"))
        before = run_analysis(src, f"model-{model_id}", 0.8, None, model_id)
    with tempfile.TemporaryDirectory(dir=get_settings().files_dir) as td:
        out = Path(td) / "repaired.stl"
        rep = repair_file(str(src), str(out), o, lambda p, msg: progress(0.05 + 0.6 * p, msg))
        base = m["file_name"].rsplit(".", 1)[0] if m.get("file_name") else m["name"]
        with open(out, "rb") as fh:
            info = store_file(fh, f"{base}-repare.stl")
    new = registry.models.create({
        "name": tr("{0} (réparé)", m['name']), "category": m.get("category"), "source": m.get("source"),
        "source_url": m.get("source_url"), "license": m.get("license"),
        "description": tr("Réparé automatiquement depuis le modèle #{0} « {1} ».", model_id, m['name']),
        "tags": sorted(set((m.get("tags") or []) + [tr("réparé")])), **info})
    progress(0.7, tr("Analyse du modèle réparé…"))
    after = run_analysis(abs_file(new["file_path"]), f"model-{new['id']}", 0.8, None, new["id"])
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
