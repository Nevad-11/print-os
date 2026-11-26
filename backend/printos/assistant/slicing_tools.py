"""Assistant tools for slicing (OrcaSlicer). They call the same SlicingManager as the interface.

Read-only: state, preset search, check of a configuration (every resolved setting, warnings), job
results. Sensitive (approval card + audit log, like every other action): slicing, saving a preset,
adding a result to the queue. Sending to a printer stays a user action in the interface.
"""
from __future__ import annotations

import time
from typing import Any

from ..core.i18n import tr
from ..modules import registry
from ..slicing.base import PRESET_TYPES
from ..slicing.jobs import download_name
from ..slicing.manager import manager

ENGINE = "orca"

# settings worth showing when analysing a configuration (the rest on request with `keys`)
KEY_SETTINGS = [
    "printer_model", "nozzle_diameter", "printable_area", "printable_height", "gcode_flavor",
    "layer_height", "initial_layer_print_height", "line_width", "outer_wall_line_width", "wall_loops",
    "top_shell_layers", "bottom_shell_layers", "sparse_infill_density", "sparse_infill_pattern",
    "enable_support", "support_type", "support_threshold_angle", "support_on_build_plate_only",
    "brim_type", "brim_width", "skirt_loops", "seam_position", "ironing_type", "print_sequence",
    "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed", "internal_solid_infill_speed",
    "top_surface_speed", "travel_speed", "initial_layer_speed", "default_acceleration",
    "filament_type", "filament_diameter", "filament_density", "filament_cost", "filament_max_volumetric_speed",
    "nozzle_temperature", "nozzle_temperature_initial_layer", "hot_plate_temp", "hot_plate_temp_initial_layer",
    "fan_min_speed", "fan_max_speed", "close_fan_the_first_x_layers", "retraction_length", "retraction_speed",
    "z_hop", "enable_prime_tower",
]


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def _pick(values: dict[str, Any], keys: list[str] | None) -> dict[str, Any]:
    wanted = keys or KEY_SETTINGS
    return {k: _first(values[k]) for k in wanted[:120] if k in values}


def _job_brief(j: dict[str, Any]) -> dict[str, Any]:
    s = (j.get("stats") or {}).get("summary") or {}
    return {"job_id": j["id"], "name": j["name"], "status": j["status"], "time_min": round(s["time_s"] / 60, 1) if s.get("time_s") else None,
            "filament_g": s.get("weight_g"), "error": j.get("error")}


def t_slicing_status() -> Any:
    eng = manager.engines()
    pm = manager.profiles(ENGINE)
    presets = [{"id": p["id"], "ref": f"printos:{p['id']}", "type": p["type"], "name": p["name"], "inherits": p["inherits"],
                "changed": p["overrides"], "status": p["status"], "status_message": p["status_message"]} for p in pm.list()]
    links = []
    for kind, repo in (("printer", registry.printers), ("material", registry.materials)):
        for r in repo.list(limit=500):
            lk = manager.links(ENGINE, kind, r["id"])
            if lk:
                links.append({kind + "_id": r["id"], "name": r["name"], "presets": {t: v["ref"] for t, v in lk.items()}})
    return {"engines": [{k: e.get(k) for k in ("id", "name", "compatible", "version", "problems", "warnings", "install_url")} for e in eng],
            "printos_presets": presets, "links": links, "recent_jobs": [_job_brief(j) for j in manager.jobs.list(10)],
            "note": tr("Références de profil : « system:<nom> » (profil d'OrcaSlicer) ou « printos:<id> » (profil PRINT OS).")}


def t_slicing_find_presets(type: str, query: str | None = None, vendor: str | None = None,
                           printer_id: int | None = None, material_id: int | None = None) -> Any:
    if type not in PRESET_TYPES:
        raise ValueError(tr("Type de profil inconnu : {0}", type))
    sug = manager.suggest(ENGINE, printer_id, material_id) if (printer_id or material_id) else {}
    cat = manager.profiles(ENGINE).catalog(type, query, vendor, 40)
    return {"suggested": [f"system:{n}" for n in (sug.get(type) or [])[:15]],
            "material_values": sug.get("material_values"),
            "matches": [{"ref": f"system:{p['name']}", "vendor": p["vendor"]} for p in cat["presets"]],
            "total_matches": cat["total"], "vendors": cat["vendors"] if not query else None}


