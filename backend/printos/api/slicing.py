"""Slicing routes: engines, presets, printer / material links, slicing jobs, results, sending."""
from __future__ import annotations

import json
import struct
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .download import attachment
from ..core.db import audit
from ..core.i18n import tr
from ..modules import printqueue, registry
from ..printers.adapters import AdapterError
from ..printers.files import safe_name
from ..slicing.base import SlicerError
from ..slicing.manager import manager

router = APIRouter()

PresetType = Literal["machine", "process", "filament"]


def _engine_errors(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except SlicerError as e:
        raise HTTPException(409, str(e) + (f" — {e.details}" if e.details else "")) from e


# ------------------------------------------------------------------ engines and settings
@router.get("/slicing/engines")
def engines(refresh: bool = False) -> list[dict[str, Any]]:
    return manager.engines(refresh=refresh)


@router.get("/slicing/settings")
def get_settings_() -> dict[str, Any]:
    return manager.settings()


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orca_path: str | None = None
    orca_profiles_dir: str | None = None
    timeout_min: float | None = Field(default=None, ge=1, le=600)


@router.put("/slicing/settings")
def put_settings(body: SettingsIn) -> dict[str, Any]:
    return manager.save_settings(body.model_dump(exclude_unset=True))


@router.post("/slicing/refresh")
def refresh() -> list[dict[str, Any]]:
    return manager.refresh()


# ------------------------------------------------------------------ system presets, keys, suggestions
@router.get("/slicing/{engine}/catalog")
def catalog(engine: str, type: PresetType | None = None, q: str | None = None, vendor: str | None = None,
            limit: int = 300) -> dict[str, Any]:
    return _engine_errors(manager.profiles(engine).catalog, type, q, vendor, limit)


@router.get("/slicing/{engine}/keys")
def keys(engine: str, type: PresetType) -> dict[str, Any]:
    from ..slicing import base
    eng = base.get(engine)
    return {"type": type, "keys": [k for k in eng.setting_keys(type) if k not in eng.blocked_keys()],
            "blocked": sorted(eng.blocked_keys())}


@router.get("/slicing/{engine}/settings-catalog")
def settings_catalog(engine: str) -> dict[str, Any]:
    """Settings shown as fields in the Slicing page, by category (only those the engine knows)."""
    from ..slicing import base, settings_catalog as sc
    if engine != "orca":
        return {"categories": [], "keys": []}
    eng = base.get(engine)
    return sc.catalog(eng)


@router.get("/slicing/{engine}/suggest")
def suggest(engine: str, printer_id: int | None = None, material_id: int | None = None,
            machine: str | None = None) -> dict[str, Any]:
    return _engine_errors(manager.suggest, engine, printer_id, material_id, machine)


class CompatibleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    machine: str = Field(min_length=1, max_length=300)
    filament: str | None = Field(default=None, max_length=300)


@router.post("/slicing/{engine}/compatible-process")
def compatible_process(engine: str, body: CompatibleIn) -> dict[str, Any]:
    return _engine_errors(manager.find_compatible_process, engine, body.machine, body.filament)


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    presets: dict[PresetType, str | None] = Field(default_factory=dict)
    overrides: dict[PresetType, dict[str, Any]] = Field(default_factory=dict)
    printer_id: int | None = None
    material_id: int | None = None
    material_temps: bool = False


@router.post("/slicing/{engine}/resolve")
def resolve(engine: str, body: ResolveIn) -> dict[str, Any]:
    return _engine_errors(manager.resolve, engine, {k: v for k, v in body.presets.items() if v}, body.overrides,
                          body.printer_id, body.material_id, body.material_temps)


# ------------------------------------------------------------------ materials <-> filament presets
class FromPresetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    presets: dict[PresetType, str | None]
    printer_id: int | None = None
    name: str | None = Field(default=None, max_length=120)


@router.post("/slicing/{engine}/materials/from-preset", status_code=201)
def material_from_preset(engine: str, body: FromPresetIn) -> dict[str, Any]:
    """Creates a PRINT OS material (stock 0) from the filament preset, and links them: the material
    record then becomes the place where stock, price and colour are managed."""
    from ..core.db import audit
    from ..modules import registry
    from ..slicing import profiles as pm
    presets = {k: v for k, v in body.presets.items() if v}
    r = _engine_errors(manager.resolve, engine, presets, None, body.printer_id, None)
    ref = r["presets"]["filament"]
    preset_name = pm.describe_ref(engine, ref).get("name") or ref
    data = {"kind": "filament", "name": (body.name or preset_name.split("@", 1)[0].strip() or preset_name)[:120],
            "quantity": 0, **r["filament_as_material"]}
    m = registry.materials.create(data)
    manager.set_links(engine, "material", m["id"], {"filament": ref})
    audit("user", "material.from_preset", {"id": m["id"], "preset": ref})
    return m


class FillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    presets: dict[PresetType, str | None]
    printer_id: int | None = None


@router.post("/slicing/{engine}/materials/{mid}/fill")
def material_fill(engine: str, mid: int, body: FillIn) -> dict[str, Any]:
    """Fills the EMPTY fields of a material record from its filament preset. A field that already has
    a value is never changed."""
    from ..core.db import audit
    from ..modules import registry
    from ..slicing import profiles as pm
    m = registry.materials.get(mid)
    r = _engine_errors(manager.resolve, engine, {k: v for k, v in body.presets.items() if v}, None, body.printer_id, mid)
    patch = pm.fill_patch(m, (r.get("material_sync") or {}).get("fill") or [])
    if patch:
        m = registry.materials.update(mid, patch)
        audit("user", "material.fill_from_preset", {"id": mid, "fields": sorted(patch)})
    return {"material": m, "filled": sorted(patch)}


# ------------------------------------------------------------------ PRINT OS presets
class PresetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: PresetType
    name: str = Field(min_length=1, max_length=120)
    inherits: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class PresetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    inherits: str | None = None
    overrides: dict[str, Any] | None = None
    notes: str | None = None


@router.get("/slicing/{engine}/presets")
def list_presets(engine: str, type: PresetType | None = None) -> list[dict[str, Any]]:
    return manager.profiles(engine).list(type)


@router.post("/slicing/{engine}/presets", status_code=201)
def create_preset(engine: str, body: PresetIn) -> dict[str, Any]:
    return _engine_errors(manager.profiles(engine).create, body.model_dump())


@router.get("/slicing/{engine}/presets/{pid}")
def get_preset(engine: str, pid: int) -> dict[str, Any]:
    return manager.profiles(engine).get(pid)


@router.patch("/slicing/{engine}/presets/{pid}")
def patch_preset(engine: str, pid: int, body: PresetPatch) -> dict[str, Any]:
    return _engine_errors(manager.profiles(engine).update, pid, body.model_dump(exclude_unset=True))


@router.delete("/slicing/{engine}/presets/{pid}")
def delete_preset(engine: str, pid: int) -> dict[str, Any]:
    return manager.profiles(engine).delete(pid)


@router.get("/slicing/{engine}/presets/{pid}/export")
def export_preset(engine: str, pid: int) -> Response:
    pm = manager.profiles(engine)
    data = pm.export(pid)
    name = safe_name(f"{data['name']}.json")
    audit("user", "slicing.preset.export", {"id": pid})
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers=attachment(name))


