"""Mesh repair for STL / OBJ / 3MF models.

Steps (each one reported with what it actually changed):
  1. weld coincident vertices
  2. remove degenerate (zero-area) and duplicate faces
  3. non-manifold edges: keep the two largest faces on each such edge, remove the
     others (the resulting openings are closed by step 5)
  4. remove isolated debris (optional): small shells (size below a % of the model) that have
     few faces or a negligible volume (< 0.1 % of the main part)
  5. fill holes: every boundary loop is triangulated (ear clipping on the loop's
     best-fit plane, or a fan around its centroid when the projection is not a
     simple polygon), with the winding of the surrounding faces
  6. orientation: consistent winding inside each shell; outer shells outward,
     shells enclosed in another one (hollowing cavities) inward
  7. merge overlapping shells (optional): boolean union of the closed shells
     with manifold3d, cavities subtracted — removes the intersections *between*
     shells

Not repaired: intersections of a shell with itself, wall thickness, and the
shape of large holes (a filled hole is closed with a flat or fan surface, not
reconstructed). The repaired mesh is re-analysed so the result is measured,
not assumed. The original file is never modified.

Dependencies: numpy and trimesh (MIT), manifold3d (Apache-2.0).
"""
from __future__ import annotations

import time
from typing import Any, Callable

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from .analysis import _components, _edges, load_mesh, merge_vertices
from ..core.i18n import tr

Progress = Callable[[float, str], None]
MAX_EAR_LOOP = 3000      # longer loops are closed with a centroid fan (ear clipping is O(n²))


class RepairOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fix_non_manifold: bool = True
    remove_debris: bool = True
    debris_max_faces_pct: float = Field(default=0.5, ge=0, le=20)    # % of the model's faces
    debris_max_size_pct: float = Field(default=5.0, ge=0, le=50)     # % of the model's bounding diagonal
    fill_holes: bool = True
    max_hole_edges: int = Field(default=0, ge=0)                     # 0 = no limit
    fix_normals: bool = True
    merge_shells: bool = True


# ------------------------------------------------------------------ helpers

def _area(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    t = v[f]
    return 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)


