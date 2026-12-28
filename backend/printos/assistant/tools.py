"""Tools the assistant can call. Each tool maps to a real module function.

`sensitive=True` tools modify data or act on hardware: the agent pauses and
the user must approve each call in the UI before it runs. Every executed
sensitive call is written to the audit log.
"""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Callable

from ..core import files, tenancy
from ..core.db import audit, connect, now
from ..core.search import search
from ..modules import costs, library, registry, services
from ..core.i18n import N_, tr
from .rules import rules

log = logging.getLogger("printos.assistant")


@dataclass
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    fn: Callable[..., Any]
    sensitive: bool = False
    summary: Callable[[dict[str, Any]], str] | None = None  # human description for the confirmation card


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}


def _slim_printer(p: dict[str, Any]) -> dict[str, Any]:
    from ..printers.monitor import monitor
    st = monitor.status(p["id"])
    return {k: p.get(k) for k in ("id", "name", "kind", "manufacturer", "model", "build_x", "build_y", "build_z",
                                  "power_w", "hours_used", "notes")} | {
        "connection": (p.get("connection") or {}).get("type"),
        "live": {k: st.get(k) for k in ("state", "state_label", "progress", "filename", "layer_current",
                                        "layer_total", "remaining_s", "error", "online")}}


# ------------------------------------------------------------------ read tools

def t_search(query: str, kinds: list[str] | None = None) -> Any:
    return search(query, kinds, limit=25)


def t_list_printers() -> Any:
    return [_slim_printer(p) for p in registry.printers.list(limit=200)]


def t_get_printer(printer_id: int) -> Any:
    from ..printers.monitor import monitor
    p = registry.printers.get(printer_id)
    return {"printer": p, "live": monitor.status(printer_id),
            "recent_events": registry.printer_events.list(where={"printer_id": printer_id}, limit=30),
            "profiles": registry.profiles.list(where={"printer_id": printer_id}, limit=50)}


def t_list_materials(kind: str | None = None, low_stock_only: bool = False) -> Any:
    where = {"kind": kind} if kind in ("resin", "filament") else None
    extra = "low_stock_threshold IS NOT NULL AND quantity <= low_stock_threshold" if low_stock_only else ""
    mats = registry.materials.list(where=where, extra_sql=extra, limit=500)
    for m in mats:
        m["unit"] = "ml" if m["kind"] == "resin" else "g"
        m["profiles"] = [{"id": p["id"], "name": p["name"], "printer_id": p["printer_id"]}
                         for p in registry.profiles.list(where={"material_id": m["id"]}, limit=20)]
    return mats


def t_list_consumables() -> Any:
    return registry.consumables.list(limit=500)


def t_history(printer_id: int | None = None, material_id: int | None = None, model_id: int | None = None,
              status: str | None = None, limit: int = 30) -> Any:
    where: dict[str, Any] = {}
    for k, v in (("printer_id", printer_id), ("material_id", material_id), ("model_id", model_id),
                 ("status", status)):
        if v is not None:
            where[k] = v
    rows = registry.prints.list(where=where, limit=min(limit, 200))
    return [{k: r.get(k) for k in ("id", "name", "status", "printer_id", "material_id", "model_id", "started_at",
                                   "duration_s", "material_used", "failure_reason", "result_notes", "params")}
            for r in rows]


def t_get_print(print_id: int) -> Any:
    p = registry.prints.get(print_id)
    p["photos"] = [{"id": ph["id"], "caption": ph.get("caption")} for ph in registry.photos.list(where={"print_id": print_id})]
    return p


def t_stats(days: int = 30) -> Any:
    return services.statistics(days)


def t_list_models(query: str | None = None, category: str | None = None, limit: int = 30) -> Any:
    if query:
        hits = [h["id"] for h in search(query, ["model"], limit=limit)]
        rows = [m for m in (registry.models.find(i) for i in hits) if m]
    else:
        rows = registry.models.list(where={"category": category} if category else None, limit=limit)
    return [{k: m.get(k) for k in ("id", "name", "category", "source", "description", "tags", "file_name",
                                   "file_format", "stats")} for m in rows]


def t_analyze_mesh(model_id: int | None = None, attachment_id: int | None = None, min_wall_mm: float = 0.8) -> Any:
    from ..core.jobs import jobs
    from ..mesh import service
    if model_id:
        m = registry.models.get(model_id)
        source, key = f"files/{m['file_path']}", f"model-{model_id}"
    elif attachment_id:
        source, key = f"attachments/{registry.attachments.get(attachment_id)['path']}", f"att-{attachment_id}"
    else:
        raise ValueError(tr("model_id ou attachment_id requis"))
    rep = jobs.run_sync("analysis", tr("Analyse (assistant)"),
                        lambda ctx: service.run_analysis(source, key, min_wall_mm, ctx, model_id))
    return {k: rep[k] for k in ("file", "metrics", "checks", "issues", "score", "printable")}


def t_cost(**kwargs: Any) -> Any:
    return costs.compute(costs.CostInput(**kwargs))


def t_sim_status() -> Any:
    from ..simulation.fea import list_runs, tools_status
    from ..simulation.presets import list_presets
    return {"tools": tools_status(), "recent_runs": list_runs(10), "generic_material_profiles": list_presets()}