@router.post("/slicing/{engine}/presets/import")
def import_presets(engine: str, file: UploadFile = File(...)) -> dict[str, Any]:
    content = file.file.read(50 * 1024 * 1024 + 1)
    return manager.profiles(engine).import_bytes(file.filename or "preset.json", content)


@router.get("/slicing/{engine}/local-presets")
def local_presets(engine: str) -> list[dict[str, Any]]:
    return manager.profiles(engine).local_candidates()


class ImportLocalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=500)


@router.post("/slicing/{engine}/local-presets/import")
def import_local(engine: str, body: ImportLocalIn) -> dict[str, Any]:
    return manager.profiles(engine).import_local(body.paths)


# ------------------------------------------------------------------ links
class LinksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    presets: dict[PresetType, str | None]


@router.get("/slicing/{engine}/links/{entity}/{entity_id}")
def get_links(engine: str, entity: Literal["printer", "material", "profile"], entity_id: int) -> dict[str, Any]:
    return manager.links(engine, entity, entity_id)


@router.put("/slicing/{engine}/links/{entity}/{entity_id}")
def put_links(engine: str, entity: Literal["printer", "material", "profile"], entity_id: int, body: LinksIn) -> dict[str, Any]:
    return _engine_errors(manager.set_links, engine, entity, entity_id, dict(body.presets))


