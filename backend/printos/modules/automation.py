"""Automation engine: event- and schedule-triggered scenarios.

trigger
  {"type": "event", "event": "print.finished", "cooldown_minutes": 0}
  {"type": "schedule", "every_minutes": 60}
  {"type": "schedule", "daily_at": "02:00", "weekdays": [0,1,2,3,4]}   (0 = lundi)
conditions (all must hold, evaluated on the event payload)
  [{"field": "printer_id", "op": "eq", "value": 3}]
actions
  {"type": "notify", "title": "...", "body": "... {name}", "level": "info"}
  {"type": "backup"}
  {"type": "report", "report": "stock" | "activity", "days": 7}
  {"type": "stock_check"}
  {"type": "webhook", "url": "https://…"}     (POST JSON, user-configured)
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
import time
from typing import Any

import httpx

from ..core.db import get_setting, now
from ..core.events import EVENT_TYPES, bus
from ..core.notify import notify
from . import registry
from ..core.i18n import N_, tr

log = logging.getLogger("printos.automation")

OPS = {
    "eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
    "gt": lambda a, b: a is not None and a > b, "gte": lambda a, b: a is not None and a >= b,
    "lt": lambda a, b: a is not None and a < b, "lte": lambda a, b: a is not None and a <= b,
    "contains": lambda a, b: a is not None and str(b).lower() in str(a).lower(),
}
ACTION_TYPES = ("notify", "backup", "report", "stock_check", "webhook")

_TPL = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def render(template: str, payload: dict[str, Any]) -> str:
    """Only plain {key} substitution — no attribute/format-spec access."""
    def sub(m: re.Match[str]) -> str:
        v = payload.get(m.group(1))
        if isinstance(v, float):
            return f"{v:.2f}".rstrip("0").rstrip(".")
        return "" if v is None else str(v)
    return _TPL.sub(sub, template or "")


def validate(a: dict[str, Any]) -> None:
    t = a.get("trigger") or {}
    if t.get("type") == "event":
        if t.get("event") not in EVENT_TYPES:
            raise ValueError(tr("Événement inconnu : {0}", t.get('event')))
    elif t.get("type") == "schedule":
        if not t.get("every_minutes") and not t.get("daily_at"):
            raise ValueError(tr("Planification : every_minutes ou daily_at requis"))
        if t.get("every_minutes") is not None and float(t["every_minutes"]) < 1:
            raise ValueError(tr("Intervalle minimal : 1 minute"))
        if t.get("daily_at") and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t["daily_at"]):
            raise ValueError(tr("daily_at doit être au format HH:MM"))
    else:
        raise ValueError(tr("Type de déclencheur invalide"))
    for c in a.get("conditions") or []:
        if c.get("op") not in OPS or not c.get("field"):
            raise ValueError(tr("Condition invalide : {0}", c))
    acts = a.get("actions") or []
    if not acts:
        raise ValueError(tr("Au moins une action est requise"))
    for act in acts:
        if act.get("type") not in ACTION_TYPES:
            raise ValueError(tr("Action inconnue : {0}", act.get('type')))
        if act["type"] == "webhook" and not str(act.get("url", "")).startswith(("http://", "https://")):
            raise ValueError(tr("URL de webhook invalide"))
        if act["type"] == "report" and act.get("report") not in ("stock", "activity"):
            raise ValueError(tr("Rapport inconnu"))


STATUS_LABELS = {"planned": N_("Planifiée"), "printing": N_("En cours"), "success": N_("Réussie"),
                 "failed": N_("Échouée"), "cancelled": N_("Annulée")}

DEFAULTS = [
    {"name": N_("Notification de fin d'impression"), "enabled": True,
     "trigger": {"type": "event", "event": "print.finished"}, "conditions": [],
     "actions": [{"type": "notify", "level": "success", "title": N_("Impression terminée"),
                  "body": "{name} — {printer_name}"}]},
    {"name": N_("Alerte d'échec d'impression"), "enabled": True,
     "trigger": {"type": "event", "event": "print.failed"}, "conditions": [],
     "actions": [{"type": "notify", "level": "error", "title": N_("Impression interrompue"),
                  "body": "{name} — {printer_name} ({status}) {failure_reason}"}]},
    {"name": N_("Alerte de stock bas"), "enabled": True,
     "trigger": {"type": "event", "event": "stock.low", "cooldown_minutes": 720}, "conditions": [],
     "actions": [{"type": "notify", "level": "warning", "title": N_("Stock bas"),
                  "body": N_("{name} : {quantity} {unit} restant(s) (seuil {threshold})")}]},
    {"name": N_("Imprimante hors ligne ou en erreur"), "enabled": True,
     "trigger": {"type": "event", "event": "printer.offline", "cooldown_minutes": 30}, "conditions": [],
     "actions": [{"type": "notify", "level": "warning", "title": N_("Imprimante injoignable"),
                  "body": "{printer_name} : {error}"}]},
    {"name": N_("Erreur signalée par une imprimante"), "enabled": True,
     "trigger": {"type": "event", "event": "printer.error"}, "conditions": [],
     "actions": [{"type": "notify", "level": "error", "title": N_("Erreur imprimante"),
                  "body": "{printer_name} : {error}"}]},
    {"name": N_("Sauvegarde quotidienne"), "enabled": False,
     "trigger": {"type": "schedule", "daily_at": "02:00"}, "conditions": [],
     "actions": [{"type": "backup"}]},
    {"name": N_("Rapport hebdomadaire"), "enabled": False,
     "trigger": {"type": "schedule", "daily_at": "08:00", "weekdays": [0]}, "conditions": [],
     "actions": [{"type": "report", "report": "activity", "days": 7}]},
]


def seed_defaults() -> None:
    if registry.automations.count() == 0:
        # stored with their French key and shown / sent in the language in use (see localized());
        # a text the user changes is kept as written
        for a in DEFAULTS:
            registry.automations.create(dict(a))


def _default_texts() -> dict[str, str]:
    """Every built-in automation text, and its English / Spanish translation, -> its French key.

    Older versions stored the built-in automations already translated in the language of the first start
    (an install started in English kept English notifications after switching to French)."""
    from ..core.i18n import translations
    keys = {a["name"] for a in DEFAULTS} | {x[k] for a in DEFAULTS for x in a["actions"] for k in ("title", "body")
                                           if isinstance(x.get(k), str)}
    out = {k: k for k in keys}
    for lang in ("en", "es"):
        d = translations(lang)
        out.update({d[k]: k for k in keys if d.get(k)})
    return out


def localized(text: str | None) -> str | None:
    """A built-in automation text in the current language; any other text unchanged."""
    if not text:
        return text
    key = _default_texts().get(text)
    return tr(key) if key else text


class Engine:
    def __init__(self) -> None:
        self._cool: dict[tuple[int, str], float] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        bus.subscribe("*", self.on_event)
        self._stop.clear()
        self._thread = threading.Thread(target=self._scheduler, name="automation-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------- events
    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        for a in registry.automations.list(where={"enabled": 1}, limit=1000):
            t = a["trigger"] or {}
            if t.get("type") != "event" or t.get("event") != name:
                continue
            if not self._conditions(a, payload):
                continue
            cd = float(t.get("cooldown_minutes") or 0)
            if cd:
                key = (a["id"], f"{payload.get('entity', '')}:{payload.get('id', '')}:{payload.get('printer_id', '')}")
                last = self._cool.get(key, 0)
                if now() - last < cd * 60:
                    continue
                self._cool[key] = now()
            self.execute(a, {"event": name, **payload})

    def _conditions(self, a: dict[str, Any], payload: dict[str, Any]) -> bool:
        for c in a.get("conditions") or []:
            fn = OPS.get(c.get("op"))
            if not fn:
                return False
            try:
                if not fn(payload.get(c["field"]), c.get("value")):
                    return False
            except TypeError:
                return False
        return True

    # ------------------------------------------------------------- schedule
    @staticmethod
    def due(t: dict[str, Any], last: float | None, at: float) -> bool:
        if t.get("every_minutes"):
            return last is None or at - last >= float(t["every_minutes"]) * 60
        if t.get("daily_at"):
            h, m = map(int, t["daily_at"].split(":"))
            local = dt.datetime.fromtimestamp(at)
            if t.get("weekdays") and local.weekday() not in t["weekdays"]:
                return False
            slot = local.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
            return at >= slot and (last is None or last < slot) and at - slot < 6 * 3600
        return False

    def _scheduler(self) -> None:
        while not self._stop.wait(20):
            try:
                at = now()
                for a in registry.automations.list(where={"enabled": 1}, limit=1000):
                    t = a["trigger"] or {}
                    if t.get("type") == "schedule" and self.due(t, a.get("last_run_at"), at):
                        self.execute(a, {"event": "schedule"})
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")

    # ------------------------------------------------------------- actions
    def execute(self, a: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        msgs, status = [], "ok"
        for act in a.get("actions") or []:
            try:
                msgs.append(self._action(act, payload))
            except Exception as e:  # noqa: BLE001
                status = "error"
                msgs.append(f"{act.get('type')}: {e}")
                log.warning("automation %s action %s failed: %s", a["id"], act.get("type"), e)
        message = " | ".join(m for m in msgs if m)
        registry.automation_runs.create({"automation_id": a["id"], "ts": now(), "status": status, "message": message})
        registry.automations.update(a["id"], {"last_run_at": now(), "last_status": status})
        if status == "error":
            notify(tr("Automatisation en échec : {0}", a['name']), message, "error", "automation")
        return {"status": status, "message": message}

    def _action(self, act: dict[str, Any], payload: dict[str, Any]) -> str:
        typ = act["type"]
        if typ == "notify":
            if payload.get("status") in STATUS_LABELS:   # "failed" -> "échouée" in the notification text
                payload = {**payload, "status": tr(STATUS_LABELS[payload["status"]]).lower()}
            title = render(localized(act.get("title")) or tr("Notification"), payload)
            body = re.sub(r"\(\s*\)", "", render(localized(act.get("body")) or "", payload))   # empty "()" from missing values
            body = re.sub(r"\s{2,}", " ", body).strip(" —:")
            notify(title, body, act.get("level") or "info", "automation", {"event": payload.get("event")})
            return f"notification « {title} »"
        if typ == "backup":
            from .backup import create_backup
            info = create_backup("auto", include_simulations=bool(get_setting("backup", {}).get("include_simulations")))
            notify(tr("Sauvegarde effectuée"), info["name"], "success", "automation")
            return f"sauvegarde {info['name']}"
        if typ == "report":
            from . import reports
            r = reports.stock_report() if act.get("report") == "stock" else reports.activity_report(int(act.get("days") or 7))
            notify(tr("Rapport généré"), r["name"], "info", "automation", {"report": r["name"]})
            return f"rapport {r['name']}"
        if typ == "stock_check":
            from .services import low_stock_items
            items = low_stock_items()
            if items:
                names = ", ".join(f"{i.get('brand') or ''} {i['name']}".strip() for i in items[:10])
                notify(tr("{0} article(s) sous le seuil de stock", len(items)), names, "warning", "automation")
            return f"{len(items)} article(s) bas"
        if typ == "webhook":
            r = httpx.post(act["url"], json={"source": "PRINT OS", **{k: v for k, v in payload.items()
                                                                      if isinstance(v, (str, int, float, bool, type(None)))}},
                           timeout=10)
            r.raise_for_status()
            return f"webhook {r.status_code}"
        raise ValueError(tr("action inconnue {0}", typ))


engine = Engine()
