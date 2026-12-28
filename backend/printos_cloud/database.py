"""PostgreSQL access: migrations, transactions scoped to a workspace, and the engine's database on top of it.

Isolation does not depend on remembering a WHERE clause: every transaction says which workspace it works for
(`app.workspace_id`), and row-level security hides and refuses every other row. The service connects with a role
that owns nothing and cannot bypass those rules; `Database.open` refuses to start otherwise.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader
from psycopg.types.string import TextLoader
from psycopg_pool import ConnectionPool

from printos.core import tenancy
from printos.core.search import tokens

log = logging.getLogger("printos.cloud.db")
MIGRATIONS = Path(__file__).parent / "migrations"
_LOCK = 0x5052_494E_5400          # advisory lock "PRINT": one migration at a time
RESTING = 5.0                     # seconds without use after which a connection is tried before it serves again


# ------------------------------------------------------------------ migrations

def migrate(owner_url: str, app_role: str) -> list[str]:
    """Applies the missing migrations, each in its own transaction. Refuses an applied file that changed."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", app_role):
        raise ValueError(f"invalid role name: {app_role!r}")
    done: list[str] = []
    with psycopg.connect(owner_url, autocommit=True) as c:
        c.execute("SELECT pg_advisory_lock(%s)", (_LOCK,))
        c.execute("CREATE TABLE IF NOT EXISTS public.printos_migrations "
                  "(name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        applied = dict(c.execute("SELECT name, checksum FROM public.printos_migrations").fetchall())
        for f in sorted(MIGRATIONS.glob("*.sql")):
            sql = f.read_text(encoding="utf-8")
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if f.name in applied:
                if applied[f.name] != digest:
                    raise RuntimeError(f"{f.name} was changed after being applied: write a new migration instead")
                continue
            with c.transaction():
                c.execute(sql.replace("__APP_ROLE__", app_role))  # type: ignore[arg-type]
                c.execute("INSERT INTO public.printos_migrations(name, checksum) VALUES (%s, %s)", (f.name, digest))
            done.append(f.name)
        c.execute(f"GRANT SELECT ON public.printos_migrations TO {app_role}")  # type: ignore[arg-type]
    return done


def _configure(c: psycopg.Connection) -> None:
    c.adapters.register_loader("numeric", FloatLoader)     # the engine works with floats
    c.adapters.register_loader("uuid", TextLoader)         # and the API with text identifiers


class UnsafeRole(RuntimeError):
    pass


class Database:
    def __init__(self, url: str, pool_size: int = 10) -> None:
        self.pool = ConnectionPool(url, min_size=1, max_size=pool_size, open=False, configure=_configure,
                                   check=self._still_there, kwargs={"row_factory": dict_row})

    def _still_there(self, c: psycopg.Connection) -> None:
        """Asks the server only when the connection has been resting: one used a moment ago is most likely alive, and each request takes several."""
        now = time.monotonic()
        if now - getattr(c, "printos_seen", 0.0) > RESTING:
            try:
                ConnectionPool.check_connection(c)
            except psycopg.Error:
                self.pool.check()        # the server restarted: the others are dead too, and finding it out one by one takes seconds
                raise
        c.printos_seen = now  # type: ignore[attr-defined]

    def open(self) -> None:
        self.pool.open(wait=True, timeout=15)
        try:
            self._check()
        except BaseException:
            self.pool.close()
            raise

    def _check(self) -> None:
        with self.pool.connection() as c:
            r = c.execute("SELECT rolsuper, rolbypassrls, (SELECT count(*) FROM pg_tables WHERE schemaname IN "
                          "('cloud','workshop') AND tableowner = current_user) AS owned FROM pg_roles "
                          "WHERE rolname = current_user").fetchone()
            assert r
            if r["rolsuper"] or r["rolbypassrls"] or r["owned"]:
                raise UnsafeRole("PRINTOS_CLOUD_DATABASE_URL uses a role that bypasses row-level security "
                                 "(superuser, BYPASSRLS or owner of the tables). Use the service role.")
            have = {x["name"] for x in c.execute("SELECT name FROM public.printos_migrations")}
        missing = [f.name for f in sorted(MIGRATIONS.glob("*.sql")) if f.name not in have]
        if missing:
            raise RuntimeError(f"database not up to date ({', '.join(missing)}): run `python -m printos_cloud migrate`")

    def close(self) -> None:
        self.pool.close()

    @contextmanager
    def tx(self, *, workspace: str | None = None, user: str | None = None, device: str | None = None,
           code: str | None = None, wait: float | None = None, engine_tz: str | None = None) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        """One transaction, for one workspace (or none: accounts only). The settings end with the transaction,
        so a pooled connection never carries a workspace over to the next request. `wait`: seconds for a free connection.
        `engine_tz`: for the engine's queries, which name no schema and reckon days in the time zone of the workspace."""
        with self.pool.connection(wait) as c, c.transaction():
            c.execute("SELECT set_config('app.workspace_id', %s, true), set_config('app.user_id', %s, true), "
                      "set_config('app.device_id', %s, true), set_config('app.code_hash', %s, true)"
                      + (", set_config('search_path', 'workshop, public', true), set_config('TimeZone', %s, true)" if engine_tz else ""),
                      (workspace or "", user or "", device or "", code or "", *([engine_tz] if engine_tz else [])))
            yield c


# ------------------------------------------------------------------ the engine's database (printos.core.db.Backend)

class Row:
    """A row readable by name and by position, like sqlite3.Row."""
    __slots__ = ("_names", "_values")

    def __init__(self, names: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._names, self._values = names, values

    def keys(self) -> list[str]:
        return list(self._names)

    def __getitem__(self, k: int | str | slice) -> Any:
        if isinstance(k, str):
            try:
                return self._values[self._names.index(k)]
            except ValueError:
                raise IndexError(f"No item with that key: {k}") from None
        return self._values[k]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _row_factory(cursor: Any) -> Callable[[Any], Row]:
    names = [d.name for d in cursor.description or ()]
    keep = [i for i, n in enumerate(names) if n not in ("workspace_id", "owner_id")]      # details of the cloud
    shown = tuple(names[i] for i in keep)
    if len(keep) == len(names):
        return lambda values: Row(shown, tuple(values))
    return lambda values: Row(shown, tuple(values[i] for i in keep))


_STRING = re.compile(r"('(?:[^']|'')*')")
_INSERT = re.compile(r"\s*INSERT\s+INTO\s+(\w+)(?!\.|\w)", re.I)     # the engine's tables, not cloud.*
_NO_ID = {"settings", "search_index", "device_printers", "local_rows", "files", "films_to_come"}


def translate(sql: str) -> str:
    """The engine's SQL is standard but for its placeholders; unique keys are per workspace here."""
    parts = _STRING.split(sql)
    for i, p in enumerate(parts):
        p = p.replace("%", "%%")
        if i % 2 == 0:
            p = re.sub(r"\bON CONFLICT\s*\(", "ON CONFLICT(workspace_id, ", p.replace("?", "%s"), flags=re.I)
        parts[i] = p
    return "".join(parts)


class Cursor:
    def __init__(self, cur: Any, lastrowid: int | None) -> None:
        self._cur, self.lastrowid = cur, lastrowid
        self.rowcount = cur.rowcount

    def fetchone(self) -> Row | None:
        return self._cur.fetchone()

    def fetchall(self) -> list[Row]:
        return self._cur.fetchall()

    def __iter__(self) -> Iterator[Row]:
        return iter(self._cur)


class EngineConnection:
    """What the engine's business code receives in place of a sqlite3 connection."""

    def __init__(self, conn: psycopg.Connection, held: "_Held") -> None:
        self._conn, self._held = conn, held

    @property
    def raw(self) -> psycopg.Connection:
        """The same transaction, for the cloud's own queries."""
        return self._conn

    def execute(self, sql: str, params: Any = ()) -> Cursor:
        q = translate(sql)
        if not q.lstrip()[:6].upper() == "SELECT":
            self._held.wrote = True
        m = _INSERT.match(q)
        with_id = bool(m and m[1].lower() not in _NO_ID and "returning" not in q.lower())
        cur = self._conn.cursor(row_factory=_row_factory)
        try:
            cur.execute(q + (" RETURNING id" if with_id else ""), tuple(params))  # type: ignore[arg-type]
        except psycopg.errors.IntegrityError as e:
            raise sqlite3.IntegrityError(e.diag.message_primary or "constraint failed") from e
        except psycopg.errors.OperationalError as e:
            raise sqlite3.OperationalError(e.diag.message_primary or str(e)) from e
        except psycopg.errors.DataError as e:
            raise ValueError(e.diag.message_primary or str(e)) from e
        return Cursor(cur, cur.fetchone()[0] if with_id else None)


class _Held(threading.local):
    def __init__(self) -> None:
        self.workspace: str | None = None
        self.conn: psycopg.Connection | None = None
        self.locked = False
        self.after: list[Callable[[], None]] = []
        self.undo: list[Callable[[], None]] = []
        self.wrote = False


class NoWorkspace(RuntimeError):
    pass


class EngineDatabase:
    """`printos.core.db` on PostgreSQL, for the workspace of `tenancy.current()`. Without one, nothing opens."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._held = _Held()
        self._versions: dict[str, int] = {}
        self._counting = threading.Lock()
        self._not_null: dict[str, set[str]] = {}

    @contextmanager
    def _session(self) -> Iterator[psycopg.Connection]:
        """The transaction of this thread: nested uses join the one already open."""
        h, t = self._held, tenancy.current()
        if t is None:
            raise NoWorkspace("database access outside a workspace")
        if h.conn is not None:
            if h.workspace != t.id:
                raise RuntimeError("workspace changed inside a transaction")
            yield h.conn
            return
        after: list[Callable[[], None]] = []
        undo: list[Callable[[], None]] = []
        wrote = False
        try:
            with self.db.tx(workspace=t.id, user=t.user_id, engine_tz=t.timezone or "UTC") as c:
                h.workspace, h.conn, h.locked, h.after, h.undo, h.wrote = t.id, c, False, after, undo, False
                try:
                    yield c
                finally:
                    wrote = h.wrote
                    h.workspace, h.conn, h.locked, h.after, h.undo = None, None, False, [], []
        except BaseException:
            for fn in undo:
                try:
                    fn()
                except Exception:  # noqa: BLE001 - the first error is the one to report
                    log.exception("clean-up after a cancelled transaction failed")
            raise
        if wrote:
            self.changed(t.id)
        for fn in after:       # committed: the change can be announced
            fn()

    def version(self, workspace_id: str) -> int:
        """Another number whenever the engine wrote something in this workspace (in this process)."""
        return self._versions.get(workspace_id, 0)

    def changed(self, workspace_id: str) -> None:
        with self._counting:
            self._versions[workspace_id] = self._versions.get(workspace_id, 0) + 1

    @contextmanager
    def connect(self) -> Iterator[EngineConnection]:
        with self._session() as c:
            yield EngineConnection(c, self._held)

    @contextmanager
    def transaction(self) -> Iterator[EngineConnection]:
        with self._session() as c:
            if not self._held.locked:
                # one writer at a time per workspace, as the engine expects (it reads, computes, then writes)
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self._held.workspace,))
                self._held.locked = True
            with c.transaction():
                yield EngineConnection(c, self._held)

    def after_commit(self, fn: Callable[[], None]) -> None:
        if self._held.conn is not None:
            self._held.after.append(fn)
        else:
            fn()

    def on_rollback(self, fn: Callable[[], None]) -> None:
        """For what the database cannot cancel itself. Runs once the transaction is over."""
        self._held.undo.append(fn)

    def not_null_columns(self, table: str) -> set[str]:
        if table not in self._not_null:
            with self.connect() as c:
                rows = c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'workshop' "
                                 "AND table_name = ? AND is_nullable = 'NO'", (table,)).fetchall()
            self._not_null[table] = {r[0] for r in rows}
        return self._not_null[table]

    def search(self, q: str, kinds: list[str] | None, limit: int) -> list[dict[str, Any]]:
        words = tokens(q)
        if not words:
            return []
        # each word is quoted (no query syntax from the user) and matched as a prefix, like the local search
        ts = " & ".join("'" + w.replace("\\", "").replace("'", "''") + "':*" for w in words)
        sql = ("SELECT kind, ref_id, title, ts_headline('simple', body, query, "
               "'StartSel=[, StopSel=], MaxFragments=1, MaxWords=12, MinWords=4') AS snippet "
               "FROM search_index, to_tsquery('simple', plain(?)) query WHERE words @@ query")
        params: list[Any] = [ts]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            params += kinds
        sql += " ORDER BY ts_rank(words, query) DESC, ref_id DESC LIMIT ?"
        with self.connect() as c:
            rows = c.execute(sql, [*params, limit]).fetchall()
        return [{"kind": r["kind"], "id": int(r["ref_id"]), "title": r["title"], "snippet": r["snippet"]} for r in rows]
