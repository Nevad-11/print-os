"""Workshop planner ("plan de nuit").

Spreads the print queue over the printers so that prints are launched while the
user is present and, as much as possible, end while the user is present too
(or shortly before they come back), with no printer left idle when it can be
avoided. Optionally prefers off-peak electricity hours.

Inputs, all from the user: weekly presence hours, absences, handling time per
technology, the longest acceptable wait for a finished part, and optionally an
off-peak tariff. Print durations come from the queue item (slicer estimate
typed by the user or read from the G-code file), else from earlier prints of
the same model. Estimates are corrected per printer by the real/estimated ratio
of past prints launched from the queue (needs at least 3 of them).

The plan is a suggestion: nothing here starts a printer. Printers with automatic launch
(modules/autostart.py) change only when a print may start: "plate confirmed" needs the user
present before the launch (to clear and confirm the plate) but not at the launch itself, so a
print can start in the night and end when the user is back; "fully automatic" needs no presence.

Method: list scheduling (queue order, first free printer) gives the baseline,
which is what happens without the planner; a local search (swaps and moves
between printers, fixed seed, bounded number of evaluations) then lowers a cost
made of: completion times (urgent items weigh more), time a finished part waits
for the user, lateness against due dates, and electricity cost when enabled.
Both plans are evaluated by the same simulator, so the comparison is fair, but
it is only as good as the durations and presence hours entered.
"""
from __future__ import annotations

import bisect
import logging
import random
import re
import statistics
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..core.db import connect, get_setting, set_setting
from ..core.i18n import N_, tr
from ..core.tenancy import zone

log = logging.getLogger("printos.planner")

INF = float("inf")
MAX_JOBS = 200
HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


# ------------------------------------------------------------------ settings

class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        if not HHMM.match(v) and v != "24:00":
            raise ValueError(tr("Heure au format HH:MM"))
        return v


class Absence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: date
    end: date
    label: str | None = Field(default=None, max_length=100)


class PlannerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # weekday 0 = Monday ... 6 = Sunday; a window ending before it starts runs past midnight
    presence: dict[str, list[Window]] = Field(default_factory=dict)
    absences: list[Absence] = Field(default_factory=list)
    handling_min: dict[str, float] = Field(default_factory=lambda: {"resin": 15.0, "fdm": 10.0})
    max_wait_h: dict[str, float] = Field(default_factory=lambda: {"resin": 2.0, "fdm": 12.0})
    # time a finished part stays on the printer before it is removed (resin: the resin drips back into the vat)
    drip_min: dict[str, float] = Field(default_factory=lambda: {"resin": 60.0, "fdm": 0.0})
    offpeak: list[Window] = Field(default_factory=list)
    price_peak_kwh: float | None = Field(default=None, ge=0)
    price_offpeak_kwh: float | None = Field(default=None, ge=0)
    eco: str = Field(default="off", pattern="^(off|normal|strong)$")
    learn: bool = True
    reminders: bool = True
    horizon_days: int = Field(default=7, ge=1, le=14)

    @field_validator("presence")
    @classmethod
    def _days(cls, v: dict[str, list[Window]]) -> dict[str, list[Window]]:
        for k, wins in v.items():
            if k not in {str(i) for i in range(7)}:
                raise ValueError(tr("Jour invalide (0 = lundi … 6 = dimanche)"))
            if len(wins) > 4:
                raise ValueError(tr("4 plages par jour au maximum"))
        return v

    @field_validator("handling_min", "max_wait_h", "drip_min")
    @classmethod
    def _kinds(cls, v: dict[str, float]) -> dict[str, float]:
        for k, x in v.items():
            if k not in ("resin", "fdm") or x < 0 or x > 24 * 60:
                raise ValueError(tr("Valeur invalide"))
        return v


def load_settings() -> PlannerSettings:
    raw = get_setting("planner") or {}
    try:
        return PlannerSettings(**raw)
    except Exception:  # noqa: BLE001 - corrupted settings must not break the page
        log.warning("invalid planner settings, using defaults")
        return PlannerSettings()


def save_settings(s: PlannerSettings) -> PlannerSettings:
    set_setting("planner", s.model_dump(mode="json"))
    return s


def configured(s: PlannerSettings) -> bool:
    return any(s.presence.get(str(d)) for d in range(7))


# ------------------------------------------------------------------ intervals

def _merge(iv: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for s, e in sorted(x for x in iv if x[1] > x[0]):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def _subtract(iv: list[tuple[float, float]], cut: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = []
    for s, e in iv:
        pieces = [(s, e)]
        for cs, ce in cut:
            nxt = []
            for ps, pe in pieces:
                if ce <= ps or cs >= pe:
                    nxt.append((ps, pe))
                    continue
                if cs > ps:
                    nxt.append((ps, cs))
                if ce < pe:
                    nxt.append((ce, pe))
            pieces = nxt
        out += pieces
    return out


def _ts(d: date, hhmm: str) -> float:
    """That hour of the workshop's own time zone."""
    if hhmm == "24:00":
        return datetime.combine(d + timedelta(days=1), time(0, 0), zone()).timestamp()
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, m), zone()).timestamp()


def _daily(windows_for, start: float, days: int) -> list[tuple[float, float]]:
    """Local-time daily windows (summer time included) from the day before `start`."""
    d0 = datetime.fromtimestamp(start, zone()).date() - timedelta(days=1)
    iv = []
    for k in range(days + 2):
        d = d0 + timedelta(days=k)
        for w in windows_for(d):
            s, e = _ts(d, w.start), _ts(d, w.end)
            if e <= s:          # runs past midnight
                e = _ts(d + timedelta(days=1), w.end)
            iv.append((s, e))
    return _merge(iv)


def presence_intervals(s: PlannerSettings, start: float, days: int) -> list[tuple[float, float]]:
    iv = _daily(lambda d: s.presence.get(str(d.weekday()), []), start, days)
    cut = [(_ts(a.start, "00:00"), _ts(a.end, "24:00")) for a in s.absences]
    end = start + days * 86400
    return [(max(a, start), min(b, end)) for a, b in _subtract(iv, cut) if b > start and a < end]


def offpeak_intervals(s: PlannerSettings, start: float, days: int) -> list[tuple[float, float]]:
    if not s.offpeak:
        return []
    return _daily(lambda d: s.offpeak, start, days + 1)


