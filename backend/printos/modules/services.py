"""Business operations shared by the REST API, the monitor and the AI assistant."""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import PurePosixPath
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
        return _do(conn)  # the owner of the transaction publishes after commit
    with transaction() as c:
        m = _do(c)
    _stock_changed(m, delta, reason, actor)
    return m


def _stock_changed(m: dict[str, Any], delta: float, reason: str, actor: str) -> None:
    audit(actor, "stock.adjust", {"material_id": m["id"], "delta": delta, "reason": reason})
    if delta < 0:      # a refund or a refill is not a reason to warn again
        check_material_low(m)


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
LAYERS = ("layers_printed", "layer_total")


def layer_count(v: Any) -> int | None:
    """A number of layers, or None when it is not one."""
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return int(n) if 0 <= n < 1e9 else None


def clean_params(params: dict[str, Any]) -> dict[str, Any]:
    """The details of a print are free, except what the counters add up. ValueError: someone has to correct them."""
    try:
        text = json.dumps(params, default=str, allow_nan=False)
    except ValueError:
        text = "\\u0000"
    bad = [k for k in LAYERS if params.get(k) is not None and layer_count(params[k]) is None]
    if bad or "\\u0000" in text:
        raise ValueError(tr("Détails de l'impression : valeur inattendue ({0}).", ", ".join(bad) or "params"))
    return params | {k: layer_count(params[k]) for k in LAYERS if params.get(k) is not None}


