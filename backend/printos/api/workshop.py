"""Printers, inventory (materials, consumables, profiles), prints and photos."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse

from ..core.config import get_settings
from ..core.db import audit, now
from ..core.secrets import secrets_store
from ..modules import autostart, costs, registry, services
from ..printers import catalog
from ..printers.adapters import AdapterError, sdcp_discover, secret_name
from ..printers.monitor import monitor
from . import schemas as sc
from ..core.i18n import tr

router = APIRouter()


# ------------------------------------------------------------------ printers

@router.get("/printers/catalog")
def printer_catalog() -> list[dict[str, Any]]:
    return [catalog.public(c) for c in catalog.CATALOG]


@router.get("/printers/drivers")
def printer_drivers() -> dict[str, Any]:
    """Every protocol PRINT OS can talk to (built in and plugins), with the fields to ask the user."""
    from ..printers import drivers
    return {"drivers": [d.public() for d in drivers.all_drivers()], "plugin_errors": drivers.plugin_errors(),
            "plugins_dir": str(drivers.plugins_dir())}


@router.get("/printers/discover")
def printers_discover(timeout: float = 3.0, scan: bool = False) -> dict[str, Any]:
    """Printers answering on the network (SDCP, Bambu Lab), USB/serial ports and, with scan=true,
    an HTTP probe of the local /24 network for Moonraker, OctoPrint and PrusaLink."""
    from ..printers.discovery import discover_all
    return discover_all(min(max(timeout, 1.0), 10.0), scan)


@router.get("/printers")
def list_printers() -> list[dict[str, Any]]:
    out = []
    for p in registry.printers.list(limit=1000):
        p["live"] = monitor.status(p["id"])
        p["has_api_key"] = secrets_store.masked(secret_name(p["id"]))["configured"]
        out.append(p)
    return out


@router.post("/printers", status_code=201)
def create_printer(body: sc.PrinterIn) -> dict[str, Any]:
    p = registry.printers.create(body.model_dump())
    audit("user", "printer.create", {"id": p["id"]})
    monitor.sync(p["id"])
    return p


@router.get("/printers/{pid}")
def get_printer(pid: int) -> dict[str, Any]:
    p = registry.printers.get(pid)
    p["live"] = monitor.status(pid)
    p["api_key"] = secrets_store.masked(secret_name(pid))
    p["catalog"] = catalog.public(catalog.get(p["catalog_id"])) if p.get("catalog_id") else None
    from ..printers import drivers
    d = drivers.get((p.get("connection") or {}).get("type") or "none")
    p["driver"] = d.public() if d else None
    p["compat_warning"] = d.version_check(p["detected"]) if d and d.version_check and p.get("detected") else None
    p["profiles"] = registry.profiles.list(where={"printer_id": pid})
    p["recent_prints"] = registry.prints.list(where={"printer_id": pid}, limit=20)
    return p


@router.patch("/printers/{pid}")
@autostart.serialized
def update_printer(pid: int, body: sc.PrinterPatch) -> dict[str, Any]:
    before = registry.printers.get(pid)
    fields = body.model_dump(exclude_unset=True)
    if any(fields[k] != before.get(k) for k in ("kind", "connection") if k in fields):
        if autostart.mode_of(pid) != "off":
            autostart.set_mode(pid, "off")
            from ..core.notify import notify
            notify(tr("Lancement automatique désactivé sur {0}", before["name"]),
                   tr("La connexion ou la technologie a changé. Réactivez-le dans Plan de l'atelier › Machines après vérification."),
                   "warning", "autostart", {"printer_id": pid})
    p = registry.printers.update(pid, fields)
    if p.get("connection") != before.get("connection"):
        monitor.sync(pid)          # reconnect only when needed: reopening a USB port resets most boards
    else:
        monitor.refresh_printer(p)
    return p


@router.delete("/printers/{pid}")
def delete_printer(pid: int) -> dict[str, Any]:
    import shutil
    from ..camera.timelapse import timelapses, tl_dir
    timelapses.stop_for_printer(pid)
    tl_ids = [t["id"] for t in registry.timelapses.list(where={"printer_id": pid}, limit=10000)]
    registry.printers.get(pid)
    autostart.forget(pid)      # its programmed start would keep the part locked
    p = registry.printers.delete(pid)
    for tid in tl_ids:
        shutil.rmtree(tl_dir(tid), ignore_errors=True)
    from ..camera.hub import hub
    from ..camera.watch import watch
    watch.stop(pid)
    hub.forget(pid)
    shutil.rmtree(get_settings().sub("watch") / str(pid), ignore_errors=True)
    secrets_store.delete(secret_name(pid))
    monitor.sync(pid)
    audit("user", "printer.delete", {"id": pid, "name": p["name"]})
    return {"deleted": pid}


@router.put("/printers/{pid}/api-key")
def set_printer_key(pid: int, body: sc.SecretIn) -> dict[str, Any]:
    registry.printers.get(pid)
    secrets_store.set(secret_name(pid), body.value)
    audit("user", "printer.api_key.set", {"id": pid})
    monitor.sync(pid)
    return secrets_store.masked(secret_name(pid))


@router.delete("/printers/{pid}/api-key")
def delete_printer_key(pid: int) -> dict[str, Any]:
    secrets_store.delete(secret_name(pid))
    monitor.sync(pid)
    return {"configured": False}


@router.get("/printers/{pid}/events")
def printer_events(pid: int, limit: int = 100) -> list[dict[str, Any]]:
    return registry.printer_events.list(where={"printer_id": pid}, limit=limit)


@router.post("/printers/{pid}/events", status_code=201)
def add_printer_event(pid: int, body: sc.PrinterEventIn) -> dict[str, Any]:
    registry.printers.get(pid)
    return registry.printer_events.create({"printer_id": pid, "ts": now(), **body.model_dump()})


@router.get("/printers/{pid}/raw")
def printer_raw(pid: int) -> dict[str, Any]:
    return monitor.raw(pid)


class BulkCommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: Literal["pause", "resume", "stop", "camera_on", "camera_off"]
    printer_ids: list[int] = Field(min_length=1, max_length=100)


@router.post("/printers/commands")
def printers_bulk_command(body: BulkCommandIn) -> dict[str, Any]:
    """Same command sent to several printers (e.g. pause everything). Each printer answers on its own:
    one refusal does not stop the others; only commands the printer currently announces are sent."""
    results = []
    for pid in dict.fromkeys(body.printer_ids):
        p = registry.printers.find(pid)
        if not p:
            results.append({"printer_id": pid, "ok": False, "error": tr("Imprimante introuvable")})
            continue
        try:
            monitor.command(pid, body.command)
            audit("user", "printer.command", {"id": pid, "command": body.command, "bulk": True})
            results.append({"printer_id": pid, "name": p["name"], "ok": True})
        except AdapterError as e:
            results.append({"printer_id": pid, "name": p["name"], "ok": False, "error": str(e)})
    return {"command": body.command, "results": results, "ok": sum(r["ok"] for r in results),
            "failed": sum(not r["ok"] for r in results)}


@router.post("/printers/{pid}/command/{name}")
def printer_command(pid: int, name: str) -> dict[str, Any]:
    try:
        r = monitor.command(pid, name)
    except AdapterError as e:
        raise HTTPException(409, str(e)) from e
    audit("user", "printer.command", {"id": pid, "command": name})
    return r


@router.get("/printers/{pid}/controls")
def printer_controls(pid: int) -> dict[str, Any]:
    """Machine commands this printer really offers now (read from the machine itself)."""
    registry.printers.get(pid)
    return monitor.controls(pid)


class ControlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["jog", "home", "motors_off", "set_temp", "set_fan", "set_light", "calibrate", "macro",
                    "save_config", "emergency_stop", "gcode"]
    args: dict[str, Any] = Field(default_factory=dict)


@router.post("/printers/{pid}/control")
def printer_control(pid: int, body: ControlIn) -> dict[str, Any]:
    """One machine command, checked against what the machine announced. Long commands (homing,
    calibrations, macros, saving the configuration) run as a background job."""
    from ..core.jobs import jobs
    from ..printers import control
    p = registry.printers.get(pid)
    desc = monitor.controls(pid)
    try:
        clean = control.check(desc, body.action, body.args)
    except AdapterError as e:
        raise HTTPException(409, str(e)) from e
    audit("user", "printer.control", {"id": pid, "action": body.action, "args": control.public_args(clean)})
    if body.action in control.LONG or (body.action == "gcode" and desc.get("protocol") == "moonraker"):
        def run(ctx):
            ctx.progress(0.1, tr("Commande envoyée à {0}…", p["name"]))
            return monitor.control(pid, body.action, body.args, desc)
        return {"ok": True, "job": jobs.submit("printer", tr("{0} : {1}", p["name"], body.action), run).public()}
    try:
        return monitor.control(pid, body.action, body.args, desc)
    except AdapterError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/printers/{pid}/reconnect")
def printer_reconnect(pid: int) -> dict[str, Any]:
    registry.printers.get(pid)
    monitor.sync(pid)
    return {"ok": True}


@router.get("/discovery/sdcp")
def discover_sdcp(timeout: float = 2.0) -> list[dict[str, Any]]:
    try:
        return sdcp_discover(min(max(timeout, 0.5), 10))
    except OSError as e:
        raise HTTPException(500, tr("Découverte réseau impossible : {0}", e)) from e


# ------------------------------------------------------------------ materials

@router.get("/materials")
def list_materials(kind: str | None = None) -> list[dict[str, Any]]:
    return registry.materials.list(where={"kind": kind} if kind else None, limit=5000)


@router.post("/materials", status_code=201)
def create_material(body: sc.MaterialIn) -> dict[str, Any]:
    m = registry.materials.create(body.model_dump())
    if m["quantity"]:
        registry.movements.create({"material_id": m["id"], "ts": now(), "delta": m["quantity"],
                                   "reason": tr("Stock initial"), "actor": "user"})
    services.check_material_low(m)
    return m


@router.get("/materials/{mid}")
def get_material(mid: int) -> dict[str, Any]:
    m = registry.materials.get(mid)
    m["movements"] = registry.movements.list(where={"material_id": mid}, limit=100)
    m["profiles"] = registry.profiles.list(where={"material_id": mid})
    m["prints"] = registry.prints.list(where={"material_id": mid}, limit=20)
    return m


@router.patch("/materials/{mid}")
def update_material(mid: int, body: sc.MaterialPatch) -> dict[str, Any]:
    data = body.model_dump(exclude_unset=True)
    if data.get("quantity", 0) is None:
        raise HTTPException(400, tr("Valeur obligatoire : {0}", "quantity"))
    if "quantity" in data:
        before = registry.materials.get(mid)
        delta = data.pop("quantity") - (before["quantity"] or 0)
        if delta:
            services.adjust_stock(mid, delta, tr("Correction d'inventaire"), actor="user")
    return registry.materials.update(mid, data) if data else registry.materials.get(mid)


@router.post("/materials/{mid}/stock")
def adjust_material(mid: int, body: sc.StockAdjust) -> dict[str, Any]:
    return services.adjust_stock(mid, body.delta, body.reason, actor="user")


@router.delete("/materials/{mid}")
def delete_material(mid: int) -> dict[str, Any]:
    m = registry.materials.delete(mid)
    audit("user", "material.delete", {"id": mid, "name": m["name"]})
    return {"deleted": mid}


# ------------------------------------------------------------------ consumables

@router.get("/consumables")
def list_consumables() -> list[dict[str, Any]]:
    return registry.consumables.list(limit=5000)


@router.post("/consumables", status_code=201)
def create_consumable(body: sc.ConsumableIn) -> dict[str, Any]:
    c = registry.consumables.create(body.model_dump())
    services.check_consumable_low(c)
    return c


@router.patch("/consumables/{cid}")
def update_consumable(cid: int, body: sc.ConsumablePatch) -> dict[str, Any]:
    c = registry.consumables.update(cid, body.model_dump(exclude_unset=True))
    services.check_consumable_low(c)
    return c


@router.delete("/consumables/{cid}")
def delete_consumable(cid: int) -> dict[str, Any]:
    registry.consumables.delete(cid)
    return {"deleted": cid}


# ------------------------------------------------------------------ profiles

@router.get("/profiles")
def list_profiles(printer_id: int | None = None, material_id: int | None = None) -> list[dict[str, Any]]:
    where: dict[str, Any] = {}
    if printer_id:
        where["printer_id"] = printer_id
    if material_id:
        where["material_id"] = material_id
    return registry.profiles.list(where=where or None, limit=2000)


@router.post("/profiles", status_code=201)
def create_profile(body: sc.ProfileIn) -> dict[str, Any]:
    return registry.profiles.create(body.model_dump())


@router.patch("/profiles/{pid}")
def update_profile(pid: int, body: sc.ProfilePatch) -> dict[str, Any]:
    return registry.profiles.update(pid, body.model_dump(exclude_unset=True))


@router.delete("/profiles/{pid}")
def delete_profile(pid: int) -> dict[str, Any]:
    registry.profiles.delete(pid)
    return {"deleted": pid}


# ------------------------------------------------------------------ prints

@router.get("/prints")
def list_prints(status: str | None = None, printer_id: int | None = None, material_id: int | None = None,
                model_id: int | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    where = {k: v for k, v in (("status", status), ("printer_id", printer_id), ("material_id", material_id),
                               ("model_id", model_id)) if v is not None}
    rows = registry.prints.list(where=where or None, limit=limit, offset=offset)
    clause = " AND ".join(f"{k} = ?" for k in where)
    total = registry.prints.count(clause, list(where.values()))
    ids = [r["id"] for r in rows]
    if ids:
        from ..core.db import connect
        with connect() as c:
            counts = dict(c.execute(f"SELECT print_id, COUNT(*) FROM print_photos WHERE print_id IN "
                                    f"({','.join('?' * len(ids))}) GROUP BY print_id", ids).fetchall())
        for r in rows:
            r["photo_count"] = counts.get(r["id"], 0)
    return {"items": rows, "total": total}


@router.post("/prints", status_code=201)
def create_print(body: sc.PrintIn) -> dict[str, Any]:
    return services.create_print(body.model_dump(exclude_unset=True) | {"name": body.name, "status": body.status})


@router.get("/prints/{pid}")
def get_print(pid: int) -> dict[str, Any]:
    p = registry.prints.get(pid)
    p["photos"] = registry.photos.list(where={"print_id": pid}, order="id ASC")
    return p


@router.patch("/prints/{pid}")
def update_print(pid: int, body: sc.PrintPatch) -> dict[str, Any]:
    return services.update_print(pid, body.model_dump(exclude_unset=True))


@router.delete("/prints/{pid}")
def delete_print(pid: int) -> dict[str, Any]:
    photos = registry.photos.list(where={"print_id": pid})
    registry.prints.delete(pid)
    for ph in photos:
        (get_settings().photos_dir / ph["path"]).unlink(missing_ok=True)
    audit("user", "print.delete", {"id": pid})
    return {"deleted": pid}


@router.post("/prints/{pid}/cost")
def compute_print_cost(pid: int, body: costs.CostInput) -> dict[str, Any]:
    p = registry.prints.get(pid)
    data = body.model_copy(update={"printer_id": body.printer_id or p.get("printer_id"),
                                   "material_id": body.material_id or p.get("material_id")})
    if data.material_quantity is None and p.get("material_used"):
        data.material_quantity = p["material_used"]
    if data.print_hours is None and p.get("duration_s"):
        data.print_hours = p["duration_s"] / 3600
    result = costs.compute(data)
    registry.prints.update(pid, {"cost": result})
    return result


IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


@router.post("/prints/{pid}/photos", status_code=201)
async def upload_photo(pid: int, file: UploadFile = File(...), caption: str = Form("")) -> dict[str, Any]:
    registry.prints.get(pid)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMG_EXT:
        raise HTTPException(400, tr("Formats acceptés : JPG, PNG, WEBP, GIF"))
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(400, tr("Photo trop volumineuse (25 Mo max)"))
    rel = f"{pid}/{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}{ext}"
    dest = get_settings().photos_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return registry.photos.create({"print_id": pid, "path": rel, "caption": caption or None, "created_at": now()})


@router.get("/photos/{phid}")
def get_photo(phid: int) -> FileResponse:
    ph = registry.photos.get(phid)
    return FileResponse(get_settings().photos_dir / ph["path"])


@router.delete("/photos/{phid}")
def delete_photo(phid: int) -> dict[str, Any]:
    ph = registry.photos.delete(phid)
    (get_settings().photos_dir / ph["path"]).unlink(missing_ok=True)
    return {"deleted": phid}


# ------------------------------------------------------------------ costs

@router.post("/costs/calculate")
def calculate(body: costs.CostInput) -> dict[str, Any]:
    return costs.compute(body)
