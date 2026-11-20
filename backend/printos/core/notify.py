"""Central notification service (persisted + pushed live to the UI)."""
from __future__ import annotations

import json
from typing import Any

from .db import now, transaction
from .events import bus

LEVELS = ("info", "success", "warning", "error")


def notify(title: str, body: str = "", level: str = "info", source: str = "system",
           data: dict[str, Any] | None = None) -> int:
    if level not in LEVELS:
        level = "info"
    with transaction() as c:
        cur = c.execute("INSERT INTO notifications(ts, level, title, body, source, data) VALUES (?,?,?,?,?,?)",
                        (now(), level, title, body, source, json.dumps(data or {}, default=str)))
        nid = int(cur.lastrowid)
    bus.broadcast({"type": "notification", "notification": {
        "id": nid, "ts": now(), "level": level, "title": title, "body": body, "source": source,
        "read": 0, "data": data or {}}})
    return nid
