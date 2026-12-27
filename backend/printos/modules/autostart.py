"""Automatic launch of planned prints (workshop plan).

Off by default, chosen printer by printer:
  * "confirm" — plate confirmed: the user confirms that the plate is clear and programs the next
    print (for example in the evening); it starts on its own at the planned time (for example in the
    night, to end when the user is back). One confirmation = one print.
  * "auto" — fully automatic, for machines that clear their plate themselves (plate ejector, belt
    printer): the next planned print is programmed and started without any confirmation.

What is checked before a print starts on its own (otherwise it does not start, and the user is told):
  * the mode is still on for the printer, the queue item is still waiting and fits the printer;
  * the printer is online and free (not printing, paused or in error) and accepts a remote start
    with the verified local file uploaded by PRINT OS;
  * plate confirmed: no print started on that printer since the confirmation (the plate would no
    longer be the one confirmed);
  * the start is not more than 30 min late (PRINT OS was closed or the computer asleep: a print
    is never started long after the planned time).
A notification 2 minutes before the start lets the user cancel it. Everything is in the audit log.
"""
from __future__ import annotations

from functools import wraps
import hashlib
import json
import logging
import time
import uuid
from typing import Any

from ..core import tenancy
from ..core.db import audit, get_setting, set_setting
from ..core.i18n import tr

log = logging.getLogger("printos.autostart")

MODES = ("off", "confirm", "auto")
NOTICE_S = 120            # warning before the start
LATE_S = 30 * 60          # a start missed by more than this is dropped
MAX_AHEAD_S = 48 * 3600   # how far ahead a start can be programmed
AVAILABLE = ("idle", "finished")
_lock = tenancy.Lock()


class AutostartError(ValueError):
    pass


class ArmedItemError(ValueError):
    """The operator must explicitly cancel a programmed launch before editing."""


