"""SQLite access layer.

Reads use one connection per thread, opened once and reused: a fresh
connection re-reads the schema first, which made a trivial read ~40x slower.
Each write transaction opens its own short-lived connection (measured: sharing
the per-thread one made concurrent writers wait much longer). WAL mode lets
readers run while the monitor threads write. A process-wide lock serialises
writers and lets the backup/restore service take exclusive access.

Another database can stand behind the same functions (`set_backend`): PRINT OS
Cloud runs this business code on PostgreSQL, one workspace at a time.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Iterator, Protocol

from .config import get_settings

WRITE_LOCK = threading.RLock()


class Backend(Protocol):
    """A database other than the local SQLite file. Connections accept the same SQL and return the same
    rows (by name and by position) as sqlite3, and raise sqlite3's exceptions."""
    def connect(self) -> Any: ...                                 # context manager, for reads
    def transaction(self) -> Any: ...                             # context manager, one writer per workshop
    def not_null_columns(self, table: str) -> set[str]: ...
    def search(self, q: str, kinds: list[str] | None, limit: int) -> list[dict[str, Any]]: ...
    def after_commit(self, fn: Callable[[], None]) -> None: ...    # at once when no transaction is open


_backend: Backend | None = None


def set_backend(b: Backend | None) -> None:
    global _backend
    _backend = b


def backend() -> Backend | None:
    return _backend

