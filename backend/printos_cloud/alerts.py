"""Tells whoever runs the service that something needs them: an e-mail when a problem begins, one a day while it lasts, one when it ends.

What the service cannot say of itself, that it is down, is for a monitor outside: /api/health (docs/saas/operations.md).
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .context import Service
    from .scheduler import Scheduler

log = logging.getLogger("printos.cloud.alerts")
DAY = 86400.0
BACKUP_HOURS, DISK_FREE = 26, 0.15
# kept in English, like the log and the commands: for the operator only
WHAT = {
    "backup": "No good backup for more than 26 hours. Look at: docker compose logs nightly-backup",
    "disk": "Less than 15 % of the disk is free. Nothing can be added once it is full.",
    "jobs": "A scheduled job is stuck or keeps failing. Look at: docker compose logs cloud",
    "errors": "Errors were written in the log. Look at: docker compose logs cloud",
    "messages": "Messages wait for more than an hour (e-mails or webhooks).",
}


class Alerts:
    def __init__(self, s: "Service", scheduler: "Scheduler") -> None:
        self.s, self.scheduler = s, scheduler
        self.file = s.settings.data_dir / "alerts.json"                  # a restart must not say everything again
        self._seen: tuple[int, int] = (0, 0)

    def _state(self) -> dict[str, Any]:
        try:
            return dict(json.loads(self.file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}

    def problems(self, now: float, state: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        data = self.s.settings.data_dir
        saved = data / "last-backup"                                     # written by nightly.sh
        if now - (saved.stat().st_mtime if saved.exists() else state.setdefault("since", now)) > BACKUP_HOURS * 3600:
            out["backup"] = WHAT["backup"]
        disk = shutil.disk_usage(data)
        if disk.free < DISK_FREE * disk.total:
            out["disk"] = f"{WHAT['disk']} Free: {disk.free / 2**30:.1f} GB."
        errors: Counter[str] = self.s.metrics.errors.by_logger
        before, self._seen = self._seen, (sum(self.scheduler.failures.values()), sum(errors.values()))
        if self.scheduler.stuck() or self._seen[0] - before[0] >= 3:
            out["jobs"] = WHAT["jobs"]
        if self._seen[1] > before[1]:
            out["errors"] = WHAT["errors"]
        with self.s.db.tx() as c:
            r = c.execute("SELECT value FROM cloud.totals() WHERE name = 'messages_oldest_seconds'").fetchone()
        if r and r["value"] > 3600:
            out["messages"] = WHAT["messages"]
        return out

    def check(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        state = self._state()
        told: dict[str, float] = state.setdefault("told", {})
        found = self.problems(now, state)
        new = [k for k in found if now - told.get(k, 0) >= DAY]
        # an error is a moment, not a state: it does not end
        over = [k for k in told if k not in found and (k != "errors" or now - told[k] >= DAY)]
        ended = [k for k in over if k != "errors"]
        if new or ended:
            text = "\n\n".join([f"- {found[k]}" for k in new] + [f"- Over: {WHAT[k]}" for k in ended if k in WHAT])
            self.s.mailer.send(self.s.settings.operator_email, f"[{self.s.settings.brand}] " + ("needs you: " + ", ".join(new) if new else "back to normal: " + ", ".join(ended)),
                               f"{self.s.settings.public_url}\n\n{text}\n\nIt is said again in a day if it lasts.\n" if new else f"{self.s.settings.public_url}\n\n{text}\n")
        for k in over:
            del told[k]
        told |= dict.fromkeys(new, now)
        self.file.write_text(json.dumps(state), encoding="utf-8")        # after the e-mail left: a failure is tried again