def create_print(data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    data = dict(data)
    if data.get("status") == "printing" and not data.get("started_at"):
        data["started_at"] = now()
    if data.get("status") in TERMINAL and not data.get("ended_at") and data.get("started_at") and data.get("duration_s"):
        data["ended_at"] = data["started_at"] + data["duration_s"]
    return _save_print(None, data, actor)


def announced_print(printer_id: int, filename: str | None, began: float | None = None) -> tuple[int, dict[str, Any]] | None:
    """The print prepared in PRINT OS that a job seen on a printer corresponds to: (its number, its details from now on).
    Exact file-name match first; then a queue item launched on the machine itself ('adopt_any').
    `began`: when that job started, if it was not just now; it cannot be older than the announcement."""
    fname = PurePosixPath(str(filename or "")).name
    cands = [c for c in registry.prints.list(where={"printer_id": printer_id, "status": "planned"}, limit=20)
             if (began is None or began > c["created_at"] - 300)       # clocks of two computers
             and (now() - c["created_at"] < 6 * 3600
                  # still announced in the queue ("waiting for the machine"): no time limit
                  or registry.queue_items.count("current_print_id = ? AND status IN ('launching','printing')", (c["id"],)))]
    exact = [c for c in cands if fname and (c.get("params") or {}).get("sent_file")
             and PurePosixPath(c["params"]["sent_file"]).name == fname]
    anyc = [c for c in cands if (c.get("params") or {}).get("adopt_any")]
    pick = (exact or sorted(anyc, key=lambda c: c["created_at"]) or [None])[0]
    if not pick:
        return None
    params = dict(pick.get("params") or {})
    if params.pop("adopt_any", None) and fname:
        params["sent_file"] = fname
    return int(pick["id"]), params


def told_to_start(p: dict[str, Any], for_seconds: float = 0) -> float | None:
    """When PRINT OS asked the machine to start this print, if that was more than `for_seconds` ago."""
    at = (p.get("params") or {}).get("start_sent")
    return at if at and now() - at >= for_seconds else None


def starting(print_id: int) -> None:
    """Written before the machine is told, so that the print can be closed if it is never seen (monitor._never_seen)."""
    p = registry.prints.find(print_id)
    if p and p["status"] == "planned":
        registry.prints.update(print_id, {"params": (p.get("params") or {}) | {"start_sent": now()}})


def update_print(print_id: int, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    return _save_print(print_id, dict(data), actor)


class PrintWriteError(RuntimeError):
    """The print and its accounting changes were rolled back together."""


def _save_print(print_id: int | None, data: dict[str, Any], actor: str) -> dict[str, Any]:
    if isinstance(data.get("params"), dict):
        if actor not in ("user", "assistant"):      # a machine may count badly: its print is recorded all the same
            data["params"] = {k: v for k, v in data["params"].items() if k not in LAYERS or layer_count(v) is not None}
        data["params"] = clean_params(data["params"])
    # Read the old contribution under the same write lock as the update. A monitor
    # event racing an edit must never debit the same consumption twice.
    try:
        with transaction() as c:
            before = registry.prints.get(print_id, c) if print_id is not None else {}
            if before:
                status = data.get("status", before["status"])
                if status == "printing" and not (data.get("started_at") or before.get("started_at")):
                    data["started_at"] = now()
                if status in TERMINAL and before["status"] not in TERMINAL:
                    data.setdefault("ended_at", now())
                started = data.get("started_at", before.get("started_at"))
                ended = data.get("ended_at", before.get("ended_at"))
                if started and ended and not data.get("duration_s") and not before.get("duration_s"):
                    data["duration_s"] = max(0.0, ended - started)
                p = registry.prints.update(before["id"], data, c)
            else:
                p = registry.prints.create(data, c)
            _adjust_hours(c, before, p)
            changes = _adjust_consumption(c, before, p, actor)
            _refresh_cost(c, before, p)
    except (OSError, sqlite3.OperationalError) as exc:
        log.exception("print write rolled back")
        raise PrintWriteError(tr("Enregistrement annulé. Vérifiez le stockage puis réessayez.")) from exc

    if not before:
        audit(actor, "print.create", {"id": p["id"], "name": p["name"]})
    for material, delta, reason in changes:
        _stock_changed(material, delta, reason, actor)
    if before.get("status") != p["status"]:
        _after_status_change(p)
    return p


def _adjust_hours(c: sqlite3.Connection, before: dict, p: dict) -> None:
    seconds: dict[int, float] = {}
    for row, sign in ((before, -1), (p, 1)):
        pid = row.get("printer_id")
        if pid and row["status"] in TERMINAL and row.get("duration_s"):
            seconds[pid] = seconds.get(pid, 0) + sign * row["duration_s"]
    for pid, delta in seconds.items():
        if delta:
            c.execute("UPDATE printers SET hours_used = CASE WHEN hours_used + ? > 0 THEN hours_used + ? ELSE 0 END "
                      "WHERE id = ?", (delta / 3600, delta / 3600, pid))


def _adjust_consumption(c: sqlite3.Connection, before: dict, p: dict, actor: str) -> list:
    """Reconcile the net recorded debit. Never return more than was taken from stock."""
    mid = p.get("material_id")
    used = float(p.get("material_used") or 0) if mid and p["status"] in TERMINAL else 0
    if (before.get("stock_deducted") and used and before.get("material_id") == mid
            and before.get("material_used") == used):
        return []
    changes = []
    debits = {}
    if before.get("stock_deducted"):
        debits = dict(c.execute("SELECT material_id, -SUM(delta) FROM inventory_movements "
                                "WHERE print_id = ? GROUP BY material_id", (p["id"],)))
    if used:
        debits.setdefault(mid, 0)
    for material_id, taken in debits.items():
        desired = used if material_id == mid else 0
        delta = taken - desired
        if delta < 0:
            # When stock was insufficient, a reduction must not consume a later refill.
            if material_id == before.get("material_id") and before.get("stock_deducted"):
                delta = min(0, max(delta, float(before.get("material_used") or 0) - desired))
            delta = max(delta, -registry.materials.get(material_id, c)["quantity"])
        if abs(delta) < 1e-9:
            continue
        reason = tr("Impression #{0} {1}", p["id"], p["name"])
        material = adjust_stock(material_id, delta, reason, actor=actor, print_id=p["id"], conn=c)
        changes.append((material, delta, reason))
    if bool(used) != bool(p["stock_deducted"]):
        p["stock_deducted"] = int(bool(used))
        c.execute("UPDATE prints SET stock_deducted = ? WHERE id = ?", (p["stock_deducted"], p["id"]))
    return changes


def _after_status_change(p: dict[str, Any]) -> None:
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


def _refresh_cost(c: sqlite3.Connection, before: dict, p: dict) -> None:
    changed = any(before.get(k) != p.get(k) for k in
                  ("printer_id", "material_id", "material_used", "duration_s"))
    if p.get("cost"):
        if not before:
            return
        if not changed and (before.get("status") in TERMINAL) == (p["status"] in TERMINAL):
            return
        if not p["cost"].get("automatic"):
            p.update(registry.prints.update(p["id"], {"cost": {**p["cost"], "stale": True}}, c))
            return
        p.update(registry.prints.update(p["id"], {"cost": None}, c))
    if p["status"] not in TERMINAL or not (p.get("material_used") or p.get("duration_s")):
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
    p.update(registry.prints.update(p["id"], {"cost": {**result, "automatic": True}}, c))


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
            "SELECT date(COALESCE(started_at, created_at), 'unixepoch', 'localtime') AS day, "
            "SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) ok, "
            "SUM(CASE WHEN status IN ('failed','cancelled') THEN 1 ELSE 0 END) ko, COUNT(*) n "
            "FROM prints WHERE COALESCE(started_at, created_at) >= ? GROUP BY day ORDER BY day", (since,))]
        per_printer = [dict(r) for r in c.execute(
            "SELECT pr.id, pr.name, COUNT(p.id) n, "
            "SUM(CASE WHEN p.status = 'success' THEN 1 WHEN p.status IS NOT NULL THEN 0 END) ok, "
            "COALESCE(SUM(p.duration_s),0)/3600.0 hours FROM printers pr LEFT JOIN prints p "
            "ON p.printer_id = pr.id AND COALESCE(p.started_at, p.created_at) >= ? GROUP BY pr.id ORDER BY n DESC",
            (since,))]
        cost_total = 0.0
        for r in c.execute("SELECT cost FROM prints WHERE cost IS NOT NULL AND COALESCE(started_at, created_at) >= ?",
                           (since,)):
            import json
            try:
                cost = json.loads(r[0]) or {}
                if not cost.get("stale"):
                    cost_total += float(cost.get("total_cost") or 0)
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