def t_slicing_check(presets: dict[str, str] | None = None, printer_id: int | None = None, material_id: int | None = None,
                    overrides: dict[str, dict[str, Any]] | None = None, keys: list[str] | None = None) -> Any:
    try:
        r = manager.resolve(ENGINE, {k: v for k, v in (presets or {}).items() if v}, overrides or {}, printer_id, material_id)
    except Exception as e:  # noqa: BLE001  (the configuration is the thing being checked)
        return {"ok": False, "error": str(e) + (f" — {e.details}" if getattr(e, "details", None) else "")}
    return {"ok": True, "presets": r["presets"], "settings": _pick(r["values"], keys), "warnings": r["warnings"],
            "values_from_material": r["material_values"], "changed_by_you": overrides or {},
            "engine_version": r["engine_version"], "settings_available": len(r["values"])}


def t_slicing_job(job_id: int, keys: list[str] | None = None) -> Any:
    j = manager.jobs.get(job_id)
    out: dict[str, Any] = {k: j.get(k) for k in ("id", "name", "status", "engine_version", "models", "printer_id",
                                                 "material_id", "presets", "overrides", "options", "warnings",
                                                 "error", "error_code")}
    out["engine_message"] = j.get("message") if j["status"] == "error" else None
    if j["status"] == "done":
        out["summary"] = (j.get("stats") or {}).get("summary")
        out["plates"] = [{"index": p["index"], "gcode": p["gcode"], **{k: v for k, v in p["summary"].items() if k != "source"}}
                         for p in (j.get("outputs") or {}).get("plates") or []]
        settings_file = (j.get("outputs") or {}).get("settings")
        if settings_file:
            import json
            values = json.loads(manager.jobs.output_path(job_id, settings_file).read_text(encoding="utf-8"))
            out["settings_used"] = _pick(values, keys)
    elif j["status"] in ("queued", "running"):
        out["progress"] = j.get("progress")
    return out


def t_slice_models(models: list[dict[str, Any]], printer_id: int | None = None, material_id: int | None = None,
                   presets: dict[str, str] | None = None, overrides: dict[str, dict[str, Any]] | None = None,
                   options: dict[str, bool] | None = None, name: str | None = None) -> Any:
    job = manager.jobs.create({"engine": ENGINE, "name": name, "models": models, "printer_id": printer_id,
                               "material_id": material_id, "presets": presets or {}, "overrides": overrides or {},
                               "options": options or {}}, actor="assistant")
    manager.jobs.start(job["id"], actor="assistant")
    t0 = time.time()
    while time.time() - t0 < 120:
        j = manager.jobs.get(job["id"])
        if j["status"] not in ("queued", "running"):
            return t_slicing_job(job["id"])
        time.sleep(0.5)
    return {"job_id": job["id"], "status": "running",
            "note": tr("Tranchage toujours en cours : consultez le résultat plus tard avec slicing_job.")}


def t_save_slicer_preset(type: str, name: str, inherits: str | None = None, overrides: dict[str, Any] | None = None,
                         notes: str | None = None) -> Any:
    if inherits and inherits.startswith("system:"):
        inherits = inherits[7:]
    return manager.profiles(ENGINE).create({"type": type, "name": name, "inherits": inherits, "overrides": overrides or {},
                                            "notes": notes}, actor="assistant")


def t_add_slice_to_queue(job_id: int, quantity: int = 1, plate: int | None = None) -> Any:
    from ..modules import printqueue
    job = manager.jobs.get(job_id)
    p = manager.jobs.plate(job_id, plate)
    weight = (p.get("summary") or {}).get("weight_g")
    data: dict[str, Any] = {"name": job["name"], "quantity": max(1, int(quantity)),
                            "model_id": (job.get("models") or [{}])[0].get("model_id"), "material_id": job.get("material_id"),
                            "material_estimate": round(weight, 2) if weight else None}
    if job.get("printer_id"):
        data["printer_id"] = job["printer_id"]
    else:
        data["kind"] = "fdm"
    item = printqueue.create(data, actor="assistant")
    with open(manager.jobs.output_path(job_id, p["gcode"]), "rb") as f:
        return printqueue.attach_file(item["id"], download_name(job, p["gcode"]), f)


def _models_label(models: Any) -> str:
    parts = []
    for m in models or []:
        try:
            parts.append(f"{registry.models.get(int(m.get('model_id'))).get('name')} ×{int(m.get('copies') or 1)}")
        except Exception:  # noqa: BLE001
            parts.append(f"#{m.get('model_id')}")
    return ", ".join(parts) or "?"


