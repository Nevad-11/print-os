"""Maintenance tracking per printer.

Each task follows one usage counter, measured by PRINT OS — nothing is estimated:
  hours   printer hours (`printers.hours_used`: initial value entered by the user
          plus the duration of every finished print). This is total print time,
          NOT LCD exposure time, which no supported protocol reports.
  prints  number of finished prints (success, failure or cancellation)
  layers  layers printed, recorded for prints followed by a connected printer
          that reports layers (SDCP, Moonraker when the slicer provides them)
  days    calendar time

Intervals are always entered by the user (manufacturer manual, own experience):
PRINT OS ships suggestions of components to track, never lifetimes.
"""
from __future__ import annotations

import logging
from typing import Any

from ..core.db import audit, connect, now
from ..core.events import bus
from ..core.notify import notify
from . import registry, services

log = logging.getLogger("printos.maintenance")

METRICS = {
    "hours": {"label": "Heures d'impression", "unit": "h"},
    "prints": {"label": "Impressions", "unit": "impr."},
    "layers": {"label": "Couches imprimées", "unit": "couches"},
    "days": {"label": "Jours", "unit": "j"},
}

# Suggested components (names and a sensible counter only — the interval is the user's).
TEMPLATES: dict[str, list[dict[str, str]]] = {
    "resin": [
        {"component": "fep", "name": "Film du bac (FEP / PFA / ACF)", "metric": "layers",
         "hint": "Usure liée au nombre de décollements : le compteur de couches est le plus direct."},
        {"component": "lcd", "name": "Écran LCD", "metric": "hours",
         "hint": "Compteur = temps total d'impression, pas le temps d'exposition réel de l'écran."},
        {"component": "vat", "name": "Nettoyage du bac et filtrage de la résine", "metric": "prints", "hint": ""},
        {"component": "plate", "name": "Plateau : nettoyage et contrôle du nivellement", "metric": "prints", "hint": ""},
        {"component": "zaxis", "name": "Axe Z : nettoyage et lubrification", "metric": "hours", "hint": ""},
        {"component": "filter", "name": "Filtre / purificateur d'air (si équipé)", "metric": "hours", "hint": ""},
        {"component": "screen_protector", "name": "Film de protection de l'écran", "metric": "days", "hint": ""},
    ],
    "fdm": [
        {"component": "nozzle", "name": "Buse", "metric": "hours",
         "hint": "L'usure dépend fortement du filament (chargé fibre/paillettes = plus abrasif)."},
        {"component": "belts", "name": "Courroies : contrôle de la tension", "metric": "hours", "hint": ""},
        {"component": "rails", "name": "Axes / rails : nettoyage et lubrification", "metric": "hours", "hint": ""},
        {"component": "bed", "name": "Plateau : nettoyage et nivellement", "metric": "prints", "hint": ""},
        {"component": "extruder", "name": "Extrudeur : nettoyage de l'engrenage", "metric": "hours", "hint": ""},
        {"component": "fans", "name": "Ventilateurs : dépoussiérage", "metric": "days", "hint": ""},
        {"component": "ptfe", "name": "Tube PTFE", "metric": "hours", "hint": ""},
    ],
}


def counters(printer_id: int) -> dict[str, float]:
    p = registry.printers.get(printer_id)
    with connect() as c:
        prints = c.execute("SELECT COUNT(*) FROM prints WHERE printer_id = ? AND status IN "
                           "('success','failed','cancelled')", (printer_id,)).fetchone()[0]
        layers = c.execute("SELECT COALESCE(SUM(CAST(json_extract(params, '$.layers_printed') AS INTEGER)), 0) "
                           "FROM prints WHERE printer_id = ? AND status IN ('success','failed','cancelled')",
                           (printer_id,)).fetchone()[0]
        layer_prints = c.execute("SELECT COUNT(*) FROM prints WHERE printer_id = ? AND status IN "
                                 "('success','failed','cancelled') AND json_extract(params, '$.layers_printed') "
                                 "IS NOT NULL", (printer_id,)).fetchone()[0]
    return {"hours": float(p.get("hours_used") or 0), "prints": float(prints), "layers": float(layers),
            "days": now() / 86400, "_layer_prints": float(layer_prints), "_prints": float(prints)}


def evaluate(task: dict[str, Any], cnt: dict[str, float] | None = None) -> dict[str, Any]:
    cnt = cnt or counters(task["printer_id"])
    used = max(0.0, cnt[task["metric"]] - (task.get("baseline") or 0))
    interval = float(task["interval"])
    ratio = used / interval
    state = "due" if ratio >= 1 else "soon" if ratio * 100 >= float(task.get("warn_pct") or 90) else "ok"
    out = dict(task)
    out.update(used=used, remaining=interval - used, ratio=ratio, state=state if task.get("enabled", 1) else "off",
               unit=METRICS[task["metric"]]["unit"])
    if task["metric"] == "layers" and cnt["_prints"] and cnt["_layer_prints"] < cnt["_prints"]:
        out["coverage_note"] = (f"Couches connues pour {int(cnt['_layer_prints'])} impression(s) sur "
                                f"{int(cnt['_prints'])} : les impressions sans suivi des couches ne sont pas comptées.")
    return out


