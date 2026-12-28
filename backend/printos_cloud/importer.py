"""Brings the workshop of a desktop application into a workspace, from the file it prepares (printos.modules.transfer).

The file is checked as anything received from outside, then everything is written in one transaction. The check asked
first is that same transaction, cancelled at the end: what it announces is what will happen. Rows get new numbers
(numbers are shared by all workspaces), and every link between them is rewritten. A machine or a print that a Bridge
already reported is recognised and completed, not doubled.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import re
import threading
import zlib
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from printos.api.schemas import CostSettings
from printos.bridge.protocol import ref
from printos.core import db as engine_db
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.modules.services import TERMINAL, clean_params
from printos.modules import maintenance
from printos.modules.transfer import FORMAT, LEFT, TABLES, VERSION, Table
from printos.slicing.base import SlicerError
from printos.slicing.profiles import parse_ref, validate_values

from .access import WORKSPACE, Access
from .accounts import limit
from .context import Service, User, client_ip, current_user, require, security_log, service
from .entitlements import LimitReached, hold_local_rows, require_room, used

workspace = APIRouter()          # /api/w/{id}/cloud/import
MAX_FILE, MAX_CONTENT = 8 << 20, 32 << 20            # compressed, then read: about 100,000 prints
MAX_LISTS = 1_500_000                                # lists and objects cost far more memory than their text
_AT_ONCE = threading.BoundedSemaphore(2)             # each may hold a few hundred megabytes for some seconds
MAX_TEXT, MAX_ROWS = 200_000, 400_000
_KNOWN_LEFT = {*LEFT, "prints_running", "timers_running"}
_INTEGERS = {"bigint": 2 ** 53, "integer": 2 ** 31 - 1}
_NUMBER = re.compile(r"#(\d+)")                       # of a print, in the reason of a stock movement
NOT_A_FILE = N_("Ce fichier n'est pas un fichier préparé par PRINT OS pour le cloud.")

Rows = list[dict[str, Any]]


class Cancelled(Exception):
    """The check is over: nothing it wrote is kept."""


# ------------------------------------------------------------------ reading the file

def _open(raw: bytes) -> dict[str, Any]:
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        text = d.decompress(raw, MAX_CONTENT)
        if d.unconsumed_tail:
            raise HTTPException(413, tr("Fichier trop volumineux."))
        if text.count(b"[") + text.count(b"{") > MAX_LISTS:
            raise HTTPException(413, tr("Fichier trop volumineux."))
        data = json.loads(text, parse_constant=_no_constant) if d.eof else None
    except (zlib.error, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("tables"), dict):
        raise ValueError(tr(NOT_A_FILE))
    version, schema = data.get("version"), data.get("schema_version")
    if version != VERSION or not isinstance(schema, int) or schema > len(engine_db.MIGRATIONS):
        raise ValueError(tr("Ce fichier vient d'une version plus récente de PRINT OS que ce service."))
    return data


def _no_constant(_: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def _bad(table: str, column: str) -> ValueError:
    return ValueError(tr("Fichier illisible : valeur inattendue ({0}).", f"{table}.{column}"))


def _clean(o: Any) -> Any:
    if isinstance(o, str):
        return o.replace("\0", "")
    if isinstance(o, dict):
        return {_clean(k): _clean(v) for k, v in o.items()}
    return [_clean(x) for x in o] if isinstance(o, list) else o


def _json_text(v: str) -> str:
    """JSON as PostgreSQL accepts it: no NaN, no null character, no half of a character."""
    d = json.loads(v, parse_constant=_no_constant)
    if not isinstance(d, (dict, list)):
        raise ValueError
    return json.dumps(_clean(d), ensure_ascii=False, allow_nan=False)


def _value(v: Any, kind: str, is_json: bool, is_time: bool) -> Any:
    if kind == "text":
        if not isinstance(v, str) or len(v) > MAX_TEXT:
            raise ValueError
        v = _json_text(v) if is_json else v.replace("\0", "")
        v.encode()
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError
    if kind in _INTEGERS:
        if v != int(v) or abs(v) > _INTEGERS[kind]:
            raise ValueError
        return int(v)
    if abs(v) > 1e12 or is_time and not 0 <= v < 1e11:
        raise ValueError
    return float(v)


def _read(data: dict[str, Any], c: psycopg.Connection[Any]) -> dict[str, Rows]:
    """The rows of each table, each value of the type its column has here. Anything unknown is refused."""
    if set(data["tables"]) - set(TABLES):
        raise ValueError(tr("Ce fichier vient d'une version plus récente de PRINT OS que ce service."))
    types: dict[str, dict[str, tuple[str, bool]]] = {}
    for r in c.execute("SELECT table_name, column_name, data_type, is_nullable = 'NO' AND column_default IS NULL AS needed "
                       "FROM information_schema.columns WHERE table_schema = 'workshop'"):
        types.setdefault(r["table_name"], {})[r["column_name"]] = (r["data_type"], r["needed"])
    out: dict[str, Rows] = {}
    total = 0
    for name, t in TABLES.items():
        part = data["tables"].get(name, {"columns": ["id"], "rows": []})
        columns, rows = (part.get("columns"), part.get("rows")) if isinstance(part, dict) else (None, None)
        if not isinstance(columns, list) or not isinstance(rows, list) or not all(isinstance(x, str) for x in columns) \
                or len(set(columns)) != len(columns) or set(columns) - set(t.columns) or "id" not in columns:
            raise ValueError(tr(NOT_A_FILE))
        total += len(rows)
        if total > MAX_ROWS:
            raise HTTPException(413, tr("Fichier trop volumineux."))
        spec = [(x, types[name][x][0], x in t.repo.json_fields, x == "ts" or x.endswith(("_at", "_until"))) for x in columns]
        missing = {x for x, (_, needed) in types[name].items() if needed and x not in ("id", "workspace_id")}
        kept: Rows = []
        seen: set[int] = set()
        for row in rows:
            if not isinstance(row, list) or len(row) != len(spec):
                raise ValueError(tr(NOT_A_FILE))
            one: dict[str, Any] = {}
            for v, (column, kind, is_json, is_time) in zip(row, spec):
                if v is None:
                    continue                                    # the column's default, as when the row was created
                try:
                    one[column] = _value(v, kind, is_json, is_time)
                    if name == "prints" and column == "params":
                        one[column] = json.dumps(clean_params(json.loads(one[column])))
                except (ValueError, RecursionError, AttributeError, TypeError):
                    raise _bad(name, column) from None
            for x in ("id", *missing):
                if x not in one:
                    raise _bad(name, x)
            if one["id"] in seen or one["id"] < 1:
                raise _bad(name, "id")
            seen.add(one["id"])
            kept.append(one)
        out[name] = kept
    return out


# ------------------------------------------------------------------ writing

class Import:
    def __init__(self, c: Any, rows: dict[str, Rows], costs: Any) -> None:
        self.c, self.raw, self.rows, self.costs = c, c.raw, rows, costs
        self.numbers: dict[str, dict[int, int]] = {}        # table -> number in the file -> number here
        self.add: dict[str, int] = {}
        self.merged: dict[str, int] = {}
        self.kept: set[int] = set()                         # prints already here that took their material from here

    def run(self) -> None:
        before: dict[int, dict[str, float]] = {}
        for name, t in TABLES.items():
            self.numbers[name] = {}
            self._link(name, t)
            new = self.rows[name]
            if name == "printers":
                new = self._merge_printers(self._known("printer", name))
                before = {here: maintenance.counters(here) for here in self.hours}
            elif name == "prints":
                new = self._merge_prints(self._known("print", name))
            elif name == "printer_events":
                new = self._new_events()
            elif name == "slicer_presets":
                new = self._new_presets()
            elif name == "slicer_links":
                new = self._new_links()
            self._insert(name, t, new)
            if name == "prints":
                self._keep_intervals(before)
        self._costs()

    def _keep_intervals(self, before: dict[int, dict[str, float]]) -> None:
        """A machine already here now counts its past: a task planned here must not become due because of it."""
        for pid, was in before.items():
            now = maintenance.counters(pid)
            for metric in ("hours", "prints", "layers"):
                self.raw.execute("UPDATE workshop.maintenance_tasks SET baseline = baseline + %s WHERE printer_id = %s AND metric = %s",
                                 (now[metric] - was[metric], pid, metric))

    def _link(self, name: str, t: Table) -> None:
        """Every link rewritten with the numbers of here. A link to nothing (deleted there since) is left empty."""
        kept = []
        for r in self.rows[name]:
            for column, target in t.refs.items():
                if isinstance(target, tuple):
                    target = target[1].get(r[target[0]]) or ""
                    if not target:
                        raise _bad(name, column)
                if column in r and (n := self.numbers[target].get(r.pop(column))) is not None:
                    r[column] = n
            if all(x in r for x in t.needs):
                kept.append(r)
        self.rows[name] = kept
        prints = self.numbers.get("prints", {})
        if name == "printer_events":
            for r in kept:
                n = prints.get(json.loads(r.get("data", "{}")).get("print_id"))
                r["data"] = json.dumps({"print_id": n} if n else {})
        elif name == "inventory_movements":
            there = {n: old for old, n in prints.items()}
            for r in kept:
                if (n := r.get("print_id")) and r.get("reason"):
                    r["reason"] = _NUMBER.sub(lambda m, old=there[n], new=n: f"#{new}" if m[1] == str(old) else m[0], r["reason"], count=1)

    def _known(self, kind: str, name: str) -> dict[int, dict[str, Any]]:
        """Rows of the file that are here already, thanks to a Bridge: number in the file -> row here."""
        by_ref = {ref(r): r["id"] for r in self.rows[name]}
        found = self.raw.execute(f"SELECT l.ref AS local_ref, t.* FROM workshop.local_rows l JOIN workshop.{name} t ON t.id = l.row_id "
                                 "WHERE l.kind = %s AND l.ref = ANY(%s) ORDER BY t.id", (kind, list(by_ref))).fetchall()
        return {by_ref[r["local_ref"]]: r for r in found}

    def _complete(self, name: str, here: dict[str, Any], r: dict[str, Any], skip: tuple[str, ...] = (), **more: Any) -> None:
        """What is still empty here takes the value of the file; what was filled in here stays."""
        t = TABLES[name]
        new = {k: v for k, v in self._decoded(t, r).items() if here.get(k) in (None, "", "{}") and k != "id" and k not in skip} | more
        if new:
            t.repo.update(here["id"], new, self.c)
        self.numbers[name][r["id"]] = here["id"]

    def _merge_printers(self, known: dict[int, dict[str, Any]]) -> Rows:
        for r in self.rows["printers"]:
            if here := known.get(r["id"]):
                self._complete("printers", here, r)
        self.merged["printers"] = len(known)
        self.hours = {here["id"]: r.get("hours_used", 0.0) for r in self.rows["printers"] if (here := known.get(r["id"]))}
        return [r for r in self.rows["printers"] if r["id"] not in known]

    def _merge_prints(self, known: dict[int, dict[str, Any]]) -> Rows:
        counted: dict[int, float] = {}
        for r in self.rows["prints"]:
            here = known.get(r["id"])
            if not here:
                continue
            # a material chosen here, with its own stock, is kept as it is
            own = here["material_id"] is not None
            more = {"params": json.loads(r.get("params", "{}")) | json.loads(here["params"])}
            if here["status"] not in TERMINAL and r["status"] in TERMINAL:      # its Bridge has not said yet that it ended
                more |= {k: r[k] for k in ("status", "started_at", "ended_at", "duration_s", "failure_reason") if k in r}
            if not own and r.get("cost") and json.loads(here["cost"] or "{}").get("automatic"):
                more["cost"] = json.loads(r["cost"])        # counted there with the material, unknown to the Bridge
            self._complete("prints", here, r, ("material_id", "material_used", "stock_deducted") if own else (), **more)
            if not own and r.get("stock_deducted"):
                self.raw.execute("UPDATE workshop.prints SET stock_deducted = 1 WHERE id = %s", (here["id"],))
            if own:
                self.kept.add(here["id"])
            if here["printer_id"] and here["status"] in TERMINAL and here["duration_s"]:
                counted[here["printer_id"]] = counted.get(here["printer_id"], 0) + here["duration_s"] / 3600
        # hours of a machine already here: those of the file, plus what happened here that the file does not know
        for pid, there in self.hours.items():
            self.raw.execute("UPDATE workshop.printers SET hours_used = greatest(0, hours_used - %s) + %s WHERE id = %s",
                             (counted.get(pid, 0), there, pid))
        self.merged["prints"] = len(known)
        return [r for r in self.rows["prints"] if r["id"] not in known]

    def _new_events(self) -> Rows:
        """The log of a machine already here has what its Bridge reported since."""
        prints: set[tuple[str, Any]] = set()
        seen: dict[tuple[int, str], list[float]] = {}
        for e in self.raw.execute("SELECT printer_id, kind, ts, data FROM workshop.printer_events WHERE printer_id = ANY(%s) ORDER BY ts", (list(self.hours),)):
            prints.add((e["kind"], json.loads(e["data"]).get("print_id")))
            seen.setdefault((e["printer_id"], e["kind"]), []).append(e["ts"])

        def reported(r: dict[str, Any]) -> bool:
            if r["kind"].startswith("print."):
                return (r["kind"], json.loads(r["data"]).get("print_id")) in prints
            times = seen.get((r["printer_id"], r["kind"]), [])
            i = bisect.bisect_left(times, r["ts"] - 2)          # both note the time, one just after the other
            return i < len(times) and times[i] <= r["ts"] + 2
        return [r for r in self.rows["printer_events"] if not reported(r)]

    def _new_presets(self) -> Rows:
        """Only settings that a workspace may hold. The same preset is not added twice; another one of that name is renamed."""
        def content(r: dict[str, Any]) -> tuple[Any, ...]:
            return r.get("inherits"), json.loads(r["overrides"])
        here = {(r["engine"], r["type"], r["name"]): r for r in self.raw.execute("SELECT id, engine, type, name, inherits, overrides FROM workshop.slicer_presets").fetchall()}
        new = []
        for r in self.rows["slicer_presets"]:
            try:
                r["overrides"] = json.dumps(validate_values(r["engine"], r["type"], json.loads(r.get("overrides", "{}")), strict=False)[0])
            except (ValueError, SlicerError):
                raise _bad("slicer_presets", "overrides") from None
            name, n = r["name"], 1
            while (known := here.get((r["engine"], r["type"], r["name"]))) and content(known) != content(r):
                n += 1
                r["name"] = f"{name} ({n})"
            if known:
                self.numbers["slicer_presets"][r["id"]] = known["id"]
            else:
                here[(r["engine"], r["type"], r["name"])] = r
                new.append(r)
        return new

    def _new_links(self) -> Rows:
        """The presets of a machine or a material, unless some were chosen here already."""
        key = ("engine", "entity", "entity_id", "preset_type")
        here = {tuple(r[k] for k in key) for r in self.raw.execute("SELECT engine, entity, entity_id, preset_type FROM workshop.slicer_links").fetchall()}
        new = []
        for r in self.rows["slicer_links"]:
            try:
                kind, value = parse_ref(r["preset"])
            except ValueError:
                raise _bad("slicer_links", "preset") from None
            if kind == "printos":
                if (n := self.numbers["slicer_presets"].get(int(value))) is None:
                    continue
                r["preset"] = f"printos:{n}"
            if tuple(r[k] for k in key) not in here:
                new.append(r)
        return new

    def _insert(self, name: str, t: Table, rows: Rows) -> None:
        self.add[name] = len(rows)
        if name == "inventory_movements":
            for r in rows:
                if r.get("print_id") in self.kept:
                    r.pop("print_id")
        if not rows:
            return
        ids = [r["n"] for r in self.raw.execute("SELECT nextval(pg_get_serial_sequence(%s, 'id')) AS n FROM generate_series(1, %s)",
                                                (f"workshop.{name}", len(rows)))]
        groups: dict[tuple[str, ...], list[tuple[Any, ...]]] = {}
        for r, n in zip(rows, ids):
            self.numbers[name][r["id"]] = n
            values = {**r, "id": n}
            groups.setdefault(tuple(sorted(values)), []).append(tuple(values[k] for k in sorted(values)))
        with self.raw.cursor() as cur:
            for columns, values in groups.items():      # names from our own list, never from the file
                cur.executemany(f"INSERT INTO workshop.{name} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})", values)  # type: ignore[arg-type]
            if t.repo.kind and t.repo.index:
                full = self.raw.execute(f"SELECT t.* FROM workshop.{name} t JOIN unnest(%s::bigint[]) AS n(id) USING (id)", (ids,)).fetchall()  # type: ignore[arg-type]
                cur.executemany("INSERT INTO workshop.search_index(kind, ref_id, title, body) VALUES (%s, %s, %s, %s)",
                                [(t.repo.kind, r["id"], *t.repo.index(self._decoded(t, r))) for r in full])
        self._verify(name, rows, ids)

    @staticmethod
    def _decoded(t: Table, r: dict[str, Any]) -> dict[str, Any]:
        return {k: json.loads(v) if k in t.repo.json_fields and v else v for k, v in r.items()}

    def _verify(self, name: str, rows: Rows, ids: list[int]) -> None:
        """Read again what was just written: same number of rows, same totals."""
        total = {"materials": "quantity", "consumables": "quantity", "prints": "duration_s", "inventory_movements": "delta",
                 "printers": "hours_used"}.get(name)
        r = self.raw.execute(f"SELECT count(*) AS n, coalesce(sum({total or 0}), 0)::float8 AS total FROM workshop.{name} JOIN unnest(%s::bigint[]) AS n(id) USING (id)", (ids,)).fetchone()  # type: ignore[arg-type]
        there = math.fsum(x.get(total, 0) for x in rows) if total else 0
        if r["n"] != len(rows) or not math.isclose(r["total"], there, rel_tol=1e-9, abs_tol=1e-6):
            raise RuntimeError(f"import of {name}: {r['n']} rows, total {r['total']} instead of {len(rows)}, {there}")

    def remember(self) -> None:
        for name, t in TABLES.items():
            if t.followed:
                with self.raw.cursor() as cur:
                    cur.executemany("INSERT INTO workshop.local_rows(kind, ref, row_id, imported) VALUES (%s, %s, %s, true) "
                                    "ON CONFLICT (workspace_id, kind, row_id) DO UPDATE SET imported = true",
                                    [(t.followed, ref(r), self.numbers[name][r["id"]]) for r in self.rows[name]])

    def _costs(self) -> None:
        self.costs_taken = False
        if isinstance(self.costs, dict) and engine_db.get_setting("costs") is None:
            try:
                engine_db.set_setting("costs", CostSettings(**self.costs).model_dump())
                self.costs_taken = True
            except ValidationError as e:
                raise _bad("costs", str(e.errors()[0]["loc"][0])) from None


def _instant(v: Any) -> float | None:
    try:
        return _value(v, "double precision", False, True)
    except ValueError:
        return None


def _in_turn(raw: bytes, *args: Any) -> dict[str, Any]:
    if not _AT_ONCE.acquire(timeout=60):
        raise HTTPException(503, tr("D'autres imports sont en cours. Réessayez dans une minute."))
    try:
        return _import(raw, *args)
    finally:
        _AT_ONCE.release()


def _import(raw: bytes, a: Access, u: User, s: Service, ip: str, digest: str | None) -> dict[str, Any]:
    found = hashlib.sha256(raw).hexdigest()
    if digest is not None and digest != found:
        raise HTTPException(409, tr("Ce n'est pas le fichier qui a été vérifié."))
    data = _open(raw)
    problems: list[str] = []
    out: dict[str, Any] = {"digest": found, "problems": problems, "done": digest is not None,
                           "created_at": _instant(data.get("created_at")),
                           "left": {k: v for k, v in (data.get("left") or {}).items() if k in _KNOWN_LEFT and isinstance(v, int) and v > 0}
                           if isinstance(data.get("left"), dict) else {}}
    try:
        with engine_db.transaction() as c:
            c.execute("SET LOCAL statement_timeout = '120s'")
            hold_local_rows(c.raw)
            count = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("printers", "materials", "consumables", "prints")}
            job = Import(c, _read(data, c.raw), data.get("costs"))
            if any(c.raw.execute(f"SELECT 1 FROM workshop.local_rows l JOIN workshop.{name} t ON t.id = l.row_id WHERE l.imported AND l.kind = %s AND l.ref = ANY(%s) LIMIT 1",
                                 (t.followed, [ref(r) for r in job.rows[name]])).fetchone() for name, t in TABLES.items() if t.followed):
                problems.append(tr("Les données de cet ordinateur ont déjà été importées dans cet espace."))
            job.run()
            try:
                require_room(c.raw, a.plan, "printers", a.organization_id, adding=0)
            except LimitReached:
                problems.append(tr("Avec ce fichier, l'espace aurait {0} imprimantes ; la formule « {1} » en permet {2}.",
                                   used(c.raw, "printers", a.organization_id), a.plan.name, a.plan.limits["printers"]))
            job.remember()
            out |= {"add": job.add, "merged": {k: n for k, n in job.merged.items() if n}, "costs": job.costs_taken,
                    "existing": {k: n - job.merged.get(k, 0) for k, n in count.items() if n > job.merged.get(k, 0)}}
            if digest is None:
                raise Cancelled
            if problems:
                raise HTTPException(409, " ".join(problems))
            bus.broadcast({"type": "event", "name": "workshop.imported", "payload": {}})        # screens read again
            security_log(c.raw, "workspace.import", user=u.id, workspace=a.workspace_id, ip=ip, **job.add)
        s.computers.presets_changed(a.workspace_id)
    except Cancelled:
        pass
    except psycopg.errors.DeadlockDetected:
        raise HTTPException(409, tr("L'espace est en train d'être modifié. Réessayez.")) from None
    except (psycopg.errors.IntegrityError, psycopg.errors.DataError) as e:
        raise ValueError(tr("Fichier illisible : valeur inattendue ({0}).", f"{e.diag.table_name or '?'}.{e.diag.column_name or e.diag.constraint_name or '?'}")) from e
    return out


async def _receive(request: Request) -> bytes:
    parts, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_FILE:
            raise HTTPException(413, tr("Fichier trop volumineux."))
        parts.append(chunk)
    return b"".join(parts)


@workspace.post("/import/check")
async def check(request: Request, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """What the file would bring. Nothing is kept, neither the rows nor the file."""
    await run_in_threadpool(limit, s, f"import:{a.workspace_id}", 30, 3600)
    return await run_in_threadpool(_in_turn, await _receive(request), a, u, s, client_ip(request), None)


@workspace.post("/import/{digest}")
async def run(digest: str, request: Request, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """The same file, once a person has read what it brings (the digest says which one)."""
    await run_in_threadpool(limit, s, f"import:{a.workspace_id}", 30, 3600)
    return await run_in_threadpool(_in_turn, await _receive(request), a, u, s, client_ip(request), digest)
