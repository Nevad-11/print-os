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
# in French, like the commands of the operator (operate.py)
WHAT = {
    "backup": "Aucune sauvegarde réussie depuis plus de 26 heures. Regardez : docker compose logs nightly-backup",
    "disk": "Moins de 15 % du disque est libre. Plus rien ne pourra être ajouté quand il sera plein.",
    "jobs": "Une tâche du service est bloquée ou échoue sans cesse. Regardez : docker compose logs cloud",
    "errors": "Des erreurs sont écrites dans le journal. Regardez : docker compose logs cloud",
    "messages": "Des messages attendent depuis plus d'une heure (e-mails ou webhooks).",
}

NAMES = {"backup": "sauvegarde", "disk": "disque", "jobs": "tâches du service", "errors": "erreurs", "messages": "messages en attente"}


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
            out["disk"] = f"{WHAT['disk']} Reste : {disk.free / 2**30:.1f} Go."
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
            text = "\n\n".join([f"- {found[k]}" for k in new] + [f"- Terminé : {NAMES[k]}" for k in ended if k in NAMES])
            self.s.mailer.send(self.s.settings.operator_email, f"[{self.s.settings.brand}] " + ("à regarder : " + ", ".join(NAMES[k] for k in new) if new else "retour à la normale : " + ", ".join(NAMES[k] for k in ended if k in NAMES)),
                               f"{self.s.settings.public_url}\n\n{text}\n\nRappel dans un jour si cela dure.\n" if new else f"{self.s.settings.public_url}\n\n{text}\n")
        for k in over:
            del told[k]
        told |= dict.fromkeys(new, now)
        self.file.write_text(json.dumps(state), encoding="utf-8")        # after the e-mail left: a failure is tried again
