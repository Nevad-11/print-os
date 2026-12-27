"""Global full-text search (SQLite FTS5) across every workshop entity."""
from __future__ import annotations

import re
import sqlite3
from typing import Any

from .db import backend, connect, transaction

KINDS = ("printer", "material", "print", "model", "conversation", "memory", "consumable", "profile", "queue")


def index_upsert(conn: sqlite3.Connection, kind: str, ref_id: int, title: str, body: str) -> None:
    conn.execute("DELETE FROM search_index WHERE kind = ? AND ref_id = ?", (kind, ref_id))
    conn.execute("INSERT INTO search_index(kind, ref_id, title, body) VALUES (?,?,?,?)",
                 (kind, ref_id, title or "", body or ""))


def index_delete(conn: sqlite3.Connection, kind: str, ref_id: int) -> None:
    conn.execute("DELETE FROM search_index WHERE kind = ? AND ref_id = ?", (kind, ref_id))


def index_append(conn: sqlite3.Connection, kind: str, ref_id: int, extra: str) -> None:
    row = conn.execute("SELECT title, body FROM search_index WHERE kind = ? AND ref_id = ?",
                       (kind, ref_id)).fetchone()
    if row is None:
        return
    body = (row["body"] + "\n" + extra)[-200_000:]
    index_upsert(conn, kind, ref_id, row["title"], body)


_TOKEN = re.compile(r"[\w\-.]+", re.UNICODE)


def tokens(q: str) -> list[str]:
    return [t for t in _TOKEN.findall(q) if t.strip("-.")][:12]


def build_query(q: str) -> str | None:
    # Each token is quoted (no FTS syntax injection) and prefix-matched.
    return " AND ".join('"' + t.replace('"', '""') + '"*' for t in tokens(q)) or None


def search(q: str, kinds: list[str] | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if (b := backend()) is not None:
        return b.search(q, kinds, limit)
    fts = build_query(q)
    if not fts:
        return []
    sql = ("SELECT kind, ref_id, title, snippet(search_index, 3, '[', ']', ' … ', 12) AS snippet, "
           "bm25(search_index, 0, 0, 5.0, 1.0) AS score FROM search_index WHERE search_index MATCH ?")
    params: list[Any] = [fts]
    if kinds:
        sql += " AND kind IN (%s)" % ",".join("?" * len(kinds))
        params += kinds
    sql += " ORDER BY score LIMIT ?"
    params.append(limit)
    with connect() as c:
        rows = c.execute(sql, params).fetchall()
    return [{"kind": r["kind"], "id": int(r["ref_id"]), "title": r["title"], "snippet": r["snippet"]}
            for r in rows]


def rebuild_all() -> int:
    """Reindex everything from source tables (used after restore)."""
    from ..modules import registry  # local import to avoid cycles
    count = 0
    with transaction() as c:
        c.execute("DELETE FROM search_index")
        for kind, fn in registry.INDEXERS.items():
            count += fn(c)
    return count