def serialized(fn):
    """Order arming, dispatch, cancellation, queue edits and restore before DB writes."""
    @wraps(fn)
    def locked(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return locked


def locked() -> tenancy.Lock:
    """The same lock, for a block: `with locked(): …`"""
    return _lock


def require_unarmed(item_id: int) -> None:
    if any(e["item_id"] == item_id for e in schedule()):
        raise ArmedItemError(tr("Annulez le départ programmé dans le plan de l’atelier avant de modifier cette pièce."))


def launch_identity(item: dict, printer: dict, how: str) -> str:
    """Bind the approval to the target, file name and local file contents."""
    from . import printqueue
    target = [printer["id"], printer.get("connection"), printer.get("kind"), how,
              item.get("printer_id"), item.get("kind"), item.get("model_id"),
              item.get("material_id"), item.get("file_name"), item.get("printer_file")]
    signature = hashlib.sha256(json.dumps(target, sort_keys=True).encode())
    if how == "send":
        path = printqueue.stored_file(item)
        if not path:
            raise AutostartError(tr("Fichier indisponible ou modifié. Reprogrammez le départ."))
        try:
            with path.open("rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    signature.update(block)
        except OSError as exc:
            raise AutostartError(tr("Fichier indisponible ou modifié. Reprogrammez le départ.")) from exc
    return signature.hexdigest()


# ------------------------------------------------------------------ storage
def _state() -> dict[str, Any]:
    st = get_setting("autostart", {}) or {}
    return {"modes": dict(st.get("modes") or {}), "schedule": list(st.get("schedule") or [])}


def _save(st: dict[str, Any]) -> None:
    set_setting("autostart", st)


def modes() -> dict[int, str]:
    return {int(k): v for k, v in _state()["modes"].items() if v in MODES}


def mode_of(printer_id: int) -> str:
    return modes().get(printer_id, "off")


@serialized
def set_mode(printer_id: int, mode: str, actor: str = "user") -> dict[str, Any]:
    from . import registry
    if mode not in MODES:
        raise AutostartError(tr("Mode inconnu : {0}", mode))
    p = registry.printers.get(printer_id)
    st = _state()
    if mode == "off" or st["modes"].get(str(printer_id)) != mode:
        st["schedule"] = [e for e in st["schedule"] if e["printer_id"] != printer_id]
    st["modes"][str(printer_id)] = mode
    _save(st)
    audit(actor, "autostart.mode", {"printer_id": printer_id, "mode": mode})
    return {"printer_id": printer_id, "name": p["name"], "mode": mode}


def schedule() -> list[dict[str, Any]]:
    return sorted(_state()["schedule"], key=lambda e: e["start_at"])


def entry_for(printer_id: int) -> dict[str, Any] | None:
    return next((e for e in schedule() if e["printer_id"] == printer_id), None)


# ------------------------------------------------------------------ checks
def launch_mode(item: dict[str, Any], printer: dict[str, Any]) -> str:
    """How the item can be started remotely on this printer, or AutostartError with the reason."""
    from ..printers.adapters import AdapterError
    from ..printers.monitor import monitor
    from . import printqueue
    if (printer.get("connection") or {}).get("type", "none") == "none":
        raise AutostartError(tr("« {0} » n'est pas connectée à PRINT OS : impossible de lancer à distance", printer["name"]))
    try:
        ops = monitor.file_ops(printer["id"])
    except AdapterError as e:
        raise AutostartError(str(e)) from e
    if not ops.can_start:
        raise AutostartError(tr("L'imprimante n'accepte pas le lancement à distance"))
    # A printer-side path alone cannot prove which content would start.
    src = printqueue.stored_file(item)
    if not src:
        raise AutostartError(tr("Aucun fichier tranché n'est joint à « {0} » : joignez le G-code (ou le fichier résine) "
                                "dans la file d'attente", item["name"]))
    if not ops.can_upload:
        raise AutostartError(tr("L'imprimante n'accepte pas l'envoi de fichiers"))
    ext = src.suffix.lower().lstrip(".")
    if ops.formats and ext not in ops.formats:
        raise AutostartError(tr("Format .{0} non accepté par « {1} »", ext, printer["name"]))
    return "send"


def printer_free(printer_id: int, print_id: int | None = None) -> tuple[bool, str]:
    """(is it on, reachable and doing nothing, otherwise why). `print_id`: the announced print this is asked for."""
    from ..printers.monitor import monitor
    from . import printqueue, registry
    live = monitor.status(printer_id)
    state = live.get("state") or "unknown"
    if state not in AVAILABLE or not live.get("online"):
        return False, tr("état de l'imprimante : {0}", live.get("state_label") or state)
    for it in registry.queue_items.list(extra_sql="status IN ('launching','printing')", limit=100):
        if printqueue._active_printer(it) == printer_id:
            return False, tr("« {0} » est déjà en cours", it["name"])
    for pr in registry.prints.list(where={"printer_id": printer_id, "status": "planned"}, limit=100):
        if (pr.get("params") or {}).get("cloud_job") and pr["id"] != print_id:      # sent from PRINT OS Cloud, on its way
            return False, tr("« {0} » est déjà en cours", pr["name"])
    return True, ""


def printed_since(printer_id: int, since: float) -> bool:
    """A part may be on the plate since that time. The very same instant counts: a clock can stand still for 16 ms (Windows)."""
    from . import registry
    return bool(registry.prints.count("printer_id = ? AND started_at >= ?", (printer_id, since)))


def validate_transfer(entry: dict, print_id: int) -> None:
    """Recheck a delayed transfer just before issuing the physical start command."""
    from ..printers.monitor import monitor
    from . import registry
    pid = entry["printer_id"]
    item = registry.queue_items.get(entry["item_id"])
    printer = registry.printers.get(pid)
    live = monitor.status(pid)
    if (item.get("current_print_id") != print_id or item["status"] != "launching"
            or mode_of(pid) != entry["mode"] or time.time() > entry["start_at"] + LATE_S
            or not live.get("online") or live.get("state") not in AVAILABLE
            or (entry["mode"] == "confirm" and printed_since(pid, entry["armed_at"]))
            or launch_identity(item, printer, "send") != entry["identity"]):
        raise AutostartError(tr("Les conditions de départ ont changé pendant le transfert."))


# ------------------------------------------------------------------ programming
@serialized
def program(printer_id: int, item_id: int, start_at: float, plate_confirmed: bool = False,
            actor: str = "user", now: float | None = None, item_updated_at: float | None = None) -> dict[str, Any]:
    """Program one automatic start. Plate confirmed mode: the confirmation is required and is valid
    for this print only."""
    from . import printqueue, registry
    now = now if now is not None else time.time()
    mode = mode_of(printer_id)
    printer = registry.printers.get(printer_id)
    item = registry.queue_items.get(item_id)
    if item_updated_at is not None and item_updated_at != item["updated_at"]:
        raise AutostartError(tr("Fichier indisponible ou modifié. Reprogrammez le départ."))
    if mode == "off":
        raise AutostartError(tr("Lancement automatique désactivé pour « {0} » (Plan de l'atelier › Machines)", printer["name"]))
    if mode == "confirm" and not plate_confirmed:
        raise AutostartError(tr("Confirmez que le plateau de « {0} » est vide et prêt", printer["name"]))
    if not printqueue.ready(item):
        raise AutostartError(tr("Cet élément n'est pas en attente"))
    if not printqueue.eligible(item, printer):
        raise AutostartError(tr("Cet élément n'est pas prévu pour cette imprimante"))
    if start_at < now - 60:
        start_at = now
    if start_at > now + MAX_AHEAD_S:
        raise AutostartError(tr("Démarrage trop lointain : 48 h au plus"))
    if mode == "confirm":
        free, why = printer_free(printer_id)
        if not free:   # the plate can only be confirmed on a printer that is not printing
            raise AutostartError(tr("« {0} » n'est pas libre ({1}) : le plateau ne peut pas être confirmé maintenant", printer["name"], why))
    how = launch_mode(item, printer)
    identity = launch_identity(item, printer, how)
    entry = {"id": uuid.uuid4().hex[:10], "printer_id": printer_id, "item_id": item_id, "start_at": float(start_at),
             "mode": mode, "launch": how, "armed_at": now, "identity": identity, "actor": actor, "notified": False,
             "printer_name": printer["name"], "item_name": item["name"]}
    st = _state()
    if any(e["printer_id"] == printer_id for e in st["schedule"]):
        raise AutostartError(tr("Un lancement est déjà programmé sur « {0} » : annulez-le d'abord", printer["name"]))
    other = next((x for x in st["schedule"] if x["item_id"] == item_id), None)
    if other:   # a queue entry follows one print at a time: the second start would be dropped at its time
        raise AutostartError(tr("« {0} » est déjà programmée sur « {1} ». Pour imprimer un autre exemplaire en même temps, "
                                "utilisez « Séparer un exemplaire » dans la file d'attente.", item["name"], other["printer_name"]))
    st["schedule"].append(entry)
    _save(st)
    audit(actor, "autostart.program", {k: entry[k] for k in ("printer_id", "item_id", "start_at", "mode", "launch")})
    _changed()
    return entry


def cancel(entry_id: str, actor: str = "user", reason: str | None = None) -> dict[str, Any] | None:
    with _lock:
        st = _state()
        e = next((x for x in st["schedule"] if x["id"] == entry_id), None)
        if not e:
            return None
        st["schedule"] = [x for x in st["schedule"] if x["id"] != entry_id]
        if e["mode"] == "auto" and (actor == "user" or reason == "changed"):
            # Otherwise the very next planning pass would undo the cancellation.
            st["modes"][str(e["printer_id"])] = "off"
        _save(st)
    audit(actor, "autostart.cancel", {"printer_id": e["printer_id"], "item_id": e["item_id"], "reason": reason})
    _changed()
    return e


@serialized
def forget(printer_id: int) -> None:
    """The printer is being deleted: its programmed start, mode and hand-placed prints go with it."""
    from . import planner
    st = _state()
    gone = [e for e in st["schedule"] if e["printer_id"] == printer_id]
    st["schedule"] = [e for e in st["schedule"] if e["printer_id"] != printer_id]
    st["modes"].pop(str(printer_id), None)
    _save(st)
    planner.drop_pins(printer_id)
    if gone:
        _changed()


def _changed() -> None:
    from ..core.events import bus
    bus.emit("queue.changed", {})


# ------------------------------------------------------------------ the clock
class Starter:
    """Called every ~30 s by the background loop."""

    def __init__(self) -> None:
        self._last_plan = 0.0

    def tick(self, now: float | None = None) -> dict[str, int]:
        now = now if now is not None else time.time()
        out = self._due(now)
        if now - self._last_plan >= 300 or out["started"]:
            self._last_plan = now
            out["programmed"] = self._program_auto(now)   # the plan is computed without holding the lock
        return out

    @serialized
    def _due(self, now: float) -> dict[str, int]:
        from ..core.notify import notify
        out = {"started": 0, "dropped": 0, "notified": 0, "programmed": 0}
        for e in schedule():
            if not e.get("notified") and e["start_at"] - NOTICE_S <= now < e["start_at"]:
                notify(tr("Démarrage automatique dans 2 min sur {0}", e["printer_name"]),
                       tr("« {0} » va démarrer à {1}. Annulez dans Plan de l'atelier si le plateau n'est pas prêt.",
                          e["item_name"], time.strftime("%H:%M", time.localtime(e["start_at"]))),
                       "warning", "autostart", {"printer_id": e["printer_id"], "queue_item_id": e["item_id"]})
                self._mark(e["id"])
                out["notified"] += 1
            if now >= e["start_at"]:
                r = self._fire(e, now)
                out[r] = out.get(r, 0) + 1
        return out

    def _mark(self, entry_id: str) -> None:
        with _lock:
            st = _state()
            for x in st["schedule"]:
                if x["id"] == entry_id:
                    x["notified"] = True
            _save(st)

    def _drop(self, e: dict[str, Any], why: str, *, changed: bool = False) -> str:
        from ..core.notify import notify
        cancel(e["id"], actor="autostart", reason="changed" if changed else why)
        notify(tr("Démarrage automatique annulé sur {0}", e["printer_name"]), tr("« {0} » n'a pas été lancé : {1}", e["item_name"], why),
               "warning", "autostart", {"printer_id": e["printer_id"], "queue_item_id": e["item_id"]})
        return "dropped"

    def _fire(self, e: dict[str, Any], now: float) -> str:
        from . import printqueue, registry
        if now > e["start_at"] + LATE_S:
            return self._drop(e, tr("heure prévue dépassée de plus de 30 min (PRINT OS était fermé ?)"))
        if mode_of(e["printer_id"]) != e["mode"]:
            return self._drop(e, tr("le mode de lancement automatique a changé"))
        item = registry.queue_items.find(e["item_id"])
        printer = registry.printers.find(e["printer_id"])
        if not item or not printer or not printqueue.ready(item):
            return self._drop(e, tr("l'élément n'est plus en attente"))
        if e["mode"] == "confirm" and printed_since(e["printer_id"], e["armed_at"]):
            return self._drop(e, tr("une impression a eu lieu depuis la confirmation du plateau"))
        free, why = printer_free(e["printer_id"])
        if not free:
            if e["mode"] == "auto":
                return "waiting"          # retried until the 30 min limit
            return self._drop(e, why)
        try:
            how = launch_mode(item, printer)
            if e.get("identity") != launch_identity(item, printer, how):
                return self._drop(e, tr("Le fichier ou la machine a changé. Reprogrammez le départ."), changed=True)
            printqueue.launch(e["item_id"], e["printer_id"], how, actor="autostart")
        except ValueError as ex:
            return self._drop(e, str(ex), changed=True)
        cancel(e["id"], actor="autostart", reason="submitted")
        return "started"

    def _program_auto(self, now: float) -> int:
        """Fully automatic printers: program their next planned print when they have none."""
        from . import planner, registry
        auto = [pid for pid, m in modes().items() if m == "auto" and not entry_for(pid)]
        auto = [pid for pid in auto if registry.printers.find(pid) and printer_free(pid)[0]]
        if not auto:
            return 0
        try:
            plan = planner.compute(now, budget=2000)
        except Exception:  # noqa: BLE001
            log.exception("plan for automatic launches failed")
            return 0
        n = 0
        for pid in auto:
            taken = {e["item_id"] for e in schedule()}   # one start per queue entry
            job = next((j for j in plan["jobs"] if j["printer_id"] == pid and j["item_id"] not in taken), None)
            if not job or job["start"] > now + MAX_AHEAD_S:
                continue
            try:
                program(pid, job["item_id"], job["start"], actor="autostart", now=now)
                n += 1
            except AutostartError as ex:
                log.info("automatic launch not programmed on %s: %s", pid, ex)
        return n


starter = Starter()
