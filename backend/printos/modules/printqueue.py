"""Print queue.

A queue item is a part to print (optionally N copies) on a given printer, or on
any printer of a technology (resin / FDM). It may carry the sliced file, stored
by PRINT OS, or point to a file already on the printer.

Launches are manual by default. The optional scheduler uses the same launch path.
  send          upload the stored file to the printer, then start it
  printer_file  start a file already on the printer
  manual        the user starts it on the machine; a connected printer's job is
                attached automatically when it begins, otherwise the print record
                is created as "printing" and closed by the user

The item follows its print record: success counts one copy (done when all
copies are printed); failure or cancellation puts it back in the queue. When a
printer becomes free, the next item for it is suggested by a notification.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, BinaryIO

from ..core import files
from ..core.config import get_settings
from ..core.db import audit, connect, now, transaction
from ..core.events import bus
from ..core.jobs import jobs
from ..core.notify import notify
from . import autostart, registry, services
from ..core.i18n import tr

log = logging.getLogger("printos.queue")

ACTIVE = ("launching", "printing")
MAX_FILE = 4 * 1024 ** 3
_transfers: dict[int, str] = {}      # queue item -> its latest transfer job


def file_key(item: dict[str, Any]) -> str | None:
    """Where core.files keeps the sliced file of an item."""
    return f"queue/{item['id']}/{item['file_name']}" if item.get("file_name") else None


def has_file(item: dict[str, Any]) -> bool:
    key = file_key(item)
    return key is not None and files.store().exists(key)


def stored_file(item: dict[str, Any]) -> Path | None:
    """The file itself, to send it to a printer of this workshop."""
    return get_settings().data_dir / str(file_key(item)) if has_file(item) else None


def _drop_file(item: dict[str, Any]) -> None:
    key = file_key(item)
    if key:
        files.store().delete(key)


def _printer_kind(printer_id: int) -> str:
    return registry.printers.get(printer_id)["kind"]


def _next_position() -> float:
    with connect() as c:
        return float(c.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM queue_items").fetchone()[0])


# ------------------------------------------------------------------ CRUD

def create(data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    data = dict(data)
    if data.get("printer_id"):
        data["kind"] = _printer_kind(data["printer_id"])
    elif data.get("kind") not in ("resin", "fdm"):
        raise ValueError(tr("Choisissez une imprimante ou une technologie (résine / FDM)"))
    if data.get("model_id"):
        registry.models.get(data["model_id"])
    if data.get("material_id"):
        registry.materials.get(data["material_id"])
    if data.get("duration_estimate_s"):
        data.setdefault("duration_source", "user")
    data.update(status="queued", done_count=0, position=_next_position())
    item = registry.queue_items.create(data)
    audit(actor, "queue.create", {"id": item["id"], "name": item["name"]})
    bus.emit("queue.changed", {"queue_item_id": item["id"]})
    return item


@autostart.serialized
def update(item_id: int, data: dict[str, Any]) -> dict[str, Any]:
    autostart.require_unarmed(item_id)
    item = registry.queue_items.get(item_id)
    data = dict(data)
    if "printer_id" in data:
        if item["status"] in ACTIVE and data["printer_id"] != item["printer_id"]:
            raise ValueError(tr("Impossible de changer d'imprimante pendant l'impression"))
        if data["printer_id"]:
            data["kind"] = _printer_kind(data["printer_id"])
    if "duration_estimate_s" in data and data["duration_estimate_s"] != item.get("duration_estimate_s"):
        data["duration_source"] = "user" if data["duration_estimate_s"] else None
    if data.get("quantity") is not None:
        quantity, done = data["quantity"], item["done_count"]
        if quantity < done:
            raise ValueError(tr("{0} exemplaire(s) déjà imprimé(s)", done))
        if quantity == done and item["status"] in ACTIVE:
            raise ValueError(tr("Impression en cours"))
        if item["status"] in ("queued", "done"):    # nothing left to print: no extra copy can be launched
            data["status"] = "done" if quantity == done else "queued"
    out = registry.queue_items.update(item_id, data)
    bus.emit("queue.changed", {"queue_item_id": item_id})
    return out


@autostart.serialized
def split(item_id: int, quantity: int = 1) -> dict[str, Any]:
    """Moves some of the copies left to an entry of their own, right after this one: an entry follows one
    print at a time, so this is how two printers print the same part together."""
    autostart.require_unarmed(item_id)
    item = registry.queue_items.get(item_id)
    left = item["quantity"] - item["done_count"] - (1 if item["status"] in ACTIVE else 0)
    stay = 0 if item["status"] in ACTIVE else 1     # the original keeps at least one copy to print
    if not 1 <= quantity <= left - stay:
        raise ValueError(tr("Pas assez d'exemplaires restants à séparer"))
    copied = ("name", "printer_id", "kind", "model_id", "material_id", "material_estimate", "duration_estimate_s",
              "duration_source", "urgent", "due_at", "notes")
    if has_file(item):
        copied += ("file_name", "file_size", "printer_file", "printer_file_printer_id")
    data = {k: item.get(k) for k in copied} | {"quantity": quantity, "status": "queued", "done_count": 0,
                                               "position": _next_position()}
    with transaction() as c:
        new = registry.queue_items.create(data, c)
        if new.get("file_name"):
            files.store().copy(str(file_key(item)), str(file_key(new)))
        registry.queue_items.update(item_id, {"quantity": item["quantity"] - quantity}, c)
    order = [i["id"] for i in registry.queue_items.list(order="position ASC, id ASC", limit=5000) if i["id"] != new["id"]]
    order.insert(order.index(item_id) + 1, new["id"])
    reorder(order)
    audit("user", "queue.split", {"id": item_id, "new_id": new["id"], "quantity": quantity})
    return registry.queue_items.get(new["id"])


@autostart.serialized
def delete(item_id: int) -> dict[str, Any]:
    autostart.require_unarmed(item_id)
    item = registry.queue_items.get(item_id)
    if item["status"] in ACTIVE:
        raise ValueError(tr("Impression en cours : annulez d'abord le lancement ou attendez la fin"))
    with transaction() as c:
        registry.queue_items.delete(item_id, c)
        _drop_file(item)
    audit("user", "queue.delete", {"id": item_id, "name": item["name"]})
    bus.emit("queue.changed", {"queue_item_id": item_id})
    return item


def _at_rest(item_id: int) -> dict[str, Any]:
    """The item, if its file may be changed now."""
    autostart.require_unarmed(item_id)
    item = registry.queue_items.get(item_id)
    if item["status"] in ACTIVE:
        raise ValueError(tr("Impression en cours"))
    return item


def attach_file(item_id: int, filename: str, stream: BinaryIO) -> dict[str, Any]:
    from ..printers.files import safe_name
    from .planner import file_estimate
    _at_rest(item_id)
    name = safe_name(filename)
    # copied and read before taking the lock: nobody waits for a large file
    received, digest, size = files.receive(stream, MAX_FILE, tr("Fichier trop volumineux (4 Go max)"))
    try:
        return _attach(item_id, name, received, digest, size, file_estimate(received, Path(name).suffix))
    finally:
        received.unlink(missing_ok=True)


@autostart.serialized
def _attach(item_id: int, name: str, received: Path, digest: str, size: int, estimate: float | None) -> dict[str, Any]:
    item = _at_rest(item_id)
    # a new file invalidates the copy previously sent to a printer
    data: dict[str, Any] = {"file_name": name, "file_size": size, "printer_file": None, "printer_file_printer_id": None}
    if item.get("duration_source") != "user":
        data.update(duration_estimate_s=estimate, duration_source="gcode" if estimate else None)
    with transaction() as c:
        out = registry.queue_items.update(item_id, data, c)
        files.store().put(str(file_key(out)), received, sha256=digest)
        if item.get("file_name") != name:
            _drop_file(item)
    bus.emit("queue.changed", {"queue_item_id": item_id})
    return out


@autostart.serialized
def remove_file(item_id: int) -> dict[str, Any]:
    item = _at_rest(item_id)
    data = {"file_name": None, "file_size": None, "printer_file": None, "printer_file_printer_id": None}
    if item.get("duration_source") == "gcode":
        data.update(duration_estimate_s=None, duration_source=None)
    with transaction() as c:
        out = registry.queue_items.update(item_id, data, c)
        _drop_file(item)
    bus.emit("queue.changed", {"queue_item_id": item_id})
    return out


def reorder(ids: list[int]) -> list[dict[str, Any]]:
    with transaction() as c:
        for pos, i in enumerate(ids, start=1):
            c.execute("UPDATE queue_items SET position = ?, updated_at = ? WHERE id = ?", (pos, now(), i))
    bus.emit("queue.changed", {})
    return list_items()


def list_items(include_finished: bool = False) -> list[dict[str, Any]]:
    reconcile()
    extra = "" if include_finished else "status NOT IN ('done','cancelled')"
    items = registry.queue_items.list(extra_sql=extra, limit=1000)
    armed = {e["item_id"] for e in autostart.schedule()}
    for it in items:
        it["programmed"] = it["id"] in armed
        it["has_file"] = has_file(it)
        it["remaining"] = max(0, it["quantity"] - it["done_count"])
        it["active_printer_id"] = _active_printer(it)
        it["job_id"] = _transfer(it)
    return items


def _transfer(item: dict[str, Any]) -> str | None:
    """The job that is sending its file, if any: its progress reaches the interface by itself."""
    from ..printers.monitor import monitor
    if item["status"] != "launching":
        return None
    if monitor.remote is not None:
        job = monitor.remote.sending(item["current_print_id"]) if item.get("current_print_id") else None
        return job["id"] if job else None
    j = jobs.get(_transfers.get(item["id"]) or "")
    return j.id if j and j.status in ("queued", "running") else None


def _active_printer(item: dict[str, Any]) -> int | None:
    if item["status"] not in ACTIVE or not item.get("current_print_id"):
        return None
    pr = registry.prints.find(item["current_print_id"])
    return pr.get("printer_id") if pr else None


def eligible(item: dict[str, Any], printer: dict[str, Any]) -> bool:
    if item["printer_id"]:
        return item["printer_id"] == printer["id"]
    return item["kind"] == printer["kind"]


def ready(item: dict[str, Any]) -> bool:
    return item["status"] == "queued" and item["done_count"] < item["quantity"]


def next_for(printer_id: int) -> dict[str, Any] | None:
    p = registry.printers.find(printer_id)
    if not p:
        return None
    for it in registry.queue_items.list(where={"status": "queued"}, limit=1000):
        if ready(it) and eligible(it, p):
            return it
    return None


# ------------------------------------------------------------------ launching

def _print_name(item: dict[str, Any]) -> str:
    if item["quantity"] > 1:
        return f"{item['name']} ({item['done_count'] + 1}/{item['quantity']})"
    return item["name"]


def launch(item_id: int, printer_id: int, mode: str, actor: str = "user") -> dict[str, Any]:
    """Returns {"item", "print_id", "job"?}. Validation errors raise ValueError."""
    from ..printers.adapters import AdapterError
    from ..printers.monitor import monitor
    out = _launch(item_id, printer_id, mode, actor)
    start = out.pop("start", None)
    if out.pop("remote", False):       # the Bridge of the workshop fetches the file, sends it and starts it
        try:
            out["job"] = monitor.remote.send_print(out["item"], out["print_id"], printer_id)  # type: ignore[union-attr]
        except AdapterError as e:
            not_sent(item_id, out["print_id"], str(e))
            raise ValueError(str(e)) from e
    if start:            # the printer answers in its own time: the queue is not locked meanwhile
        _start_on_printer(item_id, out["print_id"], *start)
        out["item"] = registry.queue_items.get(item_id)
    return out


@autostart.serialized
def on_machine(item_id: int, print_id: int, fields: dict[str, Any]) -> None:
    """The file of this launch reached the machine. Nothing changes if the item follows another launch since."""
    item = registry.queue_items.find(item_id)
    if item and item.get("current_print_id") == print_id and item["status"] in ACTIVE:
        registry.queue_items.update(item_id, fields)
        bus.emit("queue.changed", {"queue_item_id": item_id})


@autostart.serialized
def not_sent(item_id: int, print_id: int, reason: str) -> None:
    """Nothing was started: the announced print goes, the part returns to the queue."""
    pr, item = registry.prints.find(print_id), registry.queue_items.find(item_id)
    # the announced print may be gone already, and its number with it: a newer launch must stay untouched
    if item and item["status"] == "launching" and item["current_print_id"] in (None, print_id):
        registry.queue_items.update(item_id, {"status": "queued", "current_print_id": None,
                                              "last_result": tr("Envoi échoué : {0}", reason)[:300]})
    if pr and pr["status"] == "planned":
        registry.prints.delete(print_id)
    bus.emit("queue.changed", {"queue_item_id": item_id})


def _start_on_printer(item_id: int, print_id: int, ops: Any, path: str) -> None:
    from ..api.printfiles import OPS_ERRORS
    from ..printers.adapters import AdapterError
    error: Exception | None = None
    services.starting(print_id)
    try:
        ops.start(path)
    except OPS_ERRORS as e:
        error = e
    with autostart.locked():
        pr = registry.prints.find(print_id)
        item = registry.queue_items.find(item_id)
        mine = bool(item and item["current_print_id"] == print_id and item["status"] == "launching")
        if error and pr and pr["status"] == "planned":       # not seen starting by the monitor either
            if mine:
                registry.queue_items.update(item_id, {"status": "queued", "current_print_id": None,
                                                      "last_result": tr("Lancement échoué : {0}", error)[:300]})
            registry.prints.delete(print_id)
        elif mine:
            registry.queue_items.update(item_id, {"status": "printing", "last_result": None})
        else:
            error = None
        bus.emit("queue.changed", {"queue_item_id": item_id})
    if error and pr and pr["status"] == "planned":
        if isinstance(error, AdapterError):
            raise ValueError(tr("{0} — le fichier a peut-être été supprimé de l'imprimante : renvoyez-le", error)) from error
        raise ValueError(tr("L'imprimante n'a pas répondu ({0}). Vérifiez sur son écran si l'impression a démarré avant de relancer.", error)) from error


@autostart.serialized
def _launch(item_id: int, printer_id: int, mode: str, actor: str) -> dict[str, Any]:
    from ..api.printfiles import _planned, submit_transfer
    from ..printers.adapters import AdapterError
    from ..printers.monitor import monitor

    if actor != "autostart":
        autostart.require_unarmed(item_id)
    item = registry.queue_items.get(item_id)
    printer = registry.printers.get(printer_id)
    if not ready(item):
        raise ValueError(tr("Cet élément n'est pas en attente"))
    if not eligible(item, printer):
        raise ValueError(tr("Cet élément n'est pas prévu pour cette imprimante"))
    for other in registry.queue_items.list(extra_sql="status IN ('launching','printing')", limit=100):
        if _active_printer(other) == printer_id:
            raise ValueError(tr("« {0} » est déjà en cours sur « {1} »", other['name'], printer['name']))
    live = monitor.status(printer_id)
    if live.get("state") in ("printing", "paused"):
        raise ValueError(tr("« {0} » est déjà en train d'imprimer", printer['name']))
    extra: dict[str, Any] = {"queue_item_id": item_id}
    authorization = None
    if actor == "autostart":
        authorization = autostart.entry_for(printer_id)
        if not authorization or authorization["item_id"] != item_id:
            raise ValueError(tr("Lancement annulé"))
        extra["autostart"] = True
    if item.get("duration_estimate_s") and item.get("duration_source") in ("user", "gcode"):
        extra["duration_estimate_s"] = item["duration_estimate_s"]
    common = dict(name=_print_name(item), model_id=item.get("model_id"), material_id=item.get("material_id"),
                  material_used=item.get("material_estimate"))

    if mode in ("send", "printer_file"):
        try:
            ops = monitor.file_ops(printer_id)
        except AdapterError as e:
            raise ValueError(str(e)) from e
        if not ops.can_start:
            raise ValueError(tr("L'imprimante n'accepte pas le lancement à distance"))

    if authorization:
        notify(tr("Demande de lancement transmise pour {0}", printer["name"]), item["name"],
               "info", "autostart", {"printer_id": printer_id, "queue_item_id": item_id})
    if mode == "send":
        if not has_file(item):
            raise ValueError(tr("Aucun fichier tranché n'est joint à cet élément"))
        if not ops.can_upload:
            raise ValueError(tr("L'imprimante n'accepte pas l'envoi de fichiers"))
        file_name = item["file_name"]
        ext = Path(file_name).suffix.lower().lstrip(".")
        if ops.formats and ext not in ops.formats:
            raise ValueError(tr("Format .{0} non accepté par « {1} » (attendu : {2})", ext, printer['name'], ', '.join('.' + f for f in ops.formats)))
        planned = _planned(printer_id, file_name, common["name"], common["model_id"], common["material_id"],
                           common["material_used"], extra, source="queue")
        launching = registry.queue_items.update(item_id, {"status": "launching",
                                                          "current_print_id": planned["id"], "last_result": None})
        audit(actor, "queue.launch", {"id": item_id, "printer_id": printer_id, "mode": mode})
        bus.emit("queue.changed", {"queue_item_id": item_id})
        if monitor.remote is not None:
            return {"item": launching, "print_id": planned["id"], "remote": True}
        src = stored_file(item)
        assert src

        @autostart.serialized
        def ok(result: dict[str, Any]) -> None:
            # For automatic starts only a monitor event confirms the print actually began.
            current = registry.queue_items.find(item_id) or {}
            fields = {"printer_file": result.get("path"), "printer_file_printer_id": printer_id}
            if not authorization:
                fields["status"] = "printing"
            elif current.get("status") == "launching":
                fields["last_result"] = tr("En attente du démarrage sur la machine")
            on_machine(item_id, planned["id"], fields)

        def before_start(ctx: Any) -> None:
            # checked under the lock, started outside it: a slow printer must not freeze the queue and the plan.
            # The item is "launching" meanwhile, so neither it nor its file can be edited.
            autostart.serialized(autostart.validate_transfer)(authorization, planned["id"])

        def ko(e: Exception) -> None:
            not_sent(item_id, planned["id"], str(e))
            if actor == "autostart":
                if autostart.mode_of(printer_id) == "auto":
                    autostart.set_mode(printer_id, "off", actor="autostart")
                notify(tr("Échec du lancement automatique sur {0}", printer["name"]), str(e)[:300],
                       "error", "autostart", {"printer_id": printer_id, "queue_item_id": item_id})

        job = submit_transfer(printer_id, src, file_name, start=True, planned=planned, on_success=ok, on_error=ko,
                              before_start=before_start if authorization else None,
                              label=tr("File d'attente : envoi de {0} vers {1} et lancement", file_name, printer['name']))
        _transfers[item_id] = job.id
        return {"item": registry.queue_items.get(item_id), "print_id": planned["id"], "job": job.public()}

    if mode == "printer_file":
        path = item.get("printer_file")
        if not path or item.get("printer_file_printer_id") != printer_id:
            raise ValueError(tr("Le fichier n'a pas encore été envoyé à cette imprimante"))
        planned = _planned(printer_id, path, common["name"], common["model_id"], common["material_id"],
                           common["material_used"], extra, source="queue")
        registry.queue_items.update(item_id, {"status": "launching",
                                              "current_print_id": planned["id"], "last_result": None})
        audit(actor, "queue.launch", {"id": item_id, "printer_id": printer_id, "mode": mode})
        return {"print_id": planned["id"], "start": (ops, path)}

    if mode == "manual":
        monitored = (printer.get("connection") or {}).get("type", "none") != "none"
        if monitored:
            # wait for the machine: the monitor attaches the job when it starts
            planned = _planned(printer_id, None, common["name"], common["model_id"], common["material_id"],
                               common["material_used"], extra | {"adopt_any": True}, source="queue")
            status, msg = "launching", tr("En attente du démarrage sur la machine")
        else:
            planned = services.create_print({"name": common["name"], "printer_id": printer_id, "status": "printing",
                                             "model_id": common["model_id"], "material_id": common["material_id"],
                                             "material_used": common["material_used"], "params": extra,
                                             "source": "queue"}, actor="user")
            status, msg = "printing", None
        registry.queue_items.update(item_id, {"status": status,
                                              "current_print_id": planned["id"], "last_result": msg})
        audit(actor, "queue.launch", {"id": item_id, "printer_id": printer_id, "mode": mode})
        bus.emit("queue.changed", {"queue_item_id": item_id})
        return {"item": registry.queue_items.get(item_id), "print_id": planned["id"]}

    raise ValueError(tr("Mode de lancement inconnu : {0}", mode))


@autostart.serialized
def reset(item_id: int) -> dict[str, Any]:
    """Abort a launch that is waiting for the machine (or stuck): back to the queue."""
    item = registry.queue_items.get(item_id)
    if item["status"] not in ACTIVE:
        raise ValueError(tr("Cet élément n'est pas en cours de lancement"))
    job = jobs.get(_transfers.get(item_id) or "")
    if item["status"] == "launching" and job and job.status in ("queued", "running"):
        # file still on its way: stop the transfer, which puts the part back in the queue by itself
        jobs.cancel(job.id)
        return registry.queue_items.get(item_id)
    pr = registry.prints.find(item["current_print_id"]) if item.get("current_print_id") else None
    if pr and pr["status"] == "printing":
        raise ValueError(tr("L'impression a démarré : terminez-la ou marquez-la comme échouée"))
    from ..printers.monitor import monitor
    if pr and monitor.remote is not None:
        monitor.remote.cancel_print(pr["id"])      # refused once the machine was told to start
    if pr and pr["status"] == "planned":
        registry.prints.delete(pr["id"])
    out = registry.queue_items.update(item_id, {"status": "queued", "current_print_id": None,
                                                "last_result": tr("Lancement annulé")})
    bus.emit("queue.changed", {"queue_item_id": item_id})
    return out


def finish(item_id: int, result: str, notes: str | None = None) -> dict[str, Any]:
    """Close the current print by hand (printers PRINT OS does not monitor)."""
    if result not in ("success", "failed", "cancelled"):
        raise ValueError(tr("Résultat invalide"))
    item = registry.queue_items.get(item_id)
    if item["status"] != "printing" or not item.get("current_print_id"):
        raise ValueError(tr("Aucune impression en cours pour cet élément"))
    data: dict[str, Any] = {"status": result}
    if notes:
        data["result_notes" if result == "success" else "failure_reason"] = notes
    p = services.update_print(item["current_print_id"], data, actor="user")
    apply_print_result(p)
    return registry.queue_items.get(item_id)


# ------------------------------------------------------------------ follow the print records

@autostart.serialized
def apply_print_result(p: dict[str, Any]) -> dict[str, Any] | None:
    """Idempotent: update the queue item attached to this print record."""
    items = registry.queue_items.list(where={"current_print_id": p["id"]}, limit=1)
    if not items:
        return None
    item = items[0]
    st = p["status"]
    if st == "printing" and item["status"] == "launching":
        out = registry.queue_items.update(item["id"], {"status": "printing", "last_result": None})
    elif st == "success":
        done = item["done_count"] + 1
        out = registry.queue_items.update(item["id"], {
            "done_count": done, "current_print_id": None, "last_result": "success",
            "status": "done" if done >= item["quantity"] else "queued"})
        if out["status"] == "done" and item.get("file_name"):
            with transaction() as c:
                registry.queue_items.update(item["id"], {"file_name": None, "file_size": None}, c)
                _drop_file(item)
    elif st in ("failed", "cancelled"):
        reason = p.get("failure_reason") or (tr("annulée") if st == "cancelled" else tr("échec"))
        out = registry.queue_items.update(item["id"], {"status": "queued", "current_print_id": None,
                                                       "last_result": f"{st}: {reason}"[:300]})
    else:
        return item
    bus.emit("queue.changed", {"queue_item_id": item["id"]})
    return out


def reconcile() -> None:
    """Repair items whose print record changed while no event was processed (restart, deletion)."""
    for it in registry.queue_items.list(extra_sql="status = 'queued' AND done_count >= quantity", limit=1000):
        registry.queue_items.update(it["id"], {"status": "done"})
    for it in registry.queue_items.list(extra_sql="status IN ('launching','printing')", limit=1000):
        pr = registry.prints.find(it["current_print_id"]) if it.get("current_print_id") else None
        if not pr:
            registry.queue_items.update(it["id"], {"status": "queued", "current_print_id": None,
                                                   "last_result": tr("Fiche d'impression supprimée")})
        elif pr["status"] in services.TERMINAL or (pr["status"] == "printing" and it["status"] == "launching"):
            apply_print_result(pr)


def recover() -> None:
    """At startup: a send interrupted by a shutdown never reached the printer."""
    for it in registry.queue_items.list(where={"status": "launching"}, limit=1000):
        pr = registry.prints.find(it["current_print_id"]) if it.get("current_print_id") else None
        if pr and pr["status"] == "planned" and (pr.get("params") or {}).get("autostart"):
            # A crash after sending the command leaves the outcome unknown. Never
            # automatically resubmit this copy. Let the monitor adopt it or the user reset it.
            if pr.get("printer_id") and autostart.mode_of(pr["printer_id"]) != "off":
                autostart.set_mode(pr["printer_id"], "off", actor="autostart")
            registry.queue_items.update(it["id"], {"last_result": tr("En attente du démarrage sur la machine")})
            continue
        if pr and pr["status"] == "planned" and not (pr.get("params") or {}).get("adopt_any"):
            registry.prints.delete(pr["id"])
            registry.queue_items.update(it["id"], {"status": "queued", "current_print_id": None,
                                                   "last_result": tr("Envoi interrompu (fermeture de PRINT OS)")})
    reconcile()


def suggest_next(printer_id: int | None) -> None:
    if not printer_id:
        return
    nxt = next_for(printer_id)
    p = registry.printers.find(printer_id)
    if not nxt or not p:
        return
    left = nxt["quantity"] - nxt["done_count"]
    body = f"{nxt['name']}" + (tr(" — {0} exemplaire(s) restant(s)", left) if nxt["quantity"] > 1 else "")
    body += tr(" · Libérez et préparez la machine, puis lancez depuis la file d'attente.")
    notify(tr("{0} est libre : prochaine impression en file", p['name']), body, "info", "queue",
           {"queue_item_id": nxt["id"], "printer_id": printer_id})


def on_print_event(name: str, payload: dict[str, Any]) -> None:
    pid = payload.get("print_id")
    p = registry.prints.find(pid) if pid else None
    if p:
        apply_print_result(p)
        if name == "print.started" and (p.get("params") or {}).get("autostart"):
            notify(tr("Impression lancée automatiquement sur {0}", payload.get("printer_name") or p["printer_id"]),
                   p["name"], "info", "autostart", {"printer_id": p["printer_id"], "print_id": p["id"]})
    if name in ("print.finished", "print.failed"):
        suggest_next(payload.get("printer_id"))


def start_listening() -> None:
    for ev in ("print.started", "print.finished", "print.failed"):
        bus.subscribe(ev, on_print_event)
