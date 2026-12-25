"""Generic repository: CRUD + JSON columns + search indexing for one table."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, Iterable

from ..core.db import connect, now, row_to_dict, transaction
from ..core.search import index_delete, index_upsert
from ..core.i18n import tr

IndexFn = Callable[[dict[str, Any]], tuple[str, str]]


class NotFound(Exception):
    pass


class Repo:
    def __init__(self, table: str, columns: Iterable[str], json_fields: Iterable[str] = (),
                 kind: str | None = None, index: IndexFn | None = None,
                 default_order: str = "id DESC", timestamps: bool = True) -> None:
        self.table = table
        self.columns = set(columns)
        self.json_fields = tuple(json_fields)
        self.kind = kind
        self.index = index
        self.default_order = default_order
        self.timestamps = timestamps
        self._not_null: set[str] | None = None

    # ---------------------------------------------------------- serialisation
    def _encode(self, data: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for k, v in data.items():
            if k not in self.columns:
                continue
            if k in self.json_fields and v is not None and not isinstance(v, str):
                v = json.dumps(v, default=str)
            if isinstance(v, bool):
                v = int(v)
            out[k] = v
        return out

    def decode(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return row_to_dict(row, self.json_fields)

    def _required(self) -> set[str]:
        """Columns that cannot be empty (NOT NULL in the schema)."""
        if self._not_null is None:
            with connect() as c:
                self._not_null = {r["name"] for r in c.execute(f"PRAGMA table_info({self.table})") if r["notnull"]}
        return self._not_null

    # ---------------------------------------------------------- reads
    def get(self, id_: int, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
        if conn is not None:
            r = conn.execute(f"SELECT * FROM {self.table} WHERE id = ?", (id_,)).fetchone()
        else:
            with connect() as c:
                r = c.execute(f"SELECT * FROM {self.table} WHERE id = ?", (id_,)).fetchone()
        if r is None:
            raise NotFound(tr("{0} #{1} introuvable", self.table, id_))
        return self.decode(r)  # type: ignore[return-value]

    def find(self, id_: int) -> dict[str, Any] | None:
        try:
            return self.get(id_)
        except NotFound:
            return None

    def list(self, where: dict[str, Any] | None = None, order: str | None = None,
             limit: int = 200, offset: int = 0, extra_sql: str = "", extra_params: Iterable[Any] = ()
             ) -> list[dict[str, Any]]:
        clauses, params = [], []
        for k, v in (where or {}).items():
            if k not in self.columns and k != "id":
                raise ValueError(tr("colonne inconnue: {0}", k))
            if v is None:
                clauses.append(f"{k} IS NULL")
            else:
                clauses.append(f"{k} = ?")
                params.append(v)
        if extra_sql:
            clauses.append(extra_sql)
            params.extend(extra_params)
        sql = f"SELECT * FROM {self.table}"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += f" ORDER BY {order or self.default_order} LIMIT ? OFFSET ?"
        params += [max(1, min(limit, 5000)), max(0, offset)]
        with connect() as c:
            return [self.decode(r) for r in c.execute(sql, params).fetchall()]  # type: ignore[misc]

    def count(self, where_sql: str = "", params: Iterable[Any] = ()) -> int:
        sql = f"SELECT COUNT(*) FROM {self.table}" + (f" WHERE {where_sql}" if where_sql else "")
        with connect() as c:
            return int(c.execute(sql, list(params)).fetchone()[0])

    # ---------------------------------------------------------- writes
    def create(self, data: dict[str, Any], conn: sqlite3.Connection | None = None) -> dict[str, Any]:
        # None on insert means "use the column default" (NULL for nullable columns).
        enc = {k: v for k, v in self._encode(data).items() if v is not None}
        if self.timestamps:
            enc.setdefault("created_at", now())
            enc["updated_at"] = now()
        cols = ", ".join(enc)
        qs = ", ".join("?" * len(enc))

        def _do(c: sqlite3.Connection) -> dict[str, Any]:
            cur = c.execute(f"INSERT INTO {self.table} ({cols}) VALUES ({qs})", list(enc.values()))
            obj = self.get(int(cur.lastrowid), c)
            self._reindex(c, obj)
            return obj

        if conn is not None:
            return _do(conn)
        with transaction() as c:
            return _do(c)

    def update(self, id_: int, data: dict[str, Any], conn: sqlite3.Connection | None = None) -> dict[str, Any]:
        enc = self._encode(data)
        enc.pop("id", None)
        enc.pop("created_at", None)
        empty = [k for k, v in enc.items() if v is None and k in self._required()]
        if empty:
            raise ValueError(tr("Valeur obligatoire : {0}", ", ".join(empty)))
        if self.timestamps:
            enc["updated_at"] = now()

        def _do(c: sqlite3.Connection) -> dict[str, Any]:
            self.get(id_, c)
            if enc:
                sets = ", ".join(f"{k} = ?" for k in enc)
                c.execute(f"UPDATE {self.table} SET {sets} WHERE id = ?", [*enc.values(), id_])
            obj = self.get(id_, c)
            self._reindex(c, obj)
            return obj

        if conn is not None:
            return _do(conn)
        with transaction() as c:
            return _do(c)

    def delete(self, id_: int, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
        def _do(c: sqlite3.Connection) -> dict[str, Any]:
            obj = self.get(id_, c)
            c.execute(f"DELETE FROM {self.table} WHERE id = ?", (id_,))
            if self.kind:
                index_delete(c, self.kind, id_)
            return obj

        if conn is not None:
            return _do(conn)
        with transaction() as c:
            return _do(c)

    # ---------------------------------------------------------- search
    def _reindex(self, c: sqlite3.Connection, obj: dict[str, Any]) -> None:
        if self.kind and self.index:
            title, body = self.index(obj)
            index_upsert(c, self.kind, int(obj["id"]), title, body)

    def reindex_all(self, c: sqlite3.Connection) -> int:
        if not (self.kind and self.index):
            return 0
        n = 0
        for r in c.execute(f"SELECT * FROM {self.table}").fetchall():
            self._reindex(c, self.decode(r))  # type: ignore[arg-type]
            n += 1
        return n


def join_text(*parts: Any) -> str:
    out = []
    for p in parts:
        if p is None or p == "":
            continue
        if isinstance(p, (dict, list)):
            p = json.dumps(p, ensure_ascii=False)
        out.append(str(p))
    return " · ".join(out)
