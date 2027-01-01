"""Work due without anyone asking: post-processing timers, prints and works without news, scheduled automations, Bridges gone
away, reminders of the workshop plan and of maintenance, clean-up. A print is never started from here."""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from typing import Callable

from printos.core import tenancy
from printos.core.files import sweep
from printos.modules import automation, maintenance, planner, postprocess

from . import contracts
from .alerts import Alerts
from .context import Service
from .copies import LATE as LATE_COPY
from .prints import PATIENCE, START_WITHIN
from .works import LATE

log = logging.getLogger("printos.cloud.scheduler")


class Scheduler:
    EVERY, AUTOMATIONS_EVERY, PLANS_EVERY, SLOW_EVERY, FORGET_EVERY, ALERTS_EVERY = 2.0, 20.0, 60.0, 3600.0, 3600.0, 600.0
    AWAY = 600.0                  # seconds before a Bridge that left is worth a message
    PATIENCE = 900.0              # a round that lasts longer is stuck
    ROWS = 5000

    def __init__(self, s: Service) -> None:
        self.s = s
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._reminders: dict[str, planner.Reminders] = {}
        self._since = time.monotonic()
        self._ended: dict[str, float] = {}            # job -> when it last ended a round, failed or not
        self._every: dict[str, float] = {}
        self.failures: Counter[str] = Counter()

    def start(self) -> None:
        # plans and reports are computed apart: a long queue somewhere must not delay the timers
        self._threads = [threading.Thread(target=f, args=a, name=n, daemon=True) for f, a, n in
                         ((self._run, (), "cloud-scheduler"), (self._loop, (self.PLANS_EVERY, self.plans), "cloud-plans"),
                          (self._loop, (self.AUTOMATIONS_EVERY, self.automations), "cloud-automations"),
                          (self._loop, (self.FORGET_EVERY, self.retention), "cloud-retention"),
                          *([(self._loop, (self.SLOW_EVERY, lambda: contracts.every_hour(self.s)), "cloud-billing")] if self.s.billing else []),
                          *([(self._loop, (self.ALERTS_EVERY, Alerts(self.s, self).check), "cloud-alerts")] if self.s.settings.operator_email else []))]
        self._ended = {t.name: time.monotonic() for t in self._threads}
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(10)

    def ages(self) -> dict[str, float]:
        """Seconds since each job last ended a round."""
        now = time.monotonic()
        return {k: now - at for k, at in self._ended.items()}

    def stuck(self) -> bool:
        """A job that never ends its round: nothing it does happens any more, for anyone."""
        return any(age > self._every.get(k, 0) + self.PATIENCE for k, age in self.ages().items())

    def forget(self) -> None:
        """What is past its time, a few thousand rows of each table per round."""
        for _ in range(200):
            with self.s.db.tx() as c:
                r = c.execute("SELECT cloud.forget_old(%s, %s, %s) AS n", (self.s.settings.security_log_days, self.s.settings.workshop_log_days, self.ROWS)).fetchone()
            if not r or r["n"] < self.ROWS or self._stop.wait(0.05):
                return

    def files(self) -> None:
        """The contents that a request did not finish removing; a deleted workspace is emptied here."""
        until = time.monotonic() + 600
        while self.s.files.clean() and time.monotonic() < until and not self._stop.is_set():
            pass
        sweep(self.s.files.incoming())

    def retention(self) -> None:
        self.forget()
        self.files()

    def timers(self) -> int:
        with self.s.db.tx() as c:
            due = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_due_timers(%s) AS id", (time.time(),))]
            late = [r["id"] for r in c.execute("SELECT cloud.workspaces_with_late_prints(%s) AS id", (START_WITHIN + PATIENCE,))]
            lost = [r["id"] for r in c.execute("SELECT cloud.workspaces_with_late_works(%s) AS id", (LATE,))]
            halted = [r["id"] for r in c.execute("SELECT cloud.workspaces_with_late_copies(%s) AS id", (LATE_COPY,))]
        return sum(self._for(ws, postprocess.tick) for ws in due) + sum(self._for(ws, self.s.hub.prints.late) for ws in late) \
            + sum(self._for(ws, self.s.hub.works.late) for ws in lost) + sum(self._for(ws, self.s.hub.copies.late) for ws in halted)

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

    def automations(self) -> int:
        with self.s.db.tx() as c:
            due = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_schedules() AS id")]
            # after a restart, each Bridge has the same time as always to come back
            gone = [r["id"] for r in c.execute("SELECT cloud.workspaces_with_bridges_away(%s, %s::uuid[]) AS id", (
                self.AWAY, list(self.s.hub.links)))] if time.monotonic() - self._since > self.AWAY else []
        return sum(self._for(ws, automation.engine.tick) for ws in due) + sum(self._for(ws, lambda: self.s.hub.tell_away(self.AWAY)) for ws in gone)

    def slow(self) -> None:
        with self.s.db.tx() as c:
            ids = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_maintenance() AS id")]
            ran = [r["id"] for r in c.execute("SELECT workshop.workspaces_with_old_runs() AS id")]
            c.execute("DELETE FROM cloud.rate_limits WHERE window_start < now() - interval '2 days'")
            c.execute("DELETE FROM cloud.sessions WHERE expires_at < now()")
            c.execute("DELETE FROM cloud.user_tokens WHERE expires_at < now()")
        for ws in ids:
            self._for(ws, maintenance.check)
        for ws in ran:
            self._for(ws, self.s.automations.clean)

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

    def _loop(self, every: float, work: Callable[[], object]) -> None:
        name = threading.current_thread().name
        self._every[name] = every
        while not self._stop.wait(every):
            try:
                work()
            except Exception:  # noqa: BLE001
                self.failures[name] += 1
                log.exception("scheduled work failed: %s", name)
            self._ended[name] = time.monotonic()

    def _run(self) -> None:
        slow_at = 0.0
        while not self._stop.is_set():
            try:
                self.timers()
                if time.monotonic() >= slow_at:
                    slow_at = time.monotonic() + self.SLOW_EVERY
                    self.slow()
            except Exception:  # noqa: BLE001
                self.failures["cloud-scheduler"] += 1
                log.exception("scheduler failed")
            self._ended["cloud-scheduler"] = time.monotonic()
            self._stop.wait(self.EVERY)
