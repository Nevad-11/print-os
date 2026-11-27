"""Geometric analysis of STL / OBJ / 3MF meshes.

Every metric is computed from the file — nothing is estimated without being
labelled as such. Checks:

  * metrics: triangles, vertices, bounding box, surface area, volume, shells
  * open edges (boundary, count == 1)          -> mesh not watertight
  * non-manifold edges (shared by > 2 faces)
  * inconsistent orientation (adjacent faces with opposite winding)
  * globally inverted normals (negative signed volume on a closed mesh)
  * degenerate (zero-area) faces
  * self-intersections (edge/triangle tests on spatially-hashed candidates)
  * thin walls (inward ray casting from sampled faces)

Overlay geometry (coordinates, not indices) is returned so the viewer can
draw the anomalies regardless of how its own loader orders faces.
"""
from __future__ import annotations

import logging

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from ..core.i18n import tr

Progress = Callable[[float, str], None]

MAX_OVERLAY_TRIS = 20000
MAX_OVERLAY_EDGES = 50000


@dataclass
class MeshData:
    vertices: np.ndarray  # (n,3) float64, merged
    faces: np.ndarray     # (m,3) int64
    source_vertices: int
    units: str = "mm"


log = logging.getLogger("printos.mesh")


def _check_binary_stl(path: Path) -> None:
    """A binary STL shorter than its face count says is truncated (the reader would see no face at all)."""
    import struct
    size = path.stat().st_size
    with path.open("rb") as fh:
        head = fh.read(1024)
    if size < 84 or (head.lstrip().startswith(b"solid") and b"facet" in head):
        return  # too short to be binary, or ASCII
    n = struct.unpack_from("<I", head, 80)[0]
    if size < 84 + 50 * n:
        raise ValueError(tr("Fichier .stl tronqué : {0} faces annoncées, {1} présentes", n, (size - 84) // 50))


def load_mesh(path: str | Path) -> MeshData:
    import trimesh
    path = Path(path)
    ext = path.suffix.lower().lstrip(".")
    if ext not in ("stl", "obj", "3mf"):
        raise ValueError(tr("Format non supporté : .{0} (STL, OBJ, 3MF)", ext))
    if ext == "stl":
        _check_binary_stl(path)
    try:
        mesh = trimesh.load_scene(str(path), file_type=ext, process=False).to_mesh()
        v = np.asarray(mesh.vertices, dtype=np.float64).reshape(-1, 3)
        f = np.asarray(mesh.faces, dtype=np.int64).reshape(-1, 3)
    except Exception as e:  # noqa: BLE001 — the readers raise anything on a damaged file
        log.info("cannot read %s: %r", path, e)
        raise ValueError(tr("Fichier .{0} illisible ou endommagé ({1})", ext, str(e)[:120] or type(e).__name__)) from e
    if len(f) == 0:
        raise ValueError(tr("Le fichier ne contient aucune face triangulaire"))
    if f.min() < 0 or f.max() >= len(v):
        raise ValueError(tr("Fichier endommagé : des faces désignent des sommets qui n'existent pas"))
    if not np.isfinite(v).all():
        raise ValueError(tr("Fichier endommagé : des coordonnées ne sont pas des nombres (NaN ou infini)"))
    src_vertices = len(v)
    v, f = merge_vertices(v, f)
    return MeshData(v, f, src_vertices)


def merge_vertices(v: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Weld coincident vertices (STL stores 3 independent vertices per face)."""
    extent = float(np.ptp(v, axis=0).max()) if len(v) else 1.0
    tol = max(extent * 1e-7, 1e-9)
    q = np.round(v / tol).astype(np.int64)
    _, idx, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    return v[idx], inv.reshape(-1)[f]


# ------------------------------------------------------------------ helpers

def _face_geometry(v: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    tri = v[f]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area2 = np.linalg.norm(cross, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        normals = cross / area2[:, None]
    normals[~np.isfinite(normals)] = 0
    return tri, area2 / 2, normals


def _edges(f: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Returns directed edges (3m,2), undirected sorted (3m,2), unique ids, counts."""
    directed = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    und = np.sort(directed, axis=1)
    _, inverse, counts = np.unique(und, axis=0, return_inverse=True, return_counts=True)
    return directed, und, inverse.reshape(-1), counts


def _components(n_faces: int, edge_face: np.ndarray, inverse: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """Connected shells via union-find over faces sharing an edge."""
    order = np.argsort(inverse, kind="stable")
    inv_sorted = inverse[order]
    faces_sorted = edge_face[order]
    same = inv_sorted[1:] == inv_sorted[:-1]
    a, b = faces_sorted[1:][same], faces_sorted[:-1][same]
    # Vectorised hooking + pointer jumping (Shiloach–Vishkin style) until stable.
    labels = np.arange(n_faces)
    while True:
        la, lb = labels[a], labels[b]
        m = np.minimum(la, lb)
        new = labels.copy()
        np.minimum.at(new, la, m)
        np.minimum.at(new, lb, m)
        while True:
            jumped = new[new]
            if np.array_equal(jumped, new):
                break
            new = jumped
        if np.array_equal(new, labels):
            break
        labels = new
    _, compact = np.unique(labels, return_inverse=True)
    return compact.reshape(-1)


def _segments_hit_triangles(p0: np.ndarray, p1: np.ndarray, tri: np.ndarray, eps: float) -> np.ndarray:
    """Möller–Trumbore, vectorised: does segment p0->p1 cross triangle tri (interior)?"""
    d = p1 - p0
    e1 = tri[:, 1] - tri[:, 0]
    e2 = tri[:, 2] - tri[:, 0]
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-14
    a_safe = np.where(ok, a, 1.0)
    s = p0 - tri[:, 0]
    u = np.einsum("ij,ij->i", s, h) / a_safe
    q = np.cross(s, e1)
    vv = np.einsum("ij,ij->i", d, q) / a_safe
    t = np.einsum("ij,ij->i", e2, q) / a_safe
    return ok & (u > eps) & (vv > eps) & (u + vv < 1 - eps) & (t > eps) & (t < 1 - eps)


class GridIndex:
    """Uniform grid over triangle AABBs (exact linear cell keys, bounded memory).

    Triangles spanning more than `max_cells` cells go to an 'oversize' list that
    is always added to candidate sets, so nothing is silently skipped.
    """

    def __init__(self, lo: np.ndarray, hi: np.ndarray, cell: float, max_cells: int = 64) -> None:
        self.origin = np.minimum(lo.min(axis=0), hi.min(axis=0)) - cell
        self.cell = cell
        top = np.maximum(lo.max(axis=0), hi.max(axis=0)) + cell
        self.dims = np.maximum(np.ceil((top - self.origin) / cell).astype(np.int64), 1) + 1
        clo = self.cell_of(lo)
        chi = self.cell_of(hi)
        span = chi - clo + 1
        ncell = span.prod(axis=1)
        normal = ncell <= max_cells
        self.oversize = np.flatnonzero(~normal)
        idx = np.flatnonzero(normal)
        nc = ncell[idx]
        face_rep = np.repeat(idx, nc)
        offs = np.arange(nc.sum()) - np.repeat(np.cumsum(nc) - nc, nc)
        sp = span[face_rep]
        ix = offs % sp[:, 0]
        iy = (offs // sp[:, 0]) % sp[:, 1]
        iz = offs // (sp[:, 0] * sp[:, 1])
        keys = self.key(np.stack([clo[face_rep, 0] + ix, clo[face_rep, 1] + iy, clo[face_rep, 2] + iz], axis=1))
        order = np.argsort(keys, kind="stable")
        self.keys = keys[order]
        self.faces = face_rep[order]
        self.ukeys, self.ustart, self.ucount = np.unique(self.keys, return_index=True, return_counts=True)

    def cell_of(self, p: np.ndarray) -> np.ndarray:
        c = np.floor((p - self.origin) / self.cell).astype(np.int64)
        return np.clip(c, 0, self.dims - 1)

    def key(self, c: np.ndarray) -> np.ndarray:
        return (c[:, 0] * self.dims[1] + c[:, 1]) * self.dims[2] + c[:, 2]

    def lookup(self, keys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """For each query key returns (query_index_repeated, face) candidate pairs."""
        pos = np.searchsorted(self.ukeys, keys)
        pos = np.clip(pos, 0, max(len(self.ukeys) - 1, 0))
        found = (len(self.ukeys) > 0) & (self.ukeys[pos] == keys) if len(self.ukeys) else np.zeros(len(keys), bool)
        q = np.flatnonzero(found)
        cnt = self.ucount[pos[q]]
        st = self.ustart[pos[q]]
        rep_q = np.repeat(q, cnt)
        offs = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        return rep_q, self.faces[np.repeat(st, cnt) + offs]


def _cell_size(tri: np.ndarray, extent: float, minimum: float = 0.0) -> float:
    size = float(np.median(np.ptp(tri, axis=1).max(axis=1))) if len(tri) else 1.0
    return max(size * 1.5, minimum, extent / 400, 1e-6)


def find_self_intersections(v: np.ndarray, f: np.ndarray, time_budget: float = 45.0,
                            progress: Progress | None = None) -> tuple[np.ndarray, bool]:
    """Returns (indices of intersecting faces, complete flag)."""
    tri = v[f]
    lo, hi = tri.min(axis=1), tri.max(axis=1)
    extent = float(np.ptp(v, axis=0).max())
    grid = GridIndex(lo, hi, _cell_size(tri, extent))
    eps_len = extent * 1e-9
    hits: set[int] = set()
    complete = True
    t0 = time.time()

    def test_pairs(a: np.ndarray, b: np.ndarray) -> None:
        if not len(a):
            return
        pr = np.stack([np.minimum(a, b), np.maximum(a, b)], axis=1)
        pr = pr[pr[:, 0] != pr[:, 1]]
        if not len(pr):
            return
        pr = np.unique(pr, axis=0)
        fa, fb = f[pr[:, 0]], f[pr[:, 1]]
        share = (fa[:, :, None] == fb[:, None, :]).any(axis=(1, 2))
        pr = pr[~share]
        ov = np.all((lo[pr[:, 0]] <= hi[pr[:, 1]] + eps_len) & (lo[pr[:, 1]] <= hi[pr[:, 0]] + eps_len), axis=1)
        pr = pr[ov]
        for s in range(0, len(pr), 500_000):
            chunk = pr[s:s + 500_000]
            ta, tb = tri[chunk[:, 0]], tri[chunk[:, 1]]
            inter = np.zeros(len(chunk), dtype=bool)
            for i, j in ((0, 1), (1, 2), (2, 0)):
                inter |= _segments_hit_triangles(ta[:, i], ta[:, j], tb, 1e-9)
                inter |= _segments_hit_triangles(tb[:, i], tb[:, j], ta, 1e-9)
            hits.update(chunk[inter, 0].tolist())
            hits.update(chunk[inter, 1].tolist())

    # pairs inside each occupied cell, processed in bounded batches
    multi = np.flatnonzero(grid.ucount > 1)
    batch_a: list[np.ndarray] = []
    batch_b: list[np.ndarray] = []
    buffered = 0
    for n_i, ci in enumerate(multi):
        s, c = grid.ustart[ci], grid.ucount[ci]
        members = grid.faces[s:s + c]
        if c > 600:
            members = members[:600]
            complete = False
        a, b = np.triu_indices(len(members), 1)
        batch_a.append(members[a]); batch_b.append(members[b])
        buffered += len(a)
        if buffered > 1_500_000:
            test_pairs(np.concatenate(batch_a), np.concatenate(batch_b))
            batch_a, batch_b, buffered = [], [], 0
            if progress:
                progress(n_i / max(len(multi), 1), tr("Auto-intersections…"))
            if time.time() - t0 > time_budget:
                complete = False
                break
    if batch_a:
        test_pairs(np.concatenate(batch_a), np.concatenate(batch_b))
    # oversize triangles against everything their AABB overlaps
    for o in grid.oversize[:2000]:
        cand = np.flatnonzero(np.all((lo <= hi[o] + eps_len) & (lo[o] <= hi + eps_len), axis=1))
        test_pairs(np.full(len(cand), o), cand)
    if len(grid.oversize) > 2000:
        complete = False
    return np.array(sorted(hits), dtype=np.int64), complete


def thin_wall_check(v: np.ndarray, f: np.ndarray, normals: np.ndarray, area: np.ndarray, min_wall: float,
                    samples: int = 4000, flip: bool = False) -> dict[str, Any]:
    """Short inward rays (length = min_wall) from area-weighted sampled face centroids.

    A hit closer than min_wall means the local wall is thinner than the threshold.
    Only short segments are cast, so cost stays bounded on dense meshes.
    """
    rng = np.random.default_rng(0)  # deterministic sampling
    valid = np.flatnonzero(area > 0)
    if not len(valid):
        return {"sampled": 0, "thin_faces": np.array([], dtype=np.int64), "min_thickness": None}
    n = min(samples, len(valid))
    p = area[valid] / area[valid].sum()
    idx = np.unique(rng.choice(valid, size=n, replace=False, p=p))
    tri = v[f]
    lo, hi = tri.min(axis=1), tri.max(axis=1)
    extent = float(np.ptp(v, axis=0).max())
    grid = GridIndex(lo, hi, _cell_size(tri, extent, minimum=min_wall))
    centroids = tri[idx].mean(axis=1)
    dirs = -normals[idx] if not flip else normals[idx]
    origins = centroids + dirs * extent * 1e-7
    ends = origins + dirs * min_wall
    seg_lo, seg_hi = np.minimum(origins, ends), np.maximum(origins, ends)
    clo, chi = grid.cell_of(seg_lo), grid.cell_of(seg_hi)
    corners = []
    for bx in (0, 1):
        for by in (0, 1):
            for bz in (0, 1):
                c = np.stack([np.where(bx, chi[:, 0], clo[:, 0]), np.where(by, chi[:, 1], clo[:, 1]),
                              np.where(bz, chi[:, 2], clo[:, 2])], axis=1)
                corners.append(grid.key(c))
    keys = np.stack(corners, axis=1)  # (n, 8)
    q_all, f_all = [], []
    for k in range(8):
        q, fc = grid.lookup(keys[:, k])
        q_all.append(q); f_all.append(fc)
    q = np.concatenate(q_all); fc = np.concatenate(f_all)
    if len(grid.oversize):
        q = np.concatenate([q, np.repeat(np.arange(len(idx)), len(grid.oversize))])
        fc = np.concatenate([fc, np.tile(grid.oversize, len(idx))])
    pairs = np.unique(np.stack([q, fc], axis=1), axis=0) if len(q) else np.empty((0, 2), np.int64)
    pairs = pairs[pairs[:, 1] != idx[pairs[:, 0]]]
    dist = np.full(len(idx), np.inf)
    for s in range(0, len(pairs), 1_000_000):
        ch = pairs[s:s + 1_000_000]
        o, d, t3 = origins[ch[:, 0]], dirs[ch[:, 0]], tri[ch[:, 1]]
        e1, e2 = t3[:, 1] - t3[:, 0], t3[:, 2] - t3[:, 0]
        h = np.cross(d, e2)
        a = np.einsum("ij,ij->i", e1, h)
        ok = np.abs(a) > 1e-14
        a = np.where(ok, a, 1.0)
        sv = o - t3[:, 0]
        u = np.einsum("ij,ij->i", sv, h) / a
        qv = np.cross(sv, e1)
        w = np.einsum("ij,ij->i", d, qv) / a
        t = np.einsum("ij,ij->i", e2, qv) / a
        hit = ok & (u >= 0) & (w >= 0) & (u + w <= 1) & (t > 0) & (t < min_wall)
        if hit.any():
            np.minimum.at(dist, ch[hit, 0], t[hit])
    thin_mask = np.isfinite(dist)
    return {"sampled": int(len(idx)), "thin_faces": idx[thin_mask], "thin_dist": dist[thin_mask],
            "min_thickness": float(dist[thin_mask].min()) if thin_mask.any() else None}


# ------------------------------------------------------------------ main entry

def analyze(path: str | Path, min_wall_mm: float = 0.8, thin_wall_samples: int = 4000,
            check_intersections: bool = True, progress: Progress | None = None) -> dict[str, Any]:
    t0 = time.time()
    pg = progress or (lambda *_: None)
    pg(0.02, tr("Chargement du maillage…"))
    md = load_mesh(path)
    v, f = md.vertices, md.faces
    pg(0.15, tr("Métriques…"))
    tri, area, normals = _face_geometry(v, f)
    degenerate = np.flatnonzero(area <= (np.ptp(v, axis=0).max() ** 2) * 1e-14)
    bbox_min, bbox_max = v.min(axis=0), v.max(axis=0)
    dims = bbox_max - bbox_min
    signed_vol = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0)

    pg(0.25, tr("Topologie (arêtes)…"))
    directed, und, inverse, counts = _edges(f)
    edge_face = np.tile(np.arange(len(f)), 3)
    ecount = counts[inverse]
    boundary_mask = ecount == 1
    nonmanifold_mask = ecount > 2
    boundary_edges = np.unique(und[boundary_mask], axis=0) if boundary_mask.any() else np.empty((0, 2), np.int64)
    nm_edges = np.unique(und[nonmanifold_mask], axis=0) if nonmanifold_mask.any() else np.empty((0, 2), np.int64)

    # orientation: for 2-face edges, the directed edges must be opposite
    two = ecount == 2
    inconsistent_faces = np.array([], dtype=np.int64)
    if two.any():
        inv2 = inverse[two]
        dir2 = directed[two]
        fac2 = edge_face[two]
        order = np.argsort(inv2, kind="stable")
        inv2, dir2, fac2 = inv2[order], dir2[order], fac2[order]
        same_edge = inv2[1::2] == inv2[0::2]
        a_dir, b_dir = dir2[0::2][same_edge], dir2[1::2][same_edge]
        bad = np.all(a_dir == b_dir, axis=1)
        if bad.any():
            inconsistent_faces = np.unique(np.concatenate([fac2[0::2][same_edge][bad], fac2[1::2][same_edge][bad]]))

    pg(0.35, tr("Coques…"))
    labels = _components(len(f), edge_face, inverse, counts)
    n_shells = int(labels.max() + 1) if len(labels) else 0
    shell_sizes = np.bincount(labels) if len(labels) else np.array([])

    watertight = len(boundary_edges) == 0 and len(nm_edges) == 0
    consistent = len(inconsistent_faces) == 0
    inverted = watertight and consistent and signed_vol < 0
    volume = abs(signed_vol)

    issues: list[dict[str, Any]] = []
    overlays: dict[str, Any] = {}

    def tri_coords(face_idx: np.ndarray) -> list[float]:
        return v[f[face_idx[:MAX_OVERLAY_TRIS]]].astype(np.float32).reshape(-1).round(5).tolist()

    def edge_coords(e: np.ndarray) -> list[float]:
        return v[e[:MAX_OVERLAY_EDGES]].astype(np.float32).reshape(-1).round(5).tolist()

    if len(boundary_edges):
        issues.append({"type": "open_edges", "severity": "error", "count": int(len(boundary_edges)),
                       "message": tr("{0} arêtes ouvertes : le maillage n'est pas fermé (trous). Le volume et l'export trancheur peuvent être faux.", len(boundary_edges))})
        overlays["open_edges"] = edge_coords(boundary_edges)
    if len(nm_edges):
        issues.append({"type": "non_manifold", "severity": "error", "count": int(len(nm_edges)),
                       "message": tr("{0} arêtes non-manifold (partagées par plus de deux faces).", len(nm_edges))})
        overlays["non_manifold"] = edge_coords(nm_edges)
    if len(inconsistent_faces):
        issues.append({"type": "inconsistent_normals", "severity": "error", "count": int(len(inconsistent_faces)),
                       "message": tr("{0} faces avec une orientation incohérente (normales retournées localement).", len(inconsistent_faces))})
        overlays["inconsistent_normals"] = tri_coords(inconsistent_faces)
    if inverted:
        issues.append({"type": "inverted_normals", "severity": "warning", "count": int(len(f)),
                       "message": tr("Toutes les normales pointent vers l'intérieur (volume signé négatif).")})
    if len(degenerate):
        issues.append({"type": "degenerate_faces", "severity": "warning", "count": int(len(degenerate)),
                       "message": tr("{0} faces dégénérées (surface nulle).", len(degenerate))})
        overlays["degenerate_faces"] = tri_coords(degenerate)
    if n_shells > 1:
        small = int((shell_sizes < max(4, 0.001 * len(f))).sum())
        issues.append({"type": "multiple_shells", "severity": "info" if small == 0 else "warning",
                       "count": n_shells,
                       "message": tr("{0} coques distinctes", n_shells) + (tr(", dont {0} très petites (débris ?).", small)
                                                                       if small else ".")})

    intersections: dict[str, Any] = {"checked": False}
    if check_intersections:
        pg(0.45, tr("Auto-intersections…"))
        hit, complete = find_self_intersections(v, f, progress=lambda x, m: pg(0.45 + 0.3 * x, m))
        intersections = {"checked": True, "complete": complete, "faces": int(len(hit))}
        if len(hit):
            issues.append({"type": "self_intersections", "severity": "error", "count": int(len(hit)),
                           "message": tr("{0} faces en auto-intersection", len(hit))
                                      + ("" if complete else tr(" (analyse partielle : maillage très dense)")) + "."})
            overlays["self_intersections"] = tri_coords(hit)

    thin: dict[str, Any] = {"checked": False, "min_wall_mm": min_wall_mm}
    if watertight:
        pg(0.8, tr("Épaisseur des parois…"))
        tw = thin_wall_check(v, f, normals, area, min_wall_mm, samples=thin_wall_samples, flip=inverted)
        thin = {"checked": True, "min_wall_mm": min_wall_mm, "sampled_faces": tw["sampled"],
                "thin_faces": int(len(tw["thin_faces"])), "min_thickness_mm": tw["min_thickness"],
                "method": tr("Segments de longueur égale au seuil, lancés vers l'intérieur depuis un "
                          "échantillon de faces pondéré par la surface")}
        if len(tw["thin_faces"]):
            ratio = len(tw["thin_faces"]) / max(tw["sampled"], 1)
            issues.append({"type": "thin_walls", "severity": "warning", "count": int(len(tw["thin_faces"])),
                           "message": tr("{0} faces échantillonnées ({1:.1%}) ont une paroi < {2} mm (minimum mesuré {3:.2f} mm).", len(tw['thin_faces']), ratio, min_wall_mm, tw['min_thickness'])})
            overlays["thin_walls"] = tri_coords(tw["thin_faces"])
    else:
        thin["skipped_reason"] = tr("Maillage non fermé : l'épaisseur ne peut pas être mesurée de façon fiable.")

    score = 100
    for i in issues:
        score -= {"error": 25, "warning": 10, "info": 0}[i["severity"]]
    printable = watertight and consistent and not intersections.get("faces")
    pg(1.0, tr("Terminé"))
    return {
        "file": Path(path).name,
        "units_assumed": "mm",
        "metrics": {
            "triangles": int(len(f)), "vertices": int(len(v)), "source_vertices": md.source_vertices,
            "bbox_min": bbox_min.round(4).tolist(), "bbox_max": bbox_max.round(4).tolist(),
            "dimensions_mm": dims.round(4).tolist(),
            "surface_area_mm2": float(area.sum()),
            "volume_mm3": volume, "volume_cm3": volume / 1000.0,
            "volume_reliable": bool(watertight and consistent),
            "shells": n_shells,
        },
        "checks": {
            "watertight": bool(watertight), "consistent_orientation": bool(consistent),
            "inverted_normals": bool(inverted), "open_edges": int(len(boundary_edges)),
            "non_manifold_edges": int(len(nm_edges)), "degenerate_faces": int(len(degenerate)),
            "self_intersections": intersections, "thin_walls": thin,
        },
        "issues": issues,
        "score": max(0, score),
        "printable": bool(printable),
        "elapsed_s": round(time.time() - t0, 2),
        "overlays_available": sorted(overlays.keys()),
        "_overlays": overlays,
    }