# ------------------------------------------------------------------ jobs
class ModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: int
    copies: int = Field(default=1, ge=1, le=50)


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine: str = "orca"
    name: str | None = Field(default=None, max_length=120)
    models: list[ModelIn] = Field(min_length=1, max_length=20)
    printer_id: int | None = None
    material_id: int | None = None
    presets: dict[PresetType, str | None] = Field(default_factory=dict)
    overrides: dict[PresetType, dict[str, Any]] = Field(default_factory=dict)
    options: dict[str, bool] = Field(default_factory=dict)
    start: bool = False


class JobPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    models: list[ModelIn] | None = Field(default=None, min_length=1, max_length=20)
    printer_id: int | None = None
    material_id: int | None = None
    presets: dict[PresetType, str | None] | None = None
    overrides: dict[PresetType, dict[str, Any]] | None = None
    options: dict[str, bool] | None = None


@router.get("/slicing/jobs")
def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    return manager.jobs.list(max(1, min(limit, 500)))


@router.post("/slicing/jobs", status_code=201)
def create_job(body: JobIn) -> dict[str, Any]:
    data = body.model_dump()
    start = data.pop("start")
    job = _engine_errors(manager.jobs.create, data)
    return _engine_errors(manager.jobs.start, job["id"]) if start else job


@router.get("/slicing/jobs/{jid}")
def get_job(jid: int) -> dict[str, Any]:
    return manager.jobs.get(jid)


@router.patch("/slicing/jobs/{jid}")
def patch_job(jid: int, body: JobPatch) -> dict[str, Any]:
    return _engine_errors(manager.jobs.update, jid, body.model_dump(exclude_unset=True))


@router.delete("/slicing/jobs/{jid}")
def delete_job(jid: int) -> dict[str, Any]:
    return manager.jobs.delete(jid)


@router.post("/slicing/jobs/{jid}/start")
def start_job(jid: int) -> dict[str, Any]:
    return _engine_errors(manager.jobs.start, jid)


@router.post("/slicing/jobs/{jid}/cancel")
def cancel_job(jid: int) -> dict[str, Any]:
    return manager.jobs.cancel(jid)


@router.get("/slicing/jobs/{jid}/files/{name}")
def job_file(jid: int, name: str) -> FileResponse:
    path = manager.jobs.output_path(jid, name)
    media = {"json": "application/json", "gcode": "text/x-gcode", "3mf": "model/3mf", "txt": "text/plain"}
    return FileResponse(path, media_type=media.get(path.suffix.lstrip("."), "application/octet-stream"),
                        headers=attachment(_download_name(jid, name)))


def _download_name(jid: int, name: str) -> str:
    from ..slicing.jobs import download_name
    return download_name(manager.jobs.get(jid), name)


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    printer_id: int
    plate: int | None = None
    start: bool = False


