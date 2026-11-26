"""Benchmark of the mechanical simulation (gmsh + CalculiX) on three reference parts.

    python scripts/bench_simulation.py [out_dir] [case ...]

case = beam | bracket | gear, optionally "@size" (mesh size in mm) or ":quality"
(fast | balanced | precise), e.g. beam@1.5 bracket:precise. Default: every part at every level.
Each run uses a fresh data folder (no cache). Prints one JSON line per run: total time, time per
step, element count, peak memory of the solver process, results. See docs/simulation.md.
"""
from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "backend"
CASES = {
    "beam": dict(fixed_side="x-", load_side="x+", force_n=[0, 0, -100]),
    "bracket": dict(fixed_side="z-", load_side="z+", force_n=[50, 0, -200]),
    "gear": dict(fixed_side="z-", load_side="z+", force_n=[0, 0, -500]),
}


def make_models(out: Path) -> None:
    import manifold3d as m3d
    import numpy as np
    import trimesh

    def save(man, name):
        mesh = man.to_mesh()
        trimesh.Trimesh(np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts)).export(out / f"{name}.stl")
    # cantilever 100 x 10 x 10 mm (analytical tip deflection F L³ / 3 E I = 13.33 mm)
    save(m3d.Manifold.cube([100, 10, 10]), "beam")
    # L bracket 5 mm thick with two holes (sharp inner corner, curved faces)
    b = m3d.Manifold.cube([60, 40, 5]) + m3d.Manifold.cube([5, 40, 50])
    for y in (12, 28):
        b = b - m3d.Manifold.cylinder(20, 3, 3, 48).translate([40, y, -5])
    save(b, "bracket")
    # gear-like disc 8 mm thick: 24 teeth, bore and 6 holes (many small features)
    g = m3d.Manifold.cylinder(8, 30, 30, 96)
    for k in range(24):
        a = 2 * np.pi * k / 24
        g = g + m3d.Manifold.cube([6, 6, 8]).translate([-3, -3, 0]).rotate([0, 0, np.degrees(a)]).translate(
            [31 * np.cos(a), 31 * np.sin(a), 0])
    g = g - m3d.Manifold.cylinder(20, 8, 8, 64).translate([0, 0, -5])
    for k in range(6):
        a = 2 * np.pi * k / 6
        g = g - m3d.Manifold.cylinder(20, 4, 4, 32).translate([18 * np.cos(a), 18 * np.sin(a), -5])
    save(g, "gear")


def run_one(out: Path, case: str) -> dict:
    sys.path.insert(0, str(ROOT))
    os.environ["PRINTOS_DATA_DIR"] = tempfile.mkdtemp(prefix="printos-bench-")
    from printos.core.db import init_db
    from printos.simulation import fea
    init_db()
    name, extra = case, {}
    if "@" in case:
        name, size = case.split("@")
        extra["mesh_size_mm"] = float(size)
    elif ":" in case:
        name, q = case.split(":")
        extra["quality"] = q
    p = fea.SimParams(youngs_modulus_mpa=3000, poisson_ratio=0.35, strength_mpa=50, **CASES[name], **extra)
    r = fea.run_static(out / f"{name}.stl", p)
    res = r["results"]
    return {"case": case, "total_s": r["elapsed_s"], "timings": r.get("timings"), "elements": r["mesh"]["elements"],
            "nodes": r["mesh"]["nodes"], "mesh_size_mm": round(r["mesh"]["mesh_size_mm"], 3),
            "solver": (r.get("solver") or {}).get("name"),
            "solver_peak_mb": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024,
            "u_max_mm": float(f"{res['displacement_max_mm']:.6g}"), "vm_max_mpa": round(res["von_mises_max_mpa"], 4),
            "vm_p99_mpa": round(res["von_mises_p99_mpa"], 4)}


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--one":
        print(json.dumps(run_one(Path(sys.argv[2]), sys.argv[3])))
        sys.exit(0)
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="printos-bench-models-"))
    out.mkdir(parents=True, exist_ok=True)
    make_models(out)
    cases = sys.argv[2:] or [f"{n}:{q}" for q in ("fast", "balanced", "precise") for n in CASES]
    for c in cases:   # one process per run: memory figures are per run
        subprocess.run([sys.executable, __file__, "--one", str(out), c], check=False)
