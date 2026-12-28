"""SlicingProfileManager: slicer presets kept by PRINT OS, links to printers / materials, import / export.

A PRINT OS preset = one system preset of the engine (`inherits`) + the values changed on top of it.
System presets are never copied: the engine resolves them, so an engine update brings its fixes
and PRINT OS only checks that every parent still exists (`check_all`).

References used everywhere (links, slicing jobs):
  "system:<name>"  a preset shipped with the engine
  "printos:<id>"   a preset stored in PRINT OS (table slicer_presets)

Nothing is converted silently: values must belong to the preset type (process, filament, machine)
of the engine's own option list, settings that would run programs are refused, and the only values
taken from PRINT OS records are listed in `material_values` (diameter, density, price per kg).
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from ..core.db import audit
from ..core.i18n import N_, tr
from ..modules import registry
from ..modules.repo import NotFound
from . import base
from .base import PRESET_TYPES, EnginePreset, SlicerError

MAX_KEYS = 600
MAX_IMPORT = 50 * 1024 * 1024
MAX_CONTENT = 64 * 1024 * 1024         # of an archive, once read
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,79}$")


def _engine(engine_id: str):
    return base.get(engine_id)


def _catalog(engine_id: str) -> dict[str, Any] | None:
    """The engine's system presets, or None when the engine is not usable right now."""
    eng = _engine(engine_id)
    if not eng.status().compatible:
        return None
    try:
        return eng.catalog()
    except SlicerError:
        return None


def system_index(engine_id: str) -> dict[tuple[str, str], dict[str, Any]] | None:
    cat = _catalog(engine_id)
    if cat is None:
        return None
    return {(p["type"], p["name"]): p for p in cat["presets"]}


# ------------------------------------------------------------------ values
def validate_values(engine_id: str, preset_type: str, values: Any, *, strict: bool = True) -> tuple[dict[str, Any], list[str]]:
    """Check changed values. strict=True raises on the first problems; strict=False (import) drops them
    and returns the reasons."""
    eng = _engine(engine_id)
    reserved = eng.reserved_keys()
    if preset_type not in PRESET_TYPES:
        raise ValueError(tr("Type de profil inconnu : {0}", preset_type))
    if values is None:
        return {}, []
    if not isinstance(values, dict):
        raise ValueError(tr("Les réglages doivent être une liste « nom : valeur »"))
    if len(values) > MAX_KEYS:
        raise ValueError(tr("Trop de réglages ({0}, maximum {1})", len(values), MAX_KEYS))
    out, problems = {}, []
    for k, v in values.items():
        if not isinstance(k, str) or not KEY_RE.match(k):
            problems.append(tr("Nom de réglage invalide : {0}", str(k)[:40]))
            continue
        if k in reserved:
            if not strict:
                continue
            problems.append(tr("« {0} » est géré par PRINT OS et ne se modifie pas ici", k))
            continue
        if k in eng.blocked_keys():
            problems.append(tr("« {0} » est refusé : ce réglage lancerait un programme ou renommerait les fichiers produits", k))
            continue
        t = eng.setting_type(k)
        if t is None:
            problems.append(tr("Réglage inconnu de {0} : {1}", eng.name, k))
            continue
        if t != preset_type:
            problems.append(tr("« {0} » appartient au profil {1}, pas au profil {2}", k, _type_label(t), _type_label(preset_type)))
            continue
        ok, val = _clean_value(v)
        if not ok:
            problems.append(tr("Valeur invalide pour « {0} »", k))
            continue
        out[k] = val
    if strict and problems:
        raise ValueError("; ".join(problems[:6]) + ("…" if len(problems) > 6 else ""))
    return out, problems


def _clean_value(v: Any) -> tuple[bool, Any]:
    def scalar(x: Any) -> bool:
        if isinstance(x, bool) or isinstance(x, int):
            return True
        if isinstance(x, float):
            return math.isfinite(x)
        return isinstance(x, str) and len(x) <= 20000 and "\x00" not in x
    if isinstance(v, list):
        return (len(v) <= 64 and all(scalar(x) for x in v)), v
    return scalar(v), v


def _type_label(t: str) -> str:
    return {"machine": tr("machine"), "process": tr("d'impression"), "filament": tr("filament")}.get(t, t)


