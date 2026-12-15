"""Read-only checks, local usage summaries and optional release lookup."""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
import time

import httpx

from ..core import db
from ..core.config import APP_VERSION, get_settings


def diagnostics() -> dict:
    settings = get_settings()
    try:
        with db.connect() as conn:
            healthy = conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.Error:
        healthy = False
    try:
        free = shutil.disk_usage(settings.data_dir).free
    except OSError:
        free = 0
    try:
        with tempfile.TemporaryFile(dir=settings.backups_dir) as probe:
            probe.write(b"PRINT OS")
            probe.flush()
        writable = True
    except OSError:
        writable = False
    return {
        "database": healthy,
        "free": free,
        "folders": writable,
        "ok": healthy and writable and free >= 512 * 1024**2,
    }


def latest_release() -> dict:
    response = httpx.get("https://api.github.com/repos/Nevad-11/print-os/releases/latest", timeout=8)
    response.raise_for_status()
    version = str(response.json()["tag_name"]).removeprefix("v")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("version")
    return {
        "latest": version,
        "available": tuple(map(int, version.split("."))) > tuple(map(int, APP_VERSION.split("."))),
    }


def insights() -> dict:
    with db.connect() as c:
        # Planned demand includes all outstanding copies, including the current one until deduction.
        stock = c.execute("""
            SELECT m.id, m.name, m.kind, m.quantity,
                   SUM(q.material_estimate * (q.quantity - q.done_count)) AS demand,
                   SUM(q.material_estimate IS NULL) AS unknown
            FROM queue_items q JOIN materials m ON m.id=q.material_id
            WHERE q.status IN ('queued','launching','printing') AND q.quantity>q.done_count
            GROUP BY m.id ORDER BY demand - m.quantity DESC
        """).fetchall()
        copies = dict(
            c.execute("""
            SELECT kind, SUM(quantity-done_count) FROM queue_items
            WHERE status IN ('queued','launching','printing') AND quantity>done_count GROUP BY kind
        """)
        )
        supplies = c.execute(
            """
            SELECT id,name,unit,quantity, per_print_fdm*? + per_print_resin*? AS demand
            FROM consumables WHERE per_print_fdm>0 OR per_print_resin>0
        """,
            (copies.get("fdm", 0), copies.get("resin", 0)),
        ).fetchall()
        conflicts = c.execute("""
            SELECT q.id, q.name, m.name AS material, COALESCE(p.kind,q.kind) AS technology
            FROM queue_items q JOIN materials m ON m.id=q.material_id
            LEFT JOIN printers p ON p.id=q.printer_id
            WHERE q.status IN ('queued','launching','printing') AND q.quantity>q.done_count
            AND (COALESCE(p.kind,q.kind)='resin') != (m.kind='resin')
        """).fetchall()
        usage = c.execute(
            """
            SELECT printer_id, m.kind, SUM(material_used) AS used
            FROM prints p JOIN materials m ON m.id=p.material_id
            WHERE p.status IN ('success','failed','cancelled') AND p.material_used IS NOT NULL
            AND COALESCE(ended_at, p.created_at)>=? GROUP BY printer_id, m.kind
        """,
            (time.time() - 7 * 86400,),
        ).fetchall()
        missing = c.execute("""
            SELECT COUNT(*) FROM queue_items WHERE status IN ('queued','launching','printing')
            AND quantity>done_count AND material_id IS NULL
        """).fetchone()[0]
    return {
        "stock": list(map(dict, stock)),
        "usage": list(map(dict, usage)),
        "unassigned": missing,
        "supplies": [dict(s) for s in supplies if s["demand"] > 0],
        "conflicts": list(map(dict, conflicts)),
    }