@router.post("/slicing/jobs/{jid}/send", status_code=202)
def send_job(jid: int, body: SendIn) -> dict[str, Any]:
    """Send a sliced plate to a printer with the existing transfer job (upload, optional start)."""
    from .printfiles import _ops, _planned, submit_transfer
    job = manager.jobs.get(jid)
    plate = manager.jobs.plate(jid, body.plate)
    ops = _ops(body.printer_id)
    if not ops.can_upload:
        raise HTTPException(409, tr("L'imprimante n'accepte pas l'envoi de fichiers (capacité non annoncée)"))
    if body.start and not ops.can_start:
        raise HTTPException(409, tr("L'imprimante n'accepte pas le lancement à distance"))
    if ops.formats and "gcode" not in ops.formats:
        raise HTTPException(409, tr("Cette imprimante n'accepte pas le G-code (attendu : {0})",
                                    ", ".join("." + f for f in ops.formats)))
    src = manager.jobs.output_path(jid, plate["gcode"])
    try:
        target = safe_name(_download_name(jid, plate["gcode"]))
    except AdapterError as e:
        raise HTTPException(400, str(e)) from e
    weight = (plate.get("summary") or {}).get("weight_g")
    first_model = (job.get("models") or [{}])[0].get("model_id")
    planned = _planned(body.printer_id, target, job["name"], first_model, job.get("material_id"),
                       round(weight, 2) if weight else None, {"slice_job_id": jid}, source="slicing") if body.start else None
    printer = registry.printers.get(body.printer_id)
    audit("user", "slicing.job.send", {"id": jid, "printer_id": body.printer_id, "file": target, "start": body.start})
    label = tr("Envoi de {0} vers {1}", target, printer["name"]) + (tr(" et lancement") if body.start else "")
    t = submit_transfer(body.printer_id, src, target, start=body.start, planned=planned, label=label)
    return t.public() | {"print_id": planned["id"] if planned else None}


class QueueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: int | None = None
    plate: int | None = None
    quantity: int = Field(default=1, ge=1, le=1000)


@router.post("/slicing/jobs/{jid}/queue")
def queue_job(jid: int, body: QueueIn) -> dict[str, Any]:
    """Attach the G-code to a queue item (new or existing); its duration is read from the file."""
    job = manager.jobs.get(jid)
    plate = manager.jobs.plate(jid, body.plate)
    src = manager.jobs.output_path(jid, plate["gcode"])
    item_id = body.item_id
    if item_id is None:
        weight = (plate.get("summary") or {}).get("weight_g")
        data: dict[str, Any] = {"name": job["name"], "quantity": body.quantity,
                                "model_id": (job.get("models") or [{}])[0].get("model_id"),
                                "material_id": job.get("material_id"),
                                "material_estimate": round(weight, 2) if weight else None}
        if job.get("printer_id"):
            data["printer_id"] = job["printer_id"]
        else:
            data["kind"] = "fdm"
        item_id = printqueue.create(data)["id"]
    with open(src, "rb") as f:
        item = printqueue.attach_file(item_id, _download_name(jid, plate["gcode"]), f)
    audit("user", "slicing.job.queue", {"id": jid, "queue_item_id": item_id})
    return item


@router.get("/slicing/jobs/{jid}/plates/{index}/statistics")
def plate_statistics(jid: int, index: int) -> Any:
    plate = manager.jobs.plate(jid, index)
    if not plate.get("statistics"):
        raise HTTPException(404, tr("Pas de statistiques pour ce plateau"))
    return json.loads(manager.jobs.output_path(jid, plate["statistics"]).read_text(encoding="utf-8"))


@router.get("/slicing/jobs/{jid}/plates/{index}/preview")
def plate_preview(jid: int, index: int) -> FileResponse:
    """Extrusion moves of a plate by layer and feature (binary, see slicing/preview.py); built once, then kept."""
    from ..slicing import preview
    from ..slicing.jobs import job_dir
    plate = manager.jobs.plate(jid, index)
    gcode = manager.jobs.output_path(jid, plate["gcode"])
    out = job_dir(jid) / "out" / f"preview_plate_{plate['index']}.bin"
    stale = not out.exists() or out.stat().st_mtime < gcode.stat().st_mtime
    if not stale:
        try:   # built by an older version of the reader: built again
            stale = preview.read_header(out).get("version") != preview.FORMAT_VERSION
        except (OSError, ValueError, struct.error):
            stale = True
    if stale:
        settings = None
        job = manager.jobs.get(jid)
        if (job.get("outputs") or {}).get("settings"):
            try:
                settings = json.loads(manager.jobs.output_path(jid, job["outputs"]["settings"]).read_text(encoding="utf-8"))
            except (ValueError, OSError):
                settings = None
        preview.build(gcode, out, preview.bed_from_settings(settings))
    return FileResponse(out, media_type="application/octet-stream")

