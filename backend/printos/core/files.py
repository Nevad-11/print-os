"""Files that belong to records: 3D models, their thumbnails, photos of prints.

The desktop keeps them in folders next to its database. PRINT OS Cloud installs a store of its own (`set_store`),
which keeps workspaces apart and counts what each one uses. Keys are chosen by the engine, never by a person:
"files/<hash>.stl", "thumbnails/…", "photos/…", "queue/<item>/<name>".

A program that works on a file needs a real path: `local` gives one for as long as it lasts. Slicing, simulation and
transfer to a machine work on the desktop's folders directly.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, ContextManager, Iterator, Protocol

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response

from .config import get_settings
from .i18n import tr

log = logging.getLogger("printos.files")


class Store(Protocol):
    def incoming(self) -> Path: ...                                         # folder of the uploads being received
    def exists(self, key: str) -> bool: ...
    def put(self, key: str, data: Path | bytes, same: bool = False, sha256: str | None = None) -> None: ...
    def copy(self, source: str, key: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def open(self, key: str) -> BinaryIO: ...
    def local(self, key: str) -> ContextManager[Path]: ...                  # a file to read, for a program
    def list(self, prefix: str) -> list[dict[str, Any]]: ...                # key, size, created_at; the latest first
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

    def put(self, key: str, data: Path | bytes, same: bool = False, sha256: str | None = None) -> None:
        """A path is moved, not copied. `same`: the key is a hash of the content, so a file already there is this one.
        `sha256`: of the content, when it is known, for a store that keeps it."""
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

    def copy(self, source: str, key: str) -> None:
        fd, name = tempfile.mkstemp(prefix=".upload-", dir=self.incoming())
        os.close(fd)
        try:
            shutil.copyfile(self.path(source), name)
            self.put(key, Path(name))
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def delete(self, key: str) -> None:
        p = self.path(key)
        try:
            p.unlink(missing_ok=True)
        except OSError as e:               # Windows: still open in another program. The record goes all the same.
            log.warning("file left behind, %s: %s", key, e)
        if len(PurePosixPath(key).parts) > 2:      # the folder of one record
            try:
                p.parent.rmdir()
            except OSError:
                pass                       # not empty, or never created

    def open(self, key: str) -> BinaryIO:
        return open(self.path(key), "rb")

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        p = self.path(key)
        if not p.is_file():
            raise FileNotFoundError(key)
        yield p

    def list(self, prefix: str) -> list[dict[str, Any]]:
        found = [(p, p.stat()) for p in self.path(prefix).glob("*") if p.is_file() and not p.name.startswith(".")]
        return [{"key": f"{prefix}/{p.name}", "size": st.st_size, "created_at": st.st_mtime} for p, st in sorted(found, key=lambda x: x[1].st_mtime, reverse=True)]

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


def sweep(folder: Path) -> None:
    """Removes the uploads that were cut short."""
    for old in folder.glob(".upload-*"):
        try:
            if old.stat().st_mtime < time.time() - 86400:
                old.unlink()
        except OSError:
            pass


def receive(src: BinaryIO, limit: int, too_large: str | None = None) -> tuple[Path, str, int]:
    """An upload, copied to a temporary file of its own: (path, SHA-256, size). The caller moves or removes it."""
    folder = store().incoming()
    sweep(folder)
    fd, name = tempfile.mkstemp(prefix=".upload-", dir=folder)
    h, size = hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := src.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise ValueError(too_large or tr("Fichier trop volumineux (max 1 Go)"))
                h.update(chunk)
                out.write(chunk)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name), h.hexdigest(), size


def private(seconds: int) -> dict[str, str]:
    """Kept by the browser of the person who asked, never by a shared cache."""
    return {"Cache-Control": f"private, max-age={seconds}"}