# ------------------------------------------------------------------ references
def parse_ref(ref: Any) -> tuple[str, str | int]:
    if not isinstance(ref, str) or ":" not in ref:
        raise ValueError(tr("Référence de profil invalide : {0}", str(ref)[:80]))
    kind, val = ref.split(":", 1)
    if kind == "system" and val.strip():
        return "system", val
    if kind == "printos" and val.isdigit():
        return "printos", int(val)
    raise ValueError(tr("Référence de profil invalide : {0}", ref[:80]))


def describe_ref(engine_id: str, ref: str) -> dict[str, Any]:
    kind, val = parse_ref(ref)
    if kind == "system":
        return {"ref": ref, "kind": "system", "name": val}
    p = registry.slicer_presets.find(int(val))
    return {"ref": ref, "kind": "printos", "name": p["name"] if p else None, "missing": p is None,
            "status": p["status"] if p else None, "inherits": p["inherits"] if p else None}


def check_ref(engine_id: str, ref: str, preset_type: str) -> None:
    kind, val = parse_ref(ref)
    if kind == "printos":
        p = registry.slicer_presets.find(int(val))
        if p is None or p["engine"] != engine_id:
            raise ValueError(tr("Profil PRINT OS #{0} introuvable", val))
        if p["type"] != preset_type:
            raise ValueError(tr("Le profil « {0} » est un profil {1}, pas {2}", p["name"], _type_label(p["type"]),
                                _type_label(preset_type)))
        return
    idx = system_index(engine_id)
    if idx is None:
        raise ValueError(tr("{0} n'est pas utilisable : impossible de vérifier le profil « {1} »",
                            _engine(engine_id).name, val))
    if (preset_type, val) not in idx:
        raise ValueError(tr("Profil {0} « {1} » introuvable dans cette version de {2}", _type_label(preset_type), val,
                            _engine(engine_id).name))


def engine_preset(engine_id: str, ref: str, preset_type: str, extra: dict[str, Any] | None = None) -> EnginePreset:
    """What the engine receives for a reference, with job-level values on top."""
    check_ref(engine_id, ref, preset_type)
    kind, val = parse_ref(ref)
    if kind == "system":
        return EnginePreset(preset_type, str(val), str(val), dict(extra or {}))
    p = registry.slicer_presets.get(int(val))
    if p["status"] == "broken":
        raise ValueError(tr("Le profil « {0} » est à réparer : {1}", p["name"], p.get("status_message") or ""))
    return EnginePreset(preset_type, p["name"], p["inherits"], {**(p["overrides"] or {}), **(extra or {})})