def _drop_unused(v: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(f) == 0:
        return v[:0], f
    used, inv = np.unique(f.reshape(-1), return_inverse=True)
    return v[used], inv.reshape(-1, 3)


def _signed_volume(v: np.ndarray, f: np.ndarray) -> float:
    t = v[f]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def _labels(f: np.ndarray) -> np.ndarray:
    _, _, inverse, counts = _edges(f)
    return _components(len(f), np.tile(np.arange(len(f)), 3), inverse, counts)


def boundary_loops(f: np.ndarray) -> list[list[int]]:
    """Closed loops of boundary edges, following the direction they have in their face."""
    directed, und, inverse, counts = _edges(f)
    b = directed[counts[inverse] == 1]
    nxt: dict[int, list[int]] = {}
    for a, c in b.tolist():
        nxt.setdefault(a, []).append(c)
    loops: list[list[int]] = []
    # walk the boundary; when the walk comes back to a vertex already on the path (holes touching at a
    # vertex, "figure 8"), the part since that vertex is a complete loop: cut it out and continue
    for start in list(nxt):
        while nxt.get(start):
            path, pos, cur = [start], {start: 0}, start
            while nxt.get(cur):
                n = nxt[cur].pop()
                if n in pos:
                    k = pos[n]
                    loop = path[k:]
                    if len(loop) >= 3:
                        loops.append(loop)
                    for x in loop[1:]:
                        pos.pop(x, None)
                    path = path[:k + 1]
                    cur = n
                else:
                    pos[n] = len(path)
                    path.append(n)
                    cur = n
    return loops


def _ear_clip(pts: np.ndarray) -> list[tuple[int, int, int]] | None:
    """Triangulate a simple 2D polygon (indices into pts, polygon order kept). None if it fails."""
    n = len(pts)
    idx = list(range(n))
    area2 = float(np.sum(pts[:, 0] * np.roll(pts[:, 1], -1) - np.roll(pts[:, 0], -1) * pts[:, 1]))
    if abs(area2) < 1e-18:
        return None
    sign = 1.0 if area2 > 0 else -1.0
    tris: list[tuple[int, int, int]] = []

    def cross(o, a, b):  # noqa: ANN001
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    guard = 0
    while len(idx) > 3 and guard < 4 * n * n:
        guard += 1
        m = len(idx)
        clipped = False
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if sign * cross(a, b, c) <= 1e-15:
                continue  # reflex or flat corner
            inside = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                p = pts[j]
                if (sign * cross(a, b, p) >= 0 and sign * cross(b, c, p) >= 0 and sign * cross(c, a, p) >= 0):
                    inside = True
                    break
            if inside:
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            clipped = True
            break
        if not clipped:
            return None
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def _fill_loop(v: np.ndarray, loop: list[int]) -> tuple[np.ndarray, np.ndarray, str]:
    """New faces (and possibly one new vertex) closing a boundary loop.
    The loop follows its edges' direction in the existing faces, so the patch uses the reverse."""
    poly = list(reversed(loop))
    p = v[poly]
    if len(poly) == 3:
        return np.array([poly], dtype=np.int64), v[:0], "triangle"
    center = p.mean(axis=0)
    if len(poly) <= MAX_EAR_LOOP:
        q = p - center
        _, _, vt = np.linalg.svd(q, full_matrices=False)
        pts2 = q @ vt[:2].T
        tris = _ear_clip(pts2)
        if tris:
            return np.array([[poly[a], poly[b], poly[c]] for a, b, c in tris], dtype=np.int64), v[:0], "plan"
    ci = len(v)
    faces = np.array([[poly[k], poly[(k + 1) % len(poly)], ci] for k in range(len(poly))], dtype=np.int64)
    return faces, center[None, :], "éventail"


def _point_in_mesh(point: np.ndarray, v: np.ndarray, f: np.ndarray) -> bool:
    """Parity of crossings of a ray (slightly skewed axis) with a closed shell."""
    d = np.array([1.0, 0.3713, 0.1931])
    d /= np.linalg.norm(d)
    t = v[f]
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-14
    inv = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
    s = point - t[:, 0]
    u = inv * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    w = inv * (q @ d)
    dist = inv * np.einsum("ij,ij->i", e2, q)
    hit = ok & (u >= 0) & (w >= 0) & (u + w <= 1) & (dist > 1e-9)
    return bool(hit.sum() % 2 == 1)


# ------------------------------------------------------------------ main

def repair_arrays(v: np.ndarray, f: np.ndarray, opts: RepairOptions | None = None,
                  progress: Progress | None = None) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], list[str]]:
    """Returns (vertices, faces, operations, warnings)."""
    import trimesh

    o = opts or RepairOptions()
    pg = progress or (lambda *_: None)
    ops: list[dict[str, Any]] = []
    warnings: list[str] = []

    def op(key: str, label: str, count: int, detail: str = "") -> None:
        ops.append({"step": key, "label": label, "count": int(count), "detail": detail})

    n0 = len(v)
    pg(0.05, tr("Soudure des sommets…"))
    v, f = merge_vertices(v, f)
    op("weld", tr("Sommets confondus soudés"), n0 - len(v))

    pg(0.12, tr("Faces dégénérées et doublons…"))
    diag = float(np.linalg.norm(np.ptp(v, axis=0))) or 1.0
    collapsed = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 0] == f[:, 2])
    tiny = _area(v, f) <= (diag ** 2) * 1e-14
    bad = collapsed | tiny
    f = f[~bad]
    op("degenerate", tr("Faces dégénérées supprimées"), int(bad.sum()))
    key = np.sort(f, axis=1)
    _, first = np.unique(key, axis=0, return_index=True)
    dup = len(f) - len(first)
    f = f[np.sort(first)]
    op("duplicates", tr("Faces en double supprimées"), dup)

    if o.fix_non_manifold:
        pg(0.2, tr("Arêtes non-manifold…"))
        removed_total = 0
        for _ in range(5):
            directed, und, inverse, counts = _edges(f)
            nm = np.flatnonzero(counts > 2)
            if len(nm) == 0:
                break
            face_of = np.tile(np.arange(len(f)), 3)
            area = _area(v, f)
            # faces whose other edges are also open or non-manifold are the stray ones (fins,
            # internal walls): on each non-manifold edge keep the two best-connected faces
            bad_edges = np.bincount(face_of, weights=(counts[inverse] != 2), minlength=len(f))
            sel = np.isin(inverse, nm)
            e_idx, fa = inverse[sel], face_of[sel]
            order = np.lexsort((-area[fa], bad_edges[fa], e_idx))
            e_idx, fa = e_idx[order], fa[order]
            rank = np.arange(len(e_idx)) - np.searchsorted(e_idx, e_idx)
            drop = np.unique(fa[rank >= 2])
            if len(drop) == 0:
                break
            f = np.delete(f, drop, axis=0)
            removed_total += len(drop)
        op("non_manifold", tr("Faces retirées sur des arêtes non-manifold"), removed_total,
           tr("Les ouvertures créées sont refermées à l'étape « trous ».") if removed_total else "")

    if o.remove_debris and len(f):
        pg(0.3, tr("Débris isolés…"))
        labels = _labels(f)
        sizes = np.bincount(labels)
        removed_shells = 0
        removed_faces = 0
        if len(sizes) > 1:
            keep = np.ones(len(f), bool)
            vols = np.array([abs(_signed_volume(v, f[labels == lab])) for lab in range(len(sizes))])
            biggest = int(np.argmax(vols)) if vols.max() > 0 else int(sizes.argmax())
            for lab in range(len(sizes)):
                if lab == biggest:
                    continue
                fi = labels == lab
                pts = v[np.unique(f[fi])]
                size = float(np.linalg.norm(np.ptp(pts, axis=0)))
                few_faces = sizes[lab] <= len(f) * o.debris_max_faces_pct / 100
                tiny_volume = vols[lab] <= vols[biggest] * 1e-3
                if size <= diag * o.debris_max_size_pct / 100 and (few_faces or tiny_volume):
                    keep &= ~fi
                    removed_shells += 1
                    removed_faces += int(sizes[lab])
            f = f[keep]
        op("debris", tr("Débris isolés supprimés"), removed_shells,
           f"{removed_faces} faces" if removed_shells else "")

    orig_faces = f.copy()   # for counting reoriented faces (same face order until holes are filled)
    if o.fill_holes and len(f):
        # hole outlines are followed along the faces' winding: make it consistent first
        m0 = trimesh.Trimesh(v, f, process=False)
        trimesh.repair.fix_winding(m0)
        f = np.asarray(m0.faces, dtype=np.int64)
        pg(0.4, tr("Fermeture des trous…"))
        loops = boundary_loops(f)
        filled, skipped, fans, largest = 0, 0, 0, 0
        new_v, new_f = [v], [f]
        nv = len(v)
        for loop in loops:
            if o.max_hole_edges and len(loop) > o.max_hole_edges:
                skipped += 1
                continue
            faces, extra, how = _fill_loop(v, loop)
            if len(extra):
                faces = np.where(faces == len(v), nv, faces)
                new_v.append(extra)
                nv += len(extra)
            new_f.append(faces)
            filled += 1
            fans += how == "éventail"
            largest = max(largest, len(loop))
        v, f = np.vstack(new_v), np.vstack(new_f)
        detail = []
        if filled:
            detail.append(tr("plus grand : {0} arêtes", largest))
        if fans:
            detail.append(tr("{0} fermé(s) en éventail autour du centre (trou non plan)", fans))
        if skipped:
            detail.append(tr("{0} trop grand(s), laissé(s) ouvert(s)", skipped))
        op("holes", tr("Trous fermés"), filled, " · ".join(detail))
        if fans:
            warnings.append(tr("Certains trous n'étaient pas plans : ils sont fermés par une surface en éventail. "
                            "Vérifiez visuellement ces zones."))


    if o.fix_normals and len(f):
        pg(0.55, tr("Orientation des faces…"))
        m = trimesh.Trimesh(v, f, process=False)
        trimesh.repair.fix_winding(m)
        f = np.asarray(m.faces, dtype=np.int64)
        labels = _labels(f)
        shells = [np.flatnonzero(labels == k) for k in range(int(labels.max()) + 1)]
        closed = [_is_closed(f[s]) for s in shells]
        vols = [abs(_signed_volume(v, f[s])) for s in shells]
        cavities = 0
        inverted = 0
        check_nesting = len(shells) <= 200
        if not check_nesting:
            warnings.append(tr("{0} coques : l'imbrication n'est pas vérifiée, toutes sont orientées vers l'extérieur (une cavité d'évidement serait remplie).", len(shells)))
        for k, s in enumerate(shells):
            if not closed[k]:
                continue
            probe = v[f[s[0], 0]]
            depth = sum(1 for j in range(len(shells)) if check_nesting and j != k and closed[j]
                        and vols[j] > vols[k] and _point_in_mesh(probe, v, f[shells[j]]))
            inside = depth % 2 == 1          # a part inside a cavity is a solid again
            want_positive = not inside
            cavities += inside
            if (_signed_volume(v, f[s]) > 0) != want_positive:
                f[s] = f[s][:, ::-1]
                inverted += 1
        flipped = int((~_same_cycle(orig_faces, f[:len(orig_faces)])).sum())
        detail = [tr("{0} coque(s) entière(s) retournée(s)", inverted)] if inverted else []
        if cavities:
            detail.append(tr("{0} cavité(s) intérieure(s) gardée(s) orientée(s) vers l'intérieur", cavities))
        op("normals", tr("Faces réorientées"), flipped, " · ".join(detail))

    if o.merge_shells and len(f):
        pg(0.7, tr("Fusion des coques qui se chevauchent…"))
        v, f, merged, msg = _merge_shells(v, f)
        if msg:
            warnings.append(msg)
        op("merge", tr("Coques fusionnées (union booléenne)"), merged,
           tr("Supprime les intersections entre coques") if merged else "")

    v, f = _drop_unused(v, f)
    pg(0.85, tr("Réparation terminée"))
    return v, f, ops, warnings