def t_run_sim(youngs_modulus_mpa: float, poisson_ratio: float, force_n: list[float], fixed_side: str = "z-",
              load_side: str = "z+", strength_mpa: float | None = None, model_id: int | None = None,
              attachment_id: int | None = None, mesh_size_mm: float | None = None, material_label: str | None = None,
              quality: str = "balanced") -> Any:
    from ..core.jobs import jobs
    from ..mesh import service
    from ..simulation.fea import SimParams, run_static
    path = service.abs_file(registry.models.get(model_id)["file_path"]) if model_id else service.attachment_path(attachment_id or 0)
    p = SimParams(youngs_modulus_mpa=youngs_modulus_mpa, poisson_ratio=poisson_ratio, strength_mpa=strength_mpa,
                  force_n=force_n, fixed_side=fixed_side, load_side=load_side, mesh_size_mm=mesh_size_mm,
                  material_label=material_label, quality=quality)
    r = jobs.run_sync("simulation", tr("Simulation (assistant)"), lambda ctx: run_static(path, p, ctx.progress))
    r.pop("field", None)
    return r


def t_load_skill(name: str) -> Any:
    from .skills import load_all
    sk = load_all().get(name)
    if not sk:
        return {"error": tr("Compétence inconnue. Disponibles : {0}", ', '.join(load_all()))}
    return {"name": sk.name, "title": sk.title, "content": sk.body}


def t_list_memory(query: str | None = None) -> Any:
    if query:
        ids = [h["id"] for h in search(query, ["memory"], limit=30)]
        return [m for m in (registry.memory.find(i) for i in ids) if m]
    return registry.memory.list(limit=100)


def t_view_photos(print_id: int, max_photos: int = 3) -> Any:
    """Returns a special marker the provider converts into image blocks."""
    photos = registry.photos.list(where={"print_id": print_id}, limit=max(1, min(max_photos, 5)))
    out = []
    for ph in photos:
        try:
            with files.store().open(f"photos/{ph['path']}") as f:
                data = f.read(4_500_000)
        except FileNotFoundError:
            continue
        if len(data) < 4_500_000:
            mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(PurePosixPath(ph["path"]).suffix.lower(), "image/jpeg")
            out.append({"caption": ph.get("caption"), "media_type": mime, "data": base64.standard_b64encode(data).decode()})
    return {"__images__": out, "text": tr("{0} photo(s) de l'impression #{1}", len(out), print_id)}


# ------------------------------------------------------------------ write tools (sensitive)

def t_adjust_stock(material_id: int, delta: float, reason: str) -> Any:
    return services.adjust_stock(material_id, delta, reason, actor="assistant")


def t_create_material(kind: str, name: str, brand: str | None = None, color: str | None = None,
                      material_type: str | None = None, price: float | None = None, package_size: float | None = None,
                      quantity: float = 0, density_g_cm3: float | None = None, diameter_mm: float | None = None,
                      low_stock_threshold: float | None = None, notes: str | None = None,
                      properties: dict[str, Any] | None = None) -> Any:
    from ..api.schemas import MaterialIn   # same rules as the interface
    data = MaterialIn.model_validate({k: v for k, v in locals().items() if v is not None and k != "MaterialIn"})
    m = registry.materials.create(data.model_dump(exclude_unset=True))
    audit("assistant", "material.create", {"id": m["id"]})
    return m


def t_update_material(material_id: int, fields: dict[str, Any]) -> Any:
    allowed = {"brand", "name", "color", "color_hex", "material_type", "diameter_mm", "density_g_cm3", "price",
               "package_size", "low_stock_threshold", "properties", "notes"}
    bad = set(fields) - allowed
    if bad:
        raise ValueError(tr("Champs non modifiables ici : {0} (le stock passe par update_material_stock)", ', '.join(bad)))
    from ..api.schemas import MaterialPatch
    fields = MaterialPatch.model_validate(fields).model_dump(exclude_unset=True)
    m = registry.materials.update(material_id, fields)
    audit("assistant", "material.update", {"id": material_id, "fields": list(fields)})
    return m


def t_create_print(name: str, status: str, printer_id: int | None = None, material_id: int | None = None,
                   model_id: int | None = None, material_used: float | None = None, duration_s: float | None = None,
                   started_at: float | None = None, params: dict[str, Any] | None = None,
                   result_notes: str | None = None, failure_reason: str | None = None) -> Any:
    from ..api.schemas import PrintIn
    data = PrintIn.model_validate({k: v for k, v in locals().items() if v is not None and k != "PrintIn"})
    return services.create_print(data.model_dump(exclude_unset=True) | {"source": "assistant"}, actor="assistant")


def t_update_print(print_id: int, fields: dict[str, Any]) -> Any:
    allowed = {"name", "status", "material_used", "duration_s", "params", "result_notes", "failure_reason",
               "material_id", "model_id", "printer_id", "ended_at"}
    bad = set(fields) - allowed
    if bad:
        raise ValueError(tr("Champs non modifiables : {0}", ', '.join(bad)))
    from ..api.schemas import PrintPatch
    return services.update_print(print_id, PrintPatch.model_validate(fields).model_dump(exclude_unset=True), actor="assistant")


def t_add_model(attachment_id: int, name: str, category: str | None = None, description: str | None = None,
                source: str | None = None, source_url: str | None = None, tags: list[str] | None = None) -> Any:
    a = registry.attachments.get(attachment_id)
    with files.store().open(f"attachments/{a['path']}") as fh:
        m = library.add_model(fh, a["file_name"], {
            "name": name, "category": category, "description": description, "source": source,
            "source_url": source_url, "tags": tags or []}, "assistant")
    return {k: m[k] for k in ("id", "name", "category", "file_name")}


def t_create_profile(name: str, params: dict[str, Any], printer_id: int | None = None,
                     material_id: int | None = None, notes: str | None = None) -> Any:
    p = registry.profiles.create({"name": name, "params": params, "printer_id": printer_id,
                                  "material_id": material_id, "notes": notes})
    audit("assistant", "profile.create", {"id": p["id"]})
    return p