# ------------------------------------------------------------------ PRINT OS presets
class SlicingProfileManager:
    def __init__(self, engine_id: str = "orca") -> None:
        self.engine_id = engine_id

    @property
    def engine(self):
        return _engine(self.engine_id)

    # ---- system presets
    def catalog(self, preset_type: str | None = None, q: str | None = None, vendor: str | None = None,
                limit: int = 300) -> dict[str, Any]:
        cat = self.engine.catalog()
        items = cat["presets"]
        if preset_type:
            items = [p for p in items if p["type"] == preset_type]
        if vendor:
            items = [p for p in items if p["vendor"] == vendor]
        if q:
            words = q.lower().split()
            items = [p for p in items if all(w in p["name"].lower() for w in words)]
        return {"engine": self.engine_id, "version": cat["version"], "vendors": cat["vendors"], "total": len(items),
                "presets": items[:max(1, min(limit, 5000))]}

    # ---- stored presets
    def list(self, preset_type: str | None = None) -> list[dict[str, Any]]:
        where: dict[str, Any] = {"engine": self.engine_id}
        if preset_type:
            where["type"] = preset_type
        return registry.slicer_presets.list(where=where, limit=5000)

    def get(self, pid: int) -> dict[str, Any]:
        p = registry.slicer_presets.get(pid)
        if p["engine"] != self.engine_id:
            raise NotFound(tr("Profil PRINT OS #{0} introuvable", pid))
        return p

    def _check(self, preset_type: str, inherits: str | None) -> tuple[str, str | None, str | None]:
        idx = system_index(self.engine_id)
        version = self.engine.status().version
        if idx is None:
            return "unchecked", tr("{0} indisponible : profil non vérifié", self.engine.name), None
        if inherits and (preset_type, inherits) not in idx:
            return "broken", tr("Profil parent « {0} » absent de {1} {2}", inherits, self.engine.name, version), version
        return "ok", None, version

    def _unique_name(self, preset_type: str, name: str, exclude: int | None = None) -> bool:
        rows = registry.slicer_presets.list(where={"engine": self.engine_id, "type": preset_type, "name": name}, limit=2)
        return not [r for r in rows if r["id"] != exclude]

    def create(self, data: dict[str, Any], actor: str = "user", origin: str = "printos") -> dict[str, Any]:
        preset_type = data.get("type")
        name = (data.get("name") or "").strip()
        if preset_type not in PRESET_TYPES:
            raise ValueError(tr("Type de profil inconnu : {0}", preset_type))
        if not name or len(name) > 120:
            raise ValueError(tr("Nom de profil obligatoire (120 caractères max)"))
        if not self._unique_name(preset_type, name):
            raise ValueError(tr("Un profil {0} « {1} » existe déjà", _type_label(preset_type), name))
        inherits = (data.get("inherits") or None)
        if inherits is not None:
            check_ref(self.engine_id, f"system:{inherits}", preset_type)
        values, _ = validate_values(self.engine_id, preset_type, data.get("overrides") or {})
        if inherits is None and not values:
            raise ValueError(tr("Choisissez un profil {0} de départ", _type_label(preset_type)))
        status, msg, version = self._check(preset_type, inherits)
        p = registry.slicer_presets.create({"engine": self.engine_id, "type": preset_type, "name": name,
                                            "inherits": inherits, "overrides": values, "origin": origin,
                                            "notes": data.get("notes"), "status": status, "status_message": msg,
                                            "checked_version": version})
        audit(actor, "slicing.preset.create", {"id": p["id"], "type": preset_type, "name": name, "inherits": inherits})
        return p

    def update(self, pid: int, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
        p = self.get(pid)
        patch: dict[str, Any] = {}
        if "name" in data:
            name = (data["name"] or "").strip()
            if not name or len(name) > 120:
                raise ValueError(tr("Nom de profil obligatoire (120 caractères max)"))
            if not self._unique_name(p["type"], name, exclude=pid):
                raise ValueError(tr("Un profil {0} « {1} » existe déjà", _type_label(p["type"]), name))
            patch["name"] = name
        if "inherits" in data:
            inherits = data["inherits"] or None
            if inherits is not None:
                check_ref(self.engine_id, f"system:{inherits}", p["type"])
            patch["inherits"] = inherits
        if "overrides" in data:
            patch["overrides"], _ = validate_values(self.engine_id, p["type"], data["overrides"] or {})
        if "notes" in data:
            patch["notes"] = data["notes"]
        inherits = patch.get("inherits", p["inherits"])
        if inherits is None and not patch.get("overrides", p["overrides"]):
            raise ValueError(tr("Choisissez un profil {0} de départ", _type_label(p["type"])))
        status, msg, version = self._check(p["type"], inherits)
        patch.update(status=status, status_message=msg, checked_version=version)
        out = registry.slicer_presets.update(pid, patch)
        audit(actor, "slicing.preset.update", {"id": pid, "fields": sorted(k for k in data)})
        return out

    def delete(self, pid: int, actor: str = "user") -> dict[str, Any]:
        p = self.get(pid)
        ref = f"printos:{pid}"
        for link in registry.slicer_links.list(where={"engine": self.engine_id, "preset": ref}, limit=1000):
            registry.slicer_links.delete(link["id"])
        registry.slicer_presets.delete(pid)
        audit(actor, "slicing.preset.delete", {"id": pid, "name": p["name"]})
        return p

    def check_all(self) -> dict[str, int]:
        """After an engine update: every stored preset is checked against the new system presets."""
        counts = {"ok": 0, "broken": 0, "unchecked": 0}
        for p in self.list():
            status, msg, version = self._check(p["type"], p["inherits"])
            if (status, msg, version) != (p["status"], p["status_message"], p["checked_version"]):
                registry.slicer_presets.update(p["id"], {"status": status, "status_message": msg,
                                                         "checked_version": version})
            counts[status] += 1
        return counts

    # ---- export / import (OrcaSlicer user preset format)
    def export(self, pid: int) -> dict[str, Any]:
        p = self.get(pid)
        st = self.engine.status()
        data: dict[str, Any] = {"type": p["type"], "name": p["name"], "from": "User", "version": st.version or "",
                                "is_custom_defined": "0"}
        if p["inherits"]:
            data["inherits"] = p["inherits"]
        keytypes = {}
        try:
            keytypes = (self.engine.catalog() or {}).get("keytypes") or {}
        except SlicerError:
            pass
        data.update(self.engine.encode(p["overrides"] or {}, keytypes))
        return data

    def import_bytes(self, filename: str, content: bytes, actor: str = "user") -> dict[str, Any]:
        if len(content) > MAX_IMPORT:
            raise ValueError(tr("Fichier trop volumineux (50 Mo max)"))
        found: list[tuple[str, dict[str, Any]]] = []
        if zipfile.is_zipfile(io.BytesIO(content)):
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                infos = [i for i in z.infolist() if i.filename.lower().endswith(".json") and not i.is_dir()]
                if len(infos) > 500:
                    raise ValueError(tr("Archive trop grande (500 profils max)"))
                if sum(i.file_size for i in infos) > MAX_CONTENT:
                    raise ValueError(tr("Archive trop grande ({0} Mo de profils max)", MAX_CONTENT >> 20))
                for i in infos:
                    if i.file_size > 4 * 1024 * 1024 or Path(i.filename).name == "bundle_structure.json":
                        continue
                    try:
                        found += [(i.filename, d) for d in _as_presets(json.loads(z.read(i).decode("utf-8-sig")))]
                    except (ValueError, UnicodeDecodeError):
                        continue
        else:
            try:
                found = [(filename, d) for d in _as_presets(json.loads(content.decode("utf-8-sig")))]
            except (ValueError, UnicodeDecodeError) as e:
                raise ValueError(tr("Fichier de profil illisible (JSON attendu) : {0}", e)) from e
        if not found:
            raise ValueError(tr("Aucun profil OrcaSlicer trouvé dans ce fichier"))
        return self._import(found, actor)

    def local_candidates(self) -> list[dict[str, Any]]:
        """User presets of the OrcaSlicer installed on this computer (read only)."""
        out = []
        for root in _orca_user_dirs():
            for f in sorted(root.glob("*/*/*.json")):
                if f.parent.name not in PRESET_TYPES:
                    continue
                try:
                    d = json.loads(f.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                if not isinstance(d, dict) or not d.get("name"):
                    continue
                exists = not self._unique_name(f.parent.name, str(d["name"]))
                out.append({"path": str(f), "type": f.parent.name, "name": d["name"], "inherits": d.get("inherits"),
                            "exists": exists})
        return out

    def import_local(self, paths: list[str], actor: str = "user") -> dict[str, Any]:
        allowed = {c["path"]: c for c in self.local_candidates()}
        found = []
        for p in paths:
            if p not in allowed:
                raise ValueError(tr("Fichier hors du dossier des profils OrcaSlicer : {0}", p))
            d = json.loads(Path(p).read_text(encoding="utf-8-sig"))
            d.setdefault("type", allowed[p]["type"])
            found.append((p, d))
        return self._import(found, actor)

    def _import(self, found: list[tuple[str, dict[str, Any]]], actor: str) -> dict[str, Any]:
        reserved = self.engine.reserved_keys()
        by_name = {(d.get("type"), d.get("name")): d for _, d in found}
        idx = system_index(self.engine_id)
        report: dict[str, Any] = {"imported": [], "skipped": [], "warnings": []}
        for source, d in found:
            preset_type, name = d.get("type"), str(d.get("name") or "").strip()
            if preset_type == "printer":
                preset_type = "machine"
            if preset_type not in PRESET_TYPES or not name:
                report["skipped"].append({"source": Path(source).name, "reason": tr("ni nom ni type de profil")})
                continue
            # a chain of user presets is flattened down to the system preset it starts from
            values = {k: v for k, v in d.items() if k not in reserved}
            inherits = d.get("inherits") or None
            seen = {name}
            while inherits and (preset_type, inherits) in by_name and inherits not in seen and (idx is None or (preset_type, inherits) not in idx):
                seen.add(inherits)
                parent = by_name[(preset_type, inherits)]
                values = {**{k: v for k, v in parent.items() if k not in reserved}, **values}
                inherits = parent.get("inherits") or None
            clean, problems = validate_values(self.engine_id, preset_type, values, strict=False)
            final = name
            n = 2
            while not self._unique_name(preset_type, final):
                final = f"{name} ({n})"
                n += 1
            status, msg, version = self._check(preset_type, inherits)
            p = registry.slicer_presets.create({"engine": self.engine_id, "type": preset_type, "name": final,
                                                "inherits": inherits, "overrides": clean, "origin": "imported",
                                                "status": status, "status_message": msg, "checked_version": version,
                                                "notes": tr("Importé depuis {0}", Path(source).name)})
            report["imported"].append({"id": p["id"], "type": preset_type, "name": final, "status": status,
                                       "renamed": final != name})
            for pr in problems:
                report["warnings"].append(f"{final} : {pr}")
        audit(actor, "slicing.preset.import", {"count": len(report["imported"]), "skipped": len(report["skipped"])})
        return report


def _as_presets(d: Any) -> list[dict[str, Any]]:
    items = d if isinstance(d, list) else [d]
    return [x for x in items if isinstance(x, dict) and x.get("name") and (x.get("type") or x.get("inherits"))]


def _orca_user_dirs() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        roots = [Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "OrcaSlicer"]
    elif sys.platform == "darwin":
        roots = [home / "Library" / "Application Support" / "OrcaSlicer"]
    else:
        roots = [home / ".config" / "OrcaSlicer", home / ".var" / "app" / "com.orcaslicer.OrcaSlicer" / "config" / "OrcaSlicer"]
    return [r / "user" for r in roots if (r / "user").is_dir()]


# ------------------------------------------------------------------ PRINT OS records -> engine values
# plate temperature settings of every bed type: the material's bed temperature goes to all of them
# (which plate is on the printer is a choice made at print time, not in the presets)
PLATE_TEMP_KEYS = ("hot_plate_temp", "textured_plate_temp", "cool_plate_temp", "eng_plate_temp",
                   "textured_cool_plate_temp", "supertack_plate_temp")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def material_values(material: dict[str, Any], temperatures: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The only values taken from a PRINT OS material, each one listed for the interface.

    Always: diameter, density, price per kg, colour. With `temperatures` (an option of the slicing
    job, off for older jobs): the nozzle and bed temperatures of the material record. Values typed in
    the job win over all of them; nothing is ever written into an OrcaSlicer or PRINT OS preset."""
    if material.get("kind") != "filament":
        raise ValueError(tr("« {0} » est une résine : ce moteur ne tranche que le FDM", material.get("name")))
    values: dict[str, Any] = {}
    notes: list[dict[str, Any]] = []
    if material.get("diameter_mm"):
        values["filament_diameter"] = [float(material["diameter_mm"])]
        notes.append({"key": "filament_diameter", "value": material["diameter_mm"], "from": tr("diamètre (mm)")})
    if material.get("density_g_cm3"):
        values["filament_density"] = [float(material["density_g_cm3"])]
        notes.append({"key": "filament_density", "value": material["density_g_cm3"], "from": tr("densité (g/cm³)")})
    if material.get("price") is not None and material.get("package_size"):
        per_kg = round(float(material["price"]) / float(material["package_size"]) * 1000, 2)
        values["filament_cost"] = [per_kg]
        notes.append({"key": "filament_cost", "value": per_kg, "from": tr("prix de la bobine ÷ poids (prix au kg)")})
    if _HEX.match(str(material.get("color_hex") or "")):
        values["default_filament_colour"] = [material["color_hex"].upper()]
        notes.append({"key": "default_filament_colour", "value": material["color_hex"].upper(), "from": tr("couleur")})
    if temperatures:
        props = material.get("properties") or {}
        t = _num(props.get("print_temp_c"))
        if t:
            values["nozzle_temperature"] = values["nozzle_temperature_initial_layer"] = [t]
            notes.append({"key": "nozzle_temperature", "value": t, "from": tr("température d'impression (°C)")})
        b = _num(props.get("bed_temp_c"))
        if b is not None:
            for k in PLATE_TEMP_KEYS:
                values[k] = values[f"{k}_initial_layer"] = [b]
            notes.append({"key": "hot_plate_temp", "value": b, "from": tr("température du plateau (°C), tous les types de plateau")})
    return values, notes


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def has_temperatures(material: dict[str, Any]) -> bool:
    props = material.get("properties") or {}
    return _num(props.get("print_temp_c")) is not None or _num(props.get("bed_temp_c")) is not None


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def material_from_filament(values: dict[str, Any]) -> dict[str, Any]:
    """What a resolved OrcaSlicer filament preset says about the material itself (type, brand,
    colour, diameter, density, price per kg, temperatures), as PRINT OS material fields."""
    out: dict[str, Any] = {}
    props: dict[str, Any] = {}
    ftype = str(_first(values.get("filament_type")) or "").strip()
    if ftype:
        out["material_type"] = ftype
    vendor = str(_first(values.get("filament_vendor")) or "").strip()
    if vendor and vendor.lower() not in ("generic", "orcafilamentlibrary", "orca", ""):
        out["brand"] = vendor
    colour = str(_first(values.get("default_filament_colour")) or "")
    if _HEX.match(colour):
        out["color_hex"] = colour.upper()
    for key, field in (("filament_diameter", "diameter_mm"), ("filament_density", "density_g_cm3")):
        v = _num(_first(values.get(key)))
        if v and v > 0:
            out[field] = v
    cost = _num(_first(values.get("filament_cost")))
    if cost and cost > 0:
        out["price"], out["package_size"] = cost, 1000.0
    t = _num(_first(values.get("nozzle_temperature")))
    if t:
        props["print_temp_c"] = t
    b = _num(_first(values.get("hot_plate_temp")))
    if b is not None:
        props["bed_temp_c"] = b
    if props:
        out["properties"] = props
    return out


FILL_FIELDS = [("material_type", N_("type")), ("brand", N_("marque")), ("color_hex", N_("couleur")),
               ("diameter_mm", N_("diamètre (mm)")), ("density_g_cm3", N_("densité (g/cm³)")),
               ("print_temp_c", N_("température d'impression (°C)")), ("bed_temp_c", N_("température du plateau (°C)"))]


def material_sync(material: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Compare a PRINT OS material with the filament preset used to slice it.

    `fill`: fields EMPTY in the material record that the preset can provide (never a field that has
    a value: PRINT OS stays the reference for its own records). `differences`: what disagrees and is
    not sent to OrcaSlicer (the filament type), shown as a warning."""
    found = material_from_filament(values)
    props = material.get("properties") or {}
    flat = {**{k: v for k, v in found.items() if k != "properties"}, **(found.get("properties") or {})}
    fill = []
    for field, label in FILL_FIELDS:
        cur = props.get(field) if field in ("print_temp_c", "bed_temp_c") else material.get(field)
        if (cur is None or cur == "") and flat.get(field) not in (None, ""):
            fill.append({"field": field, "label": tr(label), "value": flat[field]})
    diffs = []
    mtype, ptype = str(material.get("material_type") or "").strip(), str(flat.get("material_type") or "").strip()
    if mtype and ptype and mtype.lower() != ptype.lower():
        diffs.append(tr("Le matériau « {0} » est du {1}, le profil filament est prévu pour du {2} : vérifiez le profil "
                        "(températures, vitesses).", material.get("name"), mtype, ptype))
    return {"fill": fill, "differences": diffs}


def fill_patch(material: dict[str, Any], fill: list[dict[str, Any]]) -> dict[str, Any]:
    """Material update that only fills empty fields (see material_sync)."""
    patch: dict[str, Any] = {}
    props = dict(material.get("properties") or {})
    for f in fill:
        if f["field"] in ("print_temp_c", "bed_temp_c"):
            if props.get(f["field"]) in (None, ""):
                props[f["field"]] = f["value"]
                patch["properties"] = props
        elif material.get(f["field"]) in (None, ""):
            patch[f["field"]] = f["value"]
    return patch


def printer_bed_check(printer: dict[str, Any], resolved: dict[str, Any]) -> list[str]:
    """Compare the build volume of the PRINT OS printer record with the engine's machine preset."""
    out = []
    try:
        pts = [tuple(float(c) for c in str(p).lower().split("x")) for p in resolved.get("printable_area") or []]
        w = max(p[0] for p in pts) - min(p[0] for p in pts)
        d = max(p[1] for p in pts) - min(p[1] for p in pts)
        h = float(resolved.get("printable_height") or 0)
    except (ValueError, IndexError, TypeError):
        return out
    for label, mine, theirs in ((tr("largeur"), printer.get("build_x"), w), (tr("profondeur"), printer.get("build_y"), d),
                                (tr("hauteur"), printer.get("build_z"), h)):
        if mine and theirs and abs(float(mine) - theirs) > 2:
            out.append(tr("Volume d'impression différent ({0}) : {1} mm dans la fiche de « {2} », {3} mm dans le "
                          "profil machine", label, round(float(mine), 1), printer.get("name"), round(theirs, 1)))
    return out


profiles = SlicingProfileManager("orca")
