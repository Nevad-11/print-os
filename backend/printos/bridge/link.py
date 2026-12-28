"""The outgoing link to the cloud: one thread, one WebSocket, reopened for as long as the Bridge is associated.

The link only observes the engine (its monitor and its event bus) and carries out the listed commands. If it
stops, breaks or is revoked, the printers are followed exactly as before.
"""
from __future__ import annotations

import logging
import queue
import random
import threading
import time
from typing import Any, Callable

from pydantic import ValidationError
from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect as ws_connect

from ..core.config import APP_VERSION
from ..core.events import bus
from ..core.i18n import tr
from ..camera.settings import declared
from ..modules import registry
from ..modules.repo import NotFound
from ..modules.services import layer_count
from ..printers.adapters import AdapterError
from ..printers.drivers import tells_layers
from ..printers.monitor import monitor
from . import protocol as p
from .cameras import Cameras
from .commands import CommandRunner
from .films import Films
from .ai import Models
from .library import LibraryCopy
from .prints import PrintJobs, job_of
from .pairing import PairingError, sign, system, tls
from .store import BridgeStore
from .watch import camera_use
from .works import Works

log = logging.getLogger("printos.bridge")
STATUS_EVERY = 1.0          # at most one state per second and per printer, unless the state itself changes
STATUSES_PER_S = 30         # and for all of them together: a hundred printers take turns rather than fill the link
PRINTERS_EVERY = 3.0        # look for printers added, renamed or removed on the Bridge
PRINTS_EVERY = 5.0          # look for prints whose event was missed (Bridge stopped at the wrong moment)
SENT = {"printing", "success", "failed", "cancelled"}


class Ended(Exception):
    """The cloud closed the door: "pending" (not approved yet) or "revoked"."""


