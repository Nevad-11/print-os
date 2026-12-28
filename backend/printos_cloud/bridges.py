"""Bridges: association, the link each one keeps open, what they report, what they are asked.

The state of the links lives in this process: one instance of the service for now (docs/saas/architecture.md,
"More than one instance"). What must survive (last state, applied events, commands) is in the database.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
import sqlite3
import time
import uuid
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

import anyio
import psycopg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from psycopg.types.json import Jsonb
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from printos.bridge import protocol as p
from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.events import EVENT_TYPES, bus
from printos.core.i18n import tr
from printos.core.notify import notify
from printos.modules import autostart, registry, services
from printos.printers.adapters import AdapterError

from . import security
from .access import DEVICES, PRINTERS, READ, Access
from .accounts import _M, limit
from .context import Service, User, client_ip, visitor, current_user, require, security_log, service
from .copies import Copies
from .entitlements import LimitReached, hold_local_rows, require_room
from .films import Films
from .machines import Machines
from .prints import NoAnswer, Prints, Refused, proved
from .watch import STILL_NEWS, Watch
from .works import Works
from .workshop_models import WorkshopModels

log = logging.getLogger("printos.cloud.bridges")
CODE_MINUTES = 10
KEEP_LIVE_EVERY = 30.0          # seconds between two saves of an unchanged state
TENANT_FOR = 30.0
MACHINE_TIMEOUT, SCAN_TIMEOUT = 15.0, 45.0
AT_ONCE = 4                     # commands waiting for one Bridge; each holds a thread of the service
MESSAGES_PER_S, MESSAGES_BURST = 60.0, 300.0
EVENT_ATTEMPTS = 3

public = APIRouter()             # /api/bridge/…             called by the Bridge itself
workspace = APIRouter()          # /api/w/{id}/cloud/bridges  called by people


@dataclass
class Entry:
    """A printer of a workspace seen through a Bridge."""
    device_id: str
    local_id: str
    live: dict[str, Any]
    at: float


@dataclass
class Link:
    device_id: str
    workspace_id: str
    name: str
    policy: dict[str, bool]
    out: asyncio.Queue
    since: float = field(default_factory=time.time)
    skipped: list[str] = field(default_factory=list)       # printers beyond the plan's limit
    was_away: bool = False                                 # long enough for the workspace to have been told
    tenant: tenancy.Tenant | None = None                   # as it was at tenant_at: read again after a while
    tenant_at: float = 0.0


class Hub:
    def __init__(self, s: Service) -> None:
        self.s = s
        self.loop: asyncio.AbstractEventLoop | None = None
        self.links: dict[str, Link] = {}
        self._entries: dict[str, dict[int, Entry]] = {}    # workspace -> printer -> state
        self._saved: dict[int, tuple[float, str]] = {}
        self._waiting: dict[str, tuple[str, Future, bool]] = {}  # command -> (Bridge, answer, only read)
        self._failing: dict[str, tuple[int, int]] = {}           # Bridge -> (event this service fails to apply, how many times)
        self.prints, self.films, self.watch = Prints(s, self), Films(s, self), Watch(self)
        self.machines, self.works, self.copies = Machines(self), Works(s, self), Copies(s, self)
        self.models = WorkshopModels(s, self)

    # ---------------------------------------------------------------- printers seen from the engine (monitor.remote)
    def _of(self, workspace_id: str) -> dict[int, Entry]:
        known = self._entries.get(workspace_id)
        if known is None:
            with engine_db.connect() as c:
                rows = c.execute("SELECT printer_id, device_id, local_id, live, extract(epoch FROM live_at) AS at FROM device_printers").fetchall()
            known = {r["printer_id"]: Entry(r["device_id"], r["local_id"], json.loads(r["live"] or "{}"), float(r["at"] or 0)) for r in rows}
            self._entries[workspace_id] = known
        return known

    def _public(self, e: Entry | None) -> dict[str, Any]:
        if e is None:
            return {"online": None, "state": "unmonitored", "state_label": tr("Non connectée"), "connection": "none", "commands": []}
        link = self.links.get(e.device_id)
        if link is None:
            return {"online": None, "state": "bridge_offline", "state_label": tr("Bridge hors ligne"), "connection": "bridge",
                    "bridge": e.device_id, "commands": [], "last": e.live, "updated_at": e.at}
        # offered only if this Bridge's owner allowed it there; checked again by the Bridge
        commands = [x for x in e.live.get("commands") or [] if x in ("pause", "resume", "stop")]
        allowed = bool(link.policy.get("machine_control"))
        return e.live | {"connection": "bridge", "bridge": e.device_id, "commands": commands if allowed else [],
                         "control_locked": bool(commands) and not allowed,
                         "camera_locked": bool(e.live.get("has_camera")) and not link.policy.get("cameras"),
                         "timelapse_locked": bool(e.live.get("has_camera")) and not link.policy.get("timelapses"),
                         "watch_locked": bool(e.live.get("has_camera")) and not link.policy.get("failure_watch")}

    def entry(self, printer_id: int) -> Entry | None:
        return self._of(tenancy.current().id).get(printer_id)  # type: ignore[union-attr]

    def reach(self, printer_id: int, permission: str, refusal: str) -> tuple[Entry, Link]:
        """The connected Bridge that follows a printer, if its owner allows this. `refusal`: said otherwise, with its name."""
        registry.printers.get(printer_id)              # of this workspace, or not found
        e = self.entry(printer_id)
        if e is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        link = self.links.get(e.device_id)
        if link is None:
            raise AdapterError(tr("Bridge hors ligne"))
        if not link.policy.get(permission):
            raise AdapterError(tr(refusal, link.name))
        return e, link

    def status(self, printer_id: int) -> dict[str, Any]:
        return self._public(self.entry(printer_id))

    def all_status(self) -> dict[int, dict[str, Any]]:
        return {pid: self._public(e) for pid, e in self._of(tenancy.current().id).items()}  # type: ignore[union-attr]

    def command(self, printer_id: int, name: str) -> dict[str, Any]:
        """pause / resume / stop, on behalf of the person of the current request."""
        t = tenancy.current()
        assert t
        registry.printers.get(printer_id)
        e = self._of(t.id).get(printer_id)
        if e is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        if name not in self._public(e)["commands"]:
            raise AdapterError(tr("Commande « {0} » indisponible dans l'état actuel", name))
        self.ask(t.id, e.device_id, "printer.command", {"printer": e.local_id, "action": name}, t.user_id, MACHINE_TIMEOUT)
        return {"ok": True}

    def refresh(self, printer_id: int) -> None:
        """Printer edited, deleted or "reconnect" asked in the cloud."""
        t = tenancy.current()
        assert t
        e = self._of(t.id).get(printer_id)
        if e is None:
            return
        if registry.printers.find(printer_id) is None:
            self._of(t.id).pop(printer_id, None)
            return
        self.ask(t.id, e.device_id, "printer.reconnect", {"printer": e.local_id}, t.user_id, MACHINE_TIMEOUT)

    def controls(self, printer_id: int) -> dict[str, Any]:
        return self.machines.controls(printer_id)

    # what the queue asks (prints.py)
    def file_ops(self, printer_id: int) -> Any:
        return self.prints.ops(printer_id)

    def send_print(self, item: dict[str, Any], print_id: int, printer_id: int) -> dict[str, Any]:
        return self.prints.send(item, print_id, printer_id)

    def cancel_print(self, print_id: int) -> None:
        self.prints.cancel(print_id)

    def sending(self, print_id: int) -> dict[str, Any] | None:
        return self.prints.sending(print_id)

    # ---------------------------------------------------------------- commands
    def ask(self, workspace_id: str, device_id: str, name: str, args: dict[str, Any], user_id: str | None,
            timeout: float = MACHINE_TIMEOUT) -> p.Result:
        """Sends one command of the closed list and waits for its result. A Bridge that is not connected is never
        sent the command later: an old order must not move a machine."""
        link = self.links.get(device_id)
        if link is None or link.workspace_id != workspace_id:
            raise AdapterError(tr("Bridge hors ligne : commande non envoyée."))
        # what is only read leaves room for the commands, and nothing keeps a machine from being stopped
        room = AT_ONCE - 1 if name in p.READS else AT_ONCE
        if not p.stops(name, args) and sum(d == device_id for d, *_ in list(self._waiting.values())) >= room:
            raise AdapterError(tr("Trop de commandes en cours sur ce Bridge : attendez qu'elles se terminent."))
        command, answer = self._command(link, name, args, user_id, timeout), Future()
        cid = command.id
        self._waiting[cid] = (device_id, answer, name in p.READS)
        try:
            if self.links.get(device_id) is not link:    # it left after the check above: do not wait for nothing
                raise FutureTimeout
            self._post(link, command)
            r: p.Result = answer.result(timeout + 5)
        except FutureTimeout:
            if name in p.READS:
                raise AdapterError(tr("Le Bridge n'a pas répondu.")) from None
            with self.s.db.tx(workspace=workspace_id) as c:
                c.execute("UPDATE cloud.device_commands SET status = 'unknown', finished_at = now() WHERE id = %s AND status = 'sent'", (cid,))
            raise NoAnswer(tr("Le Bridge n'a pas répondu : la commande a pu être exécutée, vérifiez la machine.")) from None
        finally:
            self._waiting.pop(cid, None)
        if r.status != "ok":
            raise Refused(r.message or tr("Commande refusée par le Bridge"), r.code)
        return r

    def tell(self, workspace_id: str, device_id: str, name: str, args: dict[str, Any], user_id: str | None) -> None:
        """The same without waiting, for what the Bridge finds out anyway if it is not there to hear it."""
        link = self.links.get(device_id)
        if link and link.workspace_id == workspace_id:
            self._post(link, self._command(link, name, args, user_id, MACHINE_TIMEOUT))

    def _command(self, link: Link, name: str, args: dict[str, Any], user_id: str | None, timeout: float) -> p.Command:
        model, _ = p.COMMANDS[name]
        args, cid = model.model_validate(args).model_dump(), str(uuid.uuid4())
        if name in p.READS:                              # asked every few seconds, changes nothing: no trace
            return p.Command(id=cid, name=name, args=args, by="?", expires_in=timeout)  # type: ignore[arg-type]
        with self.s.db.tx(workspace=link.workspace_id, user=user_id) as c:
            who = c.execute("SELECT name FROM cloud.users WHERE id = %s", (user_id,)).fetchone()
            c.execute("INSERT INTO cloud.device_commands(id, device_id, user_id, name, args, status, expires_at) "
                      "VALUES (%s, %s, %s, %s, %s, 'sent', now() + make_interval(secs => %s))", (cid, link.device_id, user_id, name, Jsonb(p.logged(name, args)), timeout))
        return p.Command(id=cid, name=name, args=args, by=(who or {}).get("name", "?"), expires_in=timeout)  # type: ignore[arg-type]

    def _finish(self, link: Link, r: p.Result) -> None:
        waiting = self._waiting.get(r.id)
        if waiting and waiting[2]:
            if waiting[0] == link.device_id and not waiting[1].done():
                waiting[1].set_result(r)
            return
        with self.s.db.tx(workspace=link.workspace_id) as c:
            n = c.execute("UPDATE cloud.device_commands SET status = %s, message = %s, finished_at = now() "
                          "WHERE id::text = %s AND device_id = %s AND status IN ('sent','unknown')", (r.status, r.message, r.id, link.device_id)).rowcount
        if n and waiting and waiting[0] == link.device_id and not waiting[1].done():
            waiting[1].set_result(r)

    def _post(self, link: Link, m: Any, close: int | None = None) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(link.out.put_nowait, (p.dump(m), close))

    def tell_away(self, seconds: float) -> int:
        """The Bridges of this workspace that left a while ago, each once until it comes back."""
        with engine_db.transaction() as c:
            gone = c.raw.execute("UPDATE cloud.devices SET away_told_at = now() WHERE status = 'active' AND away_told_at IS NULL "
                                 "AND last_seen_at < now() - make_interval(secs => %s) AND id <> ALL (%s::uuid[]) RETURNING id, name",
                                 (seconds, list(self.links))).fetchall()
            for d in gone:
                bus.emit("bridge.offline", {"entity": "bridge", "id": d["id"], "name": d["name"]})
        return len(gone)

    def drop(self, device_id: str, notice: str = "revoked") -> None:
        link = self.links.pop(device_id, None)
        self.s.cameras.bridge_gone(device_id)
        self.s.computers.bridge_gone(device_id)
        if link:
            self._post(link, p.Notice(type=notice), p.CLOSE_REFUSED)  # type: ignore[arg-type]

    def workspace_deleted(self, workspace_id: str) -> None:
        for link in [x for x in self.links.values() if x.workspace_id == workspace_id]:
            self.drop(link.device_id)
        self._entries.pop(workspace_id, None)

    # ---------------------------------------------------------------- what a Bridge reports
    @contextmanager
    def _working_for(self, link: Link) -> Iterator[None]:
        # each printer says how it is every second: its language and time zone are not worth a query each time
        if link.tenant is None or time.monotonic() - link.tenant_at > TENANT_FOR:
            link.tenant, link.tenant_at = self.s.background_tenant(link.workspace_id), time.monotonic()
        if link.tenant is None:
            raise WebSocketDisconnect(p.CLOSE_REFUSED)
        with tenancy.use(link.tenant):
            yield

    def _tell(self, printer_id: int, e: Entry | None) -> None:
        bus.broadcast({"type": "printer", "printer_id": printer_id, "status": self._public(e)})

    def _printers(self, link: Link, items: list[p.PrinterState]) -> None:
        """What the Bridge follows now. A new printer is created here once; afterwards its sheet belongs to the cloud."""
        plan, organization = self._plan(link.workspace_id)
        try:
            self._apply_printers(link, items, plan, organization)
        except BaseException:
            self._entries.pop(link.workspace_id, None)      # read again: the database has kept the previous state
            raise

    def _apply_printers(self, link: Link, items: list[p.PrinterState], plan: Any, organization: str) -> None:
        added: list[str] = []
        with self._working_for(link), engine_db.transaction() as c:
            entries = self._of(link.workspace_id)
            mine = {r["local_id"]: r["printer_id"] for r in
                    c.execute("SELECT local_id, printer_id FROM device_printers WHERE device_id = ?", (link.device_id,)).fetchall()}
            skipped = []
            if any(it.id not in mine for it in items):
                hold_local_rows(c.raw)
            for it in items:
                pid = mine.pop(it.id, None)
                live = it.live.model_dump(exclude_none=True)
                if pid is None and (pid := self._known(c, "printer", it.id, link.device_id)):       # imported, or this Bridge was associated before
                    c.execute("UPDATE printers SET connection = ? WHERE id = ?", (json.dumps({"type": "bridge"}), pid))
                    c.execute("INSERT INTO device_printers(device_id, local_id, printer_id) VALUES (?, ?, ?)", (link.device_id, it.id, pid))
                if pid is None:
                    try:
                        require_room(c.raw, plan, "printers", organization)
                    except LimitReached:
                        skipped.append(it.name)
                        continue
                    row = registry.printers.create({
                        "name": it.name, "kind": it.kind, "manufacturer": it.manufacturer, "model": it.model, "catalog_id": it.catalog_id,
                        "build_x": it.build[0], "build_y": it.build[1], "build_z": it.build[2], "connection": {"type": "bridge"}}, c)
                    pid = row["id"]
                    c.execute("INSERT INTO device_printers(device_id, local_id, printer_id) VALUES (?, ?, ?)", (link.device_id, it.id, pid))
                    self._remember(c, "printer", it.id, pid)
                    added.append(it.name)
                entries[pid] = Entry(link.device_id, it.id, live, time.time())
                self._save(c, pid, entries[pid], True)
                self.watch.kept(c, pid, it.camera.model_dump(exclude_none=True) if it.camera else None)
                self._tell(pid, entries[pid])
            self.films.given_up(c.raw, list(mine.values()))
            for local, pid in mine.items():        # no longer on the Bridge: its history stays, it is just not followed
                c.execute("DELETE FROM device_printers WHERE device_id = ? AND local_id = ?", (link.device_id, local))
                c.execute("UPDATE printers SET connection = ?, camera = '{}' WHERE id = ?", (json.dumps({"type": "none"}), pid))
                entries.pop(pid, None)
                self._tell(pid, None)
            if skipped and skipped != link.skipped:
                notify(tr("Imprimantes non ajoutées"), tr("La limite de la formule est atteinte : {0}.", ", ".join(skipped)), "warning", "bridge")
            link.skipped = skipped
            if added:
                bus.emit("printer.added", {"names": added})

    @staticmethod
    def _known(c: Any, kind: str, local_id: str, device_id: str) -> int | None:
        """The row this local record already has here. A Bridge never touches a machine another one follows, nor its prints."""
        printer = "t.id" if kind == "printer" else "t.printer_id"
        r = c.execute(f"SELECT t.id FROM local_rows l JOIN {kind}s t ON t.id = l.row_id WHERE l.kind = ? AND l.ref = ? "
                      f"AND NOT EXISTS (SELECT 1 FROM device_printers d WHERE d.printer_id = {printer} AND d.device_id <> ?) ORDER BY t.id DESC LIMIT 1", (kind, local_id, device_id)).fetchone()
        return r["id"] if r else None

    @staticmethod
    def _remember(c: Any, kind: str, local_id: str, row_id: int) -> None:
        c.execute("INSERT INTO local_rows(kind, ref, row_id) VALUES (?, ?, ?)", (kind, local_id, row_id))

    def _plan(self, workspace_id: str) -> tuple[Any, str]:
        with self.s.db.tx() as c:
            r = c.execute("SELECT w.organization_id, x.plan, x.status FROM cloud.workspaces w LEFT JOIN cloud.subscriptions x "
                          "ON x.organization_id = w.organization_id WHERE w.id = %s", (workspace_id,)).fetchone()
        assert r
        return self.s.plans.of(r["plan"], r["status"]), r["organization_id"]

    def _to_save(self, pid: int, e: Entry) -> bool:
        at, state = self._saved.get(pid, (0.0, ""))
        return state != e.live.get("state") or time.monotonic() - at > KEEP_LIVE_EVERY

    def _save(self, c: Any, pid: int, e: Entry, force: bool = False) -> None:
        _, state = self._saved.get(pid, (0.0, ""))
        if force or self._to_save(pid, e):
            # through the raw transaction when only the progress moved: not a change of the workshop's records
            values = (json.dumps(e.live), pid)
            if force or state != e.live.get("state"):
                c.execute("UPDATE device_printers SET live = ?, live_at = now() WHERE printer_id = ?", values)
            else:
                c.raw.execute("UPDATE workshop.device_printers SET live = %s, live_at = now() WHERE printer_id = %s", values)
            self._saved[pid] = (time.monotonic(), str(e.live.get("state")))

    def _status(self, link: Link, m: p.Status) -> None:
        with self._working_for(link):
            entries = self._of(link.workspace_id)
            pid = next((k for k, e in entries.items() if e.device_id == link.device_id and e.local_id == m.printer), None)
            if pid is None:
                return                                    # beyond the plan's limit
            e = entries[pid] = Entry(link.device_id, m.printer, m.live.model_dump(exclude_none=True), time.time())
            if self._to_save(pid, e):
                with engine_db.connect() as c:
                    self._save(c, pid, e)
            self._tell(pid, e)

    def _events(self, link: Link, items: list[Any], epoch: str) -> int:
        """Applies each event once, in its own transaction with the mark that it was applied."""
        with self._working_for(link):
            for ev in items:
                try:
                    self._event(link, ev, epoch, self._apply)
                except (psycopg.OperationalError, sqlite3.OperationalError, WebSocketDisconnect):
                    raise                                  # the database, or the workspace, is not there: nothing against this event
                except Exception:
                    seq, times = self._failing.get(link.device_id, (0, 0))
                    self._failing[link.device_id] = (ev.seq, times + 1 if seq == ev.seq else 1)
                    if self._failing[link.device_id][1] < EVENT_ATTEMPTS:
                        raise                              # told again at its next connection
                    log.exception("bridge %s: event %s (%s) left out", link.device_id, ev.seq, ev.type)      # or nothing after it would ever be told
                    self._event(link, ev, epoch, lambda *_: None)
        return items[-1].seq

    @staticmethod
    def _event(link: Link, ev: Any, epoch: str, apply: Callable[[Any, Link, Any], Any]) -> None:
        # what concerns a launch waits its turn with the queue, before opening the transaction: always in that order
        with autostart.locked() if ev.type in ("print", "print_job") else nullcontext(), engine_db.transaction() as c:
            # both: the marks are forgotten after a month (0017_operations.sql), the last number acknowledged is not
            new = not c.execute("SELECT 1 FROM cloud.devices WHERE id = ? AND epoch = ? AND acked_seq >= ?", (link.device_id, epoch, ev.seq)).fetchone() \
                and c.execute("INSERT INTO cloud.device_events(device_id, epoch, seq, type) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                              (link.device_id, epoch, ev.seq, ev.type)).rowcount
            if new:
                apply(c, link, ev)
            c.execute("UPDATE cloud.devices SET acked_seq = greatest(acked_seq, ?) WHERE id = ? AND epoch = ?", (ev.seq, link.device_id, epoch))

    def _apply(self, c: Any, link: Link, ev: Any) -> None:
        d = ev.data
        if ev.type == "print_job":
            return self.prints.ended(c, link, d)
        if ev.type == "film":
            return self.films.record(c, link, d)
        if ev.type == "watch":
            return self.watch.record(c, link, d, ev.ts)
        r = c.execute("SELECT printer_id FROM device_printers WHERE device_id = ? AND local_id = ?", (link.device_id, d.printer)).fetchone()
        if r is None:
            return
        pid = r["printer_id"]
        if ev.type == "printer_log":
            registry.printer_events.create({"printer_id": pid, "ts": ev.ts, "kind": d.kind, "message": d.message, "data": {}}, c)
            if d.kind in EVENT_TYPES and time.time() - ev.ts < STILL_NEWS:       # what a cut delayed is history, not an alert
                bus.emit(d.kind, {"printer_id": pid, "printer_name": registry.printers.get(pid, c)["name"], "error": d.message})
            return
        hold_local_rows(c.raw)
        known = self._known(c, "print", d.id, link.device_id)
        data = {"status": d.status, "started_at": d.started_at, "ended_at": d.ended_at, "duration_s": d.duration_s, "failure_reason": d.failure_reason}
        params = {k: v for k, v in (("layers_printed", d.layers_printed), ("layer_total", d.layer_total)) if v is not None}
        if not known and (announced := self.prints.print_of(c, link, d, ev.ts)):
            # prepared here (model, material, queue): the same record goes on
            known, about = announced
            services.update_print(known, {"params": about, "source": "bridge", "external_task_id": f"bridge:{d.id}"}, actor="bridge")
            self._remember(c, "print", d.id, known)
        if known:
            # material, notes, cost… filled in here are kept: only what the machine knows is updated
            cur = registry.prints.get(known, c)
            services.update_print(cur["id"], data | {"params": (cur.get("params") or {}) | params}, actor="bridge")
        else:
            row = services.create_print(data | {"name": d.name, "printer_id": pid, "source": "bridge", "external_task_id": f"bridge:{d.id}",
                                                "params": {"auto": True} | params}, actor="bridge")
            self._remember(c, "print", d.id, row["id"])

    def handle(self, link: Link, text: str, epoch: str) -> str | None:
        """One message of a connected Bridge (in a worker thread). Returns the answer, if any."""
        m = p.FROM_BRIDGE.validate_json(p.plain(text))
        if isinstance(m, p.Printers):
            self._printers(link, m.items)
        elif isinstance(m, p.Status):
            self._status(link, m)
        elif isinstance(m, p.Events):
            return p.dump(p.Ack(seq=self._events(link, m.items, epoch)))
        elif isinstance(m, p.Result):
            self._finish(link, m)
        elif isinstance(m, p.PrintProgress):
            with self._working_for(link):
                self.prints.progress(link, m)
        elif isinstance(m, p.WorkProgress):
            with self._working_for(link):
                self.works.progress(link, m)
        return None

    # ---------------------------------------------------------------- connection
    def greet(self, hello: p.Hello, proof: p.Proof, nonce: str) -> tuple[p.Notice | None, Link | None, int]:
        """Who is this Bridge? Its status is told only once it has proved it holds the key."""
        with self.s.db.tx(device=hello.device_id) as c:
            d = c.execute("SELECT id, workspace_id, name, status, public_key, epoch, acked_seq, away_told_at FROM cloud.devices WHERE id = %s", (hello.device_id,)).fetchone()
        if not proved(d, proof.signature, p.signed_text(self.s.settings.public_url, hello.device_id, nonce)):
            d = None
        if d is None:
            return p.Notice(type="refused", message=tr("Bridge inconnu")), None, 0
        if d["status"] == "revoked":
            return p.Notice(type="revoked"), None, 0
        if d["status"] == "pending":
            return p.Notice(type="pending"), None, 0
        acked = d["acked_seq"] if d["epoch"] == proof.epoch else 0
        with self.s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
            # still active at this very moment: a revocation in between wins
            if not c.execute("UPDATE cloud.devices SET last_seen_at = now(), away_told_at = NULL, epoch = %s, acked_seq = %s, app_version = %s, platform = %s, policy = %s "
                             "WHERE id = %s AND status = 'active'", (proof.epoch, acked, hello.app_version, hello.platform, Jsonb(proof.policy), d["id"])).rowcount:
                return p.Notice(type="revoked"), None, 0
        return None, Link(d["id"], d["workspace_id"], d["name"], dict(proof.policy), asyncio.Queue(), was_away=d["away_told_at"] is not None), acked

    def names(self, workspace_id: str) -> dict[str, str]:
        with self.s.db.tx() as c:
            r = c.execute("SELECT w.name AS workspace, o.name AS organization FROM cloud.workspaces w JOIN cloud.organizations o "
                          "ON o.id = w.organization_id WHERE w.id = %s", (workspace_id,)).fetchone()
        assert r
        return r

    def announce(self, link: Link) -> None:
        """Every printer of this Bridge changes state on the screens when it comes or goes."""
        connected = link.device_id in self.links          # maybe through a newer connection
        if self.links.get(link.device_id) is not link:
            for device, answer, _ in list(self._waiting.values()):
                if device == link.device_id and not answer.done():
                    answer.set_exception(FutureTimeout())
        try:
            with self._working_for(link):
                for pid, e in self._of(link.workspace_id).items():
                    if e.device_id == link.device_id:
                        self._tell(pid, e)
                bus.broadcast({"type": "bridge", "bridge": link.device_id, "online": connected})
                if connected and link.was_away:
                    link.was_away = False
                    bus.emit("bridge.online", {"entity": "bridge", "id": link.device_id, "name": link.name})
            engine_db.backend().changed(link.workspace_id)  # type: ignore[union-attr]
            with self.s.db.tx(workspace=link.workspace_id) as c:
                c.execute("UPDATE cloud.devices SET last_seen_at = now() WHERE id = %s", (link.device_id,))
        except WebSocketDisconnect:
            pass                                    # the workspace was deleted meanwhile


# ------------------------------------------------------------------ called by the Bridge

def _code_row(c: Any) -> dict[str, Any]:
    r = c.execute("SELECT x.workspace_id, x.device_id, w.name AS workspace, o.name AS organization, w.organization_id FROM cloud.pairing_codes x "
                  "JOIN cloud.workspaces w ON w.id = x.workspace_id JOIN cloud.organizations o ON o.id = w.organization_id "
                  "WHERE x.code_hash = cloud.current_code() AND x.expires_at > now()").fetchone()
    if not r or r["device_id"]:
        raise HTTPException(404, tr("Code inconnu, déjà utilisé ou expiré."))
    return r


@public.post("/pair/check")
def check_code(body: p.PairCheckIn, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"pair:{visitor(request)}", 20, 600)
    with s.db.tx(code=security.digest(security.clean_code(body.code))) as c:
        r = _code_row(c)
    return {"workspace": r["workspace"], "organization": r["organization"]}


@public.post("/pair")
def pair(body: p.PairIn, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    """Uses the code: the Bridge is recorded, but waits for someone to approve it in the workspace."""
    ip = client_ip(request)
    limit(s, f"pair:{visitor(request)}", 20, 600)
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(body.public_key, validate=True))
    except ValueError:
        raise HTTPException(422, tr("Clé invalide")) from None
    code = security.digest(security.clean_code(body.code))
    with s.db.tx(code=code) as c:
        r = _code_row(c)
    plan, _ = s.hub._plan(r["workspace_id"])
    with s.db.tx(workspace=r["workspace_id"], code=code) as c:
        device = str(uuid.uuid4())
        if not c.execute("UPDATE cloud.pairing_codes SET device_id = %s WHERE code_hash = %s AND device_id IS NULL AND expires_at > now()", (device, code)).rowcount:
            raise HTTPException(404, tr("Code inconnu, déjà utilisé ou expiré."))
        require_room(c, plan, "bridges", r["organization_id"])
        c.execute("INSERT INTO cloud.devices(id, name, public_key, status, app_version, platform) VALUES (%s, %s, %s, 'pending', %s, %s)",
                  (device, body.name, body.public_key, body.app_version, body.platform))
        security_log(c, "bridge.pair", workspace=r["workspace_id"], device=device, ip=ip, name=body.name)
    with tenancy.use(s.background_tenant(r["workspace_id"])):
        bus.broadcast({"type": "bridge", "bridge": device, "online": False})
    return {"device_id": device, "workspace": r["workspace"], "organization": r["organization"]}


@public.websocket("/link")
async def link_endpoint(ws: WebSocket) -> None:
    s: Service = ws.app.state.service
    hub = s.hub
    ip = client_ip(ws)
    await ws.accept()
    try:
        await run_in_threadpool(limit, s, f"link:{visitor(ws)}", 120, 60)
        hello = p.Hello.model_validate_json(await asyncio.wait_for(ws.receive_text(), 15))
        if hello.v != p.VERSION:
            await ws.send_text(p.dump(p.Notice(type="refused", message=tr("Version du Bridge non prise en charge : mettez-le à jour."))))
            return await ws.close(p.CLOSE_BAD)
        nonce = secrets.token_urlsafe(32)
        await ws.send_text(p.dump(p.Challenge(nonce=nonce)))
        proof = p.Proof.model_validate_json(await asyncio.wait_for(ws.receive_text(), 15))
        notice, link, acked = await run_in_threadpool(hub.greet, hello, proof, nonce)
    except (ValidationError, asyncio.TimeoutError, security.TooMany, KeyError):
        return await ws.close(p.CLOSE_BAD)
    except WebSocketDisconnect:
        return None
    if notice or not link:
        assert notice
        await ws.send_text(p.dump(notice))
        return await ws.close(p.CLOSE_PENDING if notice.type == "pending" else p.CLOSE_REFUSED)

    older = hub.links.get(link.device_id)
    if older:                                      # the same Bridge came back before its old connection was seen dead
        older.out.put_nowait((None, p.CLOSE_REPLACED))
    hub.links[link.device_id] = link
    if not link.policy.get("cameras"):
        s.cameras.bridge_gone(link.device_id)
    names = await run_in_threadpool(hub.names, link.workspace_id)
    await ws.send_text(p.dump(p.Welcome(**names, acked=acked)))
    log.info("bridge %s connected", link.device_id)
    await run_in_threadpool(hub.announce, link)

    async def send() -> None:
        while True:
            text, close = await link.out.get()
            if text:
                await ws.send_text(text)
            if close:
                await ws.close(close)
                return

    async def receive() -> None:
        budget, at = MESSAGES_BURST, time.monotonic()
        while True:
            text = await ws.receive_text()
            now = time.monotonic()
            budget, at = min(MESSAGES_BURST, budget + (now - at) * MESSAGES_PER_S) - 1, now
            if len(text) > p.MAX_MESSAGE:
                log.warning("bridge %s: message too long", link.device_id)
                return await ws.close(p.CLOSE_BAD)
            if budget < 0:                         # not read faster than this: what it sends waits on its side. Closing would
                await asyncio.sleep(-budget / MESSAGES_PER_S)      # punish a Bridge for what piled up while this service was busy
            if hub.links.get(link.device_id) is not link:
                return None                        # revoked or replaced: nothing more is accepted from it
            answer = await run_in_threadpool(hub.handle, link, text, proof.epoch)
            if answer:
                await ws.send_text(answer)

    tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            e = t.exception()
            if isinstance(e, ValidationError):
                log.warning("bridge %s: message refused (%s)", link.device_id, e.errors(include_input=False, include_url=False)[:3])
                await ws.close(p.CLOSE_BAD)
            elif e and not isinstance(e, (WebSocketDisconnect, RuntimeError)):
                log.error("bridge %s: link failed", link.device_id, exc_info=e)
                await ws.close(1011)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        for t in tasks:
            t.cancel()
        if hub.links.get(link.device_id) is link:
            del hub.links[link.device_id]
            s.cameras.bridge_gone(link.device_id)
            s.computers.bridge_gone(link.device_id)
        log.info("bridge %s disconnected", link.device_id)
        with anyio.CancelScope(shield=True):           # told even when this connection is being cancelled
            await run_in_threadpool(hub.announce, link)


# ------------------------------------------------------------------ called by people

class RenameIn(_M):
    name: str = Field(min_length=1, max_length=80)


class AddPrinterIn(_M):
    found: str = Field(min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern="^(resin|fdm)$")


@workspace.get("/bridges")
def list_bridges(a: Access = Depends(require(READ)), s: Service = Depends(service)) -> list[dict[str, Any]]:
    with s.db.tx(workspace=a.workspace_id) as c:
        rows = c.execute("SELECT d.id, d.name, d.status, d.app_version, d.platform, d.policy, d.public_key, d.created_at, d.approved_at, d.last_seen_at, "
                         "(SELECT count(*) FROM workshop.device_printers x WHERE x.device_id = d.id) AS printers "
                         "FROM cloud.devices d WHERE d.status <> 'revoked' ORDER BY d.created_at").fetchall()
    out = []
    for r in rows:
        link = s.hub.links.get(r["id"])
        out.append(r | {"fingerprint": p.fingerprint(r.pop("public_key")), "online": link is not None, "skipped": link.skipped if link else []})
    return out


@workspace.post("/bridges/codes", status_code=201)
def new_code(a: Access = Depends(require(DEVICES)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    if s.settings.env == "production" and not u.verified:
        raise HTTPException(403, tr("Confirmez d'abord votre adresse e-mail."))
    limit(s, f"code:{a.workspace_id}", 30, 3600)
    code = security.new_code()
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        c.execute("DELETE FROM cloud.pairing_codes WHERE created_by = %s OR expires_at < now()", (u.id,))     # one live code per person
        require_room(c, a.plan, "bridges", a.organization_id)
        c.execute("INSERT INTO cloud.pairing_codes(code_hash, created_by, expires_at) VALUES (%s, %s, now() + make_interval(mins => %s))",
                  (security.digest(security.clean_code(code)), u.id, CODE_MINUTES))
    return {"code": code, "expires_in": CODE_MINUTES * 60, "cloud": s.settings.public_url}


def _device(c: Any, device_id: str) -> dict[str, Any]:
    r = c.execute("SELECT id, name, status FROM cloud.devices WHERE id::text = %s AND status <> 'revoked' FOR UPDATE", (device_id,)).fetchone()
    if not r:
        raise HTTPException(404, tr("Bridge introuvable"))
    return r


@workspace.post("/bridges/{device_id}/approve")
def approve(device_id: str, request: Request, a: Access = Depends(require(DEVICES)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        if _device(c, device_id)["status"] != "pending":
            raise HTTPException(409, tr("Ce Bridge est déjà approuvé."))
        c.execute("UPDATE cloud.devices SET status = 'active', approved_at = now(), approved_by = %s WHERE id = %s", (u.id, device_id))
        security_log(c, "bridge.approve", user=u.id, workspace=a.workspace_id, device=device_id, ip=client_ip(request))
    return {"ok": True}


@workspace.patch("/bridges/{device_id}")
def rename(device_id: str, body: RenameIn, a: Access = Depends(require(DEVICES)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        _device(c, device_id)
        c.execute("UPDATE cloud.devices SET name = %s WHERE id = %s", (body.name, device_id))
    return {"ok": True}


@workspace.delete("/bridges/{device_id}")
def revoke(device_id: str, request: Request, a: Access = Depends(require(DEVICES)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Immediate: the key is refused from now on and the open link is cut. Printers and prints already here stay."""
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        _device(c, device_id)
        c.execute("UPDATE cloud.devices SET status = 'revoked', revoked_at = now() WHERE id = %s", (device_id,))
        s.hub.films.given_up(c, [r["printer_id"] for r in c.execute("SELECT printer_id FROM workshop.device_printers WHERE device_id = %s", (device_id,))])
        c.execute("UPDATE workshop.printers SET connection = %s WHERE id IN (SELECT printer_id FROM workshop.device_printers WHERE device_id = %s)",
                  (json.dumps({"type": "none"}), device_id))
        c.execute("DELETE FROM workshop.device_printers WHERE device_id = %s", (device_id,))
        security_log(c, "bridge.revoke", user=u.id, workspace=a.workspace_id, device=device_id, ip=client_ip(request))
    s.hub.drop(device_id)
    s.hub.prints.bridge_gone(device_id)
    s.hub.works.bridge_gone(device_id)
    s.hub.copies.bridge_gone(device_id)
    entries = s.hub._of(a.workspace_id)
    for pid in [k for k, e in entries.items() if e.device_id == device_id]:
        entries.pop(pid)
        s.hub._tell(pid, None)
    return {"ok": True}


@workspace.post("/bridges/{device_id}/scan")
def scan(device_id: str, a: Access = Depends(require(PRINTERS)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    r = s.hub.ask(a.workspace_id, device_id, "printers.scan", {}, u.id, SCAN_TIMEOUT)
    return {"found": [f.model_dump() for f in r.found or []]}


@workspace.post("/bridges/{device_id}/printers", status_code=201)
def add_printer(device_id: str, body: AddPrinterIn, a: Access = Depends(require(PRINTERS)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(workspace=a.workspace_id) as c:
        require_room(c, a.plan, "printers", a.organization_id)
    s.hub.ask(a.workspace_id, device_id, "printers.add", body.model_dump(), u.id, MACHINE_TIMEOUT)
    return {"ok": True}
