"""What the link must remember between two starts: who we are associated with, the events the cloud has not
acknowledged, the commands already carried out, the prints being prepared for it, the films to bring up, the works
it was given and what is left to copy of the library. A file of its own (bridge.db), next to the engine's database,
which is left as it is. The private key is not here but in the engine's credential store."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from ..core.config import get_settings
from .protocol import DEFAULT_POLICY

KEY_SECRET = "bridge:key"
MAX_LOG_EVENTS = 2000            # connected / unreachable lines kept while offline; prints are all kept
MAX_CHECKS = 100                 # checks of the failure watch that raised no alert, the same
KEPT_DAYS, MAX_KEPT = 35, 20000  # what the cloud has acknowledged: told again if it comes back from a backup (resume)
MAX_BATCH = 400 * 1024           # of what goes in one message (protocol.MAX_MESSAGE), with some room to spare

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, type TEXT NOT NULL, ref TEXT, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS told (seq INTEGER PRIMARY KEY, ts REAL NOT NULL, type TEXT NOT NULL, ref TEXT, data TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sent_prints (id TEXT PRIMARY KEY, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, name TEXT NOT NULL, at REAL NOT NULL, result TEXT);
CREATE TABLE IF NOT EXISTS print_jobs (job TEXT PRIMARY KEY, print_id INTEGER NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS films (ref TEXT PRIMARY KEY, timelapse_id INTEGER NOT NULL, state TEXT NOT NULL, content TEXT);
CREATE TABLE IF NOT EXISTS works (job TEXT PRIMARY KEY, label TEXT NOT NULL, spec TEXT NOT NULL, at REAL NOT NULL, outcome TEXT);
CREATE TABLE IF NOT EXISTS copies (job TEXT PRIMARY KEY, total INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS copy_items (number INTEGER PRIMARY KEY, kind TEXT NOT NULL, row_id INTEGER NOT NULL);
"""
# state of a film: open (being recorded or encoded), ready (to bring up), over (kept there, or it stays here)
# outcome of a work: how it ended (protocol.WorkEnd), until the cloud has it
# copies: the one asked by the cloud, if any; copy_items: what is left of it


_OF_ONE_ASSOCIATION = ("outbox", "told", "sent_prints", "commands", "print_jobs", "films", "works", "copies", "copy_items")


def _from_now() -> float:
    """A moment later than all that is already dated: on Windows, the clock may move every 16 ms only."""
    before = time.time()
    while (now := time.time()) == before:
        time.sleep(0.001)
    return now


class BridgeStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        path = get_settings().data_dir / "bridge.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        self._c.execute("PRAGMA journal_mode = WAL")
        self._c.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._c.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                yield self._c
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise

    # ---- association and choices made on this Bridge
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            r = self._c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, key: str, value: Any) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (key, json.dumps(value)))

    @property
    def link(self) -> dict[str, Any] | None:
        """{"cloud", "device_id", "workspace", "organization", "since", "epoch"}"""
        return self.get("link")

    def associate(self, link: dict[str, Any]) -> None:
        """A new association starts a new journal: nothing recorded for another workspace may reach this one."""
        since = _from_now()
        with self._tx() as c:
            for t in _OF_ONE_ASSOCIATION:
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO meta(key, value) VALUES ('link', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (json.dumps(link | {"epoch": uuid.uuid4().hex, "since": since}),))

    def forget(self) -> None:
        with self._tx() as c:
            for t in _OF_ONE_ASSOCIATION:
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM meta WHERE key = 'link'")

    @property
    def policy(self) -> dict[str, bool]:
        return DEFAULT_POLICY | self.get("policy", {})

    def allow(self, what: str, yes: bool) -> None:
        if what not in DEFAULT_POLICY:
            raise ValueError(what)
        if what == "timelapses" and yes and not self.policy[what]:
            self.set("films_since", _from_now())            # what was filmed before stays in the workshop
        self.set("policy", self.get("policy", {}) | {what: yes})
        if what == "failure_watch" and not yes:
            with self._tx() as c:
                c.execute("DELETE FROM outbox WHERE type = 'watch'")
                c.execute("DELETE FROM told WHERE type = 'watch'")

    def update(self, key: str, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Changes a small table kept under one name, without losing what another thread writes there."""
        with self._lock:
            self.set(key, change(dict(self.get(key, {}))))

    # ---- said by another command to the Bridge that runs
    def printer_changed(self, printer_id: int) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, 'true')", (f"changed:{int(printer_id)}",))

    def changed_printers(self) -> list[int]:
        """Each one is said once."""
        with self._lock:
            keys = [r[0] for r in self._c.execute("SELECT key FROM meta WHERE key LIKE 'changed:%'")]
        for k in keys:
            with self._tx() as c:
                c.execute("DELETE FROM meta WHERE key = ?", (k,))
        return [int(k.partition(":")[2]) for k in keys]

    # ---- events waiting for the cloud
    def add_print(self, record: dict[str, Any]) -> bool:
        """The latest state of a print replaces the ones still waiting. False: nothing new."""
        content = json.dumps(record, sort_keys=True)
        with self._tx() as c:
            r = c.execute("SELECT content FROM sent_prints WHERE id = ?", (record["id"],)).fetchone()
            if r and r[0] == content:
                return False
            c.execute("INSERT INTO sent_prints(id, content) VALUES (?, ?) "
                      "ON CONFLICT(id) DO UPDATE SET content = excluded.content", (record["id"], content))
            moved = c.execute("DELETE FROM outbox WHERE type = 'print' AND ref = ?", (record["id"],)).rowcount
            c.execute("INSERT INTO outbox(ts, type, ref, data) VALUES (?, 'print', ?, ?)",
                      (time.time(), record["id"], json.dumps(record)))
            if moved:                                # its alerts are told after it, or they would not find it
                last = c.execute("SELECT MAX(seq) FROM outbox").fetchone()[0]
                about = "type = 'watch' AND ref IS NOT NULL AND seq < ? AND json_extract(data, '$.print') = ?"
                c.execute(f"INSERT INTO outbox(ts, type, ref, data) SELECT ts, type, ref, data FROM outbox WHERE {about} ORDER BY seq", (last, record["id"]))
                c.execute(f"DELETE FROM outbox WHERE {about}", (last, record["id"]))
        return True

    def add_check(self, record: dict[str, Any]) -> None:
        """A check of the failure watch. Alerts are all kept (`ref`: the check); of the others, the last ones."""
        ref = record["id"] if record.get("kind") or record["dismissed"] else None
        with self._tx() as c:
            told = c.execute("SELECT ts, data FROM outbox WHERE type = 'watch' AND ref = ?", (ref,)).fetchone() if ref else None
            if told:                                 # dismissed before it could be told
                record = json.loads(told["data"]) | {"dismissed": record["dismissed"]}
                c.execute("DELETE FROM outbox WHERE type = 'watch' AND ref = ?", (ref,))
            c.execute("INSERT INTO outbox(ts, type, ref, data) VALUES (?, 'watch', ?, ?)", (told["ts"] if told else time.time(), ref, json.dumps(record)))
            c.execute("DELETE FROM outbox WHERE type = 'watch' AND ref IS NULL AND seq <= (SELECT seq FROM outbox "
                      "WHERE type = 'watch' AND ref IS NULL ORDER BY seq DESC LIMIT 1 OFFSET ?)", (MAX_CHECKS,))

    def add_log(self, entry: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO outbox(ts, type, data) VALUES (?, 'printer_log', ?)", (time.time(), json.dumps(entry)))
            c.execute("DELETE FROM outbox WHERE type = 'printer_log' AND seq <= (SELECT seq FROM outbox "
                      "WHERE type = 'printer_log' ORDER BY seq DESC LIMIT 1 OFFSET ?)", (MAX_LOG_EVENTS,))

    def waiting(self, after: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._c.execute("SELECT seq, ts, type, data FROM outbox WHERE seq > ? ORDER BY seq LIMIT ?",
                                   (after, limit)).fetchall()
        out, size = [], 0
        for r in rows:
            size += len(r["data"].encode())
            if out and size > MAX_BATCH:
                break
            out.append({"seq": r["seq"], "ts": r["ts"], "type": r["type"], "data": json.loads(r["data"])})
        return out

    def count(self) -> int:
        with self._lock:
            return self._c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def acknowledged(self, seq: int) -> None:
        with self._tx() as c:
            now = time.time()
            c.execute("INSERT OR REPLACE INTO told(seq, ts, type, ref, data, at) SELECT seq, ts, type, ref, data, ? FROM outbox "
                      "WHERE seq <= ? AND NOT (type = 'watch' AND ref IS NULL)", (now, seq))
            c.execute("DELETE FROM outbox WHERE seq <= ?", (seq,))
            c.execute("DELETE FROM told WHERE at < ? OR seq <= (SELECT seq FROM told ORDER BY seq DESC LIMIT 1 OFFSET ?)", (now - KEPT_DAYS * 86400, MAX_KEPT))

    def resume(self, acked: int) -> int:
        """At each connection, the last event the cloud has. When it had more before, it was restored from a backup: what came
        after is waiting again, under the same numbers, and the films it may have lost are offered to it. How many events."""
        with self._tx() as c:
            again = c.execute("INSERT OR IGNORE INTO outbox(seq, ts, type, ref, data) SELECT seq, ts, type, ref, data FROM told WHERE seq > ?", (acked,)).rowcount
            c.execute("DELETE FROM told WHERE seq > ?", (acked,))
            if again:
                c.execute("UPDATE films SET state = 'ready' WHERE state = 'over' AND json_extract(content, '$.sha256') IS NOT NULL")
        self.acknowledged(acked)
        return again

    # ---- prints asked from the cloud, until their outcome is in the journal
    def add_print_job(self, job: str, print_id: int) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO print_jobs(job, print_id, state) VALUES (?, ?, 'preparing')", (job, print_id))

    def print_starts(self, job: str) -> bool:
        """The machine is about to be told. False: this print was forgotten with its association."""
        with self._tx() as c:
            return c.execute("UPDATE print_jobs SET state = 'starting' WHERE job = ?", (job,)).rowcount == 1

    def end_print_job(self, job: str, outcome: dict[str, Any]) -> None:
        with self._tx() as c:
            if c.execute("DELETE FROM print_jobs WHERE job = ?", (job,)).rowcount:
                c.execute("INSERT INTO outbox(ts, type, data) VALUES (?, 'print_job', ?)", (time.time(), json.dumps(outcome)))

    def print_jobs(self) -> list[tuple[str, int, str]]:
        with self._lock:
            return [tuple(r) for r in self._c.execute("SELECT job, print_id, state FROM print_jobs").fetchall()]

    # ---- timelapses, from the moment they are shared
    def follow_film(self, ref: str, timelapse_id: int) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO films(ref, timelapse_id, state) VALUES (?, ?, 'open') ON CONFLICT DO NOTHING", (ref, timelapse_id))

    def films(self, state: str) -> list[tuple[str, int]]:
        with self._lock:
            return [tuple(r) for r in self._c.execute("SELECT ref, timelapse_id FROM films WHERE state = ? ORDER BY timelapse_id", (state,)).fetchall()]

    def film(self, ref: str) -> tuple[str, dict[str, Any] | None] | None:
        """(state, what the cloud was last told of it)"""
        with self._lock:
            r = self._c.execute("SELECT state, content FROM films WHERE ref = ?", (ref,)).fetchone()
        return (r[0], json.loads(r[1]) if r[1] else None) if r else None

    def tell_film(self, record: dict[str, Any], state: str) -> None:
        """As for a print, the latest state replaces the ones still waiting."""
        ref, content = record["id"], json.dumps(record, sort_keys=True)
        with self._tx() as c:
            r = c.execute("SELECT content FROM films WHERE ref = ? AND state <> 'over'", (ref,)).fetchone()
            if r is None:
                return
            c.execute("UPDATE films SET state = ?, content = ? WHERE ref = ?", (state, content, ref))
            if r[0] != content:
                c.execute("DELETE FROM outbox WHERE type = 'film' AND ref = ?", (ref,))
                c.execute("INSERT INTO outbox(ts, type, ref, data) VALUES (?, 'film', ?, ?)", (time.time(), ref, content))

    def end_film(self, ref: str) -> None:
        with self._tx() as c:
            c.execute("UPDATE films SET state = 'over' WHERE ref = ?", (ref,))

    def films_to_bring(self) -> list[tuple[str, int]]:
        """Those the cloud already knows it is about to receive."""
        with self._lock:
            return [tuple(r) for r in self._c.execute("SELECT ref, timelapse_id FROM films WHERE state = 'ready' AND NOT EXISTS "
                                                      "(SELECT 1 FROM outbox o WHERE o.type = 'film' AND o.ref = films.ref) ORDER BY timelapse_id").fetchall()]

    # ---- works given by the cloud, until it has what came out of them
    def add_work(self, job: str, label: str, spec: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO works(job, label, spec, at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING", (job, label, json.dumps(spec), time.time()))

    def works(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._c.execute("SELECT job, label, spec, outcome FROM works ORDER BY at, rowid").fetchall()]

    def work_ended(self, job: str, outcome: dict[str, Any] | None) -> None:
        """None: to be carried out again."""
        with self._tx() as c:
            c.execute("UPDATE works SET outcome = ? WHERE job = ?", (outcome and json.dumps(outcome), job))

    def end_work(self, job: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM works WHERE job = ?", (job,))

    # ---- the library being copied to the workspace: one copy at a time
    def begin_copy(self, job: str, items: list[tuple[str, int]]) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM copies")
            c.execute("DELETE FROM copy_items")
            c.execute("INSERT INTO copies(job, total) VALUES (?, ?)", (job, len(items)))
            c.executemany("INSERT INTO copy_items(number, kind, row_id) VALUES (?, ?, ?)", [(n, *x) for n, x in enumerate(items, 1)])

    def copy(self) -> dict[str, Any] | None:
        """The one under way: what comes next in it (number None: nothing any more) and how much is left."""
        with self._lock:
            r = self._c.execute("SELECT job, total, number, kind, row_id, (SELECT COUNT(*) FROM copy_items) AS left FROM copies "
                                "LEFT JOIN copy_items ON number = (SELECT MIN(number) FROM copy_items)").fetchone()
        return dict(r) if r else None

    def copied(self, job: str, number: int) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM copy_items WHERE number = ? AND EXISTS (SELECT 1 FROM copies WHERE job = ?)", (number, job))

    def end_copy(self, job: str) -> None:
        with self._tx() as c:
            if c.execute("DELETE FROM copies WHERE job = ?", (job,)).rowcount:
                c.execute("DELETE FROM copy_items")

    # ---- commands: one identifier is carried out once
    def begin_command(self, id_: str, name: str) -> tuple[bool, dict[str, Any] | None]:
        """(True, None): never seen, go ahead. (False, result): already received (result None: outcome unknown)."""
        with self._tx() as c:
            r = c.execute("SELECT result FROM commands WHERE id = ?", (id_,)).fetchone()
            if r:
                return False, json.loads(r[0]) if r[0] else None
            c.execute("INSERT INTO commands(id, name, at) VALUES (?, ?, ?)", (id_, name, time.time()))
            c.execute("DELETE FROM commands WHERE at < ?", (time.time() - 30 * 86400,))
        return True, None

    def end_command(self, id_: str, result: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute("UPDATE commands SET result = ? WHERE id = ?", (json.dumps(result), id_))
