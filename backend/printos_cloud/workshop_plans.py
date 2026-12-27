"""The plan of each workshop (modules/planner.py), computed again only when something changed.

The search for a good order is real computing, up to a second here. One plan is computed at a time for the whole
service, and serves every page and the reminders until a record of the workspace changes, opening hours begin or end,
or it gets old.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.i18n import get_lang
from printos.modules import planner


class WorkshopPlans:
    BUDGET, SECONDS = 4000, 1.0
    FRESH, KEPT = 60.0, 600.0          # for someone looking at it; for the reminders

    def __init__(self) -> None:
        self._one = threading.Semaphore(1)
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._kept: dict[tuple[str, str], tuple[tuple[int, str], float, float, dict[str, Any]]] = {}     # (workspace, language)

    def get(self, max_age: float = FRESH) -> dict[str, Any]:
        t, lang = tenancy.current(), get_lang()
        assert t
        with self._locks[t.id]:                      # those who ask together get the same one
            now = time.time()
            # read before computing: a change meanwhile counts
            key = (engine_db.backend().version(t.id), t.timezone)  # type: ignore[union-attr]
            kept = self._kept.get((t.id, lang))
            if kept and kept[0] == key and now < min(kept[1] + max_age, kept[2]):
                return kept[3]
            with self._one:
                plan = planner.compute(now, budget=self.BUDGET, time_cap=self.SECONDS)
            edges = [x for interval in plan["presence"] for x in interval if x > now]
            self._kept[(t.id, lang)] = (key, now, min(edges, default=float("inf")), plan)
            return plan

    def clean(self) -> None:
        """Forgets those nobody looked at for a while."""
        for k, kept in list(self._kept.items()):
            if time.time() - kept[1] > self.KEPT:
                self._kept.pop(k, None)
