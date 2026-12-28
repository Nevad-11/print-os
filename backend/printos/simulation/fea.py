"""Linear static finite-element analysis with gmsh (meshing) + CalculiX (solver).

Both are external tools:
  * gmsh  — Python package `gmsh` (bundled with the backend when installed)
  * ccx   — CalculiX solver binary; on Windows install it separately
            (e.g. from calculix.de / PrePoMax) and set its path in Settings.

Load case: one side of the bounding box is clamped, a force vector is
distributed over the nodes of another side. Elements are quadratic tetrahedra
(C3D10). Results are indicative: isotropic linear elasticity, small strains,
no print anisotropy (FDM layers) or post-cure effects (resin). The assistant
interprets results with those limitations in mind.

Speed and reliability (measured, see docs/simulation.md):
  * mesh size from the part's volume and wall thickness, three accuracy levels;
  * gmsh HXT 3D algorithm on one thread (reproducible meshes; Delaunay as a fallback);
  * CalculiX: direct solver up to 100k nodes, preconditioned conjugate gradient
    ("ITERATIVE CHOLESKY", every core, 7x less memory) above it or when memory is short; the
    other solver when one fails. The direct solver runs on one thread: multithreaded it
    returns different, sometimes wrong, results from one run to the next;
  * the volume mesh is cached per surface + size; a solved case is reused when only the
    force magnitude or Young's modulus changed (linear elasticity: exact scaling).
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import math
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
from typing import Any, Callable, Literal

import numpy as np
from pydantic import BaseModel, Field

from ..core.config import get_settings
from ..core.db import get_setting
from ..core.i18n import N_, tr

_GMSH_LOCK = threading.Lock()  # gmsh is a global singleton

SIDES = ("x-", "x+", "y-", "y+", "z-", "z+")

# Accuracy levels: target number of quadratic elements across the estimated wall thickness, and a
# cap on the element count (the size grows when the cap would be exceeded). Chosen from the
# benchmark in docs/simulation.md (displacement within ~1 % of the "precise" level for "balanced").
QUALITY: dict[str, dict[str, float]] = {
    "fast": {"across": 1.25, "max_elements": 30_000},
    "balanced": {"across": 2.0, "max_elements": 120_000},
    "precise": {"across": 3.5, "max_elements": 380_000},
}
MAX_ELEMENTS = 400_000
# Direct solver (SPOOLES, multithreaded) up to this size: faster than the iterative one on the
# benchmark parts (bending converges slowly), but its memory grows fast (1.3 GB at 54k nodes,
# 7.8 GB at 215k). Above it, or when its estimated memory does not fit, the iterative solver
# (2× faster and 7× less memory at 215k nodes).
ITERATIVE_MIN_NODES = 100_000
MESH_VERSION = 3              # bump when the meshing options change (invalidates the cache)
_CACHE_KEEP = 12              # meshes and solutions kept in the cache


class SimParams(BaseModel):
    youngs_modulus_mpa: float = Field(gt=0, description="Module d'Young E (MPa)")
    poisson_ratio: float = Field(gt=-1, lt=0.5)
    strength_mpa: float | None = Field(default=None, gt=0, description="Résistance (traction/limite) pour le facteur de sécurité")
    fixed_side: str = "z-"
    load_side: str = "z+"
    force_n: list[float] = Field(default_factory=lambda: [0.0, 0.0, -100.0], min_length=3, max_length=3)
    side_tolerance_pct: float = Field(default=1.0, gt=0, le=20, description="épaisseur de la zone de sélection, % de la dimension")
    mesh_size_mm: float | None = Field(default=None, gt=0, description="vide = choisie d'après la géométrie et la précision")
    quality: Literal["fast", "balanced", "precise"] = "balanced"
    solver: Literal["auto", "iterative", "direct"] = "auto"
    element_order: int = Field(default=2, ge=1, le=2)
    material_label: str | None = None


def ccx_path() -> str | None:
    custom = get_setting("simulation", {}).get("ccx_path")
    if custom and Path(custom).exists():
        return custom
    for name in ("ccx", "ccx.exe", "ccx_static", "ccx_2.21", "ccx_2.22"):
        p = shutil.which(name)
        if p:
            return p
    # other versioned names (Homebrew, distribution packages): ccx_2.23, ccx-2.22…
    for d in os.environ.get("PATH", "").split(os.pathsep):
        try:
            names = sorted(os.listdir(d), reverse=True)
        except OSError:
            continue
        for n in names:
            f = os.path.join(d, n)
            if re.fullmatch(r"ccx[_-]?\d+(\.\d+)*", n) and os.access(f, os.X_OK) and os.path.isfile(f):
                return f
    return None


def tools_status() -> dict[str, Any]:
    gm: dict[str, Any] = {"available": False}
    try:
        import gmsh  # noqa: F401
        gm = {"available": True, "version": getattr(gmsh, "__version__", "?")}
    except Exception as e:  # noqa: BLE001
        gm = {"available": False, "error": str(e)}
    cx = ccx_path()
    return {"gmsh": gm, "ccx": {"available": bool(cx), "path": cx},
            "ready": gm["available"] and bool(cx), "threads": _threads(),
            "quality_levels": list(QUALITY),
            "help": _ccx_help()}


def _ccx_help() -> str:
    if sys.platform == "darwin":
        return tr("CalculiX (ccx) s'installe séparément, par exemple avec Homebrew (brew install calculix-ccx) ; "
                  "sinon indiquez son chemin dans Paramètres › Simulation.")
    if sys.platform.startswith("linux"):
        return tr("CalculiX (ccx) s'installe séparément, avec le paquet calculix-ccx de votre distribution ; "
                  "sinon indiquez son chemin dans Paramètres › Simulation.")
    return tr("CalculiX (ccx) doit être installé séparément sous Windows puis son chemin renseigné "
              "dans Paramètres › Simulation.")


def _threads() -> int:
    return max(1, min(os.cpu_count() or 1, 16))


# ------------------------------------------------------------------ mesh size
def auto_mesh_size(volume: float, area: float, extent: float, quality: str) -> dict[str, Any]:
    """Element size from the geometry instead of a fixed fraction of the bounding box.

    2·V/A estimates the wall thickness (exact for a plate, half the side for a square bar: it errs
    on the thin side). The size gives `across` quadratic elements over that thickness, unless the
    element count would pass the level's cap (≈ V / (0.118·h³) for regular tetrahedra)."""
    q = QUALITY.get(quality, QUALITY["balanced"])
    thickness = 2 * volume / area if area > 0 and volume > 0 else extent / 10
    h_wall = thickness / q["across"]
    h_cap = (volume / (0.118 * q["max_elements"])) ** (1 / 3) if volume > 0 else 0.0
    size = max(h_wall, h_cap)
    size = min(size, extent / 6) if extent > 0 else size     # never coarser than 6 elements over the part
    return {"size": float(size), "thickness_est_mm": round(float(thickness), 3), "limited_by":
            "elements" if h_cap > h_wall else "thickness",
            "estimated_elements": int(volume / (0.118 * size ** 3)) if size > 0 else 0}


