"""The library of this computer copied to the workspace: its 3D models, the photos of its prints and the notes of its
assistant (command library.copy).

Refused unless the permission "library" was given on this Bridge. What there is to copy is listed once, when it is
asked, and kept in bridge.db: after a cut or a restart, the copy goes on where it was. The cloud says of each thing
whether it is there already, so nothing is sent twice; nothing changes on this computer.
"""
from __future__ import annotations

import io
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from ..core import files
from ..core.db import connect
from ..core.i18n import tr
from ..modules import registry
from . import protocol as p
from .cameras import jpeg
from .store import BridgeStore
from .transfer import ask, bring, digest
from .worker import Worker

log = logging.getLogger("printos.bridge")
SIDE = 2560                     # longest side of a photo, in pixels
ATTEMPTS = 3                    # for what arrives damaged
_LISTS = {"model": registry.models, "photo": registry.photos, "memory": registry.memory}


class _Stays(Exception):
    """This one is not copied. The reason is one of protocol.Left."""

    def __init__(self, why: p.Left) -> None:
        super().__init__(why)
        self.why = why


def picture(data: bytes) -> bytes:
    """A photo as it leaves: upright, and nothing but the picture (neither where, when nor with what it was taken)."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(data)) as original:
        im = ImageOps.exif_transpose(original).convert("RGB")
    im.thumbnail((SIDE, SIDE))
    return jpeg(im, 2 * p.FILM_PART, (85, 70, 45))


def _cut(text: str | None, most: int) -> str | None:
    return text.replace("\0", "")[:most] if text else None


class LibraryCopy(Worker):
    name = "library"

    def __init__(self, store: BridgeStore, online: Callable[[], bool]) -> None:
        super().__init__()
        self.store, self._online = store, online
        self._damaged: tuple[int, int] = (0, 0)               # number, how many times
        self._refused: set[int] = set()

    def status(self) -> dict[str, Any]:
        """For the person in the workshop."""
        copy = self.store.copy()
        return {"running": bool(copy), "progress": round(1 - copy["left"] / copy["total"], 3) if copy and copy["total"] else None}

    # ---------------------------------------------------------------- commands
    def accept(self, a: p.CopyArgs) -> int:
        """Lists what there is; how many. Another copy, that the cloud does not wait for any more, is replaced."""
        with connect() as c:
            items = [(kind, r[0]) for kind in _LISTS if kind in a.what for r in c.execute(f"SELECT id FROM {_LISTS[kind].table} ORDER BY id").fetchall()]
        self.store.begin_copy(a.job, items)
        self._not_before, self._waited, self._damaged = 0.0, 0.0, (0, 0)
        self._refused.clear()
        self.changed()
        return len(items)

    def cancel(self, job: str) -> None:
        self.store.end_copy(job)
        self.changed()

    # ---------------------------------------------------------------- one thing after the other
    def _allowed(self, link: dict[str, Any], job: str) -> bool:
        now, copy = self.store.link, self.store.copy()
        return bool(not self._stop.is_set() and now and now["device_id"] == link["device_id"] and copy and copy["job"] == job and self.store.policy["library"])

    def step(self) -> bool:
        link, copy = self.store.link, self.store.copy()
        if not link or not copy or not self._online() or time.monotonic() < self._not_before:
            return False
        job, number = copy["job"], copy["number"]
        try:
            if not self.store.policy["library"]:
                code, over = self._say(link, job, "end", p.CopyEnd(error=tr("La copie a été arrêtée dans l'atelier."))).status_code, True
            elif number is None:
                code, over = self._say(link, job, "end", p.CopyEnd()).status_code, True
            else:
                code, over = self._one(link, job, number, copy["kind"], copy["row_id"]), False
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as e:       # cut, or an answer that makes no sense
            log.info("copy %s: %s", job, type(e).__name__)
            code, over = 0, False
        if code in (402, 404, 409) or over and code in (200, 422):   # finished; or not waited for any more, or no room there: already said
            self.store.end_copy(job)
        elif code == 200 or code == 422 and number in self._refused:
            self.store.copied(job, number)
        elif code == 422:                                            # arrived damaged, or it does not want this one
            times = self._damaged[1] + 1 if self._damaged[0] == number else 1
            self._damaged = (number, times)
            if times >= ATTEMPTS:
                self._refused.add(number)
        elif self._allowed(link, job):
            self._wait_longer()
            return False
        else:
            return self.store.copy() is not None and not self._stop.is_set()
        self._waited = 0.0
        return True

    def _one(self, link: dict[str, Any], job: str, number: int, kind: str, row_id: int) -> int:
        """The last answer of the cloud, 0 when it was interrupted."""
        row = _LISTS[kind].find(row_id)
        if row is None:
            return 200                                         # deleted here meanwhile
        try:
            if number in self._refused:
                raise _Stays("damaged")
            with self._described(kind, row) as (item, content):
                r = self._say(link, job, "offer", p.CopyOffer(number=number, item=item))
                if r.status_code != 200 or r.json()["state"] != "send" or content is None:
                    return r.status_code
                code = bring(content, int(r.json()["received"]), lambda have, piece: self._ask(link, job, "PUT", f"parts/{have}", piece),
                             lambda far: None, lambda: self._allowed(link, job))
                return self._ask(link, job, "PUT", "keep", self._thumbnail(row) if kind == "model" else b"").status_code if code == 200 else code
        except _Stays as e:
            return self._say(link, job, "offer", p.CopyOffer(number=number, item=p.LeftHere(of=kind, why=e.why))).status_code  # type: ignore[arg-type]

    # ---------------------------------------------------------------- what is said of each
    @contextmanager
    def _described(self, kind: str, row: dict[str, Any]) -> Iterator[tuple[Any, Path | None]]:
        if kind == "memory":
            yield p.CopiedNote(ref=p.ref(row), category=_cut(row["category"], 200) or "general", content=_cut(row["content"], 20_000) or "-",
                               source=_cut(row["source"], 100) or "user", pinned=bool(row["pinned"]), created_at=row["created_at"]), None
            return
        with self._model(row) if kind == "model" else self._photo(row) as content:
            size, sha256 = content.stat().st_size, digest(content)
            if kind == "photo":
                yield p.CopiedPhoto(ref=p.ref(row), print=p.ref(registry.prints.get(row["print_id"])), caption=_cut(row["caption"], 2000),
                                    size=size, sha256=sha256, created_at=row["created_at"]), content
            else:
                yield self._about(row, size, sha256), content

    @staticmethod
    def _about(m: dict[str, Any], size: int, sha256: str) -> p.CopiedModel:
        with connect() as c:
            prints = c.execute("SELECT id, created_at FROM prints WHERE model_id = ? ORDER BY id DESC LIMIT 2000", (m["id"],)).fetchall()
        stats = m.get("stats") or {}
        try:
            seen = p.CopiedStats(**{k: stats[k] for k in p.CopiedStats.model_fields if k in stats})
        except ValueError:
            seen = None
        return p.CopiedModel(
            ref=p.ref(m), name=_cut(m["name"], 500) or "-", category=_cut(m["category"], 200), source=_cut(m["source"], 500), source_url=_cut(m["source_url"], 2000),
            license=_cut(m["license"], 500), description=_cut(m["description"], 20_000), tags=[t for x in (m["tags"] or [])[:100] if (t := _cut(str(x), 100))], stats=seen,
            file_name=_cut(Path(m["file_name"] or "").name, 300) or f"{m['id']}.{m['file_format']}", format=m["file_format"], size=size, sha256=sha256,
            prints=[p.ref(dict(r)) for r in prints], created_at=m["created_at"])

    @staticmethod
    @contextmanager
    def _model(m: dict[str, Any]) -> Iterator[Path]:
        try:
            with files.store().local(f"files/{m['file_path'] or '-'}") as path:
                size = path.stat().st_size
                if size > p.MAX_COPIED:
                    raise _Stays("large")
                if not size:
                    raise _Stays("missing")
                yield path
        except FileNotFoundError:
            raise _Stays("missing") from None

    @staticmethod
    @contextmanager
    def _photo(photo: dict[str, Any]) -> Iterator[Path]:
        try:
            with files.store().open(f"photos/{photo['path']}") as f:
                data = picture(f.read())
        except FileNotFoundError:
            raise _Stays("missing") from None
        except Exception as e:  # noqa: BLE001 - whatever a damaged picture makes of its reader
            log.info("photo %s cannot be read (%s)", photo["id"], type(e).__name__)
            raise _Stays("unreadable") from None
        fd, name = tempfile.mkstemp(prefix=".upload-", dir=files.store().incoming())
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            yield Path(name)
        finally:
            Path(name).unlink(missing_ok=True)

    @staticmethod
    def _thumbnail(m: dict[str, Any]) -> bytes:
        try:
            with files.store().open(f"thumbnails/{m['thumbnail_path'] or '-'}") as f:
                data = f.read()
        except OSError:
            return b""
        return data if len(data) <= p.FILM_PART else b""

    def _say(self, link: dict[str, Any], job: str, step: str, body: Any) -> httpx.Response:
        return self._ask(link, job, "POST", step, body.model_dump_json(exclude_none=True).encode())

    @staticmethod
    def _ask(link: dict[str, Any], job: str, method: str, step: str, data: bytes = b"") -> httpx.Response:
        return ask(link, method, p.COPY_PATH.format(job=job, step=step), lambda sha256: p.signed_copy(link["cloud"], link["device_id"], job, step, sha256), data)
