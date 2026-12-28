"""Files of the workspaces: what the engine calls `core.files`, kept apart and counted.

The contents are in one folder per workspace (`Disk`, the engine's own `Folders`) or in an S3-compatible bucket
(buckets.py), with the same names and the same methods. The table `workshop.files` says what is kept: a content without
a row belongs to nobody and is removed, a row always has its content.
"""
from __future__ import annotations

import io
import json
import logging
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Callable, ContextManager, Iterator

from fastapi.responses import Response

from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.db import transaction
from printos.core.files import Folders

from .access import plan_of
from .buckets import Bucket, StorageDown
from .entitlements import MB, require_room

if TYPE_CHECKING:
    from .config import CloudSettings
    from .context import Service

log = logging.getLogger("printos.cloud.files")


class Disk(Folders):
    def all(self, prefix: str = "") -> Iterator[dict[str, Any]]:
        """Every content: key, size."""
        folder = self.root / prefix
        for f in folder.rglob("*") if folder.is_dir() else ():
            if f.is_file():
                yield {"key": f.relative_to(self.root).as_posix(), "size": f.stat().st_size}

    def check(self) -> None:
        self.incoming()

    def forget(self, folder: str) -> None:
        shutil.rmtree(self.path(folder), ignore_errors=True)


def contents(settings: "CloudSettings") -> "Disk | Bucket":
    incoming = settings.data_dir / "incoming"
    if settings.s3_url:
        return Bucket(settings.s3_url, settings.s3_region, settings.s3_key_id, settings.s3_secret, incoming)
    return Disk(settings.data_dir / "workspaces", incoming)


