"""Resin post-processing timers (wash, dry, cure).

A post-processing run is a group of ordered steps, usually linked to a print.
The first step starts immediately; each following step waits for the user
(the part has to be moved by hand) and is offered when the previous one ends.

Durations come from the user: presets (optionally tied to a resin) are created
by the user from the resin's datasheet and their own equipment. PRINT OS ships
no default durations.

Timers are persisted (end time stored), so they survive a restart; a timer that
ended while PRINT OS was closed is reported as such.
"""
from __future__ import annotations

import logging
import threading
import uuid
from typing import Any

from ..core.db import audit, connect, now
from ..core.events import bus
from ..core.notify import notify
from . import registry
from ..core.i18n import N_, tr

log = logging.getLogger("printos.postprocess")

STEPS = {"wash": N_("Lavage"), "dry": N_("Séchage"), "cure": N_("Polymérisation"), "other": N_("Autre étape")}
STEP_DONE = {"wash": N_("Lavage terminé"), "dry": N_("Séchage terminé"), "cure": N_("Polymérisation terminée"),
             "other": N_("Étape terminée")}
OPEN = ("pending", "running", "paused")


def _fmt_dur(s: float) -> str:
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d}"
    return f"{m} min" + (f" {sec:02d} s" if sec else "")


def _public(t: dict[str, Any]) -> dict[str, Any]:
    t = dict(t)
    if t["status"] == "running" and t.get("ends_at"):
        t["remaining_s"] = max(0.0, t["ends_at"] - now())
    t["step_label"] = tr(STEPS.get(t["step"], t["step"]))
    return t


