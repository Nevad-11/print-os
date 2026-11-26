"""Business operations shared by the REST API, the monitor and the AI assistant."""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from ..core.db import audit, now, transaction
from ..core.events import bus
from . import registry
from ..core.i18n import tr

log = logging.getLogger("printos.services")


# ------------------------------------------------------------------ inventory

def adjust_stock(material_id: int, delta: float, reason: str, actor: str = "user",
                 print_id: int | None = None, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    def _do(c: sqlite3.Connection) -> dict[str, Any]:
        m = registry.materials.get(material_id, c)
        new_q = max(0.0, (m.get("quantity") or 0) + delta)
        registry.movements.create({"material_id": material_id, "ts": now(), "delta": delta, "reason": reason,
                                   "print_id": print_id, "actor": actor}, c)
        return registry.materials.update(material_id, {"quantity": new_q}, c)

    if conn is not None:
        m = _do(conn)
    else:
        with transaction() as c:
            m = _do(c)
    audit(actor, "stock.adjust", {"material_id": material_id, "delta": delta, "reason": reason})
    check_material_low(m)
    return m


def check_material_low(m: dict[str, Any]) -> bool:
    thr = m.get("low_stock_threshold")
    if thr is not None and (m.get("quantity") or 0) <= thr:
        unit = "ml" if m["kind"] == "resin" else "g"
        bus.emit("stock.low", {"entity": "material", "id": m["id"],
                               "name": f"{m.get('brand') or ''} {m['name']}".strip(),
                               "quantity": m.get("quantity"), "threshold": thr, "unit": unit,
                               "kind": m["kind"]})
        return True
    return False


def check_consumable_low(c: dict[str, Any]) -> bool:
    thr = c.get("low_stock_threshold")
    if thr is not None and (c.get("quantity") or 0) <= thr:
        bus.emit("stock.low", {"entity": "consumable", "id": c["id"], "name": c["name"],
                               "quantity": c.get("quantity"), "threshold": thr, "unit": c.get("unit")})
        return True
    return False


def low_stock_items() -> list[dict[str, Any]]:
    mats = registry.materials.list(extra_sql="low_stock_threshold IS NOT NULL AND quantity <= low_stock_threshold",
                                   limit=500)
    cons = registry.consumables.list(extra_sql="low_stock_threshold IS NOT NULL AND quantity <= low_stock_threshold",
                                     limit=500)
    return ([{"entity": "material", **m} for m in mats] + [{"entity": "consumable", **c} for c in cons])


# ------------------------------------------------------------------ prints

TERMINAL = ("success", "failed", "cancelled")


def create_print(data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    data = dict(data)
    if data.get("status") == "printing" and not data.get("started_at"):
        data["started_at"] = now()
    if data.get("status") in TERMINAL and not data.get("ended_at") and data.get("started_at") and data.get("duration_s"):
        data["ended_at"] = data["started_at"] + data["duration_s"]
    p = registry.prints.create(data)
    audit(actor, "print.create", {"id": p["id"], "name": p["name"]})
    _after_status_change(None, p, actor)
    return p


def update_print(print_id: int, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    before = registry.prints.get(print_id)
    data = dict(data)
    new_status = data.get("status", before["status"])
    if new_status == "printing" and not (data.get("started_at") or before.get("started_at")):
        data["started_at"] = now()
    if new_status in TERMINAL and before["status"] not in TERMINAL:
        data.setdefault("ended_at", now())
    started = data.get("started_at", before.get("started_at"))
    ended = data.get("ended_at", before.get("ended_at"))
    if started and ended and not data.get("duration_s") and not before.get("duration_s"):
        data["duration_s"] = max(0.0, ended - started)
    p = registry.prints.update(print_id, data)
    _after_status_change(before, p, actor)
    return p


def _after_status_change(before: dict[str, Any] | None, p: dict[str, Any], actor: str) -> None:
    old = before["status"] if before else None
    if old == p["status"]:
        _maybe_deduct(p, actor)
        return
    payload = {"print_id": p["id"], "name": p["name"], "printer_id": p.get("printer_id"),
               "material_id": p.get("material_id"), "status": p["status"],
               "duration_s": p.get("duration_s"), "failure_reason": p.get("failure_reason"),
               "source": p.get("source")}
    if p["printer_id"]:
        printer = registry.printers.find(p["printer_id"])
        payload["printer_name"] = printer["name"] if printer else None
        registry.printer_events.create({"printer_id": p["printer_id"], "ts": now(), "kind": f"print.{p['status']}",
                                        "message": p["name"], "data": {"print_id": p["id"]}})
    if p["status"] == "printing":
        bus.emit("print.started", payload)
    elif p["status"] == "success":
        bus.emit("print.finished", payload)
    elif p["status"] in ("failed", "cancelled"):
        bus.emit("print.failed", payload)
    if p["status"] in TERMINAL and p.get("printer_id") and p.get("duration_s"):
        with transaction() as c:
            c.execute("UPDATE printers SET hours_used = hours_used + ? WHERE id = ?",
                      (p["duration_s"] / 3600, p["printer_id"]))
    _maybe_deduct(p, actor)
    _maybe_cost(p)


def _maybe_cost(p: dict[str, Any]) -> None:
    """Cost of a finished print with the workshop rates, once; the user can recompute it with other inputs."""
    if p["status"] not in TERMINAL or p.get("cost") or not (p.get("material_used") or p.get("duration_s")):
        return
    from . import costs
    try:
        result = costs.compute(costs.CostInput(
            printer_id=p.get("printer_id"), material_id=p.get("material_id"),
            material_quantity=p.get("material_used"),
            print_hours=p["duration_s"] / 3600 if p.get("duration_s") else None))
    except Exception as e:  # a missing rate must not break the end of a print
        log.info("automatic cost skipped for print %s: %s", p["id"], e)
        return
    p.update(registry.prints.update(p["id"], {"cost": {**result, "automatic": True}}))


def _maybe_deduct(p: dict[str, Any], actor: str) -> None:
    """Deduct material once, when a print reaches a terminal state with a known quantity."""
    if p["status"] not in TERMINAL or p.get("stock_deducted") or not p.get("material_id") or not p.get("material_used"):
        return
    with transaction() as c:
        row = c.execute("SELECT stock_deducted FROM prints WHERE id = ?", (p["id"],)).fetchone()
        if row and row[0]:
            return
        c.execute("UPDATE prints SET stock_deducted = 1 WHERE id = ?", (p["id"],))
    try:
        adjust_stock(p["material_id"], -float(p["material_used"]), tr("Impression #{0} {1}", p['id'], p['name']),
                     actor=actor, print_id=p["id"])
    except Exception:  # noqa: BLE001
        log.exception("stock deduction failed for print %s", p["id"])


# ------------------------------------------------------------------ statistics

def statistics(days: int = 30) -> dict[str, Any]:
    from ..core.db import connect
    since = now() - days * 86400
    with connect() as c:
        by_status = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) n FROM prints WHERE COALESCE(started_at, created_at) >= ? GROUP BY status",
            (since,))}
        finished = sum(by_status.get(s, 0) for s in TERMINAL)
        success_rate = (by_status.get("success", 0) / finished) if finished else None
        hours = c.execute("SELECT COALESCE(SUM(duration_s),0)/3600.0 FROM prints WHERE status IN "
                          "('success','failed','cancelled') AND COALESCE(started_at, created_at) >= ?",
                          (since,)).fetchone()[0]
        used = [dict(r) for r in c.execute(
            "SELECT m.kind, SUM(p.material_used) qty FROM prints p JOIN materials m ON m.id = p.material_id "
            "WHERE p.material_used IS NOT NULL AND COALESCE(p.started_at, p.created_at) >= ? GROUP BY m.kind",
            (since,))]
        daily = [dict(r) for r in c.execute(
            "SELECT date(COALESCE(started_at, created_at), 'unixepoch', 'localtime') day, "
            "SUM(status='success') ok, SUM(status IN ('failed','cancelled')) ko, COUNT(*) n "
            "FROM prints WHERE COALESCE(started_at, created_at) >= ? GROUP BY day ORDER BY day", (since,))]
        per_printer = [dict(r) for r in c.execute(
            "SELECT pr.id, pr.name, COUNT(p.id) n, SUM(p.status='success') ok, "
            "COALESCE(SUM(p.duration_s),0)/3600.0 hours FROM printers pr LEFT JOIN prints p "
            "ON p.printer_id = pr.id AND COALESCE(p.started_at, p.created_at) >= ? GROUP BY pr.id ORDER BY n DESC",
            (since,))]
        cost_total = 0.0
        for r in c.execute("SELECT cost FROM prints WHERE cost IS NOT NULL AND COALESCE(started_at, created_at) >= ?",
                           (since,)):
            import json
            try:
                cost_total += float((json.loads(r[0]) or {}).get("total_cost") or 0)
            except (ValueError, TypeError):
                pass
        totals = {
            "printers": c.execute("SELECT COUNT(*) FROM printers").fetchone()[0],
            "materials": c.execute("SELECT COUNT(*) FROM materials").fetchone()[0],
            "models": c.execute("SELECT COUNT(*) FROM models").fetchone()[0],
            "prints": c.execute("SELECT COUNT(*) FROM prints").fetchone()[0],
        }
    return {"days": days, "by_status": by_status, "success_rate": success_rate, "print_hours": hours,
            "material_used": used, "daily": daily, "per_printer": per_printer,
            "recorded_cost": cost_total, "totals": totals}