MIGRATIONS: list[str] = [
    # 1 — initial schema
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

    CREATE TABLE printers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('resin','fdm')),
        manufacturer TEXT, model TEXT, catalog_id TEXT, serial TEXT,
        build_x REAL, build_y REAL, build_z REAL,
        specs TEXT NOT NULL DEFAULT '{}',
        connection TEXT NOT NULL DEFAULT '{"type":"none"}',
        power_w REAL, purchase_price REAL, lifetime_hours REAL,
        hours_used REAL NOT NULL DEFAULT 0,
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE printer_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        printer_id INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
        ts REAL NOT NULL, kind TEXT NOT NULL, message TEXT, data TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_printer_events ON printer_events(printer_id, ts);

    CREATE TABLE materials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('resin','filament')),
        brand TEXT, name TEXT NOT NULL, color TEXT, color_hex TEXT,
        material_type TEXT,
        diameter_mm REAL, density_g_cm3 REAL,
        price REAL, package_size REAL,
        quantity REAL NOT NULL DEFAULT 0,
        low_stock_threshold REAL,
        properties TEXT NOT NULL DEFAULT '{}',
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE inventory_movements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        ts REAL NOT NULL, delta REAL NOT NULL, reason TEXT, print_id INTEGER, actor TEXT
    );
    CREATE INDEX idx_movements ON inventory_movements(material_id, ts);

    CREATE TABLE profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        printer_id INTEGER REFERENCES printers(id) ON DELETE CASCADE,
        material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
        params TEXT NOT NULL DEFAULT '{}',
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE consumables (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'u',
        unit_cost REAL NOT NULL DEFAULT 0,
        quantity REAL NOT NULL DEFAULT 0,
        per_print_resin REAL NOT NULL DEFAULT 0,
        per_print_fdm REAL NOT NULL DEFAULT 0,
        low_stock_threshold REAL,
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE models (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, category TEXT, source TEXT, source_url TEXT, license TEXT,
        description TEXT, tags TEXT NOT NULL DEFAULT '[]',
        file_path TEXT, file_name TEXT, file_format TEXT, file_size INTEGER, sha256 TEXT,
        thumbnail_path TEXT,
        stats TEXT NOT NULL DEFAULT '{}',
        analysis TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_models_sha ON models(sha256);
    CREATE INDEX idx_models_cat ON models(category);

    CREATE TABLE prints (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        printer_id INTEGER REFERENCES printers(id) ON DELETE SET NULL,
        model_id INTEGER REFERENCES models(id) ON DELETE SET NULL,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK (status IN ('planned','printing','success','failed','cancelled')),
        started_at REAL, ended_at REAL, duration_s REAL,
        material_used REAL, stock_deducted INTEGER NOT NULL DEFAULT 0,
        params TEXT NOT NULL DEFAULT '{}',
        cost TEXT,
        result_notes TEXT, failure_reason TEXT,
        source TEXT NOT NULL DEFAULT 'manual',
        external_task_id TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_prints_status ON prints(status);
    CREATE INDEX idx_prints_started ON prints(started_at);

    CREATE TABLE print_photos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        print_id INTEGER NOT NULL REFERENCES prints(id) ON DELETE CASCADE,
        path TEXT NOT NULL, caption TEXT, created_at REAL NOT NULL
    );

    CREATE TABLE notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL, level TEXT NOT NULL, title TEXT NOT NULL, body TEXT,
        source TEXT, read INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_notif ON notifications(read, ts);

    CREATE TABLE automations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        trigger TEXT NOT NULL, conditions TEXT NOT NULL DEFAULT '[]', actions TEXT NOT NULL DEFAULT '[]',
        last_run_at REAL, last_status TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE automation_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        automation_id INTEGER NOT NULL REFERENCES automations(id) ON DELETE CASCADE,
        ts REAL NOT NULL, status TEXT NOT NULL, message TEXT
    );

    CREATE TABLE conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL, provider_id TEXT,
        native TEXT NOT NULL DEFAULT '[]',
        native_provider TEXT,
        pending TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL
    );
    CREATE INDEX idx_messages ON messages(conversation_id, id);

    CREATE TABLE attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        file_name TEXT NOT NULL, mime TEXT, path TEXT NOT NULL, size INTEGER, created_at REAL NOT NULL
    );

    CREATE TABLE memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL DEFAULT 'general',
        content TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'user',
        pinned INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}'
    );

    CREATE VIRTUAL TABLE search_index USING fts5(
        kind UNINDEXED, ref_id UNINDEXED, title, body,
        tokenize = 'unicode61 remove_diacritics 2'
    );
    """,
    # 2 — camera settings per printer + timelapses
    """
    ALTER TABLE printers ADD COLUMN camera TEXT NOT NULL DEFAULT '{}';

    CREATE TABLE timelapses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        printer_id INTEGER REFERENCES printers(id) ON DELETE CASCADE,
        print_id INTEGER REFERENCES prints(id) ON DELETE SET NULL,
        name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('recording','encoding','done','failed','cancelled')),
        mode TEXT NOT NULL CHECK (mode IN ('interval','layer')),
        interval_s REAL, every_n_layers INTEGER, delay_s REAL NOT NULL DEFAULT 0,
        fps INTEGER NOT NULL DEFAULT 30, rotate INTEGER NOT NULL DEFAULT 0,
        keep_frames INTEGER NOT NULL DEFAULT 0,
        frames INTEGER NOT NULL DEFAULT 0,
        started_at REAL, ended_at REAL,
        video_path TEXT, poster_path TEXT, size INTEGER, duration_s REAL,
        error TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_timelapses_printer ON timelapses(printer_id, created_at);
    CREATE INDEX idx_timelapses_print ON timelapses(print_id);
    """,
    # 3 — print queue, maintenance tracking, post-processing timers
    """
    CREATE TABLE queue_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        printer_id INTEGER REFERENCES printers(id) ON DELETE SET NULL,
        kind TEXT NOT NULL CHECK (kind IN ('resin','fdm')),
        model_id INTEGER REFERENCES models(id) ON DELETE SET NULL,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        file_name TEXT, file_size INTEGER,
        printer_file TEXT, printer_file_printer_id INTEGER,
        quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
        done_count INTEGER NOT NULL DEFAULT 0,
        material_estimate REAL, duration_estimate_s REAL,
        urgent INTEGER NOT NULL DEFAULT 0,
        position REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL CHECK (status IN ('queued','launching','printing','done','cancelled')),
        due_at REAL, notes TEXT,
        current_print_id INTEGER REFERENCES prints(id) ON DELETE SET NULL,
        last_result TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_queue_status ON queue_items(status, urgent, position);

    CREATE TABLE maintenance_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        printer_id INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        component TEXT,
        metric TEXT NOT NULL CHECK (metric IN ('hours','prints','layers','days')),
        interval REAL NOT NULL CHECK (interval > 0),
        warn_pct REAL NOT NULL DEFAULT 90 CHECK (warn_pct > 0 AND warn_pct <= 100),
        baseline REAL NOT NULL DEFAULT 0,
        last_done_at REAL,
        notified TEXT,
        consumable_id INTEGER REFERENCES consumables(id) ON DELETE SET NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_maint_printer ON maintenance_tasks(printer_id);

    CREATE TABLE maintenance_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER REFERENCES maintenance_tasks(id) ON DELETE SET NULL,
        printer_id INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
        ts REAL NOT NULL, name TEXT NOT NULL,
        metric TEXT, usage REAL,
        cost REAL, notes TEXT, consumable_id INTEGER
    );
    CREATE INDEX idx_maint_log ON maintenance_log(printer_id, ts);

    CREATE TABLE postprocess_presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        step TEXT NOT NULL CHECK (step IN ('wash','dry','cure','other')),
        duration_s REAL NOT NULL CHECK (duration_s > 0),
        material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE postprocess_timers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        group_id TEXT NOT NULL, seq INTEGER NOT NULL DEFAULT 0,
        print_id INTEGER REFERENCES prints(id) ON DELETE SET NULL,
        label TEXT NOT NULL,
        step TEXT NOT NULL CHECK (step IN ('wash','dry','cure','other')),
        duration_s REAL NOT NULL CHECK (duration_s > 0),
        status TEXT NOT NULL CHECK (status IN ('pending','running','paused','done','cancelled')),
        started_at REAL, ends_at REAL, remaining_s REAL, finished_at REAL,
        notes TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_pp_status ON postprocess_timers(status, ends_at);
    CREATE INDEX idx_pp_print ON postprocess_timers(print_id);
    CREATE INDEX idx_pp_group ON postprocess_timers(group_id, seq);
    """,
    # 4 — camera failure watch
    """
    CREATE TABLE watch_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        printer_id INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
        print_id INTEGER REFERENCES prints(id) ON DELETE SET NULL,
        ts REAL NOT NULL, layer INTEGER,
        method TEXT NOT NULL CHECK (method IN ('local','ai')),
        verdict TEXT NOT NULL CHECK (verdict IN ('ok','suspect','failed','unclear','error')),
        confidence REAL, reason TEXT, metrics TEXT NOT NULL DEFAULT '{}',
        image TEXT, alerted INTEGER NOT NULL DEFAULT 0, dismissed INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_watch ON watch_checks(printer_id, ts);
    CREATE INDEX idx_watch_print ON watch_checks(print_id);
    """,
    # 5 — workshop planner: where a queue item's duration comes from
    """
    ALTER TABLE queue_items ADD COLUMN duration_source TEXT;
    """,
    # 6 — what each machine reports about itself (firmware, protocol version, model, features)
    """
    ALTER TABLE printers ADD COLUMN detected TEXT;
    """,
    # 7 — slicing: PRINT OS slicer presets, links to printers / materials, slicing jobs
    """
    CREATE TABLE slicer_presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        engine TEXT NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('machine','process','filament')),
        name TEXT NOT NULL,
        inherits TEXT,
        overrides TEXT NOT NULL DEFAULT '{}',
        origin TEXT NOT NULL DEFAULT 'printos',
        notes TEXT,
        status TEXT NOT NULL DEFAULT 'unchecked',
        status_message TEXT,
        checked_version TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL,
        UNIQUE (engine, type, name)
    );

    CREATE TABLE slicer_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        engine TEXT NOT NULL,
        entity TEXT NOT NULL CHECK (entity IN ('printer','material','profile')),
        entity_id INTEGER NOT NULL,
        preset_type TEXT NOT NULL CHECK (preset_type IN ('machine','process','filament')),
        preset TEXT NOT NULL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL,
        UNIQUE (engine, entity, entity_id, preset_type)
    );

    CREATE TABLE slice_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        engine TEXT NOT NULL,
        engine_version TEXT,
        name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('draft','queued','running','done','error','cancelled')),
        models TEXT NOT NULL DEFAULT '[]',
        printer_id INTEGER REFERENCES printers(id) ON DELETE SET NULL,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        presets TEXT NOT NULL DEFAULT '{}',
        overrides TEXT NOT NULL DEFAULT '{}',
        options TEXT NOT NULL DEFAULT '{}',
        job_id TEXT, progress REAL, message TEXT,
        stats TEXT, outputs TEXT, warnings TEXT,
        error TEXT, error_code INTEGER,
        actor TEXT, started_at REAL, finished_at REAL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE INDEX idx_slice_jobs ON slice_jobs(status, created_at);
    """,
]


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(get_settings().db_path, timeout=30, isolation_level=None,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    # WAL + NORMAL: no fsync on each commit (only at checkpoints). The database cannot be corrupted; after a
    # power cut or OS crash the last fraction of a second of changes can be lost (an app crash loses nothing).
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


_local = threading.local()


def _thread_conn() -> sqlite3.Connection:
    """This thread's connection to the current database (reopened if the data folder changed)."""
    path = str(get_settings().db_path)
    conn = getattr(_local, "conn", None)
    if conn is None or _local.path != path:
        if conn is not None:
            conn.close()
        conn = _connect()
        _local.conn, _local.path = conn, path
    elif conn.in_transaction:
        conn.execute("ROLLBACK")  # never carry an open transaction into new work
    return conn


