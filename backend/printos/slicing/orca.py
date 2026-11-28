"""OrcaSlicer driven through its command-line interface (no window, no GUI).

Facts this adapter relies on, checked by running OrcaSlicer 2.5.2:
- system presets ship as binary caches `resources/profiles/<Vendor>.opc` (internal format, never
  parsed here); the CLI loads them from `<datadir>/system/`;
- a user preset is a JSON file in `<datadir>/user/default/<type>/` with "from": "User", a
  "version" and "inherits": "<system preset name>"; the CLI resolves the inheritance itself;
- a setting written in a preset of the wrong type is silently ignored, hence the key map
  `orca_keys.json` (option lists of OrcaSlicer 2.5.2) used to route and validate every value;
- progress is only written to the log (`--logfile`, level 4): the progress pipe and result.json
  exist on Linux only, so neither is needed here; errors come from the exit code;
- `--export-statistics` writes `plate_N.statistics.json` (time, filament, per feature, per layer);
- `--export-settings` writes every resolved setting; with `--debug 5` the log lists every system
  preset loaded ("commit_vendor_preset, got preset …"), which is how the catalog is read.
OrcaSlicer is a separate program (AGPL-3.0): PRINT OS only starts it and reads its files.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..core.config import get_settings
from ..core.db import get_setting
from ..core.i18n import N_, tr
from .base import (PRESET_TYPES, EnginePreset, EngineStatus, Progress, SlicerAdapter, SlicerCancelled,
                   SlicerError, SliceRequest, SliceResult, register)

log = logging.getLogger("printos.slicing.orca")

MIN_VERSION = (2, 5, 0)
TESTED_VERSIONS = ["2.5.2"]
INSTALL_URL = "https://github.com/SoftFever/OrcaSlicer/releases"
LIBRARY_VENDOR = "OrcaFilamentLibrary"           # every vendor's filaments inherit from it
PROBE_NAME = "__printos_probe__"
# bookkeeping fields of a preset file, written by PRINT OS itself
RESERVED_KEYS = {"name", "inherits", "from", "type", "version", "setting_id", "filament_id", "instantiation",
                 "is_custom_defined", "compatible_printers", "compatible_printers_condition", "compatible_prints",
                 "compatible_prints_condition", "print_settings_id", "filament_settings_id",
                 "printer_settings_id", "base_id", "updated_time", "user_id"}
# never passed to the engine: post_process runs programs on this computer after slicing,
# filename_format decides the output file names that PRINT OS reads back
BLOCKED_KEYS = {"post_process", "filename_format"}

_KEYS: dict[str, list[str]] = json.loads((Path(__file__).with_name("orca_keys.json")).read_text(encoding="utf-8"))
_KEY_TYPE = {k: t for t in PRESET_TYPES for k in _KEYS[t]}

# exit codes of the OrcaSlicer CLI (src/libslic3r/Utils.hpp), explained to the user
CLI_ERRORS: dict[int, str] = {
    -1: N_("Installation d'OrcaSlicer incomplète ou endommagée"),
    -2: N_("OrcaSlicer a refusé les paramètres de la ligne de commande"),
    -3: N_("Un fichier transmis à OrcaSlicer est introuvable"),
    -5: N_("Profil refusé par OrcaSlicer : profil parent introuvable ou fichier de profil invalide"),
    -6: N_("Modèle 3D illisible par OrcaSlicer"),
    -7: N_("Le profil machine n'est pas un profil FDM"),
    -14: N_("Mémoire insuffisante pour trancher ce modèle"),
    -17: N_("Le profil d'impression n'est pas compatible avec ce profil machine"),
    -19: N_("Les scripts de post-traitement ne sont pas pris en charge"),
    -21: N_("Placement automatique des pièces impossible"),
    -22: N_("Orientation automatique impossible"),
    -50: N_("Aucune pièce n'entre entièrement dans le volume d'impression (trop grande, ou à faire pivoter)"),
    -51: N_("Réglages refusés par OrcaSlicer (valeur hors limites ou incohérente)"),
    -52: N_("Une pièce dépasse du volume d'impression"),
    -58: N_("Tranchage trop long : limite de temps d'OrcaSlicer atteinte"),
    -59: N_("Modèle trop détaillé : trop de triangles"),
    -61: N_("Le filament choisi ne convient pas au type de plateau"),
    -62: N_("Filaments aux températures trop différentes sur un même plateau"),
    -63: N_("Collision entre pièces en impression pièce par pièce"),
}

_PROGRESS_RE = re.compile(r"default_status_callback: percent=(-?\d+), warning_step=(-?\d+), message=(.*?), message_type=")
_PRESET_RE = re.compile(r"commit_vendor_preset, got preset (.*?), filament_id (.*?), from (.*)$")
_PATH_RE = re.compile(r"[\\/]system[\\/]([^\\/]+)[\\/](machine|process|filament)[\\/](.*)$")
_VERSION_RE = re.compile(r"OrcaSlicer[- ](\d+\.\d+\.\d+)")
_LOG_VERSION_RE = re.compile(r"Current OrcaSlicer Version (\d+\.\d+\.\d+)")

# 20 mm cube (ASCII STL): the model handed to the CLI when only presets are wanted
_CUBE = ["solid printos"]
for _n, _tri in (((0, 0, -1), [(0, 0, 0), (20, 20, 0), (20, 0, 0)]), ((0, 0, -1), [(0, 0, 0), (0, 20, 0), (20, 20, 0)]),
                 ((0, 0, 1), [(0, 0, 20), (20, 0, 20), (20, 20, 20)]), ((0, 0, 1), [(0, 0, 20), (20, 20, 20), (0, 20, 20)]),
                 ((0, -1, 0), [(0, 0, 0), (20, 0, 0), (20, 0, 20)]), ((0, -1, 0), [(0, 0, 0), (20, 0, 20), (0, 0, 20)]),
                 ((0, 1, 0), [(0, 20, 0), (20, 20, 20), (20, 20, 0)]), ((0, 1, 0), [(0, 20, 0), (0, 20, 20), (20, 20, 20)]),
                 ((-1, 0, 0), [(0, 0, 0), (0, 0, 20), (0, 20, 20)]), ((-1, 0, 0), [(0, 0, 0), (0, 20, 20), (0, 20, 0)]),
                 ((1, 0, 0), [(20, 0, 0), (20, 20, 0), (20, 20, 20)]), ((1, 0, 0), [(20, 0, 0), (20, 20, 20), (20, 0, 20)])):
    _CUBE += [f"facet normal {_n[0]} {_n[1]} {_n[2]}", "outer loop", *[f"vertex {x} {y} {z}" for x, y, z in _tri],
              "endloop", "endfacet"]
_CUBE.append("endsolid printos")
CUBE_STL = "\n".join(_CUBE) + "\n"


def normalize_rc(rc: int | None) -> int | None:
    """Exit codes are negative in OrcaSlicer; POSIX shows them modulo 256, Windows as unsigned 32-bit."""
    if rc is None:
        return None
    if rc >= 2 ** 31:
        return rc - 2 ** 32
    if 128 <= rc <= 255:
        return rc - 256
    return rc


def version_tuple(v: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(v).split(".")[:3])
    except ValueError:
        return ()


def _num(v: float | int) -> str:
    if isinstance(v, int):
        return str(v)
    return ("%.6f" % v).rstrip("0").rstrip(".") or "0"


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return _num(v)
    if isinstance(v, str):
        return v
    raise SlicerError(tr("Valeur de réglage non prise en charge : {0}", repr(v)[:60]))


def _link_or_copy(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _settings() -> dict[str, Any]:
    return get_setting("slicing", {}) or {}


class OrcaSlicerAdapter(SlicerAdapter):
    id = "orca"
    name = "OrcaSlicer"
    technology = "fdm"
    model_formats = ("stl", "obj", "3mf", "step", "stp", "amf")
    output_formats = ("gcode", "3mf")

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._status: EngineStatus | None = None
        self._status_key: Any = None
        self._catalog: dict[str, Any] | None = None

    # ------------------------------------------------------------------ locating
    def _argv0(self, exe: str) -> list[str]:
        """Command starting the engine (the tests replace it with a simulator)."""
        return [exe]

    def candidates(self) -> list[tuple[str, str]]:
        s = _settings()
        if s.get("orca_path"):
            return [(s["orca_path"], "settings")]
        out: list[tuple[str, str]] = []
        if os.environ.get("PRINTOS_ORCA_PATH"):
            out.append((os.environ["PRINTOS_ORCA_PATH"], "environment"))
        if sys.platform == "win32":
            for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
                if os.environ.get(var):
                    out.append((str(Path(os.environ[var]) / "OrcaSlicer" / "orca-slicer.exe"), "default"))
            if os.environ.get("LOCALAPPDATA"):
                out.append((str(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OrcaSlicer" / "orca-slicer.exe"), "default"))
        elif sys.platform == "darwin":
            out.append(("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer", "default"))
            out.append((str(Path.home() / "Applications" / "OrcaSlicer.app" / "Contents" / "MacOS" / "OrcaSlicer"), "default"))
        # Linux: AppImage or distribution package in PATH, or the Flathub build (its launcher is in PATH
        # once extend_tool_path() added the Flatpak folders)
        for name in ("orca-slicer", "OrcaSlicer", "io.github.softfever.OrcaSlicer", "io.github.orcaslicer.OrcaSlicer"):
            found = shutil.which(name)
            if found:
                out.append((found, "default"))
        return out

    def find_profiles(self, exe: str) -> Path | None:
        custom = _settings().get("orca_profiles_dir")
        if custom:
            return Path(custom)
        p = Path(exe).resolve()
        for d in (p.parent / "resources" / "profiles", p.parent.parent / "Resources" / "profiles",
                  p.parent.parent / "share" / "OrcaSlicer" / "profiles", p.parent.parent / "resources" / "profiles"):
            if d.is_dir():
                return d
        return None

    def _read_version(self, exe: str) -> str | None:
        try:
            p = subprocess.run(self._argv0(exe) + ["--help"], capture_output=True, timeout=60,
                               stdin=subprocess.DEVNULL, **_popen_kwargs())
        except (OSError, subprocess.SubprocessError) as e:
            raise SlicerError(tr("OrcaSlicer ne démarre pas : {0}", e)) from e
        m = _VERSION_RE.search((p.stdout + p.stderr).decode("utf-8", "replace"))
        return m.group(1) if m else None

    def status(self, refresh: bool = False) -> EngineStatus:
        with self._lock:
            st = EngineStatus(id=self.id, name=self.name, technology=self.technology, tested_versions=TESTED_VERSIONS,
                              min_version=".".join(map(str, MIN_VERSION)), install_url=INSTALL_URL,
                              license=tr("AGPL-3.0 — programme séparé, non inclus dans PRINT OS"))
            exe, source = None, None
            for path, src in self.candidates():
                if Path(path).is_file():
                    exe, source = path, src
                    break
            if exe is None:
                st.problems.append(tr("OrcaSlicer introuvable. Installez-le (version {0} ou plus récente) ou indiquez "
                                      "le chemin de orca-slicer.exe dans Réglages › Trancheur.", st.min_version))
                if _settings().get("orca_path"):
                    st.problems.append(tr("Le chemin indiqué n'existe pas : {0}", _settings()["orca_path"]))
                self._status, self._status_key = st, None
                return st
            stat = Path(exe).stat()
            key = (exe, stat.st_mtime, stat.st_size, json.dumps(_settings(), sort_keys=True))
            if not refresh and self._status is not None and self._status_key == key:
                return self._status
            st.path, st.source = exe, source
            try:
                st.version = self._read_version(exe)
            except SlicerError as e:
                st.problems.append(str(e))
            if st.version is None and not st.problems:
                st.version = self._version_from_log(exe)
            st.available = st.version is not None
            if st.version is None and not st.problems:
                st.problems.append(tr("Version d'OrcaSlicer illisible : ce fichier est-il bien orca-slicer ?"))
            elif st.version is not None:
                if version_tuple(st.version) < MIN_VERSION:
                    st.problems.append(tr("OrcaSlicer {0} est trop ancien : PRINT OS demande la version {1} ou plus récente "
                                          "(résolution des profils et statistiques en ligne de commande).",
                                          st.version, st.min_version))
                elif st.version not in TESTED_VERSIONS:
                    st.warnings.append(tr("OrcaSlicer {0} n'a pas été testé avec PRINT OS (versions testées : {1}).",
                                          st.version, ", ".join(TESTED_VERSIONS)))
            prof = self.find_profiles(exe)
            if prof is None or not any(prof.glob("*.opc")):
                st.problems.append(tr("Profils système d'OrcaSlicer introuvables (dossier resources/profiles avec des "
                                      "fichiers .opc). Indiquez le dossier dans Réglages › Trancheur."))
            else:
                st.profiles_dir = str(prof)
            st.compatible = st.available and not st.problems
            self._status, self._status_key = st, key
            if refresh:
                self._catalog = None
            return st

    def _require(self) -> EngineStatus:
        st = self.status()
        if not st.compatible:
            raise SlicerError(st.problems[0] if st.problems else tr("OrcaSlicer n'est pas utilisable"))
        return st

    def _version_from_log(self, exe: str) -> str | None:
        """Windows builds have no console: when --help prints nothing, the version is read from the log."""
        work = self._tmp_dir()
        try:
            (work / "cube.stl").write_text(CUBE_STL, encoding="ascii")
            self._run(exe, ["--datadir", str(work / "data"), "--logfile", str(work / "orca.log"), "--debug", "3",
                            "--info", str(work / "cube.stl")], work, 120)
            text = (work / "orca.log").read_text("utf-8", "replace") if (work / "orca.log").exists() else ""
            m = _LOG_VERSION_RE.search(text)
            return m.group(1) if m else None
        except SlicerError:
            return None
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # ------------------------------------------------------------------ running
    def _tmp_dir(self) -> Path:
        d = get_settings().slicing_dir / "tmp" / uuid.uuid4().hex[:12]
        d.mkdir(parents=True)
        return d

    def _run(self, exe: str, args: list[str], work: Path, timeout_s: int,
             cancelled: Callable[[], bool] | None = None, tick: Callable[[], None] | None = None) -> int | None:
        """Start the engine with an argument list (never a shell), wait, stop it on cancel / timeout."""
        _windows_no_error_dialogs()
        with open(work / "stdout.txt", "wb") as out, open(work / "stderr.txt", "wb") as err:
            try:
                proc = subprocess.Popen(self._argv0(exe) + args, cwd=work, stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=err, **_popen_kwargs(), **_group_kwargs())
            except OSError as e:
                raise SlicerError(tr("OrcaSlicer ne démarre pas : {0}", e)) from e
            t0 = time.time()
            try:
                while proc.poll() is None:
                    if cancelled is not None and cancelled():
                        raise SlicerCancelled(tr("Tranchage annulé"))
                    if time.time() - t0 > timeout_s:
                        raise SlicerError(tr("OrcaSlicer n'a pas fini en {0} min : tranchage arrêté", max(1, timeout_s // 60)))
                    if tick is not None:
                        tick()
                    time.sleep(0.2)
            finally:
                if proc.poll() is None:
                    _kill_tree(proc)
                    try:
                        proc.wait(15)
                    except subprocess.TimeoutExpired:
                        log.warning("OrcaSlicer (pid %s) did not stop", proc.pid)
            if tick is not None:
                tick()
        return normalize_rc(proc.returncode)

    def _check_path(self, p: Path) -> str:
        s = str(p)
        if ";" in s:   # --load-settings / --load-filaments take ";"-separated lists
            raise SlicerError(tr("Le chemin du dossier de données contient « ; », que la ligne de commande "
                                 "d'OrcaSlicer ne sait pas lire : {0}", s))
        return s

    # ------------------------------------------------------------------ system presets
    def _system_mirror(self, st: EngineStatus) -> Path:
        """Copy of the engine's .opc caches inside the PRINT OS data folder, one per engine version,
        so that every run can hard-link them (same disk) instead of copying 15 MB."""
        src = Path(st.profiles_dir or "")
        files = sorted(src.glob("*.opc"))
        sig = hashlib.sha256(json.dumps([st.version, str(src)] + [(f.name, f.stat().st_size, int(f.stat().st_mtime))
                                                                   for f in files]).encode()).hexdigest()[:12]
        base = get_settings().slicing_dir / "orca"
        mirror = base / f"system-{sig}"
        if not (mirror / ".complete").exists():
            tmp = base / f".system-{uuid.uuid4().hex[:8]}"
            tmp.mkdir(parents=True)
            for f in files:
                shutil.copy2(f, tmp / f.name)
            (tmp / ".complete").write_text(st.version or "", encoding="utf-8")
            if mirror.exists():
                shutil.rmtree(mirror, ignore_errors=True)
            tmp.rename(mirror)
            for old in base.glob("system-*"):      # earlier engine versions
                if old != mirror:
                    shutil.rmtree(old, ignore_errors=True)
        return mirror

    def _datadir(self, st: EngineStatus, work: Path, vendors: set[str] | None) -> Path:
        mirror = self._system_mirror(st)
        d = work / "orca-data"
        (d / "system").mkdir(parents=True)
        for f in mirror.glob("*.opc"):
            if vendors is None or f.stem in vendors or f.stem == LIBRARY_VENDOR:
                _link_or_copy(f, d / "system" / f.name)
        return d

    def catalog(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            st = self._require()
            mirror = self._system_mirror(st)
            # "catalog2": presets carry their sub-folder ("group"); older caches are rebuilt once
            cache = mirror.parent / f"catalog2-{mirror.name.split('-', 1)[1]}.json"
            if not refresh and self._catalog is not None and self._catalog.get("cache") == str(cache):
                return self._catalog
            if not refresh and cache.exists():
                try:
                    self._catalog = json.loads(cache.read_text(encoding="utf-8"))
                    return self._catalog
                except (OSError, ValueError):
                    pass
            work = self._tmp_dir()
            try:
                d = self._datadir(st, work, None)
                probe = d / "user" / "default" / "machine" / "printos-probe.json"
                probe.parent.mkdir(parents=True)
                probe.write_text(json.dumps({"type": "machine", "from": "User", "name": "printos-probe",
                                             "inherits": PROBE_NAME, "version": st.version}), encoding="utf-8")
                (work / "cube.stl").write_text(CUBE_STL, encoding="ascii")
                # fails on purpose (unknown parent) once every system preset has been loaded and logged
                self._run(st.path or "", ["--datadir", self._check_path(d), "--logfile", str(work / "orca.log"),
                                          "--debug", "5", "--load-settings", str(probe),
                                          "--export-settings", str(work / "settings.json"), str(work / "cube.stl")],
                          work, 300)
                text = (work / "orca.log").read_text("utf-8", "replace") if (work / "orca.log").exists() else ""
            finally:
                shutil.rmtree(work, ignore_errors=True)
            presets = parse_catalog_log(text)
            if not presets:
                raise SlicerError(tr("OrcaSlicer n'a listé aucun profil système : version non prise en charge ou "
                                     "installation incomplète"))
            cat: dict[str, Any] = {"engine": self.id, "version": st.version, "cache": str(cache),
                                   "built_at": time.time(), "presets": presets,
                                   "vendors": sorted({p["vendor"] for p in presets})}
            cat["keytypes"] = self._keytypes(st, presets)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(cat), encoding="utf-8")
            tmp.replace(cache)
            self._catalog = cat
            return cat

    def _keytypes(self, st: EngineStatus, presets: list[dict[str, Any]]) -> dict[str, bool]:
        """Which settings are lists (one value per extruder / filament): read from one resolved dump."""
        first = {t: next((p["name"] for p in presets if p["type"] == t), None) for t in PRESET_TYPES}
        if not all(first.values()):
            return {}
        work = self._tmp_dir()
        try:
            values = self._resolve(st, {t: EnginePreset(t, f"probe {t}", first[t]) for t in PRESET_TYPES},
                                   {p["name"]: p["vendor"] for p in presets}, work)
        except SlicerError as e:
            log.warning("setting types unavailable: %s", e)
            return {}
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {k: isinstance(v, list) for k, v in values.items()}

    def vendor_of(self, name: str | None) -> str | None:
        if not name:
            return None
        cat = self.catalog()
        return next((p["vendor"] for p in cat["presets"] if p["name"] == name), None)

    # ------------------------------------------------------------------ settings
    def setting_type(self, key: str) -> str | None:
        return _KEY_TYPE.get(key)

    def setting_keys(self, preset_type: str) -> list[str]:
        return list(_KEYS.get(preset_type, []))

    def blocked_keys(self) -> set[str]:
        return set(BLOCKED_KEYS)

    def reserved_keys(self) -> set[str]:
        return set(RESERVED_KEYS)

    def encode(self, values: dict[str, Any], keytypes: dict[str, bool]) -> dict[str, Any]:
        """PRINT OS values -> preset file values (strings; lists for per-extruder settings)."""
        out: dict[str, Any] = {}
        for k, v in values.items():
            is_list = keytypes.get(k)
            if isinstance(v, list):
                vals = [_scalar(x) for x in v]
                if is_list is False:
                    if len(vals) != 1:
                        raise SlicerError(tr("Le réglage « {0} » attend une seule valeur", k))
                    out[k] = vals[0]
                else:
                    out[k] = vals
            else:
                out[k] = [_scalar(v)] if is_list else _scalar(v)
        return out

    def _write_preset(self, d: Path, p: EnginePreset, version: str | None, keytypes: dict[str, bool]) -> Path:
        values = {k: v for k, v in p.values.items() if k not in RESERVED_KEYS and k not in BLOCKED_KEYS}
        wrong = [k for k in values if _KEY_TYPE.get(k) not in (None, p.type)]
        if wrong:
            raise SlicerError(tr("Réglages placés dans le mauvais profil ({0}) : {1}", p.type, ", ".join(wrong[:5])))
        data: dict[str, Any] = {"type": p.type, "from": "User", "name": f"{p.name} [PRINT OS {p.type}]",
                                "version": version or "", **self.encode(values, keytypes)}
        if p.inherits:
            data["inherits"] = p.inherits
        if p.type == "process":
            data["post_process"] = []
        f = d / "user" / "default" / p.type / f"printos-{p.type}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return f

    def _vendors(self, presets: dict[str, EnginePreset], vendor_of: dict[str, str]) -> set[str]:
        out = set()
        for p in presets.values():
            if p.inherits:
                v = vendor_of.get(p.inherits)
                if v is None:
                    raise SlicerError(tr("Profil système « {0} » introuvable dans cette version d'OrcaSlicer", p.inherits))
                out.add(v)
        return out

    def _resolve(self, st: EngineStatus, presets: dict[str, EnginePreset], vendor_of: dict[str, str], work: Path,
                 keytypes: dict[str, bool] | None = None) -> dict[str, Any]:
        d = self._datadir(st, work, self._vendors(presets, vendor_of))
        files = {t: self._write_preset(d, presets[t], st.version, keytypes or {}) for t in PRESET_TYPES}
        (work / "cube.stl").write_text(CUBE_STL, encoding="ascii")
        out = work / "settings.json"
        rc = self._run(st.path or "", ["--datadir", self._check_path(d), "--logfile", str(work / "orca.log"),
                                       "--debug", "2", "--load-settings", f"{files['machine']};{files['process']}",
                                       "--load-filaments", str(files["filament"]), "--export-settings", str(out),
                                       str(work / "cube.stl")], work, 300)
        if rc != 0 or not out.exists():
            raise self._error(rc, work)
        return json.loads(out.read_text(encoding="utf-8"))

    def resolve(self, machine: EnginePreset, process: EnginePreset, filament: EnginePreset,
                work_dir: Path) -> dict[str, Any]:
        st = self._require()
        cat = self.catalog()
        vendor_of = {p["name"]: p["vendor"] for p in cat["presets"]}
        return self._resolve(st, {"machine": machine, "process": process, "filament": filament}, vendor_of, work_dir,
                             cat.get("keytypes"))

    # ------------------------------------------------------------------ slicing
    def slice(self, req: SliceRequest, progress: Progress, cancelled: Callable[[], bool]) -> SliceResult:
        st = self._require()
        cat = self.catalog()
        vendor_of = {p["name"]: p["vendor"] for p in cat["presets"]}
        presets = {"machine": req.machine, "process": req.process, "filament": req.filament}
        work = req.work_dir
        out = work / "out"
        out.mkdir(parents=True, exist_ok=True)
        d = self._datadir(st, work, self._vendors(presets, vendor_of))
        files = {t: self._write_preset(d, presets[t], st.version, cat.get("keytypes") or {}) for t in PRESET_TYPES}
        args = ["--datadir", self._check_path(d), "--logfile", str(work / "orca.log"), "--debug", "4",
                "--load-settings", f"{files['machine']};{files['process']}", "--load-filaments", str(files["filament"]),
                "--slice", "0", "--export-statistics", "--outputdir", str(out), "--arrange", "1"]
        if req.orient:
            args += ["--orient", "1"]
        if req.allow_rotations:
            args += ["--allow-rotations"]
        if req.export_3mf:
            args += ["--export-3mf", "project.3mf"]
        if any(m.copies > 1 for m in req.models):
            args += ["--clone-objects", ",".join(str(max(1, int(m.copies))) for m in req.models)]
        args += [str(m.path) for m in req.models]

        reader = _LogReader(work / "orca.log")
        warnings: list[str] = []

        def tick() -> None:
            for pct, warn, msg in reader.read():
                if warn != -1:
                    if msg and msg not in warnings:
                        warnings.append(msg)
                elif pct >= 0:
                    progress(0.05 + 0.9 * min(100, pct) / 100, msg)

        progress(0.02, tr("Démarrage d'OrcaSlicer…"))
        rc = self._run(st.path or "", args, work, req.timeout_s, cancelled, tick)
        if rc != 0:
            raise self._error(rc, work)
        plates = []
        for g in sorted(out.glob("plate_*.gcode"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)):
            idx = int(re.sub(r"\D", "", g.stem) or 0)
            stat_file = out / f"plate_{idx}.statistics.json"
            summary = _plate_summary(stat_file if stat_file.exists() else None, g)
            plates.append({"index": idx, "gcode": g.name, "statistics": stat_file.name if stat_file.exists() else None,
                           "size": g.stat().st_size, "summary": summary})
        if not plates:
            raise SlicerError(tr("OrcaSlicer n'a produit aucun G-code"), details=self._tail(work))
        summary = _total(plates)
        project = "project.3mf" if (out / "project.3mf").exists() else None
        return SliceResult(plates=plates, project_3mf=project, summary=summary, warnings=warnings,
                           log_tail=self._tail(work))

    def _tail(self, work: Path) -> str:
        parts = []
        for name in ("stderr.txt", "stdout.txt"):
            f = work / name
            if f.exists():
                parts.append(f.read_text("utf-8", "replace")[-3000:])
        return "\n".join(p for p in parts if p.strip())[-4000:]

    def _error(self, rc: int | None, work: Path) -> SlicerError:
        engine_text = ""
        rj = work / "out" / "result.json"         # Linux builds only
        if rj.exists():
            try:
                engine_text = json.loads(rj.read_text("utf-8", "replace")).get("error_string") or ""
            except ValueError:
                pass
        tail = self._tail(work)
        if not engine_text:
            lines = [ln.strip() for ln in tail.splitlines() if ln.strip() and "run found error" not in ln]
            engine_text = lines[-1] if lines else ""
        base = CLI_ERRORS.get(rc or 0)
        msg = tr(base) if base else tr("OrcaSlicer a échoué (code {0})", rc)
        return SlicerError(msg, code=rc, details=engine_text or None)


class _LogReader:
    """Reads the progress lines OrcaSlicer appends to its log while it runs."""

    def __init__(self, path: Path) -> None:
        self.path, self.pos, self.buf = path, 0, b""

    def read(self) -> list[tuple[int, int, str]]:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return []
        self.pos += len(chunk)
        data = self.buf + chunk
        lines = data.split(b"\n")
        self.buf = lines.pop()
        out = []
        for raw in lines:
            if b"default_status_callback" not in raw:
                continue
            m = _PROGRESS_RE.search(raw.decode("utf-8", "replace"))
            if m:
                out.append((int(m.group(1)), int(m.group(2)), m.group(3).strip()))
        return out


def parse_catalog_log(text: str) -> list[dict[str, Any]]:
    seen, out = set(), []
    for line in text.splitlines():
        if "commit_vendor_preset" not in line:
            continue
        m = _PRESET_RE.search(line)
        if not m:
            continue
        name, path = m.group(1).strip(), m.group(3).strip()
        pm = _PATH_RE.search(path)
        if not pm or (pm.group(2), name) in seen:
            continue
        seen.add((pm.group(2), name))
        p = {"type": pm.group(2), "name": name, "vendor": pm.group(1)}
        # sub-folder of the vendor's presets (e.g. Elegoo "EN4SERIES"): the machines and processes of one
        # printer series; the only link between them the log gives (names differ: "Neptune 4" / "N4")
        sub = re.split(r"[\\/]", pm.group(3))[:-1]
        if sub:
            p["group"] = "/".join(sub)
        out.append(p)
    out.sort(key=lambda p: (p["type"], p["vendor"], p["name"].lower()))
    return out


def _plate_summary(stat_file: Path | None, gcode: Path) -> dict[str, Any]:
    if stat_file is not None:
        try:
            s = json.loads(stat_file.read_text(encoding="utf-8")).get("summary") or {}
            fil = s.get("filaments") or []
            return {"time_s": s.get("time"), "prepare_time_s": s.get("prepare_time"), "layers": s.get("layer_count"),
                    "weight_g": s.get("weight"), "volume_mm3": s.get("volume"), "cost": s.get("filament_cost"),
                    "length_mm": sum(f.get("length") or 0 for f in fil) or None,
                    "features": {k: {"time_s": v.get("time"), "weight_g": v.get("weight")}
                                 for k, v in (s.get("features") or {}).items()},
                    "source": "statistics"}
        except (OSError, ValueError, AttributeError):
            pass
    # older builds without statistics: the comments OrcaSlicer writes in the G-code
    from ..modules.planner import gcode_estimate_text
    with open(gcode, "rb") as f:
        head = f.read(65536)
        f.seek(max(0, gcode.stat().st_size - 65536))
        tail = f.read()
    text = (head + b"\n" + tail).decode("utf-8", "replace")
    weight = re.search(r"; total filament used \[g\] = ([\d.]+)", text)
    return {"time_s": gcode_estimate_text(text), "weight_g": float(weight.group(1)) if weight else None,
            "layers": None, "source": "gcode"}


def _total(plates: list[dict[str, Any]]) -> dict[str, Any]:
    def total(key: str) -> float | None:
        vals = [p["summary"].get(key) for p in plates]
        return None if any(v is None for v in vals) else sum(vals)
    return {"plates": len(plates), "time_s": total("time_s"), "weight_g": total("weight_g"),
            "length_mm": total("length_mm"), "cost": total("cost"),
            "layers": max((p["summary"].get("layers") or 0 for p in plates), default=None) or None}


def _popen_kwargs() -> dict[str, Any]:
    from ..camera.ffmpeg import popen_kwargs
    return popen_kwargs()


def _group_kwargs() -> dict[str, Any]:
    """POSIX: the engine gets its own process group, so a launcher (AppImage, wrapper script) and the
    slicer it starts are stopped together."""
    return {} if sys.platform == "win32" else {"start_new_session": True}


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop the engine and the processes it started (cancel, time limit)."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, **_popen_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
    if proc.poll() is None:
        proc.kill()


def _windows_no_error_dialogs() -> None:
    from ..simulation.fea import _windows_no_error_dialogs as f
    f()


orca = register(OrcaSlicerAdapter())
