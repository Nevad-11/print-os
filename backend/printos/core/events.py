"""In-process event bus + server-sent-events fan-out to the UI.

Events are plain (name, payload) pairs. Subscribers run in a worker thread so
a slow automation never blocks the emitter (e.g. the printer monitor).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import defaultdict
from typing import Any, Callable
from . import db, tenancy
from .i18n import N_

log = logging.getLogger("printos.events")

Handler = Callable[[str, dict[str, Any]], None]

# Documented event names (also used by the automation UI).
EVENT_TYPES: dict[str, str] = {
    "print.started": N_("Impression démarrée"),
    "print.finished": N_("Impression terminée (succès)"),
    "print.failed": N_("Impression échouée ou annulée"),
    "stock.low": N_("Stock de matériau ou consommable sous le seuil"),
    "printer.online": N_("Imprimante connectée"),
    "printer.offline": N_("Imprimante injoignable"),
    "printer.error": N_("Erreur signalée par l'imprimante"),
    "backup.completed": N_("Sauvegarde terminée"),
    "backup.failed": N_("Sauvegarde échouée"),
    "analysis.completed": N_("Analyse 3D terminée"),
    "maintenance.due": N_("Entretien bientôt dû ou à faire"),
    "maintenance.done": N_("Entretien effectué"),
    "print.watch_alert": N_("Surveillance caméra : échec possible détecté"),
    "postprocess.done": N_("Étape de post-traitement terminée (lavage, polymérisation…)"),
}


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Handler]] = defaultdict(list)
        self._q: queue.Queue[tuple[str, dict[str, Any], tenancy.Tenant | None]] = queue.Queue()
        self._sse: list[tuple[Any, str | None]] = []     # (queue, workspace it belongs to)
        self._sse_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def subscribe(self, name: str, handler: Handler) -> None:
        """name may be '*' to receive everything."""
        self._subs[name].append(handler)

    def emit(self, name: str, payload: dict[str, Any] | None = None) -> None:
        payload = dict(payload or {})
        payload.setdefault("ts", time.time())
        tenant = tenancy.current()
        db.after_commit(lambda: self._q.put((name, payload, tenant)))
        self.broadcast({"type": "event", "name": name, "payload": payload})

    # ---- SSE
    def broadcast(self, message: dict[str, Any]) -> None:
        workspace = tenancy.current_id()
        db.after_commit(lambda: self._send(workspace, message))

    def _send(self, workspace: str | None, message: dict[str, Any]) -> None:
        with self._sse_lock:
            for q, owner in list(self._sse):
                if owner != workspace:      # another workspace's screen
                    continue
                try:
                    q.put_nowait(message)
                except queue.Full:
                    pass  # slow client: drop rather than block

    def open_stream(self, q: Any = None) -> Any:
        """Live messages of the workshop served now. `q`: anything with put_nowait (default: a queue)."""
        q = q if q is not None else queue.Queue(maxsize=500)
        with self._sse_lock:
            self._sse.append((q, tenancy.current_id()))
        return q

    def streams(self) -> int:
        """Pages receiving live messages."""
        with self._sse_lock:
            return len(self._sse)

    def close_stream(self, q: Any) -> None:
        with self._sse_lock:
            self._sse = [e for e in self._sse if e[0] is not q]

    # ---- dispatch loop
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return
            self._thread.join(timeout=2)  # a stop is in progress: wait for it, then restart
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="event-bus", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def drain(self, timeout: float = 5.0) -> None:
        """Process queued events synchronously (tests / shutdown)."""
        end = time.time() + timeout
        while not self._q.empty() and time.time() < end:
            try:
                name, payload, tenant = self._q.get_nowait()
            except queue.Empty:
                break
            self._dispatch(name, payload, tenant)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                name, payload, tenant = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            self._dispatch(name, payload, tenant)

    def _dispatch(self, name: str, payload: dict[str, Any], tenant: tenancy.Tenant | None = None) -> None:
        for h in self._subs.get(name, []) + self._subs.get("*", []):
            try:
                with tenancy.use(tenant):
                    h(name, payload)
            except Exception:  # noqa: BLE001 — a failing subscriber must not kill the bus
                log.exception("event handler failed for %s", name)


bus = EventBus()