def t_remember(content: str, category: str = "general") -> Any:
    m = registry.memory.create({"content": content, "category": category, "source": "assistant"})
    audit("assistant", "memory.create", {"id": m["id"]})
    return m


def t_forget(memory_id: int) -> Any:
    m = registry.memory.delete(memory_id)
    audit("assistant", "memory.delete", {"id": memory_id})
    return {"deleted": m["id"]}


def t_printer_command(printer_id: int, command: str) -> Any:
    from ..printers.monitor import monitor
    r = monitor.command(printer_id, command)
    audit("assistant", "printer.command", {"printer_id": printer_id, "command": command})
    return r


# ------------------------------------------------------------------ queue / maintenance / post-processing

def t_list_queue(include_finished: bool = False) -> Any:
    from ..modules import printqueue
    return [{k: i.get(k) for k in ("id", "name", "status", "printer_id", "kind", "quantity", "done_count", "urgent",
                                    "file_name", "has_file", "material_estimate", "duration_estimate_s", "due_at",
                                    "last_result", "notes", "active_printer_id")}
            for i in printqueue.list_items(include_finished)]


def t_maintenance_status(printer_id: int | None = None) -> Any:
    from ..modules import maintenance
    return {"tasks": [{k: t.get(k) for k in ("id", "printer_id", "name", "metric", "interval", "used", "remaining",
                                              "state", "unit", "last_done_at", "coverage_note", "notes")}
                      for t in maintenance.list_tasks(printer_id)],
            "recent_log": maintenance.log(printer_id, 20),
            "note": tr("Intervalles saisis par l'utilisateur ; heures = temps total d'impression (pas l'exposition LCD).")}


def t_postprocess_status() -> Any:
    from ..modules import postprocess
    return {"active_timers": postprocess.list_timers(True, limit=50), "todo": postprocess.todo(7),
            "presets": postprocess.presets()}


def t_add_to_queue(name: str, printer_id: int | None = None, kind: str | None = None, quantity: int = 1,
                   model_id: int | None = None, material_id: int | None = None,
                   material_estimate: float | None = None, duration_estimate_s: float | None = None,
                   urgent: bool = False, notes: str | None = None) -> Any:
    from ..modules import printqueue
    return printqueue.create({"name": name, "printer_id": printer_id, "kind": kind, "quantity": max(1, int(quantity)),
                              "model_id": model_id, "material_id": material_id,
                              "material_estimate": material_estimate, "duration_estimate_s": duration_estimate_s,
                              "urgent": urgent, "notes": notes}, actor="assistant")


def t_workshop_plan() -> Any:
    p = rules().workshop_plan()
    hm = lambda ts: datetime.fromtimestamp(ts, tenancy.zone()).strftime("%a %d/%m %H:%M") if ts else None  # noqa: E731
    names = {x["id"]: x["name"] for x in p["printers"]}
    return {
        "configured": p["configured"], "warnings": p["warnings"],
        "printers": [{"name": x["name"], "state": x["state"], "free_at": hm(x["free_at"]), "warning": x["warning"]}
                     for x in p["printers"]],
        "plan": [{"item_id": j["item_id"], "name": j["name"], "printer_id": j["printer_id"], "printer": names.get(j["printer_id"]),
                  "launch": hm(j["start"]), "end": hm(j["end"]),
                  "removable_from": hm(j.get("ready")) if j.get("ready") and j.get("ready") != j["end"] else None,
                  "wait_after_end_h": round(j["wait_s"] / 3600, 1) if j["wait_s"] else 0,
                  "urgent": j["urgent"], "due": hm(j["due_at"]), "duration_source": j["source"]} for j in p["jobs"]],
        "programmed_autostarts": [{"printer_id": e.get("printer_id"), "item": e.get("item_name"), "start": hm(e.get("start_at"))}
                                  for e in p.get("programmed") or []],
        "next_actions": [{"at": hm(a["at"]), "text": a["text"]} for a in p["actions"][:12]],
        "unplanned": p["unplanned"], "optimised": p["metrics"], "queue_order_only": p["baseline"],
        "schedule": _planning_schedule(p["settings"]),
        "note": tr("Plan suggéré à partir des horaires de présence et des durées estimées ; PRINT OS ne lance rien seul."),
    }


DAYS = [N_("lundi"), N_("mardi"), N_("mercredi"), N_("jeudi"), N_("vendredi"), N_("samedi"), N_("dimanche")]


def _planning_schedule(st: dict[str, Any]) -> dict[str, Any]:
    """Planning settings as the model reads and edits them (days 0 = Monday … 6 = Sunday)."""
    return {
        "presence": {f"{d} ({tr(DAYS[int(d)])})": [f"{w['start']}-{w['end']}" for w in st["presence"].get(d, [])]
                     for d in map(str, range(7))},
        "absences": st["absences"], "handling_min": st["handling_min"], "drip_min": st.get("drip_min"),
        "max_wait_h": st["max_wait_h"], "offpeak": [f"{w['start']}-{w['end']}" for w in st["offpeak"]],
        "eco": st["eco"], "reminders": st["reminders"], "horizon_days": st["horizon_days"],
    }


QUEUE_FIELDS = ("name", "printer_id", "kind", "material_id", "quantity", "material_estimate", "duration_estimate_s",
                "urgent", "due_at", "notes")