class Presence:
    def __init__(self, iv: list[tuple[float, float]]) -> None:
        self.iv = iv
        self.starts = [a for a, _ in iv]

    def _idx(self, t: float) -> int:
        """Index of the first interval that ends after t."""
        i = bisect.bisect_right(self.starts, t) - 1
        if i >= 0 and self.iv[i][1] > t:
            return i
        return i + 1

    def present(self, t: float) -> bool:
        i = bisect.bisect_right(self.starts, t) - 1
        return i >= 0 and self.iv[i][0] <= t < self.iv[i][1]

    def next_present(self, t: float) -> float:
        i = self._idx(t)
        if i >= len(self.iv):
            return INF
        return max(t, self.iv[i][0])

    def launch_at(self, t: float, h: float) -> float:
        """Earliest launch time s >= t + h such that the user is present during [s - h, s]."""
        i = self._idx(t)
        while i < len(self.iv):
            a, b = self.iv[i]
            s = max(t, a) + h
            if s <= b:
                return s
            i += 1
        return INF


def _latest_launch(self: "Presence", c: float, h: float, lo: float) -> float | None:
    """Latest launch s <= c (and >= lo) with the user present during [s - h, s]."""
    i = bisect.bisect_right(self.starts, c) - 1
    while i >= 0:
        a, b = self.iv[i]
        s = min(c, b)
        if s < lo:
            return None
        if s - h >= a:
            return s
        i -= 1
    return None


Presence.latest_launch = _latest_launch  # type: ignore[attr-defined]


def _overlap(s: float, e: float, iv: list[tuple[float, float]]) -> float:
    tot = 0.0
    for a, b in iv:
        if b <= s:
            continue
        if a >= e:
            break
        tot += min(b, e) - max(a, s)
    return tot


# ------------------------------------------------------------------ durations

_DUR_TOKEN = re.compile(r"(\d+(?:\.\d+)?)\s*(d|h|m|s)", re.I)
_GCODE_PATTERNS = [
    # PrusaSlicer, OrcaSlicer, SuperSlicer, Bambu Studio
    (re.compile(r"^;\s*estimated printing time(?: \(normal mode\))?\s*[=:]\s*(.+)$", re.I | re.M), "tokens"),
    (re.compile(r"^;\s*total estimated time\s*[=:]\s*(.+)$", re.I | re.M), "tokens"),
    # Cura, Elegoo Cura, Creality Print (seconds)
    (re.compile(r"^;TIME:(\d+(?:\.\d+)?)\s*$", re.M), "seconds"),
    # Simplify3D
    (re.compile(r"^;\s*Build time:\s*(\d+) hours? (\d+) minutes?", re.I | re.M), "hm"),
]


def _parse_tokens(txt: str) -> float | None:
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    toks = _DUR_TOKEN.findall(txt)
    if not toks:
        return None
    return sum(float(n) * mult[u.lower()] for n, u in toks)


def gcode_estimate_text(txt: str) -> float | None:
    for rx, kind in _GCODE_PATTERNS:
        m = rx.search(txt)
        if not m:
            continue
        if kind == "seconds":
            v: float | None = float(m.group(1))
        elif kind == "hm":
            v = int(m.group(1)) * 3600 + int(m.group(2)) * 60
        else:
            v = _parse_tokens(m.group(1))
        if v and 0 < v < 30 * 86400:
            return v
    return None


def file_estimate(path: Path, extension: str) -> float | None:
    """Print time written by the slicer in a text G-code file (header or footer). Resin files
    (.goo, .ctb, ...) are binary formats whose time field is not read: enter the estimate by hand."""
    if extension.lower() not in (".gcode", ".gco", ".g"):
        return None
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            head = f.read(256 * 1024)
            if size > 512 * 1024:
                f.seek(size - 256 * 1024)
            tail = f.read(256 * 1024)
        return gcode_estimate_text((head + b"\n" + tail).decode("utf-8", "replace"))
    except OSError:
        return None


_BASE = re.compile(r"\s*\(\d+/\d+\)\s*$")


def _history() -> list[dict[str, Any]]:
    with connect() as c:
        rows = c.execute(
            "SELECT p.id, p.name, p.printer_id, p.model_id, p.duration_s, p.started_at, p.ended_at, p.params, "
            "pr.kind FROM prints p LEFT JOIN printers pr ON pr.id = p.printer_id "
            "WHERE p.status = 'success' AND (p.duration_s > 0 OR (p.ended_at > p.started_at)) "
            "ORDER BY COALESCE(p.ended_at, p.created_at) DESC LIMIT 2000").fetchall()
    import json
    out = []
    for r in rows:
        d = dict(r)
        d["duration"] = d["duration_s"] or (d["ended_at"] - d["started_at"])
        try:
            d["params"] = json.loads(d["params"] or "{}")
        except ValueError:
            d["params"] = {}
        out.append(d)
    return out


