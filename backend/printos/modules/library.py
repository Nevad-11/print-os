"""3D library and photos: a record in the database and its files, added and removed together."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from ..core import files
from ..core.db import audit, now, transaction
from ..core.events import bus
from ..core.i18n import tr
from . import registry

FORMATS = {"stl", "obj", "3mf"}
MAX_MODEL = 1024 * 1024 * 1024  # 1 GiB
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_PHOTO, MAX_THUMBNAIL = 25 * 1024 * 1024, 2_000_000


def add_model(src: BinaryIO, filename: str, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    """Files are named by their content: two entries of the library with the same content share one file."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in FORMATS:
        raise ValueError(tr("Formats acceptés : STL, OBJ, 3MF"))
    received, digest, size = files.receive(src, MAX_MODEL)
    try:
        with transaction() as c:
            known = c.execute("SELECT id FROM models WHERE sha256 = ? ORDER BY id DESC LIMIT 1", (digest,)).fetchone()
            files.store().put(f"files/{content_path(digest, ext)}", received, same=True)
            m = record_model(c, digest, size, ext, filename, data)
    finally:
        received.unlink(missing_ok=True)
    audit(actor, "model.create", {"id": m["id"], "file": m["file_name"]})
    bus.emit("library.changed", {"model_id": m["id"]})       # a library open elsewhere shows it
    m["duplicate_of"] = known[0] if known else None
    return m


def content_path(digest: str, ext: str) -> str:
    return f"{digest[:2]}/{digest}.{ext}"


def record_model(c: Any, digest: str, size: int, ext: str, filename: str, data: dict[str, Any]) -> dict[str, Any]:
    """The entry of a file already kept under its content_path."""
    return registry.models.create({**data, "file_path": content_path(digest, ext), "sha256": digest, "file_size": size, "file_format": ext,
                                   "file_name": Path(filename).name}, conn=c)


def delete_model(mid: int, actor: str = "user") -> dict[str, Any]:
    with transaction() as c:
        m = registry.models.delete(mid, c)
        # the stored file goes only when no other entry has the same content
        if m.get("file_path") and not c.execute("SELECT 1 FROM models WHERE file_path = ? LIMIT 1", (m["file_path"],)).fetchone():
            files.store().delete(f"files/{m['file_path']}")
        if m.get("thumbnail_path"):
            files.store().delete(f"thumbnails/{m['thumbnail_path']}")
        files.store().delete(f"analysis/model-{mid}.json")
    audit(actor, "model.delete", {"id": mid, "name": m["name"]})
    bus.emit("library.changed", {"model_id": mid})
    return m


def set_thumbnail(mid: int, png: bytes) -> None:
    with transaction() as c:
        registry.models.get(mid, c)
        keep_thumbnail(c, mid, png)
    bus.emit("library.changed", {"model_id": mid})


def keep_thumbnail(c: Any, mid: int, png: bytes) -> None:
    if not png.startswith(b"\x89PNG") or len(png) > MAX_THUMBNAIL:
        raise ValueError(tr("Miniature PNG attendue (2 Mo max)"))
    rel = f"model-{mid}.png"
    files.store().put(f"thumbnails/{rel}", png)
    registry.models.update(mid, {"thumbnail_path": rel}, conn=c)


def add_photo(print_id: int, data: bytes, caption: str | None, ext: str = ".jpg", origin: str = "", at: float | None = None) -> dict[str, Any]:
    with transaction() as c:
        registry.prints.get(print_id, c)
        rel = f"{print_id}/{time.strftime('%Y%m%d%H%M%S')}-{origin and origin + '-'}{uuid.uuid4().hex[:6]}{ext}"
        files.store().put(f"photos/{rel}", data)
        return registry.photos.create({"print_id": print_id, "path": rel, "caption": caption, "created_at": at or now()}, conn=c)


def delete_photo(photo_id: int) -> None:
    with transaction() as c:
        files.store().delete(f"photos/{registry.photos.delete(photo_id, c)['path']}")


def delete_print(pid: int) -> None:
    with transaction() as c:
        photos = [r[0] for r in c.execute("SELECT path FROM print_photos WHERE print_id = ?", (pid,)).fetchall()]
        registry.prints.delete(pid, c)
        for path in photos:
            files.store().delete(f"photos/{path}")
    audit("user", "print.delete", {"id": pid})
