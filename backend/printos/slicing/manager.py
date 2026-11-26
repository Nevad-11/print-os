"""SlicingManager: the single entry point used by the API, the assistant and (later) automations.

It ties the engines (status, catalog), the presets (SlicingProfileManager), the printer / material
links and the jobs (SlicingJobManager) together, and adds the checks that need several of them:
preset suggestions for a printer or a material, resolved settings with the build-volume check.
"""
from __future__ import annotations

import difflib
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
    part = _NOZZLE_RE.sub("", name.split("@", 1)[1])
    return _norm(_BARE_NOZZLE_RE.sub("", part))


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9.]+", (s or "").lower()) if t}


_NOZZLE_RE = re.compile(r"\(?\b([0-2]?\.\d+|[12])\s*(?:mm\s*)?nozzle\)?", re.I)
_BARE_NOZZLE_RE = re.compile(r"\s\(?([01]\.\d+)\)?\s*$")   # "@MINIIS 0.6", "@Creality Ender3V3SE 0.8"


def _nozzle(name: str) -> str | None:
    """Nozzle size written in a preset name ("0.4 nozzle", "(0.6 nozzle)", "@… 0.8"), else None."""
    m = _NOZZLE_RE.search(name or "")
    if not m and "@" in (name or ""):
        m = _BARE_NOZZLE_RE.search(name.split("@", 1)[1])
    return f"{float(m.group(1)):g}" if m else None


def _process_suggestions(presets: list[dict[str, Any]], machine: str, limit: int = 30) -> list[str]:
    """Process presets that probably go with a machine preset, best first.

    OrcaSlicer's real rule (compatible_printers) is inside its binary preset caches, which PRINT OS does
    not read; OrcaSlicer itself checks the final combination. Signals used here:
    - same vendor; when the vendor files presets by printer series (sub-folder, e.g. Elegoo "EN4SERIES"),
      only that series (a "Neptune 4" machine goes with "@Elegoo N4" processes, not "@Elegoo Neptune");
    - otherwise the printer named after "@" must be the machine's own name (or a part of it, ranked lower);
    - a process made for another nozzle size is left out; one without a size is taken as 0.4 mm;
    - closest printer name first ("N4" before "N4Max" for a Neptune 4), then "Standard" presets;
    - when no name matches (e.g. Bambu Lab "X1" machines, "@BBL X1C" processes), the vendor's processes for
      that nozzle, closest name first.
    """
    mp = next((p for p in presets if p["type"] == "machine" and p["name"] == machine), None)
    vendor, group = (mp or {}).get("vendor"), (mp or {}).get("group")
    core = _norm(_NOZZLE_RE.sub("", machine))
    noz = _nozzle(machine)
    scored = []
    for p in presets:
        if p["type"] != "process" or p["vendor"] != vendor:
            continue
        part = _machine_part(p["name"])
        pn = _nozzle(p["name"])
        if noz and pn and pn != noz:
            continue
        # no size in the name: vendors use that for their 0.4 mm presets
        size_penalty = 0 if pn or not noz or noz == "0.4" else 1
        if group and p.get("group"):
            if p["group"] != group:
                continue
            rank = 0
        elif part and part == core:
            rank = 0
        elif part and part in core:
            rank = 1
        else:
            rank = 2   # same vendor and nozzle only: used when nothing better exists

        sim = difflib.SequenceMatcher(None, core, part).ratio() if part else 0
        standard = 0 if "standard" in p["name"].split("@", 1)[0].lower() else 1   # the usual everyday preset first
        scored.append((rank, size_penalty, -round(sim, 3), standard, p["name"]))
    scored.sort()
    if scored and scored[0][0] < 2:
        scored = [x for x in scored if x[0] < 2]
    return [n for *_, n in scored[:limit]]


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
            out["process"] = _process_suggestions(cat["presets"], machine)
        material = registry.materials.get(material_id) if material_id else None
        if material:
            values, notes = profiles_mod.material_values(material)
            out["material_values"] = notes
            mtype = (material.get("material_type") or "").lower()
            brand = _tokens(material.get("brand") or "") - {"generic"}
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
                        # the material's own brand first (an "eSUN PETG" material: "eSUN PETG @System")
                        own = bool(brand and brand <= toks)
                        # then: made for this machine, then for any printer ("@System"), then for another printer
                        scope = 0 if for_machine else 1 if not part or part == "system" else 2
                        fil.append((0 if own else 1 if for_machine else 2 if generic else 3, scope, p["name"]))
                out["filament"] = [n for *_, n in sorted(fil)[:20]]
        return out

    def find_compatible_process(self, engine_id: str, machine: str, filament: str | None = None,
                                tries: int = 8) -> dict[str, Any]:
        """First suggested process preset that the engine itself accepts with this machine preset.

        Each candidate is checked by the engine (about 0.5 s each with OrcaSlicer 2.5.2 on Linux), at most
        `tries` of them, best-ranked first. `machine` and `filament` are references ("system:…").
        """
        eng = base.get(engine_id)
        if not machine.startswith("system:"):
            raise ValueError(tr("Recherche possible seulement depuis un profil machine système"))
        cat = eng.catalog()
        candidates = _process_suggestions(cat["presets"], machine[7:])[:max(1, min(tries, 20))]
        if not filament:
            names = {p["name"] for p in cat["presets"] if p["type"] == "filament"}
            filament = next((f"system:{n}" for n in ("Generic PLA @System", "Generic PLA") if n in names), None)
            if not filament:
                raise ValueError(tr("Profils manquants : {0}", "filament"))
        m = profiles_mod.engine_preset(engine_id, machine, "machine", {})
        f = profiles_mod.engine_preset(engine_id, filament, "filament", {})
        tried = 0
        for name in candidates:
            tried += 1
            work = get_settings().slicing_dir / "tmp" / f"compat-{uuid.uuid4().hex[:10]}"
            work.mkdir(parents=True)
            try:
                eng.resolve(m, profiles_mod.engine_preset(engine_id, f"system:{name}", "process", {}), f, work)
                return {"process": f"system:{name}", "tried": tried, "candidates": len(candidates)}
            except base.SlicerError as e:
                if e.code != -17:   # only "process not compatible with machine" means: try the next one
                    raise
            finally:
                shutil.rmtree(work, ignore_errors=True)
        return {"process": None, "tried": tried, "candidates": len(candidates)}

    # ------------------------------------------------------------------ resolved settings
    def resolve(self, engine_id: str, presets: dict[str, str], overrides: dict[str, Any] | None = None,
                printer_id: int | None = None, material_id: int | None = None,
                material_temps: bool = False) -> dict[str, Any]:
        """Every setting the engine would use, plus the checks PRINT OS can make before slicing."""
        eng = base.get(engine_id)
        extra = {t: profiles_mod.validate_values(engine_id, t, (overrides or {}).get(t) or {})[0] for t in PRESET_TYPES}
        notes: list[dict[str, Any]] = []
        material = registry.materials.get(material_id) if material_id else None
        if material:
            mv, notes = profiles_mod.material_values(material, material_temps)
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
        sync = profiles_mod.material_sync(material, values) if material else None
        if sync:
            warnings += sync["differences"]
        types = {k: eng.setting_type(k) for k in values}
        return {"presets": presets, "values": values, "types": types, "warnings": warnings, "material_values": notes,
                "material_sync": sync, "material_has_temperatures": bool(material and profiles_mod.has_temperatures(material)),
                "filament_as_material": profiles_mod.material_from_filament(values),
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