def t_update_queue_item(item_id: int, fields: dict[str, Any]) -> Any:
    from ..api.planning import QueuePatch
    from ..modules import printqueue
    bad = [k for k in fields if k not in QUEUE_FIELDS]
    if bad:
        raise ValueError(tr("Champs non modifiables : {0}", ", ".join(bad)))
    data = QueuePatch(**fields).model_dump(exclude_unset=True)
    out = printqueue.update(item_id, data)
    audit("assistant", "queue.update", {"id": item_id, "fields": list(data)})
    return out


def t_reorder_queue(item_ids: list[int]) -> Any:
    """Puts these waiting items first, in this order; the others keep their order after them."""
    from ..modules import printqueue
    queued = [it["id"] for it in printqueue.list_items() if it["status"] == "queued"]
    unknown = [i for i in item_ids if i not in queued]
    if unknown:
        raise ValueError(tr("Pas dans la file (ou déjà lancés) : {0}", ", ".join(map(str, unknown))))
    order = list(dict.fromkeys(item_ids)) + [i for i in queued if i not in item_ids]
    printqueue.reorder(order)
    audit("assistant", "queue.reorder", {"order": order})
    return [{"id": it["id"], "name": it["name"]} for it in printqueue.list_items() if it["status"] == "queued"]


def t_remove_from_queue(item_id: int) -> Any:
    from ..modules import printqueue
    printqueue.delete(item_id)
    return {"deleted": item_id}


def t_update_planning(changes: dict[str, Any]) -> Any:
    """Merges changes into the planning settings. presence: {day: ["HH:MM-HH:MM", …]} replaces only those days;
    handling_min / drip_min / max_wait_h: only the kinds given; absences: the whole list."""
    from ..modules import planner
    cur = planner.load_settings().model_dump(mode="json")
    allowed = {"presence", "absences", "handling_min", "drip_min", "max_wait_h", "offpeak", "eco", "reminders",
               "horizon_days", "price_peak_kwh", "price_offpeak_kwh"}
    bad = [k for k in changes if k not in allowed]
    if bad:
        raise ValueError(tr("Réglages inconnus : {0}", ", ".join(bad)))

    def windows(v: Any) -> list[dict[str, str]]:
        out = []
        for w in v or []:
            if isinstance(w, str):
                a, _, b = w.partition("-")
                out.append({"start": a.strip(), "end": b.strip()})
            else:
                out.append(w)
        return out

    for k, v in changes.items():
        if k == "presence":
            for day, wins in v.items():
                cur["presence"][str(day).split()[0]] = windows(wins)
        elif k == "offpeak":
            cur["offpeak"] = windows(v)
        elif k in ("handling_min", "drip_min", "max_wait_h"):
            cur[k] = {**cur.get(k, {}), **v}
        else:
            cur[k] = v
    saved = planner.save_settings(planner.PlannerSettings(**cur))
    audit("assistant", "planner.settings", {"changed": list(changes)})
    return _planning_schedule(saved.model_dump(mode="json"))


def t_place_print(item_id: int, start: str | None = None, printer_id: int | None = None, release: bool = False) -> Any:
    """Places one copy by hand in the plan (as dragging it in the calendar), or gives it back to the automatic plan."""
    from ..modules import autostart, planner
    mine = [p for p in planner.load_pins() if p.get("item_id") == item_id]
    if release:
        for p in mine:
            planner.remove_pin(p["id"])
        return {"released": len(mine)}
    if not start:
        raise ValueError(tr("Indiquez la date et l'heure de lancement"))
    try:
        asked = datetime.fromisoformat(start)
        at = (asked if asked.tzinfo else asked.replace(tzinfo=tenancy.zone())).timestamp()       # hours of the workshop
    except ValueError as e:
        raise ValueError(tr("Date invalide : {0} (attendu AAAA-MM-JJTHH:MM)", start)) from e
    if at < now() - 60:
        raise ValueError(tr("Cette date est déjà passée"))
    item = registry.queue_items.get(item_id)
    pid = printer_id or item.get("printer_id") or (mine[0]["printer_id"] if mine else None)
    if not pid:
        raise ValueError(tr("Précisez l'imprimante"))
    # every copy left is already placed: move the first one instead of adding another
    full = len(mine) >= planner._copies_left(item, autostart.schedule())
    pn = planner.set_pin(item_id, pid, at, mine[0]["id"] if mine and full else None)
    return {"placed": {"item": item["name"], "printer_id": pid,
                       "start": datetime.fromtimestamp(pn["start_at"], tenancy.zone()).strftime("%Y-%m-%dT%H:%M")},
            "note": tr("Placée dans le plan : l'impression n'est pas lancée.")}


def t_apply_plan(assign_printers: bool = False) -> Any:
    from ..modules import planner
    return planner.apply(assign_printers)


def t_maintenance_done(task_id: int, notes: str | None = None, cost: float | None = None,
                       consume_part: bool = False) -> Any:
    from ..modules import maintenance
    return maintenance.mark_done(task_id, notes, cost, consume_part, actor="assistant")


def t_start_postprocess(steps: list[dict[str, Any]], print_id: int | None = None, label: str | None = None) -> Any:
    from ..modules import postprocess
    return postprocess.start_group(steps, print_id, label)


def t_repair_model(model_id: int, fill_holes: bool = True, remove_debris: bool = True,
                   merge_shells: bool = True, fix_non_manifold: bool = True) -> Any:
    from ..core.jobs import jobs as _jobs
    from ..mesh import service as mesh_service
    opts = {"fill_holes": fill_holes, "remove_debris": remove_debris, "merge_shells": merge_shells,
            "fix_non_manifold": fix_non_manifold}
    return _jobs.run_sync("repair", tr("Réparation (assistant)"),
                          lambda ctx: mesh_service.repair_model(model_id, opts, ctx, actor="assistant"))


