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

ALLOWED_3D = {"stl", "obj", "3mf"}
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GiB


def store_file(src: BinaryIO, filename: str) -> dict[str, Any]:
    """Copy an uploaded stream into content-addressed storage (dedup by sha256)."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in ALLOWED_3D:
        raise ValueError("Formats acceptés : STL, OBJ, 3MF")
    tmp = get_settings().files_dir / f".upload-{hashlib.md5(filename.encode()).hexdigest()}"
    h = hashlib.sha256()
    size = 0
    with open(tmp, "wb") as out:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            size += len(chunk)
            if size > MAX_UPLOAD:
                out.close()
                tmp.unlink(missing_ok=True)
                raise ValueError("Fichier trop volumineux (max 1 Go)")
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
    return jobs.submit("analysis", f"Analyse de {m['name']}",
                       lambda ctx: run_analysis(path, f"model-{model_id}", min_wall_mm, ctx, model_id))


def attachment_path(att_id: int) -> Path:
    a = registry.attachments.get(att_id)
    base = get_settings().attachments_dir.resolve()
    p = (base / a["path"]).resolve()
    if base not in p.parents:
        raise FileNotFoundError(a["path"])
    return p