def _slice_summary(a: dict[str, Any]) -> str:
    pr = ", ".join(f"{t} : {v}" for t, v in (a.get("presets") or {}).items() if v) or tr("profils liés à l'imprimante / au matériau")
    changed = [f"{k}={v}" for t in (a.get("overrides") or {}).values() for k, v in (t or {}).items()]
    return tr("Trancher {0} avec OrcaSlicer ({1})", _models_label(a.get("models")), pr) + \
        (tr(" — réglages modifiés : {0}", ", ".join(changed[:12])) if changed else "")


def build_tools(Tool: Any, _obj: Any) -> list[Any]:
    S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
    ptype = {"type": "string", "enum": list(PRESET_TYPES)}
    refs = {"type": "object", "properties": {t: S for t in PRESET_TYPES}, "additionalProperties": False,
            "description": "Références « system:<nom> » ou « printos:<id> »"}
    changed = {"type": "object", "properties": {t: {"type": "object"} for t in PRESET_TYPES}, "additionalProperties": False,
               "description": "Réglages OrcaSlicer modifiés, rangés par profil : {\"process\": {\"layer_height\": 0.28}, \"filament\": {\"nozzle_temperature\": 215}}"}
    models = {"type": "array", "minItems": 1, "maxItems": 20, "items": _obj({"model_id": I, "copies": I}, ["model_id"])}
    return [
        Tool("slicing_status", "État du trancheur OrcaSlicer (version, problèmes), profils PRINT OS, profils liés aux "
             "imprimantes et matériaux, derniers tranchages.", _obj({}), t_slicing_status),
        Tool("slicing_find_presets", "Cherche des profils système d'OrcaSlicer (machine, process, filament) par texte "
             "ou marque, et les suggestions pour une imprimante / un matériau de l'atelier.",
             _obj({"type": ptype, "query": S, "vendor": S, "printer_id": I, "material_id": I}, ["type"]),
             t_slicing_find_presets),
        Tool("slicing_check", "Vérifie une configuration de tranchage SANS rien créer ni lancer : OrcaSlicer résout les "
             "profils et renvoie les réglages effectifs (principaux, ou ceux demandés dans `keys`), les avertissements "
             "(volume d'impression) et les valeurs venant de la fiche matériau. À utiliser pour analyser des réglages, "
             "préparer un tranchage ou tester une optimisation avant de la proposer.",
             _obj({"presets": refs, "printer_id": I, "material_id": I, "overrides": changed,
                   "keys": {"type": "array", "items": S, "maxItems": 120}}), t_slicing_check),
        Tool("slicing_job", "Résultat d'un tranchage : état, durée, filament, coût, couches, temps par type de trajet, "
             "avertissements, erreur avec le code et le message d'OrcaSlicer, réglages utilisés.",
             _obj({"job_id": I, "keys": {"type": "array", "items": S, "maxItems": 120}}, ["job_id"]), t_slicing_job),
        # ---- sensitive
        Tool("slice_models", "Tranche des modèles de la bibliothèque avec OrcaSlicer (en arrière-plan, attend jusqu'à "
             "2 min le résultat). Sans `presets`, utilise les profils liés à l'imprimante et au matériau. Vérifiez "
             "d'abord la configuration avec slicing_check.",
             _obj({"models": models, "printer_id": I, "material_id": I, "presets": refs, "overrides": changed,
                   "options": _obj({"orient": B, "allow_rotations": B, "export_3mf": B}), "name": S}, ["models"]),
             t_slice_models, True, _slice_summary),
        Tool("save_slicer_preset", "Enregistre un profil PRINT OS : un profil système d'OrcaSlicer (`inherits`) + des "
             "réglages modifiés de ce type de profil.",
             _obj({"type": ptype, "name": S, "inherits": S, "overrides": {"type": "object"}, "notes": S}, ["type", "name"]),
             t_save_slicer_preset, True,
             lambda a: tr("Créer le profil {0} « {1} » basé sur {2} ({3} réglage(s) modifié(s))", a.get("type"), a.get("name"),
                          a.get("inherits") or "—", len(a.get("overrides") or {}))),
        Tool("add_slice_to_queue", "Ajoute le G-code d'un tranchage terminé à la file d'attente (durée lue dans le "
             "fichier). Le lancement reste manuel.",
             _obj({"job_id": I, "quantity": I, "plate": I}, ["job_id"]), t_add_slice_to_queue, True,
             lambda a: tr("Ajouter le tranchage #{0} à la file d'attente ({1} exemplaire(s))", a.get("job_id"), a.get("quantity") or 1)),
    ]