def _name(table: Any, id_: Any) -> str:
    try:
        o = table.get(int(id_))
        return f"{o.get('brand') + ' ' if o.get('brand') else ''}{o.get('name') or o.get('content', '')[:60]} (#{id_})"
    except Exception:  # noqa: BLE001
        return tr("#{0} (introuvable)", id_)


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("search_workshop", "Recherche plein texte dans tout l'atelier (imprimantes, matériaux, impressions, modèles, "
         "conversations, mémoire, consommables, profils).",
         _obj({"query": S, "kinds": {"type": "array", "items": {"type": "string", "enum": [
             "printer", "material", "print", "model", "conversation", "memory", "consumable", "profile",
             "queue"]}}}, ["query"]),
         t_search),
    Tool("list_printers", "Liste les imprimantes avec leur état en direct.", _obj({}), t_list_printers),
    Tool("get_printer", "Détail d'une imprimante : fiche, état en direct, événements récents, profils.",
         _obj({"printer_id": I}, ["printer_id"]), t_get_printer),
    Tool("list_materials", "Inventaire des résines/filaments avec stock et profils.",
         _obj({"kind": {"type": "string", "enum": ["resin", "filament"]}, "low_stock_only": B}), t_list_materials),
    Tool("list_consumables", "Liste des consommables (IPA, gants, FEP, buses…) avec stock et coût.", _obj({}),
         t_list_consumables),
    Tool("get_print_history", "Historique des impressions, filtrable.",
         _obj({"printer_id": I, "material_id": I, "model_id": I,
               "status": {"type": "string", "enum": ["planned", "printing", "success", "failed", "cancelled"]},
               "limit": I}), t_history),
    Tool("get_print", "Détail complet d'une impression (paramètres, résultat, photos).",
         _obj({"print_id": I}, ["print_id"]), t_get_print),
    Tool("view_print_photos", "Charge les photos d'une impression pour les examiner visuellement.",
         _obj({"print_id": I, "max_photos": I}, ["print_id"]), t_view_photos),
    Tool("get_statistics", "Statistiques de l'atelier sur N jours (réussite, heures, consommation, coûts).",
         _obj({"days": I}), t_stats),
    Tool("list_models", "Bibliothèque de modèles 3D (recherche par texte ou catégorie).",
         _obj({"query": S, "category": S, "limit": I}), t_list_models),
    Tool("analyze_mesh", "Analyse géométrique réelle d'un modèle (bibliothèque) ou d'un fichier joint : dimensions, "
         "volume, maillage ouvert, normales, auto-intersections, parois fines.",
         _obj({"model_id": I, "attachment_id": I, "min_wall_mm": N}), t_analyze_mesh),
    Tool("calculate_cost", "Calcule le coût d'une impression à partir des données de l'atelier. Quantité en ml "
         "(résine) ou g (filament), ou volume du modèle en cm³.",
         _obj({"printer_id": I, "material_id": I, "material_quantity": N, "model_volume_cm3": N,
               "support_overhead_pct": N, "print_hours": N, "power_w": N, "electricity_price_kwh": N,
               "post_processing_kwh": N, "labor_minutes": N, "labor_rate_hour": N, "failure_rate_pct": N,
               "margin_pct": N, "quantity": I}), t_cost),
    Tool("simulation_status", "Disponibilité des outils de simulation (gmsh, CalculiX), derniers calculs et profils "
         "matériaux génériques (PLA, PETG, résine…) à utiliser seulement sans fiche technique, en le signalant.",
         _obj({}), t_sim_status),
    Tool("run_simulation", "Lance une analyse statique linéaire par éléments finis (gmsh + CalculiX) : une face "
         "de la boîte englobante est encastrée, une force (N) est appliquée sur une autre. Fournir les propriétés "
         "du matériau (E en MPa, ν, résistance en MPa) issues de sa fiche technique. quality : fast (ordre de "
         "grandeur), balanced (défaut), precise (contraintes locales) ; mesh_size_mm l'emporte s'il est donné. "
         "Le résultat donne le temps de chaque étape (timings) et ce qui a été réutilisé (reuse).",
         _obj({"model_id": I, "attachment_id": I, "youngs_modulus_mpa": N, "poisson_ratio": N, "strength_mpa": N,
               "force_n": {"type": "array", "items": N, "minItems": 3, "maxItems": 3},
               "fixed_side": {"type": "string", "enum": ["x-", "x+", "y-", "y+", "z-", "z+"]},
               "load_side": {"type": "string", "enum": ["x-", "x+", "y-", "y+", "z-", "z+"]},
               "mesh_size_mm": N, "material_label": S,
               "quality": {"type": "string", "enum": ["fast", "balanced", "precise"]}},
              ["youngs_modulus_mpa", "poisson_ratio", "force_n"]), t_run_sim),
    Tool("load_skill", "Charge une compétence spécialisée du catalogue (méthode, tableaux de diagnostic, règles) "
         "quand le sujet en relève et qu'elle n'est pas déjà active. Elle reste active pour la suite de la conversation.", _obj({"name": S}, ["name"]), t_load_skill),
    Tool("list_memory", "Lit la mémoire technique persistante de l'atelier.", _obj({"query": S}), t_list_memory),
    Tool("list_queue", "File d'attente des impressions (ordre, exemplaires, fichier joint, état).",
         _obj({"include_finished": B}), t_list_queue),
    Tool("workshop_plan", "Plan de l'atelier : quand lancer chaque impression de la file et sur quelle machine, "
         "pour lancer et récupérer les pièces pendant les heures de présence de l'utilisateur ; comparaison avec "
         "l'ordre simple de la file.", _obj({}), t_workshop_plan),
    Tool("maintenance_status", "État de l'entretien des machines : compteurs, échéances, historique.",
         _obj({"printer_id": I}), t_maintenance_status),
    Tool("postprocess_status", "Minuteurs de post-traitement en cours, impressions résine à post-traiter, préréglages.",
         _obj({}), t_postprocess_status),
    # ---- sensitive
    Tool("update_material_stock", "Ajoute (delta > 0) ou retire (delta < 0) du stock d'un matériau (ml ou g).",
         _obj({"material_id": I, "delta": N, "reason": S}, ["material_id", "delta", "reason"]), t_adjust_stock, True,
         lambda a: tr("{0} {1:g} au stock de {2} — {3}", 'Ajouter' if a.get('delta', 0) >= 0 else 'Retirer', abs(a.get('delta', 0)), _name(registry.materials, a.get('material_id')), a.get('reason', ''))),
    Tool("create_material", "Crée une fiche matériau dans l'inventaire.",
         _obj({"kind": {"type": "string", "enum": ["resin", "filament"]}, "name": S, "brand": S, "color": S,
               "material_type": S, "price": N, "package_size": N, "quantity": N, "density_g_cm3": N,
               "diameter_mm": N, "low_stock_threshold": N, "notes": S, "properties": {"type": "object"}},
              ["kind", "name"]), t_create_material, True,
         lambda a: tr("Créer le matériau {0} {1} ({2})", a.get('brand', ''), a.get('name'), a.get('kind'))),
    Tool("update_material", "Modifie une fiche matériau (hors stock).",
         _obj({"material_id": I, "fields": {"type": "object"}}, ["material_id", "fields"]), t_update_material, True,
         lambda a: tr("Modifier {0} : {1}", _name(registry.materials, a.get('material_id')), ', '.join(a.get('fields', {})))),
    Tool("create_print_record", "Crée une fiche d'impression dans l'historique.",
         _obj({"name": S, "status": {"type": "string", "enum": ["planned", "printing", "success", "failed", "cancelled"]},
               "printer_id": I, "material_id": I, "model_id": I, "material_used": N, "duration_s": N,
               "started_at": N, "params": {"type": "object"}, "result_notes": S, "failure_reason": S},
              ["name", "status"]), t_create_print, True,
         lambda a: tr("Créer la fiche d'impression « {0} » ({1})", a.get('name'), a.get('status'))),
    Tool("update_print_record", "Met à jour une fiche d'impression (statut, notes, consommation…).",
         _obj({"print_id": I, "fields": {"type": "object"}}, ["print_id", "fields"]), t_update_print, True,
         lambda a: tr("Modifier l'impression #{0} : {1}", a.get('print_id'), ', '.join(a.get('fields', {})))),
    Tool("add_model_to_library", "Ajoute un fichier 3D joint à la bibliothèque de modèles.",
         _obj({"attachment_id": I, "name": S, "category": S, "description": S, "source": S, "source_url": S,
               "tags": {"type": "array", "items": S}}, ["attachment_id", "name"]), t_add_model, True,
         lambda a: tr("Ajouter « {0} » à la bibliothèque", a.get('name'))),
    Tool("create_profile", "Crée un profil d'impression (paramètres) pour une machine et/ou un matériau.",
         _obj({"name": S, "params": {"type": "object"}, "printer_id": I, "material_id": I, "notes": S},
              ["name", "params"]), t_create_profile, True,
         lambda a: tr("Créer le profil « {0} »", a.get('name'))),
    Tool("remember", "Enregistre une information durable dans la mémoire technique de l'atelier.",
         _obj({"content": S, "category": S}, ["content"]), t_remember, True,
         lambda a: tr("Mémoriser : « {0} »", a.get('content', '')[:160])),
    Tool("forget_memory", "Supprime une entrée de la mémoire technique.", _obj({"memory_id": I}, ["memory_id"]),
         t_forget, True, lambda a: tr("Oublier {0}", _name(registry.memory, a.get('memory_id')))),
    Tool("add_to_queue", "Ajoute une pièce à la file d'attente (sans fichier : l'utilisateur joint le fichier "
         "tranché dans l'interface). Indiquer printer_id ou kind (resin/fdm).",
         _obj({"name": S, "printer_id": I, "kind": {"type": "string", "enum": ["resin", "fdm"]}, "quantity": I,
               "model_id": I, "material_id": I, "material_estimate": N, "duration_estimate_s": N, "urgent": B,
               "notes": S}, ["name"]), t_add_to_queue, True,
         lambda a: tr("Ajouter « {0} » à la file d'attente", a.get('name'))
                   + (f" ({a.get('quantity')} ex.)" if (a.get("quantity") or 1) > 1 else "")),
    Tool("update_queue_item", "Modifie un élément de la file d'attente (item_id de list_queue / workshop_plan) : "
         "name, printer_id, kind, material_id, quantity, material_estimate, duration_estimate_s (s), urgent, "
         "due_at (horodatage Unix, échéance), notes. Seulement à la demande de l'utilisateur.",
         _obj({"item_id": I, "fields": {"type": "object"}}, ["item_id", "fields"]), t_update_queue_item, True,
         lambda a: tr("Modifier « {0} » dans la file : {1}", _name(registry.queue_items, a.get('item_id')),
                      ", ".join(f"{k} = {v}" for k, v in (a.get('fields') or {}).items()))),
    Tool("reorder_queue", "Change l'ordre de la file : les éléments donnés passent en tête, dans cet ordre ; les "
         "autres gardent leur ordre derrière. Éléments en attente seulement.",
         _obj({"item_ids": {"type": "array", "items": I, "minItems": 1}}, ["item_ids"]), t_reorder_queue, True,
         lambda a: tr("Mettre en tête de file : {0}", ", ".join(_name(registry.queue_items, i) for i in a.get('item_ids') or []))),
    Tool("remove_from_queue", "Retire un élément de la file d'attente (pas pendant son impression).",
         _obj({"item_id": I}, ["item_id"]), t_remove_from_queue, True,
         lambda a: tr("Retirer « {0} » de la file", _name(registry.queue_items, a.get('item_id')))),
    Tool("update_planning", "Modifie le planning de la semaine (réglages du plan de l'atelier). changes : presence "
         "{\"0\": [\"08:00-12:00\", \"14:00-19:00\"]} (0 = lundi … 6 = dimanche ; remplace seulement les jours donnés, "
         "[] = absent ce jour-là), absences (liste complète [{start: AAAA-MM-JJ, end, label}]), handling_min / "
         "drip_min (égouttage) / max_wait_h par technologie {resin, fdm}, offpeak, eco (off/normal/strong), "
         "reminders, horizon_days. Lire d'abord workshop_plan.schedule.",
         _obj({"changes": {"type": "object"}}, ["changes"]), t_update_planning, True,
         lambda a: tr("Modifier le planning : {0}", ", ".join(
             f"{k} {v}" if k != "presence" else tr("horaires de {0}", ", ".join(tr(DAYS[int(str(d).split()[0])]) for d in v))
             for k, v in (a.get('changes') or {}).items()))),
    Tool("place_print", "Place une impression en attente à une date et sur une machine dans le plan de l'atelier (comme "
         "en la faisant glisser dans le calendrier) ; le reste du plan s'organise autour. start : heure locale "
         "AAAA-MM-JJTHH:MM. release = true : la rend au plan automatique. Ne lance rien. item_id de workshop_plan.",
         _obj({"item_id": I, "start": S, "printer_id": I, "release": B}, ["item_id"]), t_place_print, True,
         lambda a: tr("Rendre « {0} » au plan automatique", _name(registry.queue_items, a.get("item_id"))) if a.get("release")
         else tr("Placer « {0} » dans le plan : {1}", _name(registry.queue_items, a.get("item_id")), " · ".join(
             x for x in ((a.get("start") or "").replace("T", " "),
                         _name(registry.printers, a["printer_id"]) if a.get("printer_id") else "") if x))),
    Tool("apply_plan", "Applique le plan de l'atelier : réordonne la file selon les lancements prévus ; avec "
         "assign_printers, fixe aussi la machine prévue de chaque élément.",
         _obj({"assign_printers": B}), t_apply_plan, True,
         lambda a: tr("Réordonner la file selon le plan") + (tr(" et fixer les machines") if a.get("assign_printers") else "")),
    Tool("record_maintenance_done", "Enregistre qu'une tâche d'entretien a été effectuée (remet son compteur à zéro).",
         _obj({"task_id": I, "notes": S, "cost": N, "consume_part": B}, ["task_id"]), t_maintenance_done, True,
         lambda a: tr("Marquer l'entretien {0} comme effectué", _name(registry.maintenance_tasks, a.get('task_id')))),
    Tool("start_postprocess_timer", "Démarre un post-traitement : étapes ordonnées (wash, dry, cure, other) avec "
         "durée en secondes. Utiliser les préréglages de l'utilisateur ou les durées qu'il donne ; ne pas inventer.",
         _obj({"steps": {"type": "array", "minItems": 1, "maxItems": 10, "items": _obj(
             {"step": {"type": "string", "enum": ["wash", "dry", "cure", "other"]}, "duration_s": N, "label": S},
             ["step", "duration_s"])}, "print_id": I, "label": S}, ["steps"]), t_start_postprocess, True,
         lambda a: tr("Démarrer le post-traitement : ") + " → ".join(
             f"{s.get('step')} {round((s.get('duration_s') or 0) / 60, 1):g} min" for s in a.get("steps", []))),
    Tool("repair_model", "Répare le maillage d'un modèle de la bibliothèque (soudure, faces dégénérées/doublons, "
         "non-manifold, trous, débris, orientation, fusion des coques qui se chevauchent). Crée un NOUVEAU modèle "
         "« (réparé) » et renvoie la comparaison avant/après mesurée ; l'original est conservé. Ne répare pas les "
         "auto-intersections internes à une coque ni les parois fines.",
         _obj({"model_id": I, "fill_holes": B, "remove_debris": B, "merge_shells": B, "fix_non_manifold": B},
              ["model_id"]), t_repair_model, True,
         lambda a: tr("Réparer le maillage de {0} (nouveau modèle créé)", _name(registry.models, a.get('model_id')))),
    Tool("printer_command", "Envoie une commande documentée à une imprimante connectée (pause, resume, stop, "
         "camera_on, camera_off) si elle la supporte.",
         _obj({"printer_id": I, "command": {"type": "string", "enum": ["pause", "resume", "stop", "camera_on",
                                                                        "camera_off"]}}, ["printer_id", "command"]),
         t_printer_command, True,
         lambda a: tr("Commande « {0} » sur {1}", a.get('command'), _name(registry.printers, a.get('printer_id')))),
]}