def close_thread_connection() -> None:
    """Closes this thread's connection (it is reopened on next use)."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Connection for reads (this thread's, kept open)."""
    if _backend is not None:
        with _backend.connect() as c:
            yield c
        return
    yield _thread_conn()


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Serialised write transaction."""
    if _backend is not None:
        with _backend.transaction() as c:
            yield c
        return
    with WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def after_commit(fn: Callable[[], None]) -> None:
    """Announce a change once it can be read by others. Local engine: callers announce after their own
    transaction, so at once."""
    if _backend is not None:
        _backend.after_commit(fn)
    else:
        fn()


def init_db() -> None:
    s = get_settings()
    s.ensure()
    with WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in _split_sql(sql):
                        conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {i}")
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
        finally:
            conn.close()


def not_null_columns(table: str) -> set[str]:
    if _backend is not None:
        return _backend.not_null_columns(table)
    with connect() as c:
        return {r["name"] for r in c.execute(f"PRAGMA table_info({table})") if r["notnull"]}


def schema_version() -> int:
    with connect() as c:
        return c.execute("PRAGMA user_version").fetchone()[0]


def _split_sql(sql: str) -> list[str]:
    stmts, buf = [], []
    for line in sql.splitlines():
        buf.append(line)
        joined = "\n".join(buf).strip()
        if joined.endswith(";") and sqlite3.complete_statement(joined):
            stmts.append(joined)
            buf = []
    rest = "\n".join(buf).strip()
    if rest:
        stmts.append(rest)
    return [s for s in stmts if s.strip(" ;\n")]


# ---------------------------------------------------------------- helpers

def now() -> float:
    return time.time()


def row_to_dict(row: sqlite3.Row | None, json_fields: Iterable[str] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for f in json_fields:
        if f in d and isinstance(d[f], str):
            try:
                d[f] = json.loads(d[f])
            except json.JSONDecodeError:
                pass
    return d


def get_setting(key: str, default: Any = None) -> Any:
    with connect() as c:
        r = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def set_setting(key: str, value: Any) -> None:
    with transaction() as c:
        c.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))


def audit(actor: str, action: str, details: dict[str, Any] | None = None) -> None:
    with transaction() as c:
        c.execute("INSERT INTO audit_log(ts, actor, action, details) VALUES (?,?,?,?)",
                  (now(), actor, action, json.dumps(details or {}, default=str)))