def list_tasks(printer_id: int | None = None) -> list[dict[str, Any]]:
    tasks = registry.maintenance_tasks.list(where={"printer_id": printer_id} if printer_id else None, limit=2000)
    cache: dict[int, dict[str, float]] = {}
    out = []
    for t in tasks:
        cnt = cache.setdefault(t["printer_id"], counters(t["printer_id"]))
        out.append(evaluate(t, cnt))
    order = {"due": 0, "soon": 1, "ok": 2, "off": 3}
    out.sort(key=lambda t: (order[t["state"]], -t["ratio"]))
    return out


def create(data: dict[str, Any], used_since: float = 0) -> dict[str, Any]:
    data = dict(data)
    if data.get("metric") not in METRICS:
        raise ValueError("Compteur inconnu")
    cnt = counters(data["printer_id"])
    data["baseline"] = cnt[data["metric"]] - max(0.0, used_since or 0)
    data["last_done_at"] = None if used_since else now()
    t = registry.maintenance_tasks.create(data)
    audit("user", "maintenance.create", {"id": t["id"], "name": t["name"]})
    check(t["printer_id"])
    return evaluate(registry.maintenance_tasks.get(t["id"]))


def update(task_id: int, data: dict[str, Any], used_since: float | None = None) -> dict[str, Any]:
    t = registry.maintenance_tasks.get(task_id)
    data = dict(data)
    metric = data.get("metric") or t["metric"]
    if metric not in METRICS:
        raise ValueError("Compteur inconnu")
    if used_since is not None or metric != t["metric"]:
        data["baseline"] = counters(t["printer_id"])[metric] - max(0.0, used_since or 0)
        if used_since is not None:
            data["last_done_at"] = now() if used_since == 0 else None   # date of the last service unknown
    data["notified"] = None   # re-evaluated below with the new settings
    registry.maintenance_tasks.update(task_id, data)
    check(t["printer_id"])
    return evaluate(registry.maintenance_tasks.get(task_id))


def mark_done(task_id: int, notes: str | None = None, cost: float | None = None,
              consume: bool = False, actor: str = "user") -> dict[str, Any]:
    t = registry.maintenance_tasks.get(task_id)
    cnt = counters(t["printer_id"])
    ev = evaluate(t, cnt)
    consumable_id = t.get("consumable_id") if consume else None
    if consumable_id:
        c = registry.consumables.find(consumable_id)
        if c:
            c = registry.consumables.update(consumable_id, {"quantity": max(0.0, (c.get("quantity") or 0) - 1)})
            services.check_consumable_low(c)
        else:
            consumable_id = None
    registry.maintenance_log.create({"task_id": task_id, "printer_id": t["printer_id"], "ts": now(),
                                     "name": t["name"], "metric": t["metric"], "usage": ev["used"],
                                     "cost": cost, "notes": notes, "consumable_id": consumable_id})
    registry.printer_events.create({"printer_id": t["printer_id"], "ts": now(), "kind": "maintenance",
                                    "message": t["name"] + (f" — {notes}" if notes else ""),
                                    "data": {"task_id": task_id, "usage": ev["used"], "unit": ev["unit"]}})
    registry.maintenance_tasks.update(task_id, {"baseline": cnt[t["metric"]], "last_done_at": now(),
                                                "notified": None})
    audit(actor, "maintenance.done", {"id": task_id, "name": t["name"], "usage": ev["used"]})
    bus.emit("maintenance.done", {"task_id": task_id, "printer_id": t["printer_id"], "name": t["name"]})
    return evaluate(registry.maintenance_tasks.get(task_id))


def log(printer_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    return registry.maintenance_log.list(where={"printer_id": printer_id} if printer_id else None, limit=limit)


def _fmt(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".") if v % 1 else str(int(v))


def check(printer_id: int | None = None) -> list[dict[str, Any]]:
    """Notify once when a task enters 'soon', once more when it becomes 'due'."""
    raised = []
    for t in list_tasks(printer_id):
        if t["state"] == "off":
            continue
        state, prev = t["state"], t.get("notified")
        if state == "ok":
            if prev:
                registry.maintenance_tasks.update(t["id"], {"notified": None})
            continue
        if prev == state or (prev == "due" and state == "soon"):
            continue
        p = registry.printers.find(t["printer_id"])
        pname = p["name"] if p else f"#{t['printer_id']}"
        if state == "due":
            title, level = f"Entretien à faire : {t['name']}", "warning"
            body = f"{pname} — {_fmt(t['used'])} {t['unit']} depuis le dernier entretien (intervalle {_fmt(t['interval'])})"
        else:
            title, level = f"Entretien bientôt : {t['name']}", "info"
            body = f"{pname} — reste {_fmt(t['remaining'])} {t['unit']} avant l'intervalle choisi"
        notify(title, body, level, "maintenance", {"task_id": t["id"], "printer_id": t["printer_id"]})
        bus.emit("maintenance.due", {"task_id": t["id"], "printer_id": t["printer_id"], "printer_name": pname,
                                     "name": t["name"], "state": state, "used": t["used"],
                                     "interval": t["interval"], "unit": t["unit"]})
        registry.maintenance_tasks.update(t["id"], {"notified": state})
        raised.append(t)
    return raised


def on_print_event(_name: str, payload: dict[str, Any]) -> None:
    if payload.get("printer_id"):
        check(payload["printer_id"])


def start_listening() -> None:
    bus.subscribe("print.finished", on_print_event)
    bus.subscribe("print.failed", on_print_event)