# slicing (OrcaSlicer): same SlicingManager as the interface
from .slicing_tools import build_tools as _slicing_tools  # noqa: E402
TOOLS.update({t.name: t for t in _slicing_tools(Tool, _obj)})


_TYPE_LABELS = {"integer": N_("nombre entier"), "number": N_("nombre"), "string": N_("texte"), "boolean": N_("booléen"),
                "array": N_("liste"), "object": N_("objet")}


def check_args(schema: dict[str, Any], value: Any, path: str = "") -> Any:
    """Checks (and lightly converts) a tool's arguments against its JSON schema: a model sometimes sends
    "5" for 5, but a list or an object where a number is expected must not reach the database."""
    import math
    if value is None:
        return None
    t = schema.get("type")

    def bad() -> ValueError:
        return ValueError(tr("Argument « {0} » : {1} attendu (reçu : {2})", path or "?",
                             tr(_TYPE_LABELS.get(t, t or "?")), json.dumps(value, ensure_ascii=False, default=str)[:60]))

    if t in ("integer", "number"):
        v = value
        if isinstance(v, str):
            try:
                v = float(v.strip().replace(",", "."))
            except ValueError:
                raise bad() from None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise bad()
        if t == "integer":
            if v != int(v):
                raise bad()
            v = int(v)
        value = v
    elif t == "string":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        elif not isinstance(value, str):
            raise bad()
    elif t == "boolean":
        if isinstance(value, str) and value.lower() in ("true", "false"):
            value = value.lower() == "true"
        elif not isinstance(value, bool):
            raise bad()
    elif t == "array":
        if not isinstance(value, list):
            raise bad()
        items = schema.get("items") or {}
        value = [check_args(items, x, f"{path}[{i}]") for i, x in enumerate(value)]
    elif t == "object":
        if not isinstance(value, dict):
            raise bad()
        props = schema.get("properties") or {}
        value = {k: (check_args(props[k], v, f"{path}.{k}" if path else k) if k in props else v) for k, v in value.items()}
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(tr("Argument « {0} » : une valeur parmi {1} attendue", path or "?", ", ".join(map(str, schema["enum"]))))
    return value


