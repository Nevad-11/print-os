"""What a Bridge brings up in pieces (films.py, works.py, copies.py): one request of a Bridge at a time, each one
answered in the name of its workspace, and files put together in the folder of the uploads until they are whole."""
from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

from fastapi import HTTPException

from printos.core import tenancy
from printos.core.i18n import tr

from .context import Service

if TYPE_CHECKING:
    from .bridges import Hub


class Deliveries:
    kind: str                                        # in the name of the files being received
    not_expected: str                                # said of what is not, or not any more, waited for

    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._busy: set[str] = set()                 # Bridges a request is being answered for
        self._lock = threading.Lock()

    def refused(self) -> HTTPException:
        return HTTPException(409, tr(self.not_expected))

    @contextmanager
    def _alone(self, device_id: str) -> Iterator[None]:
        with self._lock:
            if device_id in self._busy:              # its earlier request was cut, but goes on here
                raise HTTPException(503, tr("Une demande de ce Bridge est déjà en cours."))
            self._busy.add(device_id)
        try:
            yield
        finally:
            with self._lock:
                self._busy.discard(device_id)

    @contextmanager
    def _working_for(self, d: dict[str, Any], user_id: str | None = None) -> Iterator[None]:
        """`user_id`: who asked, when what comes out is theirs only."""
        t = self.s.background_tenant(d["workspace_id"])
        if t is None:
            raise self.refused()
        with tenancy.use(replace(t, user_id=user_id)):
            yield

    def _receiving(self, device_id: str, name: str) -> Path:
        return self.s.files.incoming() / f".upload-{self.kind}-{device_id}-{name}"

    def _drop(self, device_id: str, start: str = "", but: set[Path] | frozenset[Path] = frozenset()) -> None:
        for f in self.s.files.incoming().glob(f".upload-{self.kind}-{device_id}-{start}*"):
            if f not in but:
                f.unlink(missing_ok=True)

    @staticmethod
    def _add(part: Path, size: int, offset: int, data: bytes) -> dict[str, Any]:
        """Takes the piece if it is the next one; tells in any case where the file goes on."""
        have = part.stat().st_size if part.is_file() else 0
        if offset == have and have + len(data) <= size:
            with open(part, "ab") as f:
                f.write(data)
            have += len(data)
        return {"received": have}

    @staticmethod
    def _whole(part: Path, size: int, sha256: str) -> bool:
        """What was announced. What is not does not stay."""
        good = part.is_file() and part.stat().st_size == size
        if good:
            with open(part, "rb") as f:
                good = hashlib.file_digest(f, "sha256").hexdigest() == sha256
        if not good:
            part.unlink(missing_ok=True)
        return good
