"""Camera failure watch.

During a print, the camera image is checked regularly (every N layers on printers
that report layers, otherwise every N seconds). Two independent checks:

  local  computed on this PC, free, no network:
         - black image (camera covered, off, or no light)
         - frozen stream (no new image from the camera)
         - "no visible change": the image stays the same for several checks in a
           row while the print advances. On a resin printer this can mean the part
           is no longer on the plate. The threshold adapts to the camera noise,
           measured with two images taken one second apart.
  ai     the configured AI provider looks at the image (and the previous one)
         and answers ok / suspect / failed with a confidence and a reason.
         Costs one request per check: spaced by at least `interval_s`.

PRINT OS only alerts (notification, photo added to the print record, event for
automations). It never pauses or stops the printer by itself.

These checks are indicators, not a validated detector: they have not been
measured against a set of real failures. False alarms and missed failures are
possible; each alert can be dismissed as a false alarm.
"""
from __future__ import annotations

import io
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from ..core import files
from ..core.config import get_settings
from ..core.db import now
from ..core.events import bus
from ..core.notify import notify
from ..modules import library, registry
from .hub import CameraError, Frame, hub, upright_jpeg
from .settings import WatchSettings, load
from ..core.i18n import LANG_NAMES, N_, get_lang, tr

log = logging.getLogger("printos.watch")

KEEP_IMAGES = 40
FROZEN_WAIT_S = 5.0


def image_key(rel: str) -> str:
    """Where the picture of a check is in the store of files, from its column `image`."""
    return f"watch/{rel}"


def image_path(rel: str) -> Path:
    """The same on this computer, for what reads the picture itself."""
    return get_settings().data_dir / image_key(rel)


def said(kind: str, reason: str) -> str:
    return f"IA : {reason}" if kind == "ai_failed" else tr("IA (2 vérifications de suite) : {0}", reason) if kind == "ai_suspect" else reason


def keep_photo(check: dict[str, Any], kind: str, image: bytes | None) -> int | None:
    """What an alert saw, on the record of the print."""
    if not check["print_id"] or not image:
        return None
    return library.add_photo(check["print_id"], image, tr("Surveillance : {0}", said(kind, check["reason"])), origin="watch")["id"]


def alert(printer: dict[str, Any], check: dict[str, Any], kind: str, photo_id: int | None) -> None:
    """Tells that a print may be failing: a notification, and an event for the automations."""
    reason = said(kind, check["reason"])
    notify(tr("Échec possible : {0}", printer["name"]),
           tr("{0} (couche {1}). Vérifiez la caméra ; PRINT OS ne met pas en pause tout seul.", reason, check["layer"] or "?"),
           "error" if kind == "ai_failed" else "warning", "watch",
           {"printer_id": printer["id"], "print_id": check["print_id"], "photo_id": photo_id, "reason_key": kind, "check_id": check["id"]})
    bus.emit("print.watch_alert", {"printer_id": printer["id"], "printer_name": printer["name"], "print_id": check["print_id"],
                                   "reason": reason, "kind": kind, "layer": check["layer"]})


def small_gray(jpeg: bytes, size: tuple[int, int] = (96, 72)) -> np.ndarray:
    from PIL import Image
    with Image.open(io.BytesIO(jpeg)) as im:
        return np.asarray(im.convert("L").resize(size), dtype=np.float32)


def local_metrics(cur: bytes, twin: bytes | None, prev: bytes | None) -> dict[str, Any]:
    a = small_gray(cur)
    m: dict[str, Any] = {"brightness": round(float(a.mean()), 2), "contrast": round(float(a.std()), 2)}
    if twin is not None:
        m["noise"] = round(float(np.abs(a - small_gray(twin)).mean()), 3)
    if prev is not None:
        m["change"] = round(float(np.abs(a - small_gray(prev)).mean()), 3)
    return m


def is_black(m: dict[str, Any]) -> bool:
    return m["brightness"] < 10 and m["contrast"] < 4


def is_still(m: dict[str, Any]) -> bool:
    if "change" not in m:
        return False
    return m["change"] <= max(1.5 * m.get("noise", 0.0), 0.6)