def execute(name: str, args: dict[str, Any]) -> tuple[Any, bool]:
    """Returns (result, is_error)."""
    tool, offered = TOOLS.get(name), rules().tools()       # asked again: a role may have changed since the model was told
    if not tool or (offered is not None and name not in offered):
        return {"error": tr("Outil inconnu : {0}", name)}, True
    try:
        # null for an optional argument means "not given": the tool's default applies
        args = check_args(tool.schema, {k: v for k, v in (args or {}).items() if v is not None})
    except ValueError as e:
        return {"error": str(e)}, True
    try:
        return tool.fn(**args), False
    except TypeError as e:
        return {"error": tr("Arguments invalides : {0}", e)}, True
    except Exception as e:  # noqa: BLE001
        log.info("tool %s: %s", name, e, exc_info=not isinstance(e, ValueError))
        return {"error": rules().explain(e)}, True


MAX_RESULT_CHARS = 60_000


def to_text(result: Any) -> str:
    txt = json.dumps(result, ensure_ascii=False, default=str)
    if len(txt) > MAX_RESULT_CHARS:
        txt = txt[:MAX_RESULT_CHARS] + tr("\n[Résultat tronqué : {0} caractères au total. Affinez la requête.]", len(txt))
    return txt


def workshop_snapshot() -> str:
    """Compact, factual context injected in the system prompt."""
    with connect() as c:
        n = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
             for t in ("printers", "materials", "models", "prints", "consumables")}
    lines = [tr("Atelier : {0} imprimante(s), {1} matériau(x), {2} consommable(s), {3} modèle(s), {4} impression(s) enregistrée(s).", n['printers'], n['materials'], n['consumables'], n['models'], n['prints'])]
    for p in t_list_printers()[:20]:
        live = p["live"]
        lines.append(tr("- Imprimante #{0} {1} ({2}, {3} {4}) — connexion {5} — état {6}", p['id'], p['name'], p['kind'], p.get('manufacturer') or '', p.get('model') or '', p['connection'], live.get('state_label') or live.get('state')))
    from ..modules import maintenance, postprocess, printqueue
    q = printqueue.list_items()
    if q:
        lines.append(tr("File d'attente : {0} élément(s) — prochains : ", len(q))
                     + ", ".join(f"{i['name']} ({i['status']})" for i in q[:5]))
    due = [t for t in maintenance.list_tasks() if t["state"] in ("due", "soon")]
    if due:
        lines.append(tr("Entretien : ") + ", ".join(f"{t['name']} #{t['id']} ({tr('à faire') if t['state'] == 'due' else tr('bientôt')})"
                                                for t in due[:8]))
    timers = postprocess.list_timers(True, limit=10)
    if timers:
        lines.append(tr("Post-traitement en cours : ") + ", ".join(f"{t['step_label']} {t['label']} ({t['status']})"
                                                               for t in timers))
    low = services.low_stock_items()
    if low:
        lines.append(tr("Stock bas : ") + ", ".join(f"{i.get('brand') or ''} {i['name']}".strip() for i in low[:10]))
    return "\n".join(lines)


def memory_block(limit_chars: int = 6000) -> str:
    out, size = [], 0
    for m in registry.memory.list(limit=200):
        line = f"- [#{m['id']} {m['category']}] {m['content']}"
        if size + len(line) > limit_chars:
            out.append(tr("- … (autres entrées disponibles via list_memory)"))
            break
        out.append(line)
        size += len(line)
    return "\n".join(out) if out else "(vide)"


def tool_specs(offered: set[str] | None = None) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description + (tr(" [ACTION SENSIBLE : confirmation utilisateur requise]")
                                                             if t.sensitive else ""),
             "input_schema": t.schema} for t in TOOLS.values() if offered is None or t.name in offered]
