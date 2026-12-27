"""Work due without anyone asking: post-processing timers, prints without news, reminders of the workshop plan and of
maintenance, clean-up. A print is never started from here."""
from __future__ import annotations

import logging
import threading
import time

from printos.core import tenancy
from printos.modules import maintenance, planner, postprocess

from .context import Service
from .prints import PATIENCE, START_WITHIN

log = logging.getLogger("printos.cloud.scheduler")


class Scheduler:
    EVERY, PLANS_EVERY, SLOW_EVERY = 2.0, 60.0, 3600.0

    def __init__(self, s: Service) -> None:
        self.s = s
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._reminders: dict[str, planner.Reminders] = {}

    def start(self) -> None:
        # plans are computed apart: a long queue somewhere must not delay the timers
        self._threads = [threading.Thread(target=f, name=n, daemon=True) for f, n in
                         ((self._run, "cloud-scheduler"), (self._run_plans, "cloud-plans"))]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(10)

    def timers(self) -> int:
        with self.s.db.tx() as c:
            due = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_due_timers(%s) AS id", (time.time(),))]
            late = [r["id"] for r in c.execute("SELECT cloud.workspaces_with_late_prints(%s) AS id", (START_WITHIN + PATIENCE,))]
        return sum(self._for(ws, postprocess.tick) for ws in due) + sum(self._for(ws, self.s.hub.prints.late) for ws in late)

    def plans(self) -> int:
        """Reminders of the workshop plan, for the workspaces that have one and something to print."""
        with self.s.db.tx() as c:
            ids = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_a_plan() AS id")]
        plans = self.s.workshop_plans
        plans.clean()
        self._reminders = {ws: self._reminders.get(ws) or planner.Reminders(lambda _: plans.get(plans.KEPT)) for ws in ids}
        done = 0
        for ws in ids:
            if self._stop.is_set():
                break
            done += self._for(ws, self._reminders[ws].tick)
        return done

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

    def _run_plans(self) -> None:
        while not self._stop.wait(self.PLANS_EVERY):
            try:
                self.plans()
            except Exception:  # noqa: BLE001
                log.exception("reminders of the plans failed")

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