def list_timers(active_only: bool = True, print_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    where = {"print_id": print_id} if print_id else None
    extra = "status IN ('pending','running','paused')" if active_only else ""
    rows = registry.postprocess_timers.list(where=where, extra_sql=extra, limit=limit,
                                            order="created_at DESC, seq ASC")
    return [_public(r) for r in rows]


def open_runs(limit: int = 20) -> list[dict[str, Any]]:
    """Every step (finished ones included) of the runs that still have an open step."""
    with connect() as c:
        gids = [r[0] for r in c.execute(
            "SELECT group_id FROM postprocess_timers WHERE status IN ('pending','running','paused') "
            "GROUP BY group_id ORDER BY MIN(created_at) DESC LIMIT ?", (limit,))]
    out: list[dict[str, Any]] = []
    for g in gids:
        out += [_public(r) for r in registry.postprocess_timers.list(where={"group_id": g}, order="seq ASC", limit=20)]
    return out


def start_group(steps: list[dict[str, Any]], print_id: int | None = None, label: str | None = None,
                start_now: bool = True) -> list[dict[str, Any]]:
    if not steps:
        raise ValueError(tr("Au moins une étape est requise"))
    pr = registry.prints.get(print_id) if print_id else None
    base = label or (pr["name"] if pr else tr("Post-traitement"))
    gid = uuid.uuid4().hex
    out = []
    for seq, st in enumerate(steps):
        if st.get("step") not in STEPS:
            raise ValueError(tr("Étape inconnue : {0}", st.get('step')))
        dur = float(st.get("duration_s") or 0)
        if dur <= 0 or dur > 48 * 3600:
            raise ValueError(tr("Durée invalide (entre 1 s et 48 h)"))
    for seq, st in enumerate(steps):
        dur = float(st["duration_s"])
        first = seq == 0 and start_now
        out.append(registry.postprocess_timers.create({
            "group_id": gid, "seq": seq, "print_id": print_id, "label": st.get("label") or base,
            "step": st["step"], "duration_s": dur, "status": "running" if first else "pending",
            "started_at": now() if first else None, "ends_at": now() + dur if first else None,
            "remaining_s": None if first else dur, "notes": st.get("notes")}))
    audit("user", "postprocess.start", {"group": gid, "print_id": print_id, "steps": [s["step"] for s in steps]})
    _changed(out[0])
    service.wake()
    return [_public(t) for t in out]


def _changed(t: dict[str, Any]) -> None:
    bus.emit("postprocess.changed", {"timer_id": t["id"], "print_id": t.get("print_id"), "status": t["status"]})


def action(timer_id: int, act: str, seconds: float | None = None) -> dict[str, Any]:
    t = registry.postprocess_timers.get(timer_id)
    st = t["status"]
    data: dict[str, Any]
    if act == "start":
        if st != "pending":
            raise ValueError(tr("Cette étape n'est pas en attente"))
        running = [x for x in registry.postprocess_timers.list(where={"group_id": t["group_id"],
                                                                      "status": "running"}, limit=5)]
        if running:
            raise ValueError(tr("Une autre étape de ce post-traitement est en cours"))
        dur = float(t.get("remaining_s") or t["duration_s"])
        data = {"status": "running", "started_at": now(), "ends_at": now() + dur, "remaining_s": None}
    elif act == "pause":
        if st != "running":
            raise ValueError(tr("Le minuteur n'est pas en marche"))
        data = {"status": "paused", "remaining_s": max(0.0, t["ends_at"] - now()), "ends_at": None}
    elif act == "resume":
        if st != "paused":
            raise ValueError(tr("Le minuteur n'est pas en pause"))
        data = {"status": "running", "ends_at": now() + float(t["remaining_s"] or 0), "remaining_s": None}
    elif act == "extend":
        s = float(seconds or 60)
        if not -3600 <= s <= 3600 or s == 0:
            raise ValueError(tr("Ajustement invalide"))
        if st == "running":
            data = {"ends_at": max(now() + 1, t["ends_at"] + s), "duration_s": max(1.0, t["duration_s"] + s)}
        elif st in ("paused", "pending"):
            data = {"remaining_s": max(1.0, float(t["remaining_s"] or t["duration_s"]) + s),
                    "duration_s": max(1.0, t["duration_s"] + s)}
        else:
            raise ValueError(tr("Minuteur terminé"))
    elif act == "finish":
        if st not in OPEN:
            raise ValueError(tr("Minuteur déjà terminé"))
        data = {"status": "done", "finished_at": now(), "ends_at": None, "remaining_s": None,
                "notes": ((t.get("notes") or "") + tr(" · terminé manuellement")).strip(" ·")}
    elif act == "cancel":
        if st not in OPEN:
            raise ValueError(tr("Minuteur déjà terminé"))
        data = {"status": "cancelled", "finished_at": now(), "ends_at": None}
    else:
        raise ValueError(tr("Action inconnue : {0}", act))
    out = registry.postprocess_timers.update(timer_id, data)
    _changed(out)
    service.wake()
    return _public(out)


def delete_group(group_id: str) -> int:
    rows = registry.postprocess_timers.list(where={"group_id": group_id}, limit=50)
    for r in rows:
        registry.postprocess_timers.delete(r["id"])
    if rows:
        _changed(rows[0])
    return len(rows)


def _next_pending(t: dict[str, Any]) -> dict[str, Any] | None:
    rows = registry.postprocess_timers.list(where={"group_id": t["group_id"], "status": "pending"},
                                            order="seq ASC", limit=1)
    return rows[0] if rows else None


def _complete(t: dict[str, Any], late: bool) -> None:
    out = registry.postprocess_timers.update(t["id"], {"status": "done", "finished_at": t["ends_at"],
                                                       "ends_at": None, "remaining_s": None})
    nxt = _next_pending(t)
    step = tr(STEPS.get(t["step"], t["step"]))
    body = t["label"]
    if late:
        body += tr(" — terminé pendant que PRINT OS était fermé")
    if nxt:
        body += (tr(" · Étape suivante : {0} ({1}), à démarrer quand la pièce est en place.", tr(STEPS.get(nxt['step'], nxt['step'])), _fmt_dur(nxt.get('remaining_s') or nxt['duration_s'])))
    notify(tr(STEP_DONE.get(t["step"], "Étape terminée")), body, "success", "postprocess",
           {"timer_id": t["id"], "print_id": t.get("print_id"), "next_timer_id": nxt["id"] if nxt else None})
    bus.emit("postprocess.done", {"timer_id": t["id"], "print_id": t.get("print_id"), "label": t["label"],
                                  "step": t["step"], "step_label": step, "late": late,
                                  "next_step": nxt["step"] if nxt else None})
    _changed(out)


def tick(at: float | None = None, late: bool = False) -> int:
    at = at if at is not None else now()
    due = registry.postprocess_timers.list(extra_sql="status = 'running' AND ends_at <= ?", extra_params=[at],
                                           order="ends_at ASC", limit=100)
    for t in due:
        try:
            _complete(t, late)
        except Exception:  # noqa: BLE001
            log.exception("timer %s completion failed", t["id"])
    return len(due)


def todo(days: int = 7) -> list[dict[str, Any]]:
    """Resin prints finished successfully recently with no post-processing recorded (and not dismissed)."""
    since = now() - days * 86400
    with connect() as c:
        rows = c.execute(
            "SELECT p.id, p.name, p.printer_id, p.material_id, "
            "COALESCE(p.ended_at, p.started_at + p.duration_s, p.created_at) AS ended_at, pr.name AS printer_name "
            "FROM prints p LEFT JOIN printers pr ON pr.id = p.printer_id "
            "LEFT JOIN materials m ON m.id = p.material_id "
            "WHERE p.status = 'success' AND COALESCE(p.ended_at, p.started_at + p.duration_s, p.created_at) >= ? "
            "AND (pr.kind = 'resin' OR m.kind = 'resin') "
            "AND json_extract(p.params, '$.postprocess_skipped') IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM postprocess_timers t WHERE t.print_id = p.id AND t.status != 'cancelled') "
            "ORDER BY p.ended_at DESC LIMIT 50", (since,)).fetchall()
    return [dict(r) for r in rows]


def dismiss(print_id: int) -> None:
    p = registry.prints.get(print_id)
    registry.prints.update(print_id, {"params": {**(p.get("params") or {}), "postprocess_skipped": True}})
    bus.emit("postprocess.changed", {"print_id": print_id})


def presets(material_id: int | None = None) -> list[dict[str, Any]]:
    rows = registry.postprocess_presets.list(limit=500)
    if material_id:
        # the resin's own presets first, then generic ones; other resins' presets last
        rows.sort(key=lambda r: (0 if r.get("material_id") == material_id else 1 if not r.get("material_id") else 2))
    return rows


class TimerService:
    """Completes running timers on time; also runs the hourly maintenance check (calendar-based tasks)."""

    def __init__(self) -> None:
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_maint = 0.0

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        tick(late=True)       # ended while the app was closed
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="postprocess-timers", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _next_due(self) -> float | None:
        with connect() as c:
            r = c.execute("SELECT MIN(ends_at) FROM postprocess_timers WHERE status = 'running'").fetchone()
        return r[0] if r and r[0] is not None else None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                tick()
                try:
                    from .planner import reminders
                    reminders.tick()
                except Exception:  # noqa: BLE001
                    log.exception("planner reminders failed")
                try:
                    from .autostart import starter
                    starter.tick()
                except Exception:  # noqa: BLE001
                    log.exception("automatic launches failed")
                try:
                    from ..core.remote import remote
                    remote.retry()
                except Exception:  # noqa: BLE001
                    log.exception("phone access retry failed")
                if now() - self._last_maint > 3600:
                    self._last_maint = now()
                    from . import maintenance
                    maintenance.check()
                    from ..core.remote import remote
                    remote.check_key_expiry()
                nxt = self._next_due()
                delay = 30.0 if nxt is None else min(30.0, max(0.05, nxt - now()))
            except Exception:  # noqa: BLE001
                log.exception("timer loop failed")
                delay = 5.0
            self._wake.wait(delay)
            self._wake.clear()


service = TimerService()