AI_PROMPT = """Tu surveilles une impression 3D {tech} via la caméra de l'imprimante.
Contexte : couche {layer} / {total}, progression {progress}.
{images}
Réponds UNIQUEMENT par un objet JSON :
{{"verdict": "ok" | "suspect" | "failed" | "unclear", "confidence": 0.0-1.0, "reason": "phrase courte en français"}}
- "failed" : échec visible (pièce absente du plateau alors que l'impression est avancée, pièce décollée ou
  tombée dans la cuve, plateau vide, « spaghetti » de filament, pièce renversée, buse qui imprime dans le vide).
- "suspect" : quelque chose d'anormal sans certitude.
- "unclear" : image inexploitable (floue, trop sombre, vue masquée) ou impossible de juger.
- "ok" : rien d'anormal visible.
Ne devine pas : si tu ne vois pas clairement le plateau ou la pièce, réponds "unclear"."""

TECH = {"resin": N_("résine (MSLA : la pièce est suspendue sous le plateau, tête en bas)"),
        "fdm": N_("FDM (dépôt de filament sur un plateau)")}


def parse_ai(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"verdict": "unclear", "confidence": None, "reason": tr("Réponse non exploitable : {0}", text[:200])}
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"verdict": "unclear", "confidence": None, "reason": tr("Réponse non exploitable : {0}", text[:200])}
    verdict = d.get("verdict") if d.get("verdict") in ("ok", "suspect", "failed", "unclear") else "unclear"
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence"))))
    except (TypeError, ValueError):
        conf = None
    return {"verdict": verdict, "confidence": conf, "reason": str(d.get("reason") or "")[:300]}


class _Session:
    """Watch state for the print currently running on one printer."""

    def __init__(self, printer: dict[str, Any], print_id: int | None) -> None:
        self.printer = printer
        self.print_id = print_id
        self.started = time.time()
        self.last_layer_checked: int | None = None
        self.last_check_at = 0.0
        self.last_ai_at = 0.0
        self.prev_image: bytes | None = None       # as the camera gave it, compared with the next one
        self.prev_picture: bytes | None = None     # the same, upright
        self.still_count = 0
        self.alerted: set[str] = set()
        self.busy = threading.Lock()
        self.stream_held = False
        self.suspect_ai = 0


