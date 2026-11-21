"""Send sliced files to printers, manage printer storage, start prints."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from ..core.config import get_settings
from ..core.db import audit
from ..core.jobs import jobs
from ..modules import registry, services
from ..printers.adapters import AdapterError
from ..printers.files import safe_name
from ..printers.monitor import monitor

router = APIRouter()
MAX_SEND = 4 * 1024 ** 3


def _ops(pid: int):
    registry.printers.get(pid)
    try:
        return monitor.file_ops(pid)
    except AdapterError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/printers/{pid}/files/capabilities")
def capabilities(pid: int) -> dict[str, Any]:
    registry.printers.get(pid)
    try:
        return {"available": True, **monitor.file_ops(pid).capabilities()}
    except AdapterError as e:
        return {"available": False, "reason": str(e), "upload": False, "list": False, "delete": False,
                "start": False, "formats": [], "locations": []}


@router.get("/printers/{pid}/files")
def list_files(pid: int, location: str = "local") -> list[dict[str, Any]]:
    ops = _ops(pid)
    if not ops.can_list:
        raise HTTPException(409, "L'imprimante n'annonce pas l'accès à ses fichiers")
    try:
        return ops.list(location)
    except AdapterError as e:
        raise HTTPException(502, str(e)) from e


class DeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=200)


@router.post("/printers/{pid}/files/delete")
def delete_files(pid: int, body: DeleteIn) -> dict[str, Any]:
    ops = _ops(pid)
    if not ops.can_delete:
        raise HTTPException(409, "Suppression non disponible sur cette imprimante")
    try:
        r = ops.delete(body.paths)
    except AdapterError as e:
        raise HTTPException(502, str(e)) from e
    audit("user", "printer.files.delete", {"printer_id": pid, "paths": body.paths, "failed": r["failed"]})
    return r


def _planned(pid: int, filename: str, name: str | None, model_id: int | None, material_id: int | None,
             material_used: float | None) -> dict[str, Any]:
    data: dict[str, Any] = {"name": name or PurePosixPath(filename).name, "status": "planned", "printer_id": pid,
                            "params": {"sent_file": PurePosixPath(filename).name}, "source": "send"}
    if model_id:
        registry.models.get(model_id)
        data["model_id"] = model_id
    if material_id:
        registry.materials.get(material_id)
        data["material_id"] = material_id
    if material_used is not None:
        data["material_used"] = material_used
    return services.create_print(data, actor="user")


@router.post("/printers/{pid}/files", status_code=202)
def send_file(pid: int, file: UploadFile = File(...), start: bool = Form(False), name: str = Form(""),
              model_id: int | None = Form(None), material_id: int | None = Form(None),
              material_used: float | None = Form(None)) -> dict[str, Any]:
    """Receive the sliced file, then push it to the printer in a background job (optionally start it)."""
    ops = _ops(pid)
    if not ops.can_upload:
        raise HTTPException(409, "L'imprimante n'accepte pas l'envoi de fichiers (capacité non annoncée)")
    if start and not ops.can_start:
        raise HTTPException(409, "L'imprimante n'accepte pas le lancement à distance")
    try:
        target = safe_name(file.filename or "fichier")
    except AdapterError as e:
        raise HTTPException(400, str(e)) from e
    ext = target.rsplit(".", 1)[-1].lower() if "." in target else ""
    if ops.formats and ext not in ops.formats:
        raise HTTPException(400, f"Format .{ext or '?'} non accepté par cette imprimante "
                                 f"(attendu : {', '.join('.' + f for f in ops.formats)}). Tranchez d'abord le modèle.")
    tmp_dir = get_settings().sub("uploads") / uuid.uuid4().hex
    tmp_dir.mkdir(parents=True)
    tmp = tmp_dir / target
    size = 0
    with open(tmp, "wb") as out:
        for chunk in iter(lambda: file.file.read(1 << 20), b""):
            size += len(chunk)
            if size > MAX_SEND:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise HTTPException(400, "Fichier trop volumineux (4 Go max)")
            out.write(chunk)
    planned = _planned(pid, target, name or None, model_id, material_id, material_used) if start else None
    printer = registry.printers.get(pid)
    audit("user", "printer.files.send", {"printer_id": pid, "file": target, "size": size, "start": start})

    def run(ctx: Any) -> dict[str, Any]:
        try:
            ops2 = monitor.file_ops(pid)   # fresh status at execution time
            result = ops2.upload(tmp, target, ctx.progress, lambda: ctx.cancelled)
            if start:
                ctx.progress(1.0, "Lancement de l'impression…")
                started = ops2.start(result["path"])
                result["started"] = started
                result["print_id"] = planned["id"] if planned else None
            return result
        except Exception:
            if planned:
                registry.prints.delete(planned["id"])
            raise
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    label = f"Envoi de {target} vers {printer['name']}" + (" et lancement" if start else "")
    return jobs.submit("send", label, run).public() | {"print_id": planned["id"] if planned else None}


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=500)
    name: str | None = None
    model_id: int | None = None
    material_id: int | None = None
    material_used: float | None = Field(default=None, ge=0)


@router.post("/printers/{pid}/print")
def start_print(pid: int, body: StartIn) -> dict[str, Any]:
    ops = _ops(pid)
    if not ops.can_start:
        raise HTTPException(409, "L'imprimante n'accepte pas le lancement à distance")
    planned = _planned(pid, body.path, body.name, body.model_id, body.material_id, body.material_used)
    try:
        r = ops.start(body.path)
    except AdapterError as e:
        registry.prints.delete(planned["id"])
        raise HTTPException(409, str(e)) from e
    audit("user", "printer.print.start", {"printer_id": pid, "path": body.path})
    return r | {"print_id": planned["id"]}


def cleanup_uploads() -> None:
    """Remove temporary files left by an interrupted send (called at startup)."""
    d: Path = get_settings().sub("uploads")
    for child in d.iterdir():
        shutil.rmtree(child, ignore_errors=True)
