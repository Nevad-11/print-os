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
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import numpy as np
from pydantic import BaseModel, Field

from ..core.config import get_settings
from ..core.db import get_setting
from ..core.i18n import N_, tr

_GMSH_LOCK = threading.Lock()  # gmsh is a global singleton

SIDES = ("x-", "x+", "y-", "y+", "z-", "z+")


class SimParams(BaseModel):
    youngs_modulus_mpa: float = Field(gt=0, description="Module d'Young E (MPa)")
    poisson_ratio: float = Field(gt=-1, lt=0.5)
    strength_mpa: float | None = Field(default=None, gt=0, description="Résistance (traction/limite) pour le facteur de sécurité")
    fixed_side: str = "z-"
    load_side: str = "z+"
    force_n: list[float] = Field(default_factory=lambda: [0.0, 0.0, -100.0], min_length=3, max_length=3)
    side_tolerance_pct: float = Field(default=1.0, gt=0, le=20, description="épaisseur de la zone de sélection, % de la dimension")
    mesh_size_mm: float | None = Field(default=None, gt=0)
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
            "ready": gm["available"] and bool(cx),
            "help": tr("CalculiX (ccx) doit être installé séparément sous Windows puis son chemin renseigné "
                    "dans Paramètres › Simulation.")}


def _tet_mesh(stl_path: Path, mesh_size: float, order: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    import gmsh
    with _GMSH_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("part")
            gmsh.merge(str(stl_path))
            gmsh.model.mesh.classifySurfaces(40 * math.pi / 180, True, True, math.pi)
            gmsh.model.mesh.createGeometry()
            surfaces = gmsh.model.getEntities(2)
            sl = gmsh.model.geo.addSurfaceLoop([s[1] for s in surfaces])
            gmsh.model.geo.addVolume([sl])
            gmsh.model.geo.synchronize()
            gmsh.option.setNumber("Mesh.MeshSizeMax", mesh_size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", mesh_size / 4)
            gmsh.model.mesh.generate(3)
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


def _write_inp(path: Path, nodes: np.ndarray, tets: np.ndarray, fixed: np.ndarray,
               load_ids: np.ndarray, load_vals: np.ndarray, p: SimParams) -> None:
    order = tets.shape[1]
    conn = tets.copy()
    if order == 10:
        conn = conn[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]]  # gmsh -> CalculiX node order for C3D10
    eltype = "C3D10" if order == 10 else "C3D4"
    with open(path, "w", encoding="ascii") as fh:
        fh.write("*HEADING\nPRINT OS static analysis\n*NODE, NSET=NALL\n")
        for i, (x, y, z) in enumerate(nodes, start=1):
            fh.write(f"{i},{x:.6e},{y:.6e},{z:.6e}\n")
        fh.write(f"*ELEMENT, TYPE={eltype}, ELSET=EALL\n")
        for i, row in enumerate(conn + 1, start=1):
            fh.write(f"{i}," + ",".join(str(int(n)) for n in row) + "\n")

        def nset(name: str, idx: np.ndarray) -> None:
            fh.write(f"*NSET, NSET={name}\n")
            ids = (idx + 1).tolist()
            for k in range(0, len(ids), 16):
                fh.write(",".join(map(str, ids[k:k + 16])) + "\n")

        nset("NFIX", fixed)
        fh.write("*MATERIAL, NAME=MAT\n*ELASTIC\n"
                 f"{p.youngs_modulus_mpa:.6e},{p.poisson_ratio:.6f}\n"
                 "*SOLID SECTION, ELSET=EALL, MATERIAL=MAT\n"
                 "*STEP\n*STATIC\n*BOUNDARY\nNFIX,1,3,0.\n*CLOAD\n")
        for nid, vec in zip(load_ids, load_vals):
            for dof, val in enumerate(vec, start=1):
                if abs(val) > 0:
                    fh.write(f"{int(nid) + 1},{dof},{val:.6e}\n")
        fh.write("*NODE PRINT, NSET=NALL\nU\n*EL PRINT, ELSET=EALL\nS\n*END STEP\n")


_FLOAT = r"[-+]?\d*\.?\d+(?:[eEdD][-+]?\d+)?"


def _parse_dat(path: Path, n_nodes: int) -> tuple[np.ndarray, list[tuple[int, np.ndarray]]]:
    disp = np.zeros((n_nodes, 3))
    stresses: list[tuple[int, np.ndarray]] = []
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
                stresses.append((int(nums[0]) - 1, np.array([float(x.replace("D", "E")) for x in nums[2:8]])))
    return disp, stresses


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


def _run_solver(work: Path, timeout_s: int, pg: Callable[[float, str], None],
                cancelled: Callable[[], bool], label: str) -> tuple[int, str]:
    env = dict(os.environ, OMP_NUM_THREADS=str(max(1, (os.cpu_count() or 2) // 2)))
    from ..camera.ffmpeg import popen_kwargs  # no console window on Windows
    _windows_no_error_dialogs()
    log_path = work / "ccx.log"
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen([ccx_path(), "-i", "job"], cwd=work, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, env=env, **popen_kwargs())
        last = 0.0
        while proc.poll() is None:
            el = time.time() - t0
            if cancelled():
                proc.kill(); proc.wait(10)
                raise SimCancelled(tr("Simulation annulée"))
            if el > timeout_s:
                proc.kill(); proc.wait(10)
                raise RuntimeError(tr("CalculiX n'a pas fini en {0} min : augmentez la taille de maille", timeout_s // 60))
            if el - last >= 2:
                last = el
                pg(min(0.84, 0.35 + 0.49 * el / timeout_s), f"{label} — {int(el)} s")
            time.sleep(0.25)
    return proc.returncode, log_path.read_text(encoding="utf-8", errors="replace")


def run_static(mesh_path: Path, p: SimParams, progress: Callable[[float, str], None] | None = None,
               timeout_s: int = 900, cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    import trimesh
    pg = progress or (lambda *_: None)
    status = tools_status()
    if not status["ready"]:
        raise RuntimeError(tr("Outils de simulation indisponibles : ") + json.dumps(status, ensure_ascii=False))
    if p.fixed_side not in SIDES or p.load_side not in SIDES:
        raise ValueError(tr("Côtés invalides"))
    if p.fixed_side == p.load_side:
        raise ValueError(tr("La zone fixée et la zone chargée doivent être différentes"))
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    work = get_settings().simulation_dir / run_id
    work.mkdir(parents=True)
    t0 = time.time()
    pg(0.05, tr("Préparation de la surface…"))
    from ..mesh.analysis import load_mesh
    md = load_mesh(mesh_path)
    stl = work / "surface.stl"
    trimesh.Trimesh(md.vertices, md.faces, process=False).export(stl)
    extent = float(np.ptp(md.vertices, axis=0).max())
    size = p.mesh_size_mm or extent / 20
    pg(0.15, tr("Maillage volumique (gmsh)…"))
    try:
        nodes, tets, surf = _tet_mesh(stl, size, p.element_order)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "intersect" in msg or "PLC" in msg or "aucun tétraèdre" in msg or "self" in msg.lower():
            raise RuntimeError(tr("Maillage impossible : la surface est ouverte ou se croise elle-même. Utilisez « Réparer » sur le modèle, puis simulez le modèle réparé. (gmsh : {0})", msg[:160])) from e
        raise
    if len(tets) > 400_000:
        raise RuntimeError(tr("Maillage trop fin ({0} éléments) : augmentez la taille de maille", len(tets)))
    fixed = _side_nodes(nodes, p.fixed_side, p.side_tolerance_pct)
    loaded = _side_nodes(nodes, p.load_side, p.side_tolerance_pct)
    if not len(fixed) or not len(loaded):
        raise RuntimeError(tr("Aucun nœud sélectionné sur une des faces : augmentez la tolérance"))
    is_cancelled = cancelled or (lambda: False)
    if is_cancelled():
        raise SimCancelled(tr("Simulation annulée"))
    label = tr("Résolution CalculiX ({0} éléments, {1} nœuds)", len(tets), len(nodes))
    pg(0.35, label + "…")
    load_ids, load_vals, load_area = consistent_loads(nodes, surf, loaded, np.asarray(p.force_n, dtype=float))
    _write_inp(work / "job.inp", nodes, tets, fixed, load_ids, load_vals, p)
    code, out = _run_solver(work, timeout_s, pg, is_cancelled, label)
    dat = work / "job.dat"
    if code != 0 or not dat.exists() or "*ERROR" in out:
        tail = "\n".join(out.strip().splitlines()[-15:])
        why = _WIN_CODES.get(code & 0xFFFFFFFF) if code else None
        raise RuntimeError(tr("CalculiX a échoué (code {0}) : {1}", code, why) if why and not tail
                           else tr("CalculiX a échoué (code {0}){1} :\n{2}", code, ' — ' + why if why else '', tail))
    pg(0.85, tr("Lecture des résultats…"))
    disp, stresses = _parse_dat(dat, len(nodes))
    if not stresses:
        raise RuntimeError(tr("Aucun résultat de contrainte dans job.dat"))
    el = np.array([e for e, _ in stresses])
    vm_ip = von_mises(np.stack([s for _, s in stresses]))
    vm_el = np.zeros(len(tets))
    np.maximum.at(vm_el, el, vm_ip)
    # nodal von Mises: mean of max element values around each corner node (for display)
    corner = tets[:, :4]
    acc = np.zeros(len(nodes)); cnt = np.zeros(len(nodes))
    np.add.at(acc, corner.reshape(-1), np.repeat(vm_el, 4))
    np.add.at(cnt, corner.reshape(-1), 1)
    vm_node = np.divide(acc, cnt, out=np.zeros_like(acc), where=cnt > 0)
    umag = np.linalg.norm(disp, axis=1)
    vm_max = float(vm_ip.max())
    vm_p99 = float(np.percentile(vm_el, 99))
    sf = (p.strength_mpa / vm_max) if p.strength_mpa else None
    sf_p99 = (p.strength_mpa / vm_p99) if p.strength_mpa and vm_p99 > 0 else None
    # display surface (capped)
    surf = surf[:150_000, :3]
    used = np.unique(surf)
    remap = -np.ones(len(nodes), dtype=np.int64)
    remap[used] = np.arange(len(used))
    result = {
        "run_id": run_id,
        "params": p.model_dump(),
        "mesh": {"nodes": int(len(nodes)), "elements": int(len(tets)),
                 "element_type": "C3D10" if tets.shape[1] == 10 else "C3D4", "mesh_size_mm": size,
                 "fixed_nodes": int(len(fixed)), "loaded_nodes": int(len(load_ids)),
                 "loaded_area_mm2": load_area},
        "results": {"von_mises_max_mpa": vm_max, "von_mises_p99_mpa": vm_p99,
                    "displacement_max_mm": float(umag.max()),
                    "safety_factor": sf, "safety_factor_p99": sf_p99,
                    "max_stress_location": nodes[corner[int(np.argmax(vm_el))]].mean(axis=0).round(3).tolist()},
        "assumptions": [
            tr("Élasticité linéaire isotrope, petites déformations."),
            tr("Force appliquée comme traction uniforme sur la surface chargée (charges nodales consistantes) ; "
            "zone fixée encastrée (3 DDL bloqués)."),
            tr("Pas d'anisotropie d'impression (couches FDM, orientation) ni d'effet de post-polymérisation (résine)."),
            tr("Pics de contrainte possibles aux angles vifs et à la frontière d'encastrement : comparer aussi le "
            "99e centile."),
        ],
        "elapsed_s": round(time.time() - t0, 2),
        "field": {"positions": nodes[used].astype(np.float32).round(4).reshape(-1).tolist(),
                  "indices": remap[surf].reshape(-1).tolist(),
                  "von_mises": vm_node[used].astype(np.float32).round(4).tolist(),
                  "displacement": umag[used].astype(np.float32).round(6).tolist()},
    }
    (work / "result.json").write_text(json.dumps(result), encoding="utf-8")
    pg(1.0, tr("Terminé"))
    return result


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    out = []
    for d in sorted(get_settings().simulation_dir.iterdir(), reverse=True)[:limit]:
        f = d / "result.json"
        if f.exists():
            r = json.loads(f.read_text(encoding="utf-8"))
            r.pop("field", None)
            out.append(r)
    return out


def get_run(run_id: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"[\w\-]+", run_id):
        return None
    f = get_settings().simulation_dir / run_id / "result.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