class WatchManager:
    def __init__(self) -> None:
        self._sessions: dict[int, _Session] = {}
        self._lock = threading.Lock()
        self.remote: Any = None                  # PRINT OS Cloud: the checks are made in the workshop (printos_cloud/watch.py)

    # ------------------------------------------------------------- lifecycle
    def start_listening(self) -> None:
        bus.subscribe("print.finished", self._on_end)
        bus.subscribe("print.failed", self._on_end)

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.items())
            self._sessions.clear()
        for pid, s in sessions:
            self._release(pid, s)

    def _on_end(self, _name: str, payload: dict[str, Any]) -> None:
        pid = payload.get("printer_id")
        if pid:
            self.stop(pid)

    def stop(self, printer_id: int) -> None:
        with self._lock:
            s = self._sessions.pop(printer_id, None)
        if s:
            self._release(printer_id, s)

    def _release(self, printer_id: int, s: _Session) -> None:
        if s.stream_held:
            s.stream_held = False
            hub.get(printer_id).release()

    def forget_files(self, checks: list[dict[str, Any]]) -> None:
        for c in checks:
            if c["image"]:
                files.store().delete(image_key(c["image"]))

    def active(self, printer_id: int) -> dict[str, Any] | None:
        if self.remote:
            return self.remote.active(printer_id)
        s = self._sessions.get(printer_id)
        if not s:
            return None
        return {"print_id": s.print_id, "since": s.started, "last_check_at": s.last_check_at or None,
                "still_count": s.still_count, "alerts": sorted(s.alerted)}

    # ------------------------------------------------------------- scheduling
    def on_status(self, printer_id: int, status: dict[str, Any]) -> None:
        state = status.get("state")
        if state not in ("printing", "paused"):
            if printer_id in self._sessions and state in ("finished", "idle", "error", "offline"):
                self.stop(printer_id)
            return
        if state == "paused":
            return
        p = registry.printers.find(printer_id)
        if not p:
            return
        cfg = load(p).watch
        if not cfg.enabled or not (cfg.local or cfg.ai):
            if printer_id in self._sessions:
                self.stop(printer_id)
            return
        with self._lock:
            s = self._sessions.get(printer_id)
            if s is None:
                s = self._sessions[printer_id] = _Session(p, self._current_print(printer_id))
        layer = status.get("layer_current")
        due = False
        if layer is not None and status.get("layer_total"):
            if layer >= cfg.start_layer and (s.last_layer_checked is None
                                              or layer - s.last_layer_checked >= cfg.every_n_layers):
                due = True
        elif time.time() - s.last_check_at >= cfg.interval_s and time.time() - s.started >= 60:
            due = True
        if due and not s.busy.locked():
            s.last_layer_checked = layer
            s.last_check_at = time.time()
            threading.Thread(target=self._run_check, args=(printer_id, s, cfg, dict(status)),
                             name=f"watch-{printer_id}", daemon=True).start()

    @staticmethod
    def _current_print(printer_id: int) -> int | None:
        rows = registry.prints.list(where={"printer_id": printer_id, "status": "printing"}, limit=1)
        return rows[0]["id"] if rows else None

    def _run_check(self, printer_id: int, s: _Session, cfg: WatchSettings, status: dict[str, Any]) -> None:
        with s.busy:
            if cfg.delay_s:
                time.sleep(cfg.delay_s)
            try:
                if not s.stream_held:
                    hub.get(printer_id).acquire()
                    s.stream_held = True
                self.check(printer_id, s, cfg, status)
            except Exception as e:  # noqa: BLE001
                log.warning("watch check failed for printer %s: %s", printer_id, e)
                self._record(printer_id, s, status, "local", "error", None, str(e)[:300], {}, None)

    # ------------------------------------------------------------- one check
    def check(self, printer_id: int, s: _Session, cfg: WatchSettings, status: dict[str, Any],
              force_ai: bool = False) -> list[dict[str, Any]]:
        stream = hub.get(printer_id)
        f1: Frame | None = stream.frame if stream.frame and time.time() - stream.frame.ts < 2 else None
        f1 = f1 or stream.wait_frame(stream.seq, 15)
        if f1 is None:
            raise CameraError(stream.error or tr("Aucune image de la caméra"))
        f2 = stream.wait_frame(f1.seq, FROZEN_WAIT_S)
        picture = upright_jpeg(f1, stream.settings)
        results = []
        if cfg.local:
            m = local_metrics(f1.data, f2.data if f2 else None, s.prev_image)
            kind: str | None = None
            if f2 is None:
                verdict, reason, kind = "suspect", tr("Flux figé : aucune nouvelle image de la caméra depuis 5 s."), "frozen"
            elif is_black(m):
                verdict, reason, kind = "suspect", tr("Image noire : caméra masquée, éteinte ou sans lumière."), "black"
            else:
                still = is_still(m)
                s.still_count = m["still"] = s.still_count + 1 if still else 0
                verdict = "suspect" if s.still_count >= cfg.still_checks else "ok"
                reason = (tr("Aucun changement visible depuis {0} vérifications alors que l'impression avance : la pièce est peut-être décollée du plateau.", s.still_count) if verdict == "suspect"
                          else (tr("Image inchangée depuis la dernière vérification.") if still else tr("L'image évolue.")))
                if verdict == "suspect":
                    kind = "still"
            results.append(self._record(printer_id, s, status, "local", verdict, None, reason, m, picture, kind))
        if cfg.ai and (force_ai or time.time() - s.last_ai_at >= cfg.interval_s):
            s.last_ai_at = time.time()
            results.append(self._ai_check(printer_id, s, cfg, status, picture, s.prev_picture))
        s.prev_image, s.prev_picture = f1.data, picture
        return results

    def _ai_check(self, printer_id: int, s: _Session, cfg: WatchSettings, status: dict[str, Any],
                  image: bytes, before: bytes | None) -> dict[str, Any]:
        from ..assistant.providers import ProviderError, ask_images, get_provider
        images = [image] if before is None else [before, image]
        desc = ("Image : vue actuelle." if len(images) == 1
                else "Image 1 : vérification précédente. Image 2 : maintenant.")
        prompt = AI_PROMPT.format(tech=TECH.get(s.printer["kind"], "3D"), layer=status.get("layer_current") or "?",
                                  total=status.get("layer_total") or "?",
                                  progress=f"{round((status.get('progress') or 0) * 100)} %", images=desc)
        prompt += f"\nRédige le champ \"reason\" en {LANG_NAMES[get_lang()]}."
        try:
            text = ask_images(get_provider(), prompt, images)
        except ProviderError as e:
            return self._record(printer_id, s, status, "ai", "error", None, str(e)[:300], {}, None)
        r = parse_ai(text)
        conf = r["confidence"] or 0.0
        s.suspect_ai = s.suspect_ai + 1 if r["verdict"] == "suspect" else 0
        kind: str | None = None
        if r["verdict"] == "failed" and conf >= cfg.ai_min_confidence:
            kind = "ai_failed"
        elif s.suspect_ai >= 2:
            kind = "ai_suspect"
        return self._record(printer_id, s, status, "ai", r["verdict"], r["confidence"], r["reason"], {"raw": text[:500]}, image, kind)

    # ------------------------------------------------------------- storage & alerts
    def _record(self, printer_id: int, s: _Session, status: dict[str, Any], method: str, verdict: str, confidence: float | None,
                reason: str, metrics: dict[str, Any], image: bytes | None, kind: str | None = None) -> dict[str, Any]:
        """`kind`: of the alert this check deserves. Each kind is told once per print."""
        rel = None
        if image:
            rel = f"{printer_id}/{int(time.time() * 1000)}-{method}.jpg"
            files.store().put(image_key(rel), image)
        kind = kind if kind not in s.alerted else None
        row = registry.watch_checks.create({
            "printer_id": printer_id, "print_id": s.print_id, "ts": now(), "layer": status.get("layer_current"),
            "method": method, "verdict": verdict, "confidence": confidence, "reason": reason, "metrics": metrics,
            "image": rel, "alerted": kind is not None})
        self._prune(printer_id)
        if kind:
            s.alerted.add(kind)
            alert(s.printer, row, kind, keep_photo(row, kind, image))
        bus.broadcast({"type": "watch", "printer_id": printer_id, "check": row, "kind": kind})
        return row

    def _prune(self, printer_id: int) -> None:
        rows = registry.watch_checks.list(where={"printer_id": printer_id}, extra_sql="image IS NOT NULL AND alerted = 0",
                                          limit=1000, offset=KEEP_IMAGES)
        self.forget_files(rows)
        for r in rows:
            registry.watch_checks.update(r["id"], {"image": None})

    def dismiss(self, check_id: int) -> dict[str, Any]:
        """False alarm: keep the record, stop the 'no visible change' count."""
        if self.remote:
            return self.remote.dismiss(check_id)
        row = registry.watch_checks.update(check_id, {"dismissed": 1})
        s = self._sessions.get(row["printer_id"])
        if s:
            s.still_count = 0
            s.suspect_ai = 0
        bus.broadcast({"type": "watch", "printer_id": row["printer_id"], "check": row, "kind": None})
        return row

    def test_now(self, printer_id: int, ai: bool) -> list[dict[str, Any]]:
        """Manual check (printer page): uses the live image, works outside a print too."""
        if self.remote:
            return self.remote.test(printer_id, ai)
        p = registry.printers.get(printer_id)
        cfg = load(p).watch.model_copy(update={"local": True, "ai": ai, "delay_s": 0})
        s = self._sessions.get(printer_id) or _Session(p, self._current_print(printer_id))
        from ..printers.monitor import monitor
        stream = hub.get(printer_id)
        stream.acquire()
        try:
            status = monitor.status(printer_id)
            res = self.check(printer_id, s, cfg, status, force_ai=ai)
        finally:
            stream.release()
        return res


watch = WatchManager()