class BridgeLink:
    def __init__(self, store: BridgeStore, on_state: Callable[[str, str], None] | None = None, *, alone: bool = True) -> None:
        """alone: printers may be changed by another process (the command line), so the monitor has to be told.
        Inside the desktop application, the engine has already done it."""
        self.store = store
        self.alone = alone
        self.prints = PrintJobs(store)
        self.cameras = Cameras(store)
        self.films = Films(store, lambda: self.state == "online")
        self.works = Works(store, lambda: self.state == "online")
        self.library = LibraryCopy(store, lambda: self.state == "online")
        self.models = Models(store)
        self.runner = CommandRunner(store, self.prints, self.cameras, self.films, self.works, self.library, self.models)
        self.state = "stopped"          # stopped | unpaired | connecting | pending | online | offline | revoked
        self.detail = ""
        self._on_state = on_state
        self._stop = threading.Event()
        self._wake = threading.Event()  # something changed: do not wait for the next look
        self._thread: threading.Thread | None = None
        self._busy = threading.Semaphore(4)                       # commands under way
        self._urgent = threading.Semaphore(4)                     # the same for what stops a machine: never behind the others
        self._signals: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self._known: dict[int, dict[str, Any]] | None = None      # printers as last described in this session
        self._listening = False
        self._revoked = ""             # association refused for good by the cloud

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if not self._listening:
            bus.subscribe("*", self._on_event)
            self._listening = True
        bus.open_stream(self)
        self.prints.recover()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bridge-link", daemon=True)
        self._thread.start()
        self.films.start()
        self.works.start()
        self.library.start()
        self.runner.machines.start()

    def changed(self) -> None:
        """The association or a permission was just changed: take it into account now."""
        self._wake.set()
        self.films.changed()
        self.works.changed()
        self.library.changed()

    def _wait(self, seconds: float) -> None:
        if self._wake.wait(seconds):
            self._wake.clear()

    def stop(self, timeout: float = 10.0) -> None:
        self.prints.stop()
        self.cameras.stop()
        self.films.stop()
        self.works.stop()
        self.library.stop()
        self.runner.machines.stop()
        self._stop.set()
        self._wake.set()
        bus.close_stream(self)
        if self._thread:
            self._thread.join(timeout)
        self._set("stopped")

    def _set(self, state: str, detail: str = "") -> None:
        if (state, detail) != (self.state, self.detail):
            self.state, self.detail = state, detail
            log.info("link: %s %s", state, detail)
            if state == "online":
                self.works.changed()
                self.library.changed()
            if self._on_state:
                self._on_state(state, detail)

    # ---------------------------------------------------------------- what happens in the workshop
    def put_nowait(self, m: dict[str, Any]) -> None:
        """Live messages of the engine (bus.open_stream): the printers' states, their timelapses and failure watch."""
        if m.get("type") == "printer" and self.state == "online":
            self._signals.put(m)
        elif m.get("type") == "timelapse":
            self.films.changed()
        elif m.get("type") == "watch":
            self.runner.watch.heard(m)

    def _on_event(self, name: str, payload: dict[str, Any]) -> None:
        if not self.store.link:
            return
        if name in ("print.started", "print.finished", "print.failed"):
            self.collect_prints()
        elif name in ("printer.online", "printer.offline", "printer.error"):
            # why a printer is unreachable quotes its address: that part stays here
            try:
                printer = p.ref(registry.printers.get(payload["printer_id"]))
            except NotFound:
                return                              # deleted meanwhile
            text = {"printer.online": tr("Connectée"), "printer.offline": tr("Injoignable")}.get(name) or str(payload.get("error") or "")
            self.store.add_log({"printer": printer, "kind": name, "message": text[:500]})

    def collect_prints(self) -> int:
        """Puts in the journal every print of a followed printer that changed since the association, and the one under way."""
        link = self.store.link
        if not link:
            return 0
        since = max(link["since"], self.store.get("prints_seen", 0) - 60)
        rows = registry.prints.list(extra_sql="(updated_at >= ? OR status = 'printing') AND printer_id IS NOT NULL AND external_task_id IS NOT NULL",
                                    extra_params=[since], order="updated_at ASC", limit=500)
        printers = {x["id"]: p.ref(x) for x in registry.printers.list(limit=500)} if rows else {}
        n = 0
        for r in rows:
            if r["status"] in SENT and r["printer_id"] in printers:
                params = r.get("params") or {}
                n += self.store.add_print(p.PrintRecord(
                    id=p.ref(r), job=job_of(r), printer=printers[r["printer_id"]], name=r["name"][:500], status=r["status"],
                    started_at=r["started_at"], ended_at=r["ended_at"], duration_s=r["duration_s"],
                    layers_printed=layer_count(params.get("layers_printed")), layer_total=layer_count(params.get("layer_total")),
                    failure_reason=(r["failure_reason"] or "")[:1000] or None).model_dump())
        if rows:
            self.store.set("prints_seen", max(rows[-1]["updated_at"], self.store.get("prints_seen", 0)))
        return n

    def _describe(self) -> list[dict[str, Any]]:
        out, policy = [], self.store.policy
        for r in registry.printers.list(limit=500):
            out.append(p.PrinterState(
                id=p.ref(r), name=r["name"][:120], kind=r["kind"], manufacturer=(r["manufacturer"] or "")[:120] or None,
                model=(r["model"] or "")[:120] or None, catalog_id=(r["catalog_id"] or "")[:120] or None,
                build=(r["build_x"], r["build_y"], r["build_z"]), camera=camera_use(policy, r),
                live=self._live(r["id"], camera=declared(r), layers=tells_layers(r))).model_dump())
        return out

    @staticmethod
    def _live(pid: int, status: dict[str, Any] | None = None, camera: bool = False, layers: bool = False) -> p.Live:
        """camera: one was chosen for this printer, whether it answers or not."""
        try:
            ops = monitor.file_ops(pid)
            accepts = ops.formats if ops.can_upload and ops.can_start else None
            storage = {"list": ops.can_list, "delete": ops.can_delete, "start": ops.can_start, "locations": ops.locations()}
        except AdapterError:                    # offline, or a connection that takes no file
            accepts = storage = None
        status = status or monitor.status(pid)
        return p.Live.model_validate(p.public_live(status | {"camera": {"available": True}} if camera else status, tr("Imprimante injoignable"), accepts, layers, storage))

    # ---------------------------------------------------------------- connection
    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            link = self.store.link
            if not link or link["device_id"] == self._revoked:
                if not link:
                    self._set("unpaired")
                self._wait(PRINTERS_EVERY)        # a new association is picked up without a restart
                continue
            wait = 0.0
            try:
                self._set("connecting")
                self._session(link)
                delay = 1.0
            except Ended as e:
                self._set(str(e))
                if self.state == "revoked":
                    self._revoked = link["device_id"]
                wait = 3.0
            except (PairingError, ValidationError) as e:
                log.error("link: %s", e)
                self._set("offline", str(e)[:300])
                wait = 60.0
            except (OSError, TimeoutError, ConnectionClosed, InvalidHandshake) as e:
                if self.state == "online":
                    delay = 1.0            # it worked until now: try again at once, then less and less often
                self._set("offline", str(e)[:300])
                wait = delay * random.uniform(0.7, 1.3)          # all Bridges must not come back together
                delay = min(delay * 2, 60.0)
            except Exception as e:  # noqa: BLE001 - the link must survive anything
                log.exception("link failed")
                self._set("offline", type(e).__name__)
                wait = 30.0
            self._wait(wait)

    def _session(self, link: dict[str, Any]) -> None:
        origin = link["cloud"]
        url = origin.replace("http", "ws", 1) + p.LINK_PATH
        with ws_connect(url, ssl=tls() if url.startswith("wss") else None, max_size=p.MAX_MESSAGE, open_timeout=15, close_timeout=5, ping_interval=20, ping_timeout=20,
                        user_agent_header=f"PrintOS-Bridge/{APP_VERSION}") as ws:
            ws.send(p.dump(p.Hello(v=p.VERSION, device_id=link["device_id"], app_version=APP_VERSION, platform=system())))
            m = self._receive(ws, 15)
            if isinstance(m, p.Challenge):
                ws.send(p.dump(p.Proof(signature=sign(p.signed_text(origin, link["device_id"], m.nonce)),
                                       epoch=link["epoch"], policy=self.store.policy)))
                m = self._receive(ws, 15)
            if isinstance(m, p.Notice):
                self._notice(m)
            if not isinstance(m, p.Welcome):
                raise PairingError("unexpected greeting")
            if again := self.store.resume(m.acked):
                log.warning("link: the cloud was restored from a backup, %d events are told again", again)
            self._set("online", m.workspace)
            self._exchange(ws, m.acked, link["device_id"], dict(self.store.policy))

    def _notice(self, m: p.Notice) -> None:
        if m.type == "pending":
            raise Ended("pending")
        if m.type == "revoked":
            # the association is over for good: a new code is needed. The printers are still followed locally.
            raise Ended("revoked")
        raise PairingError(m.message or "refused")

    @staticmethod
    def _receive(ws: Any, timeout: float) -> Any:
        return p.FROM_CLOUD.validate_json(ws.recv(timeout=timeout))

    def _exchange(self, ws: Any, acked: int, device_id: str, policy: dict[str, bool]) -> None:
        results: queue.SimpleQueue[p.Result] = queue.SimpleQueue()
        sent_seq, in_flight = acked, 0
        last: dict[str, tuple[float, dict[str, Any]]] = {}        # printer -> (when, state) last sent
        dirty: dict[str, tuple[int, dict[str, Any], bool, bool]] = {}
        self._known, next_printers, next_prints, next_progress, again = None, 0.0, 0.0, 0.0, True
        while not self._stop.is_set():
            # received
            try:
                m = self._receive(ws, 0.2)
                if isinstance(m, p.Ack):
                    self.store.acknowledged(m.seq)
                    self.films.changed()            # a film is brought up once the cloud expects it
                    in_flight = 0 if m.seq >= sent_seq else in_flight
                elif isinstance(m, p.Command):
                    self._start(m, results)
                elif isinstance(m, p.Notice):
                    self._notice(m)
            except TimeoutError:
                pass
            t = time.monotonic()
            # printers. Also right before events leave: the cloud ignores what happens on a printer it was not told
            # about, for example a print already under way on a machine added this instant
            journal = [] if in_flight else self.store.waiting(sent_seq)
            if t >= next_printers or journal or self._wake.is_set():
                self._wake.clear()
                next_printers = t + PRINTERS_EVERY
                if self._printers_changed():
                    items = self._describe()
                    ws.send(p.dump(p.Printers(items=[p.PrinterState.model_validate(i) for i in items])))
                    last = {i["id"]: (t, i["live"]) for i in items}
                if (self.store.link or {}).get("device_id") != device_id or self.store.policy != policy:
                    return          # dissociated, or a permission changed on the Bridge: greet again
            while not self._signals.empty():
                s = self._signals.get()
                known = (self._known or {}).get(s["printer_id"])
                if known:
                    dirty[p.ref(known)] = (s["printer_id"], s["status"], known["has_camera"], tells_layers(known))
            every = max(STATUS_EVERY, len(last) / STATUSES_PER_S)
            for pid in list(dirty):
                if pid not in last:
                    del dirty[pid]
                    continue
                at, before = last[pid]
                live = self._live(*dirty[pid])
                new = live.model_dump()
                if new["state"] == before["state"] and t - at < every:
                    continue
                del dirty[pid]
                if new | {"updated_at": 0} != before | {"updated_at": 0}:
                    ws.send(p.dump(p.Status(printer=pid, live=live)))
                    last[pid] = (t, new)
            if t >= next_progress:
                next_progress = t + STATUS_EVERY
                for m in [*self.prints.progress(again), *self.works.progress(again)]:
                    ws.send(p.dump(m))
                again = False
            # journal
            if t >= next_prints:
                next_prints = t + PRINTS_EVERY
                self.collect_prints()
            if journal:
                ws.send(p.dump(p.Events(items=journal)))
                sent_seq, in_flight = journal[-1]["seq"], len(journal)
            while not results.empty():
                ws.send(p.dump(results.get()))

    def _printers_changed(self) -> bool:
        """Also catches printers changed by the command line, which is another process."""
        policy = self.store.policy
        rows = {r["id"]: {k: r[k] for k in ("id", "created_at", "name", "kind", "manufacturer", "model", "catalog_id", "build_x", "build_y",
                                            "build_z", "connection")} | {"has_camera": declared(r), "use": camera_use(policy, r)} for r in registry.printers.list(limit=500)}
        if rows == self._known:
            return False
        before, self._known = self._known, rows         # None: always said once, "no printer" included
        if before is not None and self.alone:
            for pid in before.keys() | rows.keys():
                if (before.get(pid) or {}).get("connection") != (rows.get(pid) or {}).get("connection"):
                    monitor.sync(pid)
        return True

    def _start(self, cmd: p.Command, results: queue.SimpleQueue) -> None:
        received = time.monotonic()
        room = self._urgent if p.stops(cmd.name, cmd.args) else self._busy
        if not room.acquire(blocking=False):
            results.put(p.Result(id=cmd.id, status="refused", message=tr("Trop de commandes en cours")))
            return

        def work() -> None:
            try:
                results.put(self.runner.run(cmd, received))
            finally:
                room.release()
        threading.Thread(target=work, name=f"bridge-{cmd.name}", daemon=True).start()