# ------------------------------------------------------------------ cache
def _cache_dir() -> Path:
    d = get_settings().simulation_dir / "_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prune(prefix: str) -> None:
    try:
        files = sorted(_cache_dir().glob(f"{prefix}-*.npz"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[_CACHE_KEEP:]:
            f.unlink(missing_ok=True)
    except OSError:
        pass


def _load_npz(path: Path) -> dict[str, np.ndarray] | None:
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=False) as z:
            out = {k: z[k] for k in z.files}
        os.utime(path)   # recently used: kept by _prune
        return out
    except (OSError, ValueError, KeyError):
        path.unlink(missing_ok=True)   # damaged cache entry: computed again
        return None


def _save_npz(path: Path, **arrays: np.ndarray) -> None:
    tmp = path.with_name(path.stem + f".{uuid.uuid4().hex[:6]}.tmp.npz")
    try:
        np.savez(tmp, **arrays)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def _key(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


# ------------------------------------------------------------------ meshing
def _initialize(gmsh: Any) -> None:
    """gmsh changes how the whole process answers signals: a connection closed by the other side would then end PRINT OS,
    and a request to stop would no longer let it finish cleanly. What was set before is put back. (signal.signal only
    works in the main thread; Windows has none of these signals.)"""
    if os.name != "posix":
        gmsh.initialize(interruptible=False)
        return
    get, put = ctypes.pythonapi.PyOS_getsig, ctypes.pythonapi.PyOS_setsig
    get.argtypes, get.restype = [ctypes.c_int], ctypes.c_void_p
    put.argtypes, put.restype = [ctypes.c_int, ctypes.c_void_p], ctypes.c_void_p
    before = {int(s): get(s) for s in (signal.SIGPIPE, signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        gmsh.initialize(interruptible=False)
    finally:
        for s, handler in before.items():
            if get(s) != handler:
                put(s, handler)


def _tet_mesh(stl_path: Path, mesh_size: float, order: int, algo: int = 10, angle: float | None = 40
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tetrahedral mesh of a closed surface. algo 10 = HXT, 1 = Delaunay.

    angle: the STL is cut into patches at edges sharper than this angle and each patch is rebuilt
    as a parametrized surface, then meshed again at the requested size. None: the STL triangles are
    kept as the skin of the part and only the inside is meshed (fallback when no patch layout can be
    parametrized; refused if it gives a degenerate element)."""
    import gmsh
    with _GMSH_LOCK:
        _initialize(gmsh)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            # one thread: HXT gives the same mesh on every run (on several threads each run differs,
            # so results would change slightly from one run to the next) and is still ~3x faster
            # than Delaunay; four threads only saved 0.4 s on 137k elements
            gmsh.option.setNumber("General.NumThreads", 1)
            gmsh.model.add("part")
            gmsh.merge(str(stl_path))
            if angle is not None:
                gmsh.model.mesh.classifySurfaces(angle * math.pi / 180, True, True, math.pi)
                gmsh.model.mesh.createGeometry()
            surfaces = gmsh.model.getEntities(2)
            sl = gmsh.model.geo.addSurfaceLoop([s[1] for s in surfaces])
            gmsh.model.geo.addVolume([sl])
            gmsh.model.geo.synchronize()
            gmsh.option.setNumber("Mesh.MeshSizeMax", mesh_size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", mesh_size / 4)
            gmsh.option.setNumber("Mesh.Algorithm3D", algo)
            gmsh.model.mesh.generate(3)
            if angle is None:
                _, ltags, _ = gmsh.model.mesh.getElements(3)
                q = np.asarray(gmsh.model.mesh.getElementQualities(ltags[0], "minSICN")) if len(ltags) else np.empty(0)
                if not len(q) or q.min() <= 0:
                    raise RuntimeError(tr("gmsh n'a généré aucun tétraèdre (maillage de surface non fermé ?)"))
            if order == 2:
                # straight-sided quadratic elements: mid-edge nodes on the chord, not on the curved
                # reconstructed surface (which can fold elements on round parts: negative jacobians)
                gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
                gmsh.model.mesh.setOrder(2)
            node_tags, coords, _ = gmsh.model.mesh.getNodes()
            nodes = np.asarray(coords, dtype=np.float64).reshape(-1, 3)
            tag_to_idx = np.zeros(int(node_tags.max()) + 1, dtype=np.int64)
            tag_to_idx[node_tags.astype(np.int64)] = np.arange(len(node_tags))
            etype = 11 if order == 2 else 4
            npe = 10 if order == 2 else 4
            tets = None
            types, _, conns = gmsh.model.mesh.getElements(3)
            for t, conn in zip(types, conns):
                if t == etype:
                    tets = tag_to_idx[np.asarray(conn, dtype=np.int64)].reshape(-1, npe)
            if tets is None or not len(tets):
                raise RuntimeError(tr("gmsh n'a généré aucun tétraèdre (maillage de surface non fermé ?)"))
            stypes, _, sconns = gmsh.model.mesh.getElements(2)
            tris = np.empty((0, 3), np.int64)
            for t, conn in zip(stypes, sconns):
                if t in (2, 9):  # 3-node or 6-node triangles (corners first, then mid-edge nodes)
                    n = 3 if t == 2 else 6
                    tris = tag_to_idx[np.asarray(conn, dtype=np.int64)].reshape(-1, n)
            return nodes, tets, tris
        finally:
            gmsh.finalize()


# (angle at which the STL is cut into patches, 3D algorithm). HXT first: several times faster with
# the same element quality on the reference parts. "Wrong topology of boundary mesh for
# parametrization" means a patch could not be flattened (a large smooth region shaped like a ring,
# for example): other angles give another patch layout. Last, the STL skin is kept as is.
MESH_ATTEMPTS: list[tuple[float | None, int]] = [(40, 10), (40, 1), (20, 1), (60, 1), (None, 1)]


def _mesh(stl: Path, size: float, order: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    """Tries the attempts in turn; returns the first mesh and how it was made."""
    errors: list[str] = []
    for angle, algo in MESH_ATTEMPTS:
        try:
            nodes, tets, tris = _tet_mesh(stl, size, order, algo=algo, angle=angle)
            how = ("hxt" if algo == 10 else "delaunay") + ("" if angle == 40 else f", {int(angle)}°" if angle else ", STL skin")
            return nodes, tets, tris, how
        except Exception as e:  # noqa: BLE001 - the next attempt may work; all messages are kept
            errors.append(str(e))
    msg = " | ".join(dict.fromkeys(e.strip().splitlines()[0][:160] for e in errors if e.strip()))
    if any(k in m for m in errors for k in ("intersect", "PLC", "aucun tétraèdre")) or any("self" in m.lower() for m in errors):
        raise RuntimeError(tr("Maillage impossible : la surface est ouverte ou se croise elle-même. Utilisez « Réparer » sur le modèle, puis simulez le modèle réparé. (gmsh : {0})", msg[:300]))
    raise RuntimeError(tr("Maillage impossible : gmsh n'arrive pas à reconstruire la surface de ce modèle (souvent une "
                          "surface très lisse ou très détaillée). Essayez « Réparer » sur le modèle, une autre taille de "
                          "maille, ou un export STL moins dense. (gmsh : {0})", msg[:300]))


def _side_nodes(nodes: np.ndarray, side: str, tol_pct: float) -> np.ndarray:
    axis = "xyz".index(side[0])
    lo, hi = nodes[:, axis].min(), nodes[:, axis].max()
    tol = (hi - lo) * tol_pct / 100
    if side[1] == "-":
        return np.flatnonzero(nodes[:, axis] <= lo + tol)
    return np.flatnonzero(nodes[:, axis] >= hi - tol)


def consistent_loads(nodes: np.ndarray, surf: np.ndarray, loaded: np.ndarray,
                     force: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """Uniform traction over the loaded surface -> consistent nodal forces.

    Linear triangle: A/3 per corner. Quadratic (6-node) triangle: 0 on corners,
    A/3 on each mid-edge node. Falls back to equal nodal shares when no surface
    triangle lies entirely in the loaded zone.
    """
    mask = np.zeros(len(nodes), dtype=bool)
    mask[loaded] = True
    sel = surf[mask[surf[:, :3]].all(axis=1)] if len(surf) else surf
    if not len(sel):
        return loaded, np.tile(force / len(loaded), (len(loaded), 1)), 0.0
    c = nodes[sel[:, :3]]
    area = 0.5 * np.linalg.norm(np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]), axis=1)
    total = float(area.sum())
    weights = np.zeros(len(nodes))
    if sel.shape[1] == 6:
        for k in (3, 4, 5):
            np.add.at(weights, sel[:, k], area / 3)
    else:
        for k in (0, 1, 2):
            np.add.at(weights, sel[:, k], area / 3)
    ids = np.flatnonzero(weights > 0)
    return ids, np.outer(weights[ids] / total, force), total


# ------------------------------------------------------------------ CalculiX input / output
def _write_inp(path: Path, nodes: np.ndarray, tets: np.ndarray, fixed: np.ndarray,
               load_ids: np.ndarray, load_vals: np.ndarray, p: SimParams, solver: str = "direct") -> None:
    order = tets.shape[1]
    conn = tets.copy()
    if order == 10:
        conn = conn[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]]  # gmsh -> CalculiX node order for C3D10
    eltype = "C3D10" if order == 10 else "C3D4"
    static = "*STATIC, SOLVER=ITERATIVE CHOLESKY" if solver == "iterative" else "*STATIC"
    with open(path, "w", encoding="ascii") as fh:
        fh.write("*HEADING\nPRINT OS static analysis\n*NODE, NSET=NALL\n")
        np.savetxt(fh, np.column_stack([np.arange(1, len(nodes) + 1), nodes]), fmt="%d,%.6e,%.6e,%.6e")
        fh.write(f"*ELEMENT, TYPE={eltype}, ELSET=EALL\n")
        np.savetxt(fh, np.column_stack([np.arange(1, len(conn) + 1), conn + 1]), fmt="%d", delimiter=",")

        def nset(name: str, idx: np.ndarray) -> None:
            fh.write(f"*NSET, NSET={name}\n")
            ids = (idx + 1).tolist()
            for k in range(0, len(ids), 16):
                fh.write(",".join(map(str, ids[k:k + 16])) + "\n")

        nset("NFIX", fixed)
        fh.write("*MATERIAL, NAME=MAT\n*ELASTIC\n"
                 f"{p.youngs_modulus_mpa:.6e},{p.poisson_ratio:.6f}\n"
                 "*SOLID SECTION, ELSET=EALL, MATERIAL=MAT\n"
                 f"*STEP\n{static}\n*BOUNDARY\nNFIX,1,3,0.\n*CLOAD\n")
        for nid, vec in zip(load_ids, load_vals):
            for dof, val in enumerate(vec, start=1):
                if abs(val) > 0:
                    fh.write(f"{int(nid) + 1},{dof},{val:.6e}\n")
        fh.write("*NODE PRINT, NSET=NALL\nU\n*EL PRINT, ELSET=EALL\nS\n*END STEP\n")


_FLOAT = r"[-+]?\d*\.?\d+(?:[eEdD][-+]?\d+)?"
_SECTION = re.compile(r"^[ \t]*(displacements|stresses)\b[^\n]*\n", re.I | re.M)


def _parse_dat_slow(path: Path, n_nodes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Line by line (any layout CalculiX may write). Used when the fast reader cannot."""
    disp = np.zeros((n_nodes, 3))
    els: list[int] = []
    vals: list[list[float]] = []
    mode = None
    with open(path, encoding="ascii", errors="replace") as fh:
        for line in fh:
            low = line.strip().lower()
            if low.startswith("displacements"):
                mode = "u"; continue
            if low.startswith("stresses"):
                mode = "s"; continue
            if not low:
                continue
            nums = re.findall(_FLOAT, line)
            if mode == "u" and len(nums) >= 4:
                disp[int(nums[0]) - 1] = [float(x.replace("D", "E")) for x in nums[1:4]]
            elif mode == "s" and len(nums) >= 8:
                els.append(int(nums[0]) - 1)
                vals.append([float(x.replace("D", "E")) for x in nums[2:8]])
    return disp, np.asarray(els, dtype=np.int64), np.asarray(vals, dtype=np.float64).reshape(-1, 6)


def _parse_dat(path: Path, n_nodes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Displacements per node and stresses per integration point -> (disp, element index, stress).

    The .dat sections are plain columns: read them in one go with numpy (about 10× faster than the
    line by line reader, which stays as the fallback for any unexpected layout)."""
    text = path.read_text(encoding="ascii", errors="replace")
    if "D" in text.replace("DISPLACEMENTS", "").replace("displacements", ""):
        text = re.sub(r"(\d)[dD]([-+]?\d)", r"\1E\2", text)
    parts = _SECTION.split(text)
    disp = np.zeros((n_nodes, 3))
    els, vals = [], []
    try:
        for kind, body in zip(parts[1::2], parts[2::2]):
            a = np.array(body.split(), dtype=np.float64)
            if kind.lower() == "displacements":
                a = a.reshape(-1, 4)
                disp[a[:, 0].astype(np.int64) - 1] = a[:, 1:4]
            else:
                a = a.reshape(-1, 8)
                els.append(a[:, 0].astype(np.int64) - 1)
                vals.append(a[:, 2:8])
    except ValueError:
        return _parse_dat_slow(path, n_nodes)
    if not els:
        return disp, np.empty(0, np.int64), np.empty((0, 6))
    return disp, np.concatenate(els), np.concatenate(vals)


def von_mises(s: np.ndarray) -> np.ndarray:
    sxx, syy, szz, sxy, sxz, syz = s.T
    return np.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                   + 3 * (sxy ** 2 + sxz ** 2 + syz ** 2))


class SimCancelled(Exception):
    pass


def _windows_no_error_dialogs() -> None:
    """A CalculiX build with a missing DLL shows a blocking system dialog on Windows; with no console
    window nobody sees it and the solver never returns. Children inherit this error mode, so the
    process fails at once with STATUS_DLL_NOT_FOUND instead."""
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32  # type: ignore[attr-defined]
            k.SetErrorMode(k.GetErrorMode() | 0x0001 | 0x0002 | 0x8000)
        except Exception:  # noqa: BLE001
            pass


_WIN_CODES = {0xC0000135: N_("DLL introuvable : CalculiX est incomplet (réinstallez-le ou choisissez un autre ccx.exe)"),
              0xC000007B: N_("CalculiX 32/64 bits incompatible avec une de ses DLL"),
              0xC0000005: N_("CalculiX a planté (violation d'accès)")}


def _solver_env(solver: str = "direct") -> dict[str, str]:
    """CalculiX's thread counts (assembly, equation solver, results; OMP_NUM_THREADS is the default
    of the three).

    The multithreaded direct solver (SPOOLES) is NOT reproducible: the same input file gave 12
    different results in 12 runs, some plainly wrong (tip deflection 0.25 mm or 12.8 mm instead of
    13.03 mm), with no error message and the reaction forces still balanced. It therefore always
    runs on one thread. Assembly and results stay bitwise identical on several threads, as does
    the iterative solver, which uses every core."""
    n = str(_threads())
    eq = n if solver == "iterative" else "1"
    return dict(os.environ, OMP_NUM_THREADS=eq, CCX_NPROC_STIFFNESS=n, CCX_NPROC_EQUATION_SOLVER=eq,
                CCX_NPROC_RESULTS=n)


def _run_solver(work: Path, timeout_s: int, pg: Callable[[float, str], None],
                cancelled: Callable[[], bool], label: str, deadline: float | None = None,
                solver: str = "direct") -> tuple[int, str]:
    from ..camera.ffmpeg import popen_kwargs  # no console window on Windows
    _windows_no_error_dialogs()
    log_path = work / "ccx.log"
    t0 = time.time()
    end = deadline if deadline is not None else t0 + timeout_s
    with open(log_path, "w", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen([ccx_path(), "-i", "job"], cwd=work, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, env=_solver_env(solver), **popen_kwargs())
        last = 0.0
        while proc.poll() is None:
            el = time.time() - t0
            if cancelled():
                proc.kill(); proc.wait(10)
                raise SimCancelled(tr("Simulation annulée"))
            if time.time() > end:
                proc.kill(); proc.wait(10)
                raise RuntimeError(tr("CalculiX n'a pas fini en {0} min : choisissez une précision plus rapide "
                                      "ou augmentez la taille de maille", max(1, timeout_s // 60)))
            if el - last >= 1:
                last = el
                pg(min(0.84, 0.35 + 0.49 * el / max(timeout_s, 1)), f"{label} — {int(el)} s")
            time.sleep(0.1)
    return proc.returncode, log_path.read_text(encoding="utf-8", errors="replace")


def _available_memory_mb() -> float | None:
    """Free physical memory, best effort (None when unknown)."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):  # type: ignore[attr-defined]
                return m.ullAvailPhys / 2**20
            return None
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**20
    except (OSError, ValueError, AttributeError):
        return None


def direct_memory_mb(n_nodes: int) -> float:
    """Memory of CalculiX's direct solver on quadratic tetrahedra, fitted on the benchmark runs."""
    return 1250 * (n_nodes / 54_000) ** 1.3


def choose_solver(n_nodes: int, wanted: str = "auto") -> str:
    if wanted != "auto":
        return wanted
    if n_nodes >= ITERATIVE_MIN_NODES:
        return "iterative"
    free = _available_memory_mb()
    if free is not None and direct_memory_mb(n_nodes) > 0.6 * free:
        return "iterative"
    return "direct"


def _solver_failed(code: int, out: str, dat: Path) -> str | None:
    if code == 0 and dat.exists() and "*ERROR" not in out:
        return None
    tail = "\n".join(out.strip().splitlines()[-15:])
    why = _WIN_CODES.get(code & 0xFFFFFFFF) if code else None
    if why and not tail:
        return tr("CalculiX a échoué (code {0}) : {1}", code, why)
    return tr("CalculiX a échoué (code {0}){1} :\n{2}", code, ' — ' + why if why else '', tail)


# ------------------------------------------------------------------ main entry
class _Stages:
    """Wall time of each step, reported with the result and in the progress messages."""
    def __init__(self, pg: Callable[[float, str], None]) -> None:
        self.pg, self.times, self._t, self._name = pg, {}, time.time(), None

    def start(self, name: str, frac: float, msg: str) -> None:
        self.stop()
        self._name, self._t = name, time.time()
        self.pg(frac, msg)

    def stop(self) -> None:
        if self._name:
            self.times[self._name] = round(self.times.get(self._name, 0) + time.time() - self._t, 3)
            self._name = None


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def assumptions(algorithm: str) -> list[str]:
    """What the result rests on, for the person who reads it."""
    return [
        tr("Élasticité linéaire isotrope, petites déformations."),
        tr("Force appliquée comme traction uniforme sur la surface chargée (charges nodales consistantes) ; "
           "zone fixée encastrée (3 DDL bloqués)."),
        tr("Pas d'anisotropie d'impression (couches FDM, orientation) ni d'effet de post-polymérisation (résine)."),
        tr("Pics de contrainte possibles aux angles vifs et à la frontière d'encastrement : comparer aussi le "
           "99e centile."),
    ] + ([tr("Surface du STL gardée telle quelle (gmsh n'a pas pu la reconstruire) : éléments moins réguliers "
             "près de la surface, contraintes locales moins fiables.")] if "STL" in algorithm else [])


def run_static(mesh_path: Path, p: SimParams, progress: Callable[[float, str], None] | None = None,
               timeout_s: int = 900, cancelled: Callable[[], bool] | None = None, folder: Path | None = None) -> dict[str, Any]:
    """`folder`: where to work, for a caller that keeps the result elsewhere than with this computer's runs."""
    import trimesh
    pg = progress or (lambda *_: None)
    status = tools_status()
    if not status["ready"]:
        raise RuntimeError(tr("Outils de simulation indisponibles : ") + json.dumps(status, ensure_ascii=False))
    if p.fixed_side not in SIDES or p.load_side not in SIDES:
        raise ValueError(tr("Côtés invalides"))
    if p.fixed_side == p.load_side:
        raise ValueError(tr("La zone fixée et la zone chargée doivent être différentes"))
    is_cancelled = cancelled or (lambda: False)
    run_id = new_run_id()
    work = folder or get_settings().simulation_dir / run_id
    work.mkdir(parents=True)
    t0 = time.time()
    st = _Stages(pg)

    # 1. surface
    st.start("prepare", 0.05, tr("Étape 1/5 — Préparation de la surface…"))
    from ..mesh.analysis import load_mesh
    md = load_mesh(mesh_path)
    surface = trimesh.Trimesh(md.vertices, md.faces, process=False)
    stl = work / "surface.stl"
    # with the empty header trimesh writes, gmsh cannot read a simple part that has a corner at the origin
    stl.write_bytes(b"PRINT OS".ljust(80) + surface.export(file_type="stl")[80:])
    extent = float(np.ptp(md.vertices, axis=0).max())
    sizing: dict[str, Any] = {"mode": "manual"}
    vol = abs(float(surface.volume)) if surface.is_volume else 0.0
    if p.mesh_size_mm:
        size = p.mesh_size_mm
        about = vol / (0.118 * size ** 3)
        if about > 3 * MAX_ELEMENTS:              # said now rather than after gmsh has filled the memory
            raise ValueError(tr("Maillage trop fin ({0} éléments) : augmentez la taille de maille", int(about)))
    else:
        sizing = {"mode": "auto", "quality": p.quality, **auto_mesh_size(vol, float(surface.area), extent, p.quality)}
        size = sizing["size"]
    surface_key = hashlib.sha256(stl.read_bytes()).hexdigest()[:24]

    # 2. volume mesh (cached per surface, size and order)
    mesh_key = _key("mesh", MESH_VERSION, surface_key, round(size, 6), p.element_order)
    reuse = {"mesh": False, "solution": None}
    cached_mesh = _load_npz(_cache_dir() / f"mesh-{mesh_key}.npz")
    if cached_mesh is not None:
        nodes, tets, surf = cached_mesh["nodes"], cached_mesh["tets"], cached_mesh["surf"]
        algo = str(cached_mesh.get("algo", np.array("hxt")))
        reuse["mesh"] = True
        st.start("mesh", 0.15, tr("Étape 2/5 — Maillage réutilisé ({0} éléments)", len(tets)))
    else:
        st.start("mesh", 0.15, tr("Étape 2/5 — Maillage volumique (gmsh, taille {0} mm)…", round(size, 2)))
        nodes, tets, surf, algo = _mesh(stl, size, p.element_order)
        if len(tets) <= MAX_ELEMENTS:
            _save_npz(_cache_dir() / f"mesh-{mesh_key}.npz", nodes=nodes, tets=tets, surf=surf, algo=np.array(algo))
            _prune("mesh")
    if len(tets) > MAX_ELEMENTS:
        raise RuntimeError(tr("Maillage trop fin ({0} éléments) : augmentez la taille de maille", len(tets)))
    fixed = _side_nodes(nodes, p.fixed_side, p.side_tolerance_pct)
    loaded = _side_nodes(nodes, p.load_side, p.side_tolerance_pct)
    if not len(fixed) or not len(loaded):
        raise RuntimeError(tr("Aucun nœud sélectionné sur une des faces : augmentez la tolérance"))
    if is_cancelled():
        raise SimCancelled(tr("Simulation annulée"))

    # 3. solve, or scale a solved case. Linear elasticity: the stress is proportional to the force and
    # does not depend on E; the displacement is proportional to F / E. Same mesh, supports, load
    # zone, Poisson ratio and force direction -> the stored solution is exact after scaling.
    force = np.asarray(p.force_n, dtype=float)
    fmag = float(np.linalg.norm(force))
    if fmag == 0:
        raise ValueError(tr("La force est nulle"))
    direction = np.round(force / fmag, 9).tolist()
    sol_key = _key("sol", mesh_key, p.fixed_side, p.load_side, p.side_tolerance_pct, round(p.poisson_ratio, 9), direction)
    solved = _load_npz(_cache_dir() / f"sol-{sol_key}.npz")
    load_ids, load_vals, load_area = consistent_loads(nodes, surf, loaded, force)
    solver_used = None
    if solved is not None:
        st.start("solve", 0.35, tr("Étape 3/5 — Cas déjà résolu : résultats mis à l'échelle (calcul linéaire)"))
        s_f = fmag / float(solved["force"])
        disp = solved["disp"] * s_f * float(solved["E"]) / p.youngs_modulus_mpa
        el, sig = solved["el"], solved["sig"].astype(np.float64) * s_f
        reuse["solution"] = "scaled"
        solver_used = str(solved.get("solver", np.array("?")))
    else:
        want = choose_solver(len(nodes), p.solver)
        # the other solver when the first one fails (iterative not converging, direct out of memory)
        attempts = [want, "direct" if want == "iterative" else "iterative"]
        deadline = time.time() + timeout_s
        err = None
        for solver in attempts:
            label = tr("Étape 3/5 — Résolution CalculiX ({0} éléments, {1} nœuds, solveur {2})", len(tets), len(nodes),
                       tr("itératif") if solver == "iterative" else tr("direct"))
            st.start("input", 0.33, label + "…")
            for f in ("job.dat", "job.frd", "job.sta", "job.cvg"):
                (work / f).unlink(missing_ok=True)
            _write_inp(work / "job.inp", nodes, tets, fixed, load_ids, load_vals, p, solver)
            st.start("solve", 0.35, label + "…")
            code, out = _run_solver(work, timeout_s, pg, is_cancelled, label, deadline, solver)
            err = _solver_failed(code, out, work / "job.dat")
            if err is None:
                solver_used = solver
                break
        if err:
            raise RuntimeError(err)
        st.start("read", 0.85, tr("Étape 4/5 — Lecture des résultats…"))
        disp, el, sig = _parse_dat(work / "job.dat", len(nodes))
        if not len(el):
            raise RuntimeError(tr("Aucun résultat de contrainte dans job.dat"))
        _save_npz(_cache_dir() / f"sol-{sol_key}.npz", disp=disp, el=el.astype(np.int32), sig=sig.astype(np.float32),
                  force=np.array(fmag), E=np.array(p.youngs_modulus_mpa), solver=np.array(solver_used))
        _prune("sol")

    # 4. post-processing
    st.start("post", 0.92, tr("Étape 5/5 — Contraintes et champ affiché…"))
    vm_ip = von_mises(sig)
    vm_el = np.zeros(len(tets))
    np.maximum.at(vm_el, el, vm_ip)
    # nodal von Mises: mean of max element values around each corner node (for display)
    corner = tets[:, :4]
    acc = np.bincount(corner.reshape(-1), weights=np.repeat(vm_el, 4), minlength=len(nodes))
    cnt = np.bincount(corner.reshape(-1), minlength=len(nodes)).astype(np.float64)
    vm_node = np.divide(acc, cnt, out=np.zeros_like(acc), where=cnt > 0)
    umag = np.linalg.norm(disp, axis=1)
    vm_max = float(vm_ip.max())
    vm_p99 = float(np.percentile(vm_el, 99))
    sf = (p.strength_mpa / vm_max) if p.strength_mpa else None
    sf_p99 = (p.strength_mpa / vm_p99) if p.strength_mpa and vm_p99 > 0 else None
    # display surface (capped)
    surf_d = surf[:150_000, :3]
    used = np.unique(surf_d)
    remap = -np.ones(len(nodes), dtype=np.int64)
    remap[used] = np.arange(len(used))
    st.stop()
    result = {
        "run_id": run_id,
        "params": p.model_dump(),
        "mesh": {"nodes": int(len(nodes)), "elements": int(len(tets)),
                 "element_type": "C3D10" if tets.shape[1] == 10 else "C3D4", "mesh_size_mm": size,
                 "sizing": sizing, "algorithm": algo,
                 "fixed_nodes": int(len(fixed)), "loaded_nodes": int(len(load_ids)),
                 "loaded_area_mm2": load_area},
        "results": {"von_mises_max_mpa": vm_max, "von_mises_p99_mpa": vm_p99,
                    "displacement_max_mm": float(umag.max()),
                    "safety_factor": sf, "safety_factor_p99": sf_p99,
                    "max_stress_location": nodes[corner[int(np.argmax(vm_el))]].mean(axis=0).round(3).tolist()},
        "solver": {"name": solver_used, "threads": _threads()},
        "reuse": reuse,
        "timings": st.times,
        "assumptions": assumptions(algo),
        "elapsed_s": round(time.time() - t0, 2),
        "field": {"positions": nodes[used].astype(np.float32).round(4).reshape(-1).tolist(),
                  "indices": remap[surf_d].reshape(-1).tolist(),
                  "von_mises": vm_node[used].astype(np.float32).round(4).tolist(),
                  "displacement": umag[used].astype(np.float32).round(6).tolist()},
    }
    if solver_used and reuse["solution"] is None:
        # the solver files are large and no longer needed (results are in result.json and the cache)
        for f in ("job.dat", "job.frd", "job.inp"):
            (work / f).unlink(missing_ok=True)
    (work / "result.json").write_text(json.dumps(result), encoding="utf-8")
    pg(1.0, tr("Terminé"))
    return result
