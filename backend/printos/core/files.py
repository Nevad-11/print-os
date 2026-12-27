"""Files that belong to records: 3D models, their thumbnails, photos of prints.

The desktop keeps them in folders next to its database. PRINT OS Cloud installs a store of its own (`set_store`),
which keeps workspaces apart and counts what each one uses. Keys are chosen by the engine, never by a person:
"files/<hash>.stl", "thumbnails/…", "photos/…".

What runs a program on a file (analysis, slicing, simulation) needs a real path and works on the folders directly.
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import BinaryIO, Protocol

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response

from .config import get_settings
from .i18n import tr

log = logging.getLogger("printos.files")


class Store(Protocol):
    def incoming(self) -> Path: ...                                         # folder of the uploads being received
    def put(self, key: str, data: Path | bytes, same: bool = False) -> None: ...
    def delete(self, key: str) -> None: ...
    def response(self, key: str, media_type: str | None = None, headers: dict[str, str] | None = None) -> Response: ...


class Folders:
    """Keys are paths below one folder."""

    def __init__(self, root: Path, incoming: Path) -> None:
        self.root, self._incoming = root, incoming

    def path(self, key: str) -> Path:
        base = self.root.resolve()
        p = (base / key).resolve()
        if base not in p.parents:
            raise FileNotFoundError(key)
        return p

    def incoming(self) -> Path:
        self._incoming.mkdir(parents=True, exist_ok=True)
        return self._incoming

    def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    def put(self, key: str, data: Path | bytes, same: bool = False) -> None:
        """A path is moved, not copied. `same`: the key is a hash of the content, so a file already there is this one."""
        dest = self.path(key)
        if same and dest.is_file():
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            fd, name = tempfile.mkstemp(prefix=".upload-", dir=self.incoming())
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            data = Path(name)
        try:
            os.replace(data, dest)         # a reader sees the old file or the new one, never half of one
        except OSError:
            data.unlink(missing_ok=True)
            raise

    def delete(self, key: str) -> None:
        try:
            self.path(key).unlink(missing_ok=True)
        except OSError as e:               # Windows: still open in another program. The record goes all the same.
            log.warning("file left behind, %s: %s", key, e)

    def open(self, key: str) -> BinaryIO:
        return open(self.path(key), "rb")

    def response(self, key: str, media_type: str | None = None, headers: dict[str, str] | None = None) -> Response:
        p = self.path(key)
        if not p.is_file():
            raise HTTPException(404, tr("Fichier introuvable"))
        return FileResponse(p, media_type=media_type, headers=headers)


_store: Store | None = None


def set_store(s: Store | None) -> None:
    global _store
    _store = s


def store() -> Store:
    s = get_settings()
    return _store or Folders(s.data_dir, s.files_dir)


def receive(src: BinaryIO, limit: int) -> tuple[Path, str, int]:
    """An upload, copied to a temporary file of its own: (path, SHA-256, size). The caller moves or removes it."""
    folder = store().incoming()
    for old in folder.glob(".upload-*"):                     # cut short by a crash
        try:
            if old.stat().st_mtime < time.time() - 86400:
                old.unlink()
        except OSError:
            pass
    fd, name = tempfile.mkstemp(prefix=".upload-", dir=folder)
    h, size = hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := src.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise ValueError(tr("Fichier trop volumineux (max 1 Go)"))
                h.update(chunk)
                out.write(chunk)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name), h.hexdigest(), size


def private(seconds: int) -> dict[str, str]:
    """Kept by the browser of the person who asked, never by a shared cache."""
    return {"Cache-Control": f"private, max-age={seconds}"}
