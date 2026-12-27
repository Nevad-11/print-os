"""Work due without anyone asking: post-processing timers, maintenance reminders, clean-up."""
from __future__ import annotations

import logging
import threading
import time

from printos.core import tenancy
from printos.modules import maintenance, postprocess

from .context import Service

log = logging.getLogger("printos.cloud.scheduler")


class Scheduler:
    EVERY, SLOW_EVERY = 2.0, 3600.0

    def __init__(self, s: Service) -> None:
        self.s = s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="cloud-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(10)

    def timers(self) -> int:
        with self.s.db.tx() as c:
            due = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_due_timers(%s) AS id", (time.time(),))]
        return sum(self._for(ws, postprocess.tick) for ws in due)

    def slow(self) -> None:
        with self.s.db.tx() as c:
            ids = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_maintenance() AS id")]
            c.execute("DELETE FROM cloud.rate_limits WHERE window_start < now() - interval '2 days'")
            c.execute("DELETE FROM cloud.sessions WHERE expires_at < now()")
            c.execute("DELETE FROM cloud.user_tokens WHERE expires_at < now()")
        self.s.files.clean()        # what a request did not finish; a deleted workspace is emptied here
        for ws in ids:
            self._for(ws, maintenance.check)

    def _for(self, workspace_id: str, fn) -> int:  # type: ignore[no-untyped-def]
        t = self.s.background_tenant(workspace_id)
        if t is None:
            return 0
        try:
            with tenancy.use(t):
                return fn() or 0
        except Exception:  # noqa: BLE001 - one workspace must not stop the others
            log.exception("scheduled work failed for workspace %s", workspace_id)
            return 0

    def _run(self) -> None:
        slow_at = 0.0
        while not self._stop.is_set():
            try:
                self.timers()
                if time.monotonic() >= slow_at:
                    slow_at = time.monotonic() + self.SLOW_EVERY
                    self.slow()
            except Exception:  # noqa: BLE001
                log.exception("scheduler failed")
            self._stop.wait(self.EVERY)
