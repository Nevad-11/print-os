"""3D library, analysis, simulation and reports."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from .download import attachment
from ..core.config import get_settings
from ..core.db import audit, connect
from ..core.jobs import jobs
from ..mesh import service
from ..mesh.repair import RepairOptions
from ..modules import registry, reports
from ..simulation import fea
from ..simulation.presets import list_presets
from . import schemas as sc
from ..core.i18n import tr

router = APIRouter()


@router.get("/models")
def list_models(q: str | None = None, category: str | None = None, limit: int = 60, offset: int = 0) -> dict[str, Any]:
    if q:
        from ..core.search import search
        hits = search(q, ["model"], limit=500)
        ids = [h["id"] for h in hits][offset:offset + limit]
        items = [m for m in (registry.models.find(i) for i in ids) if m]
        if category:
            items = [m for m in items if m.get("category") == category]
        total = len(hits)
    else:
        where = {"category": category} if category else None
        items = registry.models.list(where=where, limit=limit, offset=offset)
        total = registry.models.count("category = ?" if category else "", [category] if category else [])
    for m in items:
        m.pop("analysis", None)
    return {"items": items, "total": total}


@router.get("/models/categories")
def categories() -> list[dict[str, Any]]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT category, COUNT(*) n FROM models WHERE category IS NOT NULL "
                                           "GROUP BY category ORDER BY category")]


@router.post("/models", status_code=201)
def upload_model(file: UploadFile = File(...), name: str = Form(""), category: str = Form(""),
                 description: str = Form(""), source: str = Form(""), source_url: str = Form(""),
                 tags: str = Form("")) -> dict[str, Any]:
    try:
        info = service.store_file(file.file, file.filename or "model.stl")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    existing = registry.models.list(where={"sha256": info["sha256"]}, limit=1)
    m = registry.models.create({
        "name": name or (file.filename or tr("Modèle")).rsplit(".", 1)[0], "category": category or None,
        "description": description or None, "source": source or None, "source_url": source_url or None,
        "tags": [t.strip() for t in tags.split(",") if t.strip()], **info})
    audit("user", "model.create", {"id": m["id"], "file": info["file_name"]})
    m["duplicate_of"] = existing[0]["id"] if existing else None
    return m


@router.get("/models/{mid}")
def get_model(mid: int) -> dict[str, Any]:
    m = registry.models.get(mid)
    m["prints"] = registry.prints.list(where={"model_id": mid}, limit=50)
    return m


@router.patch("/models/{mid}")
def update_model(mid: int, body: sc.ModelPatch) -> dict[str, Any]:
    return registry.models.update(mid, body.model_dump(exclude_unset=True))


@router.delete("/models/{mid}")
def delete_model(mid: int) -> dict[str, Any]:
    m = registry.models.delete(mid)
    # remove the stored file only when no other entry references the same content
    if m.get("file_path") and not registry.models.list(where={"file_path": m["file_path"]}, limit=1):
        try:
            service.abs_file(m["file_path"]).unlink(missing_ok=True)
        except FileNotFoundError:
            pass
    if m.get("thumbnail_path"):
        (get_settings().thumbs_dir / m["thumbnail_path"]).unlink(missing_ok=True)
    service.overlay_path(f"model-{mid}").unlink(missing_ok=True)
    audit("user", "model.delete", {"id": mid, "name": m["name"]})
    return {"deleted": mid}


@router.get("/models/{mid}/file")
def model_file(mid: int) -> FileResponse:
    m = registry.models.get(mid)
    return FileResponse(service.abs_file(m["file_path"]), headers=attachment(m.get("file_name") or f"model.{m['file_format']}"))


@router.put("/models/{mid}/thumbnail")
async def put_thumbnail(mid: int, request: Request) -> dict[str, Any]:
    registry.models.get(mid)
    data = await request.body()
    if not data.startswith(b"\x89PNG") or len(data) > 2_000_000:
        raise HTTPException(400, tr("Miniature PNG attendue (2 Mo max)"))
    rel = f"model-{mid}.png"
    (get_settings().thumbs_dir / rel).write_bytes(data)
    registry.models.update(mid, {"thumbnail_path": rel})
    return {"ok": True}


@router.get("/models/{mid}/thumbnail")
def get_thumbnail(mid: int) -> FileResponse:
    m = registry.models.get(mid)
    if not m.get("thumbnail_path"):
        raise HTTPException(404, tr("Pas de miniature"))
    return FileResponse(get_settings().thumbs_dir / m["thumbnail_path"], media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})


@router.post("/models/{mid}/analyze")
def analyze_model(mid: int, body: sc.AnalyzeIn) -> dict[str, Any]:
    return service.analyze_model_job(mid, body.min_wall_mm).public()


@router.post("/models/{mid}/repair")
def repair_model(mid: int, body: RepairOptions) -> dict[str, Any]:
    return service.repair_model_job(mid, body).public()


@router.get("/analysis/{key}/overlays")
def overlays(key: str) -> Any:
    if not key.replace("-", "").isalnum():
        raise HTTPException(400, tr("clé invalide"))
    p = service.overlay_path(key)
    if not p.exists():
        raise HTTPException(404, tr("Aucune analyse"))
    return json.loads(p.read_text(encoding="utf-8"))


@router.post("/models/{mid}/report")
def model_report(mid: int) -> dict[str, Any]:
    m = registry.models.get(mid)
    if not m.get("analysis"):
        raise HTTPException(409, tr("Lancez d'abord l'analyse"))
    return reports.analysis_report(m["name"], m["analysis"])


# ------------------------------------------------------------------ simulation

@router.get("/simulation/status")
def sim_status() -> dict[str, Any]:
    return fea.tools_status()


@router.get("/simulation/presets")
def sim_presets() -> list[dict[str, Any]]:
    return list_presets()


@router.post("/models/{mid}/simulate")
def simulate(mid: int, body: fea.SimParams) -> dict[str, Any]:
    m = registry.models.get(mid)
    path = service.abs_file(m["file_path"])
    if not fea.tools_status()["ready"]:
        raise HTTPException(409, tr("gmsh et/ou CalculiX indisponibles (voir Paramètres › Simulation)"))

    def run(ctx):
        try:
            r = fea.run_static(path, body, ctx.progress, cancelled=lambda: ctx.cancelled)
        except fea.SimCancelled:
            return None
        r["model_id"] = mid
        r["model_name"] = m["name"]
        (get_settings().simulation_dir / r["run_id"] / "result.json").write_text(json.dumps(r), encoding="utf-8")
        r.pop("field", None)
        return r

    return jobs.submit("simulation", tr("Simulation de {0}", m['name']), run).public()


@router.get("/simulation/runs")
def sim_runs(model_id: int | None = None) -> list[dict[str, Any]]:
    runs = fea.list_runs(100)
    return [r for r in runs if model_id is None or r.get("model_id") == model_id]


@router.get("/simulation/runs/{run_id}")
def sim_run(run_id: str) -> dict[str, Any]:
    r = fea.get_run(run_id)
    if not r:
        raise HTTPException(404, tr("Simulation introuvable"))
    return r


@router.post("/simulation/runs/{run_id}/report")
def sim_report(run_id: str) -> dict[str, Any]:
    r = fea.get_run(run_id)
    if not r:
        raise HTTPException(404, tr("Simulation introuvable"))
    return reports.simulation_report(r.get("model_name") or run_id, r)


# ------------------------------------------------------------------ reports

@router.get("/reports")
def list_reports() -> list[dict[str, Any]]:
    return reports.list_reports()


@router.post("/reports/{kind}")
def make_report(kind: str, days: int = 7) -> dict[str, Any]:
    if kind == "stock":
        return reports.stock_report()
    if kind == "activity":
        return reports.activity_report(days)
    raise HTTPException(404, tr("Rapport inconnu"))


@router.get("/reports/file/{name}")
def report_file(name: str) -> FileResponse:
    try:
        return FileResponse(reports.report_path(name), media_type="text/html")
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Rapport introuvable")) from e
