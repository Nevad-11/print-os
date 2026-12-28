"""Analysis, repair and simulation of models, and reports. (Their files: library.py.)"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..mesh import service
from ..mesh.repair import RepairOptions
from ..modules import registry, reports
from ..simulation import fea, runs
from ..simulation.presets import list_presets
from . import schemas as sc
from ..core.i18n import tr

router = APIRouter()


@router.post("/models/{mid}/analyze")
def analyze_model(mid: int, body: sc.AnalyzeIn) -> dict[str, Any]:
    return service.analyze_model_job(mid, body.min_wall_mm).public()


@router.post("/models/{mid}/repair")
def repair_model(mid: int, body: RepairOptions) -> dict[str, Any]:
    return service.repair_model_job(mid, body).public()


@router.get("/analysis/{key}/overlays")
def overlays(key: str) -> Any:
    try:
        return Response(service.overlays(key), media_type="application/json")
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Aucune analyse")) from e


@router.post("/models/{mid}/report")
def model_report(mid: int) -> dict[str, Any]:
    m = registry.models.get(mid)
    if not m.get("analysis"):
        raise HTTPException(409, tr("Lancez d'abord l'analyse"))
    return reports.analysis_report(m["name"], m["analysis"])


# ------------------------------------------------------------------ simulation

@router.get("/simulation/status")
def sim_status() -> dict[str, Any]:
    return runs.engine().status()


@router.get("/simulation/presets")
def sim_presets() -> list[dict[str, Any]]:
    return list_presets()


@router.post("/models/{mid}/simulate")
def simulate(mid: int, body: fea.SimParams) -> dict[str, Any]:
    try:
        return runs.engine().start(runs.of_model(mid), body)
    except runs.NotReady as e:
        raise HTTPException(409, str(e)) from e


@router.get("/simulation/runs")
def sim_runs(model_id: int | None = None) -> list[dict[str, Any]]:
    return runs.engine().list(100, model_id)


@router.get("/simulation/runs/{run_id}")
def sim_run(run_id: str) -> Response:
    raw = runs.engine().raw(run_id)
    if raw is None:
        raise HTTPException(404, tr("Simulation introuvable"))
    return Response(raw, media_type="application/json")


@router.delete("/simulation/runs/{run_id}")
def delete_sim_run(run_id: str) -> dict[str, bool]:
    if not runs.engine().delete(run_id):
        raise HTTPException(404, tr("Simulation introuvable"))
    return {"ok": True}


@router.post("/simulation/runs/{run_id}/report")
def sim_report(run_id: str) -> dict[str, Any]:
    r = runs.engine().get(run_id)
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
def report_file(name: str) -> Response:
    try:
        return reports.report_file(name)
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Rapport introuvable")) from e


@router.delete("/reports/file/{name}")
def delete_report(name: str) -> dict[str, bool]:
    try:
        reports.delete_report(name)
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Rapport introuvable")) from e
    return {"ok": True}
