"""Send sliced files to printers, manage printer storage, start prints."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import httpx
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from ..core.config import get_settings
from ..core.db import audit
from ..core.jobs import jobs
from ..modules import autostart, registry, services
from ..printers.adapters import AdapterError
from ..printers.files import safe_name
from ..printers.monitor import monitor
from ..core.i18n import tr

router = APIRouter()
MAX_SEND = 4 * 1024 ** 3
# what a file operation can raise: refusal, or printer unreachable (network / serial failure)
OPS_ERRORS = (AdapterError, httpx.HTTPError, OSError)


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
        raise HTTPException(409, tr("L'imprimante n'annonce pas l'accès à ses fichiers"))
    try:
        return ops.list(location)
    except OPS_ERRORS as e:
        raise HTTPException(502, str(e)) from e


class DeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=200)


@router.post("/printers/{pid}/files/delete")
def delete_files(pid: int, body: DeleteIn) -> dict[str, Any]:
    ops = _ops(pid)
    if not ops.can_delete:
        raise HTTPException(409, tr("Suppression non disponible sur cette imprimante"))
    try:
        r = ops.delete(body.paths)
    except OPS_ERRORS as e:
        raise HTTPException(502, str(e)) from e
    audit("user", "printer.files.delete", {"printer_id": pid, "paths": body.paths, "failed": r["failed"]})
    return r


def _planned(pid: int, filename: str | None, name: str | None, model_id: int | None, material_id: int | None,
             material_used: float | None, extra_params: dict[str, Any] | None = None,
             source: str = "send") -> dict[str, Any]:
    params: dict[str, Any] = {"sent_file": PurePosixPath(filename).name} if filename else {}
    data: dict[str, Any] = {"name": name or PurePosixPath(filename or "impression").name, "status": "planned",
                            "printer_id": pid, "params": params | (extra_params or {}), "source": source}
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
        raise HTTPException(409, tr("L'imprimante n'accepte pas l'envoi de fichiers (capacité non annoncée)"))
    if start and not ops.can_start:
        raise HTTPException(409, tr("L'imprimante n'accepte pas le lancement à distance"))
    try:
        target = safe_name(file.filename or "fichier")
    except AdapterError as e:
        raise HTTPException(400, str(e)) from e
    ext = target.rsplit(".", 1)[-1].lower() if "." in target else ""
    if ops.formats and ext not in ops.formats:
        raise HTTPException(400, tr("Format .{0} non accepté par cette imprimante (attendu : {1}). Tranchez d'abord le modèle.", ext or '?', ', '.join('.' + f for f in ops.formats)))
    tmp_dir = get_settings().sub("uploads") / uuid.uuid4().hex
    tmp_dir.mkdir(parents=True)
    tmp = tmp_dir / target
    size = 0
    with open(tmp, "wb") as out:
        for chunk in iter(lambda: file.file.read(1 << 20), b""):
            size += len(chunk)
            if size > MAX_SEND:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise HTTPException(400, tr("Fichier trop volumineux (4 Go max)"))
            out.write(chunk)
    planned = _planned(pid, target, name or None, model_id, material_id, material_used) if start else None
    printer = registry.printers.get(pid)
    audit("user", "printer.files.send", {"printer_id": pid, "file": target, "size": size, "start": start})

    label = tr("Envoi de {0} vers {1}", target, printer['name']) + (tr(" et lancement") if start else "")
    job = submit_transfer(pid, tmp, target, start=start, planned=planned, label=label,
                          cleanup=lambda: shutil.rmtree(tmp_dir, ignore_errors=True))
    return job.public() | {"print_id": planned["id"] if planned else None}


def _start_authorized(ops, path: str, entry: dict, print_id: int, ctx):
    # checked under the lock, started outside it: a slow printer must not freeze the queue and the plan.
    # The item is "launching" meanwhile, so neither it nor its file can be edited.
    autostart.serialized(autostart.validate_transfer)(entry, print_id)
    if ctx.cancelled:
        raise ValueError(tr("Lancement annulé"))
    return ops.start(path)


@autostart.serialized
def submit_transfer(pid: int, src: Path, target: str, *, start: bool, planned: dict[str, Any] | None, label: str,
                    cleanup: Callable[[], None] | None = None,
                    on_success: Callable[[dict[str, Any]], None] | None = None,
                    authorization: dict | None = None,
                    on_error: Callable[[Exception], None] | None = None):
    """Background job: upload `src` to the printer as `target`, then optionally start it.
    On failure the 'planned' print record is removed (nothing was started)."""
    def undo(e: Exception) -> None:
        cur = registry.prints.find(planned["id"]) if planned else None
        if cur and cur["status"] == "planned":
            registry.prints.delete(cur["id"])
        if on_error:
            on_error(e)

    def cancelled() -> None:   # cancelled while waiting for its turn: run() is never called
        try:
            undo(ValueError(tr("Lancement annulé")))
        finally:
            if cleanup:
                cleanup()

    def run(ctx: Any) -> dict[str, Any]:
        try:
            ops2 = monitor.file_ops(pid)   # fresh status at execution time
            result = ops2.upload(src, target, ctx.progress, lambda: ctx.cancelled)
            if start:
                ctx.progress(1.0, tr("Lancement de l'impression…"))
                if authorization and planned:
                    started = _start_authorized(ops2, result["path"], authorization, planned["id"], ctx)
                elif ctx.cancelled:
                    raise ValueError(tr("Lancement annulé"))
                else:
                    started = ops2.start(result["path"])
                result["started"] = started
                result["print_id"] = planned["id"] if planned else None
            if on_success:
                on_success(result)
            return result
        except Exception as e:
            undo(e)
            raise
        finally:
            if cleanup:
                cleanup()

    return jobs.submit("send", label, run, on_cancelled=cancelled)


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
        raise HTTPException(409, tr("L'imprimante n'accepte pas le lancement à distance"))
    planned = _planned(pid, body.path, body.name, body.model_id, body.material_id, body.material_used)
    try:
        r = ops.start(body.path)
    except OPS_ERRORS as e:
        registry.prints.delete(planned["id"])
        raise HTTPException(409, str(e)) from e
    audit("user", "printer.print.start", {"printer_id": pid, "path": body.path})
    return r | {"print_id": planned["id"]}


def cleanup_uploads() -> None:
    """Remove temporary files left by an interrupted send (called at startup)."""
    d: Path = get_settings().sub("uploads")
    for child in d.iterdir():
        shutil.rmtree(child, ignore_errors=True)