class WorkspaceFiles:
    def __init__(self, s: "Service") -> None:
        self.s = s
        self.contents = contents(s.settings)

    @staticmethod
    def _workspace() -> str:
        t = tenancy.current()
        if t is None:
            raise RuntimeError("file access outside a workspace")
        return t.id

    # -------------------------------------------------------------- what the engine uses (core/files.py, Store)
    def incoming(self) -> Path:
        return self.contents.incoming()

    def exists(self, key: str) -> bool:
        return self.contents.exists(f"{self._workspace()}/{key}")

    def put(self, key: str, data: Path | bytes, same: bool = False, sha256: str | None = None) -> None:
        self._keep(key, len(data) if isinstance(data, bytes) else data.stat().st_size, sha256, same, lambda name: self.contents.put(name, data))

    def copy(self, source: str, key: str) -> None:
        with transaction() as c:                   # the source stays as it is meanwhile
            row = c.execute("SELECT size, sha256 FROM files WHERE key = ?", (source,)).fetchone()
            if row is None:
                raise FileNotFoundError(source)
            self._keep(key, row[0], row[1], False, lambda name: self.contents.copy(f"{self._workspace()}/{source}", name))

    def _keep(self, key: str, size: int, sha256: str | None, same: bool, write: Callable[[str], None]) -> None:
        ws = self._workspace()
        with transaction() as c:                   # one writer per workspace: the total cannot change meanwhile
            old = c.execute("SELECT size FROM files WHERE key = ?", (key,)).fetchone()
            if old and same and self.contents.exists(f"{ws}/{key}"):
                return
            more = size - (old[0] if old else 0)
            if more > 0:
                plan, organization = plan_of(c.raw, ws, self.s.plans)  # type: ignore[attr-defined]
                require_room(c.raw, plan, "storage_mb", organization, more / MB)  # type: ignore[attr-defined]
            c.execute("INSERT INTO files(key, size, sha256) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET size = excluded.size, "
                      "sha256 = excluded.sha256", (key, size, sha256))
            if not old:
                engine_db.backend().on_rollback(lambda: self._forget(ws, key))  # type: ignore[union-attr]
            write(f"{ws}/{key}")

    def delete(self, key: str) -> None:
        ws = self._workspace()
        with transaction() as c:
            c.execute("DELETE FROM files WHERE key = ?", (key,))
            engine_db.after_commit(lambda: self.clean(ws))

    def open(self, key: str) -> BinaryIO:
        return self.contents.open(f"{self._workspace()}/{key}")

    def local(self, key: str) -> ContextManager[Path]:
        return self.contents.local(f"{self._workspace()}/{key}")

    def list(self, prefix: str) -> list[dict[str, Any]]:
        with engine_db.connect() as c:
            rows = c.execute("SELECT key, size, extract(epoch FROM created_at)::float8 AS created_at FROM files WHERE key LIKE ? ORDER BY created_at DESC, key DESC LIMIT 1000",
                             (prefix + "/%",)).fetchall()
        return [dict(r) for r in rows]

    def response(self, key: str, media_type: str | None = None, headers: dict[str, str] | None = None) -> Response:
        return self.contents.response(f"{self._workspace()}/{key}", media_type, headers)

    # -------------------------------------------------------------- after a deletion
    def _forget(self, workspace_id: str, key: str, note: int | None = None) -> None:
        """Removes a content, unless a record needs it (again): the same file may have been sent meanwhile."""
        with self.s.db.tx(workspace=workspace_id) as c:
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (workspace_id,))    # as transaction()
            if c.execute("SELECT 1 FROM workshop.files WHERE key = %s", (key,)).fetchone() is None:
                self.contents.delete(f"{workspace_id}/{key}")
            if note is not None:
                c.execute("DELETE FROM cloud.files_to_delete WHERE id = %s", (note,))

    def clean(self, workspace_id: str | None = None) -> int:
        """What deletions left to do, for one workspace or for all: a thousand at most. How many are done."""
        with self.s.db.tx() as c:
            todo = c.execute("SELECT id, workspace_id, key FROM cloud.files_to_delete WHERE %(ws)s::uuid IS NULL "
                             "OR workspace_id = %(ws)s::uuid ORDER BY id LIMIT 1000", {"ws": workspace_id}).fetchall()
        try:
            for r in todo:
                self._forget(r["workspace_id"], r["key"], r["id"])
        except StorageDown:                        # said in the log; what was deleted is deleted all the same
            return 0
        return len(todo)

    def clean_all(self, workspace_id: str) -> None:
        """Of a workspace that was deleted: now, rather than at the next round, which does what would take too long."""
        self.contents.forget(workspace_id)
        until = time.monotonic() + 60
        while self.clean(workspace_id) and time.monotonic() < until:
            pass

    # -------------------------------------------------------------- export
    def archive(self, workspace_id: str, user_id: str) -> Iterator[bytes]:
        """Every file of a workspace, as a ZIP written while it is read: nothing is prepared on the disk. Without what
        the others sent to the assistant (their conversations are theirs), nor what an analysis can compute again."""
        with self.s.db.tx(workspace=workspace_id, user=user_id) as c:
            kept = c.execute("SELECT key, size FROM workshop.files WHERE (key NOT LIKE 'attachments/%' AND key NOT LIKE 'analysis/%' AND key NOT LIKE 'simulation/%') "
                             "OR key IN (SELECT 'attachments/' || path FROM workshop.attachments UNION ALL SELECT 'simulation/' || run_id || '.json' FROM workshop.simulations) ORDER BY key").fetchall()
            models = c.execute("SELECT id, name, file_name, file_path, thumbnail_path FROM workshop.models ORDER BY id DESC").fetchall()
        # models get their own names back; two entries of the library may share one file
        names = {f"files/{m['file_path']}": f"models/{m['id']}-{_plain(m['file_name'] or m['name'])}" for m in models}
        pipe, index = _Pipe(), []
        with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED) as z:
            for r in kept:
                name = names.get(r["key"], r["key"])
                line: dict[str, Any] = {"name": name, "size": r["size"],
                                        "models": [m["id"] for m in models if r["key"] == f"files/{m['file_path']}"]}
                index.append(line)
                try:
                    source = self.contents.open(f"{workspace_id}/{r['key']}")
                except FileNotFoundError:          # deleted during the download
                    line["missing"] = True
                    continue
                with source, z.open(zipfile.ZipInfo(name), "w", force_zip64=True) as out:
                    while chunk := source.read(1 << 20):
                        out.write(chunk)
                        yield pipe.take()
            z.writestr("files.json", json.dumps(index, ensure_ascii=False, indent=1))
        yield pipe.take()


def _plain(name: str) -> str:
    """A file name without anything a system could read as a folder."""
    return "".join(ch if ch.isprintable() and ch not in '/\\:*?"<>|' else "_" for ch in name).strip(". ")[:150] or "file"


class _Pipe(io.RawIOBase):
    """Where the archive is written; `take` empties it."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:
        self._parts.append(bytes(b))
        return len(self._parts[-1])

    def take(self) -> bytes:
        out, self._parts = b"".join(self._parts), []
        return out


class AtOnce:
    """What costs while it lasts, a few at a time: for one workspace, and for all of them."""

    def __init__(self, per_workspace: int, in_all: int) -> None:
        self.per_workspace, self.in_all = per_workspace, in_all
        self._lock = threading.Lock()
        self._now: dict[str, int] = {}

    def start(self, workspace_id: str) -> bool:
        with self._lock:
            n = self._now.get(workspace_id, 0)
            if n >= self.per_workspace or sum(self._now.values()) >= self.in_all:
                return False
            self._now[workspace_id] = n + 1
            return True

    def end(self, workspace_id: str) -> None:
        with self._lock:
            self._now[workspace_id] -= 1
            if not self._now[workspace_id]:
                del self._now[workspace_id]
