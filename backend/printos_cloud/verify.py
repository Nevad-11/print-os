"""After a restore, or from time to time: does every file that the database knows exist, with the right content?"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

import psycopg


def verify(owner_url: str, workspaces: Path, contents: bool, say: Callable[[str], None]) -> tuple[int, int, int]:
    """(good, bad, unknown). `contents`: read each file and compare its hash, for those whose hash is known.
    Unknown files are not errors: one received during the backup, or a deletion that the service will finish."""
    good = bad = 0
    known: set[Path] = set()
    with psycopg.connect(owner_url) as c, c.cursor("files") as rows:
        rows.execute("SELECT workspace_id::text, key, size, sha256 FROM workshop.files ORDER BY workspace_id, key")
        for ws, key, size, sha256 in rows:
            f = workspaces / ws / key
            known.add(f)
            problem = None if f.is_file() else "missing"
            if problem is None and f.stat().st_size != size:
                problem = f"{f.stat().st_size} bytes instead of {size}"
            # a model is named by its content; a picture has no hash, only its size is known
            expected = sha256 or (f.stem if key.startswith("files/") and len(f.stem) == 64 else None)
            if problem is None and contents and expected:
                with f.open("rb") as x:
                    problem = None if hashlib.file_digest(x, "sha256").hexdigest() == expected else "content changed"
            if problem:
                bad += 1
                say(f"{ws}/{key}: {problem}")
            else:
                good += 1
    unknown = sum(1 for f in workspaces.rglob("*") if f.is_file() and f not in known) if workspaces.is_dir() else 0
    return good, bad, unknown
