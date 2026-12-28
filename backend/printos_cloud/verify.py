"""After a restore, or from time to time: does every file that the database knows exist, with the right content?"""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any, Callable

import psycopg


def verify(owner_url: str, stored: Any, contents: bool, say: Callable[[str], None]) -> tuple[int, int, int]:
    """(good, bad, unknown). `contents`: read each file and compare its hash, for those whose hash is known.
    Unknown files are not errors: one received during the backup, or a deletion that the service will finish."""
    good = bad = 0
    there = {x["key"]: x["size"] for x in stored.all()}
    with psycopg.connect(owner_url) as c, c.cursor("files") as rows:
        rows.execute("SELECT workspace_id::text, key, size, sha256 FROM workshop.files ORDER BY workspace_id, key")
        for ws, key, size, sha256 in rows:
            name = f"{ws}/{key}"
            found = there.pop(name, None)
            if found is None and stored.exists(name):          # written while the list was read: the service may be running
                found = size
            problem = "missing" if found is None else f"{found} bytes instead of {size}" if found != size else None
            # a model is named by its content; a picture has no hash, only its size is known
            stem = PurePosixPath(key).stem
            expected = sha256 or (stem if key.startswith("files/") and len(stem) == 64 else None)
            if problem is None and contents and expected:
                try:
                    with stored.open(name) as x:
                        problem = None if hashlib.file_digest(x, "sha256").hexdigest() == expected else "content changed"
                except FileNotFoundError:
                    problem = "missing"
            if problem:
                bad += 1
                say(f"{name}: {problem}")
            else:
                good += 1
    return good, bad, len(there)

