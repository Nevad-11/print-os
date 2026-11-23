"""SlicingManager: the single entry point used by the API, the assistant and (later) automations.

It ties the engines (status, catalog), the presets (SlicingProfileManager), the printer / material
links and the jobs (SlicingJobManager) together, and adds the checks that need several of them:
preset suggestions for a printer or a material, resolved settings with the build-volume check.
"""
from __future__ import annotations

import re
import shutil
import uuid
from typing import Any

from ..core.config import get_settings
from ..core.db import audit, get_setting, set_setting
from ..core.i18n import tr
from ..modules import registry
from . import base, orca  # noqa: F401  (registers the built-in engines)
from . import profiles as profiles_mod
from .base import PRESET_TYPES, SlicerError
from .jobs import links, set_links, slicing_jobs
from .profiles import SlicingProfileManager


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _machine_part(name: str) -> str:
    """'0.20mm Standard @Creality Ender3V2' -> 'crealityender3v2' (nozzle sizes left out)."""
    if "@" not in name:
        return ""
    return _norm(re.sub(r"\d+(\.\d+)?\s*(mm\s*)?nozzle", "", name.split("@", 1)[1], flags=re.I))


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9.]+", (s or "").lower()) if t}


class SlicingManager:
    def __init__(self) -> None:
        self.jobs = slicing_jobs

    def profiles(self, engine_id: str = "orca") -> SlicingProfileManager:
        base.get(engine_id)
        return SlicingProfileManager(engine_id)

    # ------------------------------------------------------------------ engines
    def engines(self, refresh: bool = False) -> list[dict[str, Any]]:
        out = []
        for eng in base.all_engines():
            st = eng.status(refresh=refresh).public()
            st["model_formats"], st["output_formats"] = list(eng.model_formats), list(eng.output_formats)
            out.append(st)
        return out

    def settings(self) -> dict[str, Any]:
        s = get_setting("slicing", {}) or {}
        return {"orca_path": s.get("orca_path"), "orca_profiles_dir": s.get("orca_profiles_dir"),
                "timeout_min": s.get("timeout_min") or 30}

    def save_settings(self, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
        s = self.settings()
        for k in ("orca_path", "orca_profiles_dir"):
            if k in data:
                v = (data[k] or "").strip() or None
                if v and len(v) > 1000:
                    raise ValueError(tr("Chemin trop long"))
                s[k] = v
        if "timeout_min" in data:
            t = float(data["timeout_min"] or 30)
            if not 1 <= t <= 600:
                raise ValueError(tr("Temps limite entre 1 et 600 minutes"))
            s["timeout_min"] = t
        set_setting("slicing", s)
        audit(actor, "slicing.settings", s)
        return {"settings": s, "engines": self.refresh(actor)}

    def refresh(self, actor: str = "user") -> list[dict[str, Any]]:
        """Detect the engines again, re-read their presets and re-check the stored presets
        (what happens after an OrcaSlicer update)."""
        out = self.engines(refresh=True)
        for e in out:
            if e["compatible"]:
                try:
                    cat = base.get(e["id"]).catalog(refresh=True)
                    e["presets"] = len(cat["presets"])
                except SlicerError as err:
                    e["problems"].append(str(err))
                    e["compatible"] = False
            e["checked"] = self.profiles(e["id"]).check_all()
        audit(actor, "slicing.refresh", {e["id"]: e.get("version") for e in out})
        return out

    # ------------------------------------------------------------------ suggestions
    def suggest(self, engine_id: str, printer_id: int | None = None, material_id: int | None = None,
                machine: str | None = None) -> dict[str, Any]:
        """Presets that probably match a printer / material, ranked. Only a hint: the user chooses."""
        eng = base.get(engine_id)
        cat = eng.catalog()
        out: dict[str, Any] = {"machine": [], "process": [], "filament": [], "material_values": []}
        printer = registry.printers.get(printer_id) if printer_id else None
        if printer:
            want = _tokens(f"{printer.get('manufacturer') or ''} {printer.get('model') or ''}")
            want_n = _norm(f"{printer.get('manufacturer') or ''}{printer.get('model') or ''}")
            scored = []
            for p in cat["presets"]:
                if p["type"] != "machine":
                    continue
                n = _norm(p["name"])
                score = len(want & _tokens(p["name"])) + (5 if want_n and want_n in n else 0)
                score += 1 if "0.4 nozzle" in p["name"] else 0
                if score >= 2:
                    scored.append((score, p["name"]))
            out["machine"] = [n for _, n in sorted(scored, key=lambda x: (-x[0], x[1]))[:10]]
        machine = machine or (out["machine"][0] if out["machine"] else None)
        if machine:
            vendor = next((p["vendor"] for p in cat["presets"] if p["name"] == machine), None)
            core = _norm(re.sub(r"\s*\d+(\.\d+)?\s*nozzle$", "", machine))
            procs = []
            for p in cat["presets"]:
                if p["type"] != "process" or p["vendor"] != vendor:
                    continue
                suffix = _machine_part(p["name"])
                if suffix and (suffix in _norm(machine) or suffix in core):
                    procs.append((-len(suffix), p["name"]))
            out["process"] = [n for _, n in sorted(procs)[:30]]
        material = registry.materials.get(material_id) if material_id else None
        if material:
            values, notes = profiles_mod.material_values(material)
            out["material_values"] = notes
            mtype = (material.get("material_type") or "").lower()
            if mtype:
                fil = []
                for p in cat["presets"]:
                    if p["type"] != "filament":
                        continue
                    toks = _tokens(p["name"].split("@", 1)[0])
                    if mtype in toks:
                        generic = "generic" in toks
                        part = _machine_part(p["name"])
                        for_machine = bool(machine and part and part in _norm(machine))
                        fil.append((0 if for_machine else 1 if generic else 2, p["name"]))
                out["filament"] = [n for _, n in sorted(fil)[:20]]
        return out

    # ------------------------------------------------------------------ resolved settings
    def resolve(self, engine_id: str, presets: dict[str, str], overrides: dict[str, Any] | None = None,
                printer_id: int | None = None, material_id: int | None = None) -> dict[str, Any]:
        """Every setting the engine would use, plus the checks PRINT OS can make before slicing."""
        eng = base.get(engine_id)
        extra = {t: profiles_mod.validate_values(engine_id, t, (overrides or {}).get(t) or {})[0] for t in PRESET_TYPES}
        notes: list[dict[str, Any]] = []
        if material_id:
            mv, notes = profiles_mod.material_values(registry.materials.get(material_id))
            extra["filament"] = {**mv, **extra["filament"]}
        if printer_id:
            presets = {**{t: r for t, r in links(engine_id, "printer", printer_id).items()}, **{k: v for k, v in presets.items() if v}}
        if material_id:
            presets = {**{t: r for t, r in links(engine_id, "material", material_id).items() if t == "filament"},
                       **{k: v for k, v in presets.items() if v}}
        missing = [t for t in PRESET_TYPES if not presets.get(t)]
        if missing:
            raise ValueError(tr("Profils manquants : {0}", ", ".join(missing)))
        eps = {t: profiles_mod.engine_preset(engine_id, presets[t], t, extra[t]) for t in PRESET_TYPES}
        work = get_settings().slicing_dir / "tmp" / f"resolve-{uuid.uuid4().hex[:10]}"
        work.mkdir(parents=True)
        try:
            values = eng.resolve(eps["machine"], eps["process"], eps["filament"], work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        warnings = profiles_mod.printer_bed_check(registry.printers.get(printer_id), values) if printer_id else []
        types = {k: eng.setting_type(k) for k in values}
        return {"presets": presets, "values": values, "types": types, "warnings": warnings, "material_values": notes,
                "engine_version": eng.status().version}

    # ------------------------------------------------------------------ links
    def links(self, engine_id: str, entity: str, entity_id: int) -> dict[str, Any]:
        cur = links(engine_id, entity, entity_id)
        return {t: profiles_mod.describe_ref(engine_id, r) for t, r in cur.items()}

    def set_links(self, engine_id: str, entity: str, entity_id: int, values: dict[str, str | None],
                  actor: str = "user") -> dict[str, Any]:
        set_links(engine_id, entity, entity_id, values, actor)
        return self.links(engine_id, entity, entity_id)


manager = SlicingManager()
