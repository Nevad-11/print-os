"""3D library: models, their files and thumbnails. (Analysis, simulation and reports: studio.py.)"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from ..core import files
from ..core.db import connect
from ..core.i18n import tr
from ..modules import library, registry
from . import schemas as sc
from .download import attachment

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
    filename = file.filename or "model.stl"
    return library.add_model(file.file, filename, {
        "name": name or (file.filename or tr("Modèle")).rsplit(".", 1)[0], "category": category or None,
        "description": description or None, "source": source or None, "source_url": source_url or None,
        "tags": [t.strip() for t in tags.split(",") if t.strip()]})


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
    library.delete_model(mid)
    return {"deleted": mid}


@router.get("/models/{mid}/file")
def model_file(mid: int) -> Response:
    m = registry.models.get(mid)
    return files.store().response(f"files/{m['file_path']}", headers=attachment(m.get("file_name") or f"model.{m['file_format']}"))


@router.put("/models/{mid}/thumbnail")
async def put_thumbnail(mid: int, request: Request) -> dict[str, Any]:
    await run_in_threadpool(library.set_thumbnail, mid, await request.body())
    return {"ok": True}


@router.get("/models/{mid}/thumbnail")
def get_thumbnail(mid: int) -> Response:
    m = registry.models.get(mid)
    if not m.get("thumbnail_path"):
        raise HTTPException(404, tr("Pas de miniature"))
    return files.store().response(f"thumbnails/{m['thumbnail_path']}", "image/png", files.private(3600))