def correction_factors(hist: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Per printer: median of real / estimated duration over the last 20 prints launched with an estimate."""
    by: dict[int, list[float]] = {}
    for h in hist:
        est = (h["params"] or {}).get("duration_estimate_s")
        if not est or not h["printer_id"] or not h["duration"]:
            continue
        r = h["duration"] / float(est)
        if 0.3 < r < 3:
            by.setdefault(h["printer_id"], []).append(r)
    out = {}
    for pid, rs in by.items():
        rs = rs[:20]
        if len(rs) >= 3:
            out[pid] = {"factor": round(min(1.6, max(0.6, statistics.median(rs))), 3), "samples": len(rs)}
        else:
            out[pid] = {"factor": 1.0, "samples": len(rs)}
    return out


def history_duration(item: dict[str, Any], hist: list[dict[str, Any]]) -> tuple[float, int] | None:
    base = _BASE.sub("", item["name"]).strip().lower()
    same = [h["duration"] for h in hist
            if (h.get("params") or {}).get("queue_item_id") == item["id"]
            or (item.get("model_id") and h["model_id"] == item["model_id"])
            or _BASE.sub("", h["name"] or "").strip().lower() == base]
    same = same[:10]
    if not same:
        return None
    return statistics.median(same), len(same)


# ------------------------------------------------------------------ model

@dataclass
class Job:
    key: str
    item_id: int
    copy: int
    name: str
    kind: str
    printers: list[int]
    raw_s: float
    source: str
    urgent: bool
    due: float | None
    rank: int
    material_id: int | None = None
    durations: dict[int, float] = field(default_factory=dict)
    base: str = ""
    quantity: int = 1


@dataclass
class PrinterState:
    id: int
    name: str
    kind: str
    power_w: float | None
    free_at: float
    current: dict[str, Any] | None
    state: str
    warning: str | None = None
    auto: str = "off"          # automatic launch: off | confirm | auto


@dataclass
class Ctx:
    now: float
    presence: Presence
    offpeak: list[tuple[float, float]]
    settings: PlannerSettings
    printers: dict[int, PrinterState]
    price_peak: float | None
    price_off: float | None
    # prints placed by hand (pins), already placed on their printer: rows as simulate() makes them
    blocks: dict[int, list[dict[str, Any]]] = field(default_factory=dict)

    def handling(self, kind: str) -> float:
        return float(self.settings.handling_min.get(kind, 10.0)) * 60

    def max_wait(self, kind: str) -> float:
        return float(self.settings.max_wait_h.get(kind, 12.0)) * 3600

    def drip(self, p: "PrinterState") -> float:
        """Seconds a finished part stays on the printer before it is removed (none when it ejects itself)."""
        if p.auto == "auto":
            return 0.0
        return float(self.settings.drip_min.get(p.kind, 60.0 if p.kind == "resin" else 0.0)) * 60


W_COMPLETION = 1.0          # per hour from now to the end of the print
W_URGENT = 2.0
W_RANK = 0.3
W_WAIT = {"resin": 3.0, "fdm": 1.0}   # per hour a finished part waits for the user
W_OVER_WAIT = 30.0          # per hour beyond the acceptable wait
W_LATE = 40.0               # per hour late against the due date
W_UNPLANNED = 5000.0
W_ECO = {"off": 0.0, "normal": 20.0, "strong": 100.0}   # per currency unit of electricity


def _energy(ctx: Ctx, p: PrinterState, s: float, e: float) -> tuple[float | None, float | None, float]:
    """kWh, cost, off-peak share of the print [s, e]."""
    if not p.power_w or e <= s:
        return None, None, 0.0
    hours = (e - s) / 3600
    kwh = p.power_w / 1000 * hours
    off_h = _overlap(s, e, ctx.offpeak) / 3600 if ctx.offpeak else 0.0
    share = off_h / hours if hours else 0.0
    if ctx.price_peak is None:
        return kwh, None, share
    po = ctx.price_off if ctx.price_off is not None else ctx.price_peak
    cost = p.power_w / 1000 * (off_h * po + (hours - off_h) * ctx.price_peak)
    return kwh, cost, share


def _job_cost(ctx: Ctx, p: PrinterState, j: Job, s: float, d: float, w: float, eco: float) -> tuple[float, dict[str, Any]]:
    e = s + d
    ready = e + ctx.drip(p)            # dripping is not waiting: the wait counts from the end of it
    back = ctx.presence.next_present(ready)
    wait = back - ready if back != INF else INF
    cost = w * (e - ctx.now) / 3600
    if p.auto == "auto":
        pass                       # the plate clears itself: a finished part does not block anything
    elif wait == INF:
        cost += W_UNPLANNED / 10
    else:
        cost += W_WAIT.get(p.kind, 1.0) * wait / 3600
        over = wait - ctx.max_wait(p.kind)
        if over > 0:
            cost += W_OVER_WAIT * over / 3600
    late = max(0.0, e - j.due) if j.due else 0.0
    cost += W_LATE * late / 3600
    kwh, ecost, share = _energy(ctx, p, s, e)
    if eco and ecost:
        cost += eco * ecost
    return cost, {"start": s, "end": e, "ready": ready, "back": None if back == INF else back,
                  "wait_s": None if wait == INF else wait, "late_s": late, "kwh": kwh,
                  "energy_cost": ecost, "offpeak_share": share}


def _candidates(ctx: Ctx, s0: float, d: float, h: float, t: float) -> list[float]:
    """Earliest launch, plus later launches that make the print end when the user is back
    (or start in off-peak hours). Delaying leaves the printer idle on purpose."""
    out = [s0]
    pres = ctx.presence
    i = pres._idx(s0 + d)
    for k in range(i, min(i + 3, len(pres.iv))):
        a = pres.iv[k][0]
        if a > s0 + d:
            c = pres.latest_launch(a - d, h, s0)
            if c is not None:
                out.append(c)
    if ctx.offpeak and ctx.settings.eco != "off":
        for a, _ in ctx.offpeak:
            if s0 < a < s0 + 36 * 3600:
                c = pres.launch_at(max(t, a - h), h)
                if c != INF:
                    out.append(c)
    return out


def _free_candidates(ctx: Ctx, s0: float, d: float) -> list[float]:
    """Automatic launch: the start does not need the user. Earliest start, starts that make the
    print end when the user comes back, off-peak starts."""
    out = [s0]
    pres = ctx.presence
    i = pres._idx(s0 + d)
    for k in range(i, min(i + 3, len(pres.iv))):
        c = pres.iv[k][0] - d
        if c > s0:
            out.append(c)
    if ctx.offpeak and ctx.settings.eco != "off":
        out += [a for a, _ in ctx.offpeak if s0 < a < s0 + 36 * 3600]
    return out


def _fit(ctx: Ctx, p: PrinterState, c: float, d: float, h: float) -> float:
    """Moves a launch at c later until the print (preparation to removal) does not overlap a print
    placed by hand on this printer."""
    blocks = ctx.blocks.get(p.id)
    if not blocks or c == INF:
        return c
    pre = 0.0 if p.auto == "auto" else h
    drip = ctx.drip(p)
    moved = True
    while moved and c != INF:
        moved = False
        for b in blocks:
            if c - pre < b["ready"] and b["prep"] < c + d + drip:
                c = b["ready"] if p.auto == "auto" else ctx.presence.launch_at(b["ready"], h)
                moved = True
    return c


def _presence_end(pres: Presence, t: float) -> float:
    """End of the presence window around t (the last moment to confirm the plate)."""
    i = bisect.bisect_right(pres.starts, t) - 1
    if i >= 0 and pres.iv[i][0] <= t <= pres.iv[i][1]:
        return pres.iv[i][1]
    return t


def simulate(ctx: Ctx, seqs: dict[int, list[Job]], n_rank: int, delay: bool = True) -> tuple[float, list[dict[str, Any]]]:
    cost = 0.0
    rows: list[dict[str, Any]] = []
    eco = W_ECO[ctx.settings.eco]
    for pid, seq in seqs.items():
        p = ctx.printers[pid]
        t = p.free_at + (ctx.drip(p) if p.current else 0.0)   # the part being printed drips first
        h = ctx.handling(p.kind)
        ws = [W_COMPLETION * (1 + W_URGENT * j.urgent + W_RANK * (1 - j.rank / max(1, n_rank))) for j in seq]
        suffix = [0.0] * (len(seq) + 1)
        for k in range(len(seq) - 1, -1, -1):
            suffix[k] = suffix[k + 1] + ws[k]
        for k, j in enumerate(seq):
            d = j.durations[pid]
            if p.auto == "auto":
                s0 = _fit(ctx, p, max(t, ctx.now), d, h)   # no one needed: the printer clears its plate
                cands = _free_candidates(ctx, s0, d) if delay else [s0]
            elif p.auto == "confirm":
                s0 = _fit(ctx, p, ctx.presence.launch_at(t, h), d, h)   # the user clears and confirms the plate here...
                cands = _free_candidates(ctx, s0, d) if delay and s0 != INF else [s0]   # ...the start can be later
            else:
                s0 = _fit(ctx, p, ctx.presence.launch_at(t, h), d, h)
                cands = _candidates(ctx, s0, d, h, t) if delay and s0 != INF else [s0]
            if ctx.blocks.get(pid) and s0 != INF:   # around the prints placed by hand
                cands = sorted({c2 for c in cands if (c2 := _fit(ctx, p, c, d, h)) != INF})
                s0 = min(cands) if cands else INF
            if s0 == INF:
                cost += W_UNPLANNED
                rows.append({"job": j, "printer_id": pid, "start": None, "end": None})
                continue
            best = None
            for c in cands:
                jc, row = _job_cost(ctx, p, j, c, d, ws[k], eco)
                # a delay also pushes back every later print on this printer
                total = jc + suffix[k + 1] * (c - s0) / 3600
                if best is None or total < best[0] - 1e-9:
                    best = (total, jc, row)
            assert best is not None
            cost += best[1] + suffix[k + 1] * (best[2]["start"] - s0) / 3600
            start = best[2]["start"]
            auto_start = p.auto == "auto" or (p.auto == "confirm" and not ctx.presence.present(start))
            prep = s0 - h if p.auto == "confirm" else start if p.auto == "auto" else start - h
            rows.append({"job": j, "printer_id": pid, "prep": prep, "idle_s": start - s0, "auto": p.auto if auto_start else None,
                         "arm_until": _presence_end(ctx.presence, s0) if p.auto == "confirm" and auto_start else None, **best[2]})
            t = best[2]["ready"]
    return cost, rows


def _initial(ctx: Ctx, jobs: list[Job], n: int) -> dict[int, list[Job]]:
    """Queue order, each copy on the eligible printer that can launch it first (what happens by hand)."""
    seqs: dict[int, list[Job]] = {pid: [] for pid in ctx.printers}
    free = {pid: p.free_at for pid, p in ctx.printers.items()}
    for j in sorted(jobs, key=lambda j: (not j.urgent, j.rank)):
        best = None
        for pid in j.printers:
            s = ctx.presence.launch_at(free[pid], ctx.handling(ctx.printers[pid].kind))
            if best is None or s < best[0]:
                best = (s, pid)
        assert best is not None
        s, pid = best
        seqs[pid].append(j)
        if s != INF:
            free[pid] = s + j.durations[pid]
    return seqs


def _optimise(ctx: Ctx, seqs: dict[int, list[Job]], n: int, budget: int = 6000,
              time_cap: float = 3.0) -> tuple[dict[int, list[Job]], int]:
    rnd = random.Random(1234)
    best = {k: list(v) for k, v in seqs.items()}
    best_cost, _ = simulate(ctx, best, n)
    t0 = _time.monotonic()
    evals, since = 0, 0
    pids = list(best)
    while evals < budget and since < 1500 and _time.monotonic() - t0 < time_cap:
        cand = {k: list(v) for k, v in best.items()}
        a = rnd.choice(pids)
        if not cand[a]:
            since += 1
            continue
        i = rnd.randrange(len(cand[a]))
        job = cand[a][i]
        mv = rnd.random()
        if mv < 0.45 and len(cand[a]) > 1:                       # swap on one printer
            k = rnd.randrange(len(cand[a]))
            cand[a][i], cand[a][k] = cand[a][k], cand[a][i]
        elif mv < 0.8:                                          # move (same or other printer)
            b = rnd.choice(job.printers)
            cand[a].pop(i)
            cand[b].insert(rnd.randint(0, len(cand[b])), job)
        else:                                                   # swap between printers
            b = rnd.choice(pids)
            if b == a or not cand[b]:
                since += 1
                continue
            k = rnd.randrange(len(cand[b]))
            other = cand[b][k]
            if b not in job.printers or a not in other.printers:
                since += 1
                continue
            cand[a][i], cand[b][k] = other, job
        c, _ = simulate(ctx, cand, n)
        evals += 1
        if c < best_cost - 1e-9:
            best, best_cost, since = cand, c, 0
        else:
            since += 1
    return best, evals


# ------------------------------------------------------------------ building the plan

def _printer_states(now: float, items: list[dict[str, Any]], factors: dict[int, dict[str, Any]],
                    hist: list[dict[str, Any]]) -> dict[int, PrinterState]:
    from ..printers.monitor import monitor
    from . import autostart, registry
    out: dict[int, PrinterState] = {}
    for p in registry.printers.list(limit=200):
        live = monitor.status(p["id"])
        state = live.get("state") or "unknown"
        free_at, current, warn = now, None, None
        active = [it for it in items if it["status"] in ("launching", "printing")
                  and it.get("active_printer_id") == p["id"]]
        if state in ("printing", "paused"):
            rem = live.get("remaining_s")
            if rem is None and active:
                pr = registry.prints.find(active[0].get("current_print_id"))
                est = active[0].get("duration_estimate_s")
                if pr and pr.get("started_at") and est:
                    rem = max(0.0, pr["started_at"] + est * factors.get(p["id"], {}).get("factor", 1.0) - now)
            if rem is None:
                warn = tr("Fin de l'impression en cours inconnue : supposée maintenant")
                rem = 0.0
            if state == "paused":
                warn = tr("En pause : fin calculée comme si l'impression reprenait maintenant")
            free_at = now + rem
            current = {"name": live.get("filename") or (active[0]["name"] if active else tr("Impression en cours")),
                       "end": free_at, "estimated": bool(live.get("remaining_is_estimate"))}
        elif active:
            # not monitored (or waiting for the machine): estimate from the print record
            it = active[0]
            pr = registry.prints.find(it.get("current_print_id"))
            d = it.get("duration_estimate_s")
            if d is None:
                hd = history_duration(it, hist)
                d = hd[0] if hd else None
            started = (pr or {}).get("started_at") or now
            if d:
                free_at = max(now, started + d * factors.get(p["id"], {}).get("factor", 1.0))
            else:
                warn = tr("Durée de l'impression en cours inconnue : supposée finie")
            current = {"name": it["name"], "end": free_at, "estimated": True}
        elif state == "offline":
            warn = tr("Hors ligne : planifiée comme si elle était disponible")
        elif state == "error":
            warn = tr("En erreur : vérifiez la machine avant de suivre ce plan")
        mode = autostart.mode_of(p["id"])
        entry = autostart.entry_for(p["id"])
        if entry and not current:
            it = next((x for x in items if x["id"] == entry["item_id"]), None)
            d = (it or {}).get("duration_estimate_s")
            if d is None and it:
                hd = history_duration(it, hist)
                d = hd[0] if hd else None
            start = max(now, entry["start_at"])
            free_at = start + (d or 0) * factors.get(p["id"], {}).get("factor", 1.0)
            current = {"name": entry["item_name"], "end": free_at, "estimated": True, "programmed_at": entry["start_at"]}
            if not d:
                warn = tr("Durée de l'impression programmée inconnue : supposée finie au démarrage")
        out[p["id"]] = PrinterState(p["id"], p["name"], p["kind"], p.get("power_w"), free_at, current, state, warn, mode)
    return out


def _jobs(items: list[dict[str, Any]], printers: dict[int, PrinterState], factors: dict[int, dict[str, Any]],
          hist: list[dict[str, Any]], learn: bool) -> tuple[list[Job], list[dict[str, Any]]]:
    jobs: list[Job] = []
    unplanned: list[dict[str, Any]] = []
    queued = [it for it in items if it["status"] == "queued"]
    for rank, it in enumerate(queued):
        elig = [pid for pid, p in printers.items()
                if (it["printer_id"] == pid if it["printer_id"] else p.kind == it["kind"])]
        if not elig:
            unplanned.append({"item_id": it["id"], "name": it["name"],
                              "reason": tr("Aucune imprimante compatible")})
            continue
        raw, source = it.get("duration_estimate_s"), it.get("duration_source") or ("user" if it.get("duration_estimate_s") else None)
        if not raw:
            hd = history_duration(it, hist)
            if hd:
                raw = hd[0]
                source = "history"
        if not raw:
            unplanned.append({"item_id": it["id"], "name": it["name"],
                              "reason": tr("Durée inconnue : indiquez l'estimation du trancheur dans la file")})
            continue
        left = max(0, it["quantity"] - it["done_count"])
        for c in range(left):
            if len(jobs) >= MAX_JOBS:
                unplanned.append({"item_id": it["id"], "name": it["name"],
                                  "reason": tr("Au-delà de {0} impressions : non planifié", MAX_JOBS)})
                break
            j = Job(f"{it['id']}:{it['done_count'] + c + 1}", it["id"], it["done_count"] + c + 1,
                    it["name"] + (f" ({it['done_count'] + c + 1}/{it['quantity']})" if it["quantity"] > 1 else ""),
                    it["kind"], elig, float(raw), source or "user", bool(it.get("urgent")), it.get("due_at"),
                    rank, it.get("material_id"), base=it["name"], quantity=it["quantity"])
            for pid in elig:
                f = factors.get(pid, {}).get("factor", 1.0) if learn and source in ("user", "gcode") else 1.0
                j.durations[pid] = j.raw_s * f
            jobs.append(j)
    return jobs, unplanned


def _metrics(ctx: Ctx, rows: list[dict[str, Any]]) -> dict[str, Any]:
    planned = [r for r in rows if r.get("start") is not None]
    waits = [r["wait_s"] for r in planned if r["wait_s"] is not None]
    absent_end = [r for r in planned if r["wait_s"] and r["wait_s"] > 60]
    over = [r for r in planned if r["wait_s"] is not None
            and r["wait_s"] > ctx.max_wait(ctx.printers[r["printer_id"]].kind)]
    costs = [r["energy_cost"] for r in planned if r["energy_cost"] is not None]
    idle = 0.0
    by: dict[int, list[dict[str, Any]]] = {}
    for r in planned:
        by.setdefault(r["printer_id"], []).append(r)
    for pid, rs in by.items():
        t = ctx.printers[pid].free_at
        for r in rs:
            idle += max(0.0, r["start"] - t)
            t = r["end"]
    return {
        "planned": len(planned), "unplanned": len(rows) - len(planned),
        "ends_while_away": len(absent_end), "over_max_wait": len(over),
        "wait_h": round(sum(waits) / 3600, 2), "max_wait_h": round(max(waits) / 3600, 2) if waits else 0,
        "late": sum(1 for r in planned if r["late_s"] > 0),
        "idle_h": round(idle / 3600, 2),
        "all_done_at": max((r["end"] for r in planned), default=None),
        "energy_cost": round(sum(costs), 2) if costs else None,
        "kwh": round(sum(r["kwh"] for r in planned if r["kwh"]), 3) or None,
    }


def _postprocess_hint(material_id: int | None) -> str | None:
    from . import postprocess
    pre = postprocess.presets(material_id)
    steps: dict[str, dict[str, Any]] = {}
    for p in pre:
        if material_id and p.get("material_id") not in (None, material_id):
            continue
        steps.setdefault(p["step"], p)
    if not steps:
        return None
    order = [s for s in ("wash", "dry", "cure", "other") if s in steps]
    return tr(" puis ").join(f"{tr(postprocess.STEPS[s]).lower()} {round(steps[s]['duration_s'] / 60)} min" for s in order)


def _fmt(ts: float) -> str:
    d = datetime.fromtimestamp(ts, zone())
    today = datetime.now(zone()).date()
    day = "" if d.date() == today else (tr("demain ") if d.date() == today + timedelta(days=1)
                                        else d.strftime("%d/%m "))
    return f"{day}{d:%H:%M}"


def _unload(at: float, p: PrinterState, part: str, ended: float, item_id: int | None, copy: int | None,
            hint: str | None, drip: float = 0.0) -> dict[str, Any]:
    late = tr(" (fini vers {0})", _fmt(ended)) if at > ended + drip + 60 else ""
    dripped = tr(" après {0} min d'égouttage", round(drip / 60)) if drip else ""
    return {"at": at, "kind": "unload", "printer_id": p.id, "item_id": item_id, "copy": copy,
            "part": part, "late": late + dripped, "hint": hint, "ended": ended, "ready": ended + drip,
            "text": tr("Retirer « {0} » de {1}{2}", part, p.name, dripped + late) + (f", {hint}" if hint else "")}


def _actions(ctx: Ctx, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    acts: list[dict[str, Any]] = []
    for pid, p in ctx.printers.items():
        if p.current:
            drip = ctx.drip(p)
            back = ctx.presence.next_present(p.current["end"] + drip)
            if back != INF:
                acts.append(_unload(back, p, p.current["name"], p.current["end"], None, None, None, drip))
    for r in rows:
        if r.get("start") is None:
            continue
        j: Job = r["job"]
        p = ctx.printers[r["printer_id"]]
        if r.get("auto") == "auto":
            acts.append({"at": r["start"], "until": r["start"], "kind": "auto", "printer_id": p.id,
                         "item_id": j.item_id, "copy": j.copy, "part": j.name, "end": r["end"], "start": r["start"],
                         "text": tr("Démarrage automatique de « {0} » sur {1} à {2} (fin vers {3})", j.name, p.name, _fmt(r['start']), _fmt(r['end']))})
        elif r.get("auto") == "confirm":
            acts.append({"at": r["prep"], "until": r["arm_until"], "kind": "arm", "printer_id": p.id,
                         "item_id": j.item_id, "copy": j.copy, "part": j.name, "end": r["end"], "start": r["start"],
                         "text": tr("Libérer le plateau de {0} et programmer « {1} » : démarrage automatique à {2}, fin vers {3}",
                                    p.name, j.name, _fmt(r['start']), _fmt(r['end']))})
        else:
            acts.append({"at": r["prep"], "until": r["start"], "kind": "launch", "printer_id": p.id,
                         "item_id": j.item_id, "copy": j.copy, "part": j.name, "end": r["end"], "start": r["start"],
                         "text": tr("Préparer et lancer « {0} » sur {1} (fin vers {2})", j.name, p.name, _fmt(r['end']))})
        if r.get("back") is not None and r.get("auto") != "auto":   # an ejected part needs no unloading at the printer
            hint = _postprocess_hint(j.material_id) if p.kind == "resin" else None
            acts.append(_unload(r["back"], p, j.name, r["end"], j.item_id, j.copy, hint, ctx.drip(p)))
    acts.sort(key=lambda a: (a["at"], 0 if a["kind"] == "unload" else 1))
    # unloading a part and launching the next one on the same printer at once: one intervention
    merged: list[dict[str, Any]] = []
    for a in acts:
        prev = next((m for m in reversed(merged) if m["printer_id"] == a["printer_id"]), None)
        if a["kind"] in ("launch", "arm") and prev and prev["kind"] == "unload" and abs(a["at"] - prev["at"]) < 120:
            merged.remove(prev)
            name = ctx.printers[a["printer_id"]].name
            txt = (tr("Retirer « {0} »{1}, puis lancer « {2} » sur {3} (fin vers {4})", prev['part'], prev['late'], a['part'], name, _fmt(a['end']))
                   if a["kind"] == "launch" else
                   tr("Retirer « {0} »{1} de {2}, puis programmer « {3} » : démarrage automatique à {4}, fin vers {5}",
                      prev['part'], prev['late'], name, a['part'], _fmt(a['start']), _fmt(a['end'])))
            if prev["hint"]:
                txt += tr(". Pièce retirée : {0}", prev['hint'])
            merged.append({**a, "unload_item_id": prev["item_id"], "text": txt})
            continue
        merged.append(a)
    merged.sort(key=lambda a: a["at"])
    return merged


def compute(now: float | None = None, budget: int = 6000, time_cap: float = 3.0) -> dict[str, Any]:
    from . import printqueue
    now = now if now is not None else _time.time()
    s = load_settings()
    days = s.horizon_days
    pres = Presence(presence_intervals(s, now, days))
    off = offpeak_intervals(s, now, days)
    from .costs import defaults as cost_defaults
    flat = cost_defaults().get("electricity_price_kwh")
    price_peak = s.price_peak_kwh if s.price_peak_kwh is not None else flat
    price_off = s.price_offpeak_kwh if s.price_offpeak_kwh is not None else price_peak
    from . import autostart
    items = printqueue.list_items()
    programmed = autostart.schedule()
    for e in programmed:   # a programmed copy is already placed on its printer
        for it in items:
            if it["id"] == e["item_id"] and it["status"] == "queued":
                it["done_count"] = it["done_count"] + 1
    hist = _history()
    factors = correction_factors(hist) if s.learn else {}
    printers = _printer_states(now, items, factors, hist)
    ctx = Ctx(now, pres, off, s, printers, price_peak, price_off)
    out: dict[str, Any] = {
        "generated_at": now, "horizon_end": now + days * 86400, "configured": configured(s),
        "settings": s.model_dump(mode="json"), "presence": pres.iv, "offpeak": off,
        "present_now": pres.present(now), "next_presence": None if pres.next_present(now) == INF else pres.next_present(now),
        "factors": {str(k): v for k, v in factors.items()},
        "printers": [{"id": p.id, "name": p.name, "kind": p.kind, "state": p.state, "free_at": p.free_at,
                      "current": p.current, "warning": p.warning, "power_w": p.power_w, "autostart": p.auto}
                     for p in printers.values()],
        "programmed": programmed, "pins": [],
        "jobs": [], "actions": [], "unplanned": [], "metrics": None, "baseline": None, "warnings": [],
    }
    if not printers:
        out["warnings"].append(tr("Aucune imprimante enregistrée"))
        return out
    if not out["configured"]:
        out["warnings"].append(tr("Indiquez vos horaires de présence pour obtenir un plan"))
        return out
    jobs, unplanned = _jobs(items, printers, factors, hist, s.learn)
    out["unplanned"] = unplanned
    # prints placed by hand: their copy leaves the automatic search and is fixed on its printer
    pins = _clean_pins(items, programmed, set(printers))
    pinned: list[tuple[dict[str, Any], Job]] = []
    for pn in pins:
        j = next((j for j in jobs if j.item_id == pn["item_id"] and pn["printer_id"] in j.printers), None)
        if j is not None:
            jobs.remove(j)
            pinned.append((pn, j))
    ctx.blocks = _place_pins(ctx, pinned)
    pin_rows = [r for rs in ctx.blocks.values() for r in rs]
    out["pins"] = [{**pn, "name": j.base, "printer_name": printers[pn["printer_id"]].name} for pn, j in pinned]
    if s.eco != "off" and price_peak is None:
        out["warnings"].append(tr("Heures creuses : aucun prix de l'électricité renseigné, critère ignoré"))
    if s.eco != "off" and not any(p.power_w for p in printers.values()):
        out["warnings"].append(tr("Heures creuses : puissance des imprimantes non renseignée, critère ignoré"))
    if not jobs and not pin_rows:
        out["actions"] = _actions(ctx, [])
        return out
    n = max([j.rank for j in jobs] + [j.rank for _, j in pinned]) + 1
    base = _initial(ctx, jobs, n)
    _, base_rows = simulate(ctx, base, n, delay=False)
    best, evals = _optimise(ctx, base, n, budget=budget, time_cap=time_cap)
    _, rows = simulate(ctx, best, n)
    rows += pin_rows
    base_rows += pin_rows
    # copies of one item are interchangeable: number them in planned order
    by_item: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        by_item.setdefault(r["job"].item_id, []).append(r)
    for rs in by_item.values():
        copies = sorted(r["job"].copy for r in rs)
        for r, c in zip(sorted(rs, key=lambda r: (r["start"] is None, r["start"] or 0)), copies):
            j = r["job"]
            j.copy, j.key = c, f"{j.item_id}:{c}"
            if j.quantity > 1:
                j.name = f"{j.base} ({c}/{j.quantity})"
    out["metrics"], out["baseline"] = _metrics(ctx, rows), _metrics(ctx, base_rows)
    out["search"] = {"evaluations": evals}
    for r in rows:
        j: Job = r["job"]
        if r.get("start") is None:
            out["unplanned"].append({"item_id": j.item_id, "name": j.name,
                                     "reason": tr("Pas de créneau de présence dans les {0} prochains jours", days)})
            continue
        out["jobs"].append({
            "key": j.key, "item_id": j.item_id, "copy": j.copy, "name": j.name, "printer_id": r["printer_id"],
            "prep": r["prep"], "start": r["start"], "end": r["end"], "ready": r["ready"], "back": r["back"], "wait_s": r["wait_s"],
            "late_s": r["late_s"], "idle_s": r.get("idle_s", 0), "due_at": j.due, "urgent": j.urgent, "duration_s": j.durations[r["printer_id"]],
            "raw_duration_s": j.raw_s, "source": j.source, "kwh": r["kwh"], "energy_cost": r["energy_cost"],
            "offpeak_share": round(r["offpeak_share"], 3), "auto": r.get("auto"), "arm_until": r.get("arm_until"),
            "printers": j.printers, "pin_id": r.get("pin_id"), "pin_at": r.get("pin_at"), "pin_warning": r.get("pin_warning"),
        })
    out["jobs"].sort(key=lambda x: x["start"])
    out["actions"] = _actions(ctx, rows)
    return out


# ------------------------------------------------------------------ prints placed by hand (pins)
# The user drags a print in the calendar: that copy is pinned to a printer and a launch time, and the
# rest of the plan is arranged around it. A pin is consumed when a copy of the item is launched.

PIN_SNAP = 300   # seconds


def load_pins() -> list[dict[str, Any]]:
    return [dict(p) for p in (get_setting("planner_pins") or []) if isinstance(p, dict)]


def _save_pins(pins: list[dict[str, Any]]) -> None:
    set_setting("planner_pins", pins)


def _copies_left(item: dict[str, Any], programmed: list[dict[str, Any]]) -> int:
    n = max(0, int(item["quantity"]) - int(item["done_count"]))
    return max(0, n - sum(1 for e in programmed if e["item_id"] == item["id"]))


def _eligible(item: dict[str, Any], printer: dict[str, Any]) -> bool:
    return printer["kind"] == item["kind"] and (not item.get("printer_id") or item["printer_id"] == printer["id"])


def _clean_pins(items: list[dict[str, Any]], programmed: list[dict[str, Any]], printer_ids: set[int]) -> list[dict[str, Any]]:
    """Pins still meaningful: item still queued, printer still there, no more pins than copies left
    (a launched copy uses up the earliest pin). Saved when something was dropped."""
    pins = load_pins()
    by_id = {it["id"]: it for it in items if it["status"] in ("queued", "launching", "printing")}
    keep: list[dict[str, Any]] = []
    for pn in sorted(pins, key=lambda x: x["start_at"], reverse=True):   # latest first: the earliest go first
        it = by_id.get(pn.get("item_id"))
        if it is None or pn.get("printer_id") not in printer_ids:
            continue
        # a copy being launched or printed: the pins of the next copies wait for it
        if it["status"] == "queued" and sum(1 for k in keep if k["item_id"] == it["id"]) >= _copies_left(it, programmed):
            continue
        keep.append(pn)
    keep.sort(key=lambda x: x["start_at"])
    if len(keep) != len(pins):
        _save_pins(keep)
    return keep


def set_pin(item_id: int, printer_id: int, start_at: float, pin_id: str | None = None) -> dict[str, Any]:
    """Places one copy of a queued item on a printer at a launch time (or moves an existing pin)."""
    import uuid
    from . import autostart, printqueue, registry
    item = next((it for it in printqueue.list_items() if it["id"] == item_id), None)
    if item is None or item["status"] != "queued":
        raise ValueError(tr("Cette pièce n'est plus dans la file d'attente"))
    printer = registry.printers.find(printer_id)
    if printer is None:
        raise ValueError(tr("Imprimante introuvable"))
    if not _eligible(item, printer):
        raise ValueError(tr("« {0} » ne peut pas être imprimée sur {1}", item["name"], printer["name"]))
    start = round(float(start_at) / PIN_SNAP) * PIN_SNAP
    pins = load_pins()
    pn = next((x for x in pins if x.get("id") == pin_id), None) if pin_id else None
    if pn is None:
        if sum(1 for x in pins if x["item_id"] == item_id) >= _copies_left(item, autostart.schedule()):
            raise ValueError(tr("Toutes les copies de « {0} » sont déjà placées à la main", item["name"]))
        pn = {"id": uuid.uuid4().hex[:10], "item_id": item_id}
        pins.append(pn)
    pn.update({"printer_id": printer_id, "start_at": start, "set_at": _time.time()})
    _save_pins(pins)
    from ..core.db import audit
    from ..core.events import bus
    audit("user", "planner.pin", {"item_id": item_id, "printer_id": printer_id, "start_at": start})
    bus.emit("planner.changed", {})
    return pn


def drop_pins(printer_id: int) -> None:
    """The printer is deleted: the prints placed on it by hand go back to the automatic plan."""
    pins = load_pins()
    keep = [x for x in pins if x.get("printer_id") != printer_id]
    if len(keep) != len(pins):
        _save_pins(keep)


def remove_pin(pin_id: str | None = None) -> int:
    """Gives one pinned print (or all of them when pin_id is None) back to the automatic plan."""
    pins = load_pins()
    keep = [x for x in pins if pin_id is not None and x.get("id") != pin_id]
    _save_pins(keep)
    from ..core.db import audit
    from ..core.events import bus
    audit("user", "planner.unpin", {"pin": pin_id or "all"})
    bus.emit("planner.changed", {})
    return len(pins) - len(keep)


def _place_pins(ctx: Ctx, pinned: list[tuple[dict[str, Any], Job]]) -> dict[int, list[dict[str, Any]]]:
    """Rows of the prints placed by hand, printer by printer in time order. A pin is moved later only when
    the printer cannot start it at that time (still printing, another pin, time already past)."""
    out: dict[int, list[dict[str, Any]]] = {}
    eco = W_ECO[ctx.settings.eco]
    for pid in {pn["printer_id"] for pn, _ in pinned}:
        p = ctx.printers[pid]
        h = ctx.handling(p.kind)
        t = p.free_at + (ctx.drip(p) if p.current else 0.0)
        rows: list[dict[str, Any]] = []
        for pn, j in sorted((x for x in pinned if x[0]["printer_id"] == pid), key=lambda x: x[0]["start_at"]):
            d = j.durations[pid]
            earliest = max(t, ctx.now) if p.auto == "auto" else max(t + h, ctx.now)
            start = max(float(pn["start_at"]), earliest)
            _, row = _job_cost(ctx, p, j, start, d, W_COMPLETION, eco)
            auto, prep, arm = None, start - h, None
            if p.auto == "auto":
                auto, prep = "auto", start
            elif p.auto == "confirm" and not ctx.presence.present(start):
                s0 = ctx.presence.launch_at(t, h)
                if s0 <= start:
                    auto, prep, arm = "confirm", s0 - h, _presence_end(ctx.presence, s0)
            warning = None
            if start > pn["start_at"] + 60:
                warning = (tr("Heure dépassée : à lancer dès que possible") if pn["start_at"] < ctx.now
                           else tr("Décalée : la machine n'est pas libre plus tôt"))
            elif auto is None and not ctx.presence.present(start):
                warning = tr("Vous ne serez pas là à cette heure d'après vos horaires")
            row.update({"job": j, "printer_id": pid, "prep": prep, "idle_s": 0, "auto": auto, "arm_until": arm,
                        "pin_id": pn["id"], "pin_at": pn["start_at"], "pin_warning": warning})
            rows.append(row)
            t = row["ready"]
        out[pid] = rows
    return out


# ------------------------------------------------------------------ applying

def apply(assign_printers: bool = False) -> dict[str, Any]:
    """Reorder the queue by planned launch time; optionally pin each item to its planned printer."""
    from . import printqueue, registry
    plan = compute()
    first: dict[int, float] = {}
    printers_of: dict[int, set[int]] = {}
    for j in plan["jobs"]:
        first[j["item_id"]] = min(first.get(j["item_id"], INF), j["start"])
        printers_of.setdefault(j["item_id"], set()).add(j["printer_id"])
    queued = [it for it in printqueue.list_items() if it["status"] == "queued"]
    ordered = sorted(queued, key=lambda it: (first.get(it["id"], INF), it["position"]))
    if ordered:
        printqueue.reorder([it["id"] for it in ordered])
    pinned = 0
    if assign_printers:
        for it in queued:
            ps = printers_of.get(it["id"])
            if not it.get("programmed") and not it["printer_id"] and ps and len(ps) == 1:
                printqueue.update(it["id"], {"printer_id": next(iter(ps))})
                pinned += 1
    from ..core.db import audit
    audit("user", "planner.apply", {"order": [it["id"] for it in ordered], "pinned": pinned})
    return {"ordered": len(ordered), "pinned": pinned}


# ------------------------------------------------------------------ reminders

class Reminders:
    """Once per planned launch: a notification when its launch window opens and the printer is free."""

    def __init__(self, plan: Callable[[float], dict[str, Any]] = lambda now: compute(now, budget=2000)) -> None:
        self._plan = plan
        self._sent: set[str] = set()
        self._last = 0.0

    def tick(self, now: float | None = None) -> int:
        from ..core.notify import notify
        now = now if now is not None else _time.time()
        if now - self._last < 55:
            return 0
        self._last = now
        s = load_settings()
        if not s.reminders or not configured(s):
            return 0
        plan = self._plan(now)
        if not plan["present_now"]:
            return 0
        busy = {p["id"] for p in plan["printers"] if p["current"]}
        names = {p["id"]: p["name"] for p in plan["printers"]}
        sent = 0
        for a in plan["actions"]:
            if a["kind"] not in ("launch", "arm") or a["printer_id"] in busy:
                continue
            if not (a["at"] - 60 <= now <= a["until"] + 1800):
                continue
            key = f"{a['item_id']}:{a.get('copy')}:{a['printer_id']}:{datetime.fromtimestamp(now, zone()):%Y%m%d}"
            if key in self._sent:
                continue
            self._sent.add(key)
            notify(tr("Plan : lancez maintenant sur {0}", names[a['printer_id']]) if a["kind"] == "launch"
                   else tr("Plan : programmez avant {0} sur {1}", _fmt(a["until"]), names[a['printer_id']]), a["text"], "info", "planner",
                   {"queue_item_id": a["item_id"], "printer_id": a["printer_id"]})
            sent += 1
            busy.add(a["printer_id"])
        return sent


reminders = Reminders()