def _same_cycle(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """True where face b has the same vertex cycle (same winding) as face a."""
    return ((a == b).all(axis=1) | (a == np.roll(b, 1, axis=1)).all(axis=1)
            | (a == np.roll(b, 2, axis=1)).all(axis=1))


def _is_closed(f: np.ndarray) -> bool:
    _, _, inverse, counts = _edges(f)
    return bool(len(counts)) and bool((counts == 2).all())


def _merge_shells(v: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray, int, str]:
    """Union of overlapping closed shells (cavities, oriented inward, are subtracted)."""
    labels = _labels(f)
    n = int(labels.max()) + 1
    if n < 2:
        return v, f, 0, ""
    try:
        import manifold3d as mf
    except ImportError:
        return v, f, 0, tr("Fusion des coques indisponible (bibliothèque manifold3d absente).")
    if n > 200:
        return v, f, 0, tr("{0} coques : fusion non tentée (trop de coques séparées).", n)
    shells, untouched = [], []
    for k in range(n):
        vv, ff = _drop_unused(v, f[labels == k])
        if not _is_closed(ff):
            untouched.append((vv, ff))
            continue
        neg = _signed_volume(vv, ff) < 0
        mesh = mf.Mesh(vert_properties=np.ascontiguousarray(vv, dtype=np.float32),
                       tri_verts=np.ascontiguousarray((ff[:, ::-1] if neg else ff), dtype=np.uint32))
        man = mf.Manifold(mesh)
        if man.status() != mf.Error.NoError or man.is_empty():
            untouched.append((vv, ff))
            continue
        shells.append((vv, ff, man, abs(_signed_volume(vv, ff))))
    if len(shells) < 2:
        return v, f, 0, ""
    # nesting depth: even = solid, odd = cavity; booleans applied level by level from the outside in
    depth = []
    for k, (vv, ff, _, vol) in enumerate(shells):
        depth.append(sum(1 for j, (v2, f2, _, vol2) in enumerate(shells)
                         if j != k and vol2 > vol and _point_in_mesh(vv[0], v2, f2)))
    result = None
    for d in range(max(depth) + 1):
        level = [shells[k][2] for k in range(len(shells)) if depth[k] == d]
        if not level:
            continue
        u = mf.Manifold.batch_boolean(level, mf.OpType.Add) if len(level) > 1 else level[0]
        result = u if result is None else (result - u if d % 2 else result + u)
    assert result is not None
    out = result.to_mesh()
    rv = np.asarray(out.vert_properties, dtype=np.float64)[:, :3]
    rf = np.asarray(out.tri_verts, dtype=np.int64)
    if len(rf) == 0:
        return v, f, 0, tr("La fusion des coques a produit un maillage vide : étape annulée.")
    merged = len(shells) - len(result.decompose()) - sum(1 for d in depth if d % 2)
    parts_v, parts_f, off = [rv], [rf], len(rv)
    for vv, ff in untouched:
        parts_v.append(vv)
        parts_f.append(ff + off)
        off += len(vv)
    msg = ""
    if untouched:
        msg = tr("{0} coque(s) encore ouverte(s) ou invalide(s) n'ont pas pu être fusionnée(s).", len(untouched))
    return np.vstack(parts_v), np.vstack(parts_f), max(0, merged), msg


def repair_file(src: str, dest: str, opts: RepairOptions | None = None,
                progress: Progress | None = None) -> dict[str, Any]:
    import trimesh

    t0 = time.time()
    pg = progress or (lambda *_: None)
    pg(0.02, tr("Chargement…"))
    md = load_mesh(src)
    v, f, ops, warnings = repair_arrays(md.vertices, md.faces, opts, progress)
    if len(f) == 0:
        raise ValueError(tr("La réparation n'a laissé aucune face : modèle inutilisable."))
    trimesh.Trimesh(v, f, process=False).export(dest, file_type="stl")
    return {"operations": ops, "warnings": warnings, "triangles": int(len(f)), "vertices": int(len(v)),
            "elapsed_s": round(time.time() - t0, 2)}
