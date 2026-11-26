"""Content-Disposition for downloads that keeps non-ASCII names and still works everywhere."""
from __future__ import annotations

import unicodedata
from urllib.parse import quote


def attachment(name: str) -> dict[str, str]:
    """Header with an ASCII `filename` (for clients that ignore `filename*`) and the exact UTF-8 name."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    plain = "".join(c if c.isprintable() and c not in '"\\' else "_" for c in plain).strip() or "file"
    return {"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=utf-8''{quote(name)}"}
