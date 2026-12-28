# Mechanical simulation (gmsh + CalculiX)

Linear static analysis of a model: one side of its bounding box is clamped, a force is spread over another side. gmsh builds a mesh of quadratic tetrahedra (C3D10), CalculiX solves it. Results are indicative (isotropic material, small strains, no print anisotropy).

Where to find it: **3D Studio › Simulation**, and the AI assistant (`run_simulation`).

## Accuracy levels

When no mesh size is typed, the size comes from the part itself. 2·volume / area estimates the wall thickness: it is exact for a plate and gives half the side for a square bar, so it errs on the thin side. The size is chosen to put a number of elements across that thickness, and is then limited by a maximum element count:

| Level | Elements across the wall | Max. elements | Use |
|---|---|---|---|
| Fast | 1.25 | 30 000 | Order of magnitude, a few seconds |
| Balanced (default) | 2 | 120 000 | Displacement within ~0.5 % of the fine reference on the test parts |
| Precise | 3.5 | 380 000 | Local stresses (holes, corners), takes longer |

A size typed by hand overrides the level. The result shows the size used, the element count, the solver and the **time of each step** (surface, mesh, CalculiX input, solve, reading, post-processing).

## How it was made faster

Measured on three parts (`scripts/bench_simulation.py`), Linux, 4 cores. E = 3000 MPa and ν = 0.35 for every part:
- **beam:** 100 × 10 × 10 mm cantilever, 100 N at the tip;
- **bracket:** 5 mm L bracket with two holes, 200 N + 50 N;
- **gear:** 8 mm disc with 24 teeth, a bore and 6 holes, 500 N.

| Step | Before | After |
|---|---|---|
| 3D mesher | gmsh Delaunay | gmsh **HXT** on one thread (same element quality, 2.6× faster on the gear at 1 mm: 5.7 → 2.2 s), Delaunay kept as a fallback |
| Solver | Direct (SPOOLES) whatever the size | Direct up to 100 000 nodes or when its memory does not fit, **iterative** (preconditioned conjugate gradient) above it: 7× less memory and 3× faster on the fine gear |
| Threads | `OMP_NUM_THREADS` = half the cores, so the direct solver ran on several threads | Iterative solver, assembly and results on every core. Direct solver on **one thread**: on several threads it is not reproducible (see below) |
| Writing the CalculiX input | Python loop | numpy (`savetxt`) |
| Reading the results | Regex per line: 3.1 s for 544 000 integration points | numpy on whole sections: 0.9 s. The old line reader is kept as a fallback |
| Repeated runs | Everything recomputed | Mesh cached per surface and size. A solved case is **reused when only the force magnitude or Young's modulus changes** (exact in linear elasticity: stress ∝ F, displacement ∝ F / E) |
| Solver files | Kept (2–10 MB per run) | Deleted after reading: the results are in `result.json` and in the cache (last 12 meshes and 12 solutions) |

### Same mesh, before / after

| Case | Elements | Before | After | Solver memory before → after | Tip deflection before → after |
|---|---|---|---|---|---|
| beam, 5 mm | 640 | 1.5 s | 0.4 s | 97 → 98 MB | 13.306 → 13.308 mm |
| bracket, 3 mm | 5 600 | 1.5 s | 1.6 s | 130 → 105 MB | 1.3168 → 1.3234 mm |
| gear, 3.4 mm | 13 700 | 4.0 s | 3.9 s | 307 → 215 MB | 6.0 × 10⁻⁴ → 6.03 × 10⁻⁴ mm |
| beam, 1.5 mm | 14 500 | 6.3 s | 5.9 s | 581 → 353 MB | 13.043 → 13.064 mm |
| bracket, 1.5 mm | 32 000 | 15.3 s | 14.5 s | 1 338 → 746 MB | 1.3425 → 1.3418 mm |
| gear, 1 mm | 137 000 | **116.7 s** | **40.2 s** | **7 556 → 1 074 MB** | 6.1 × 10⁻⁴ → 6.07 × 10⁻⁴ mm |

"Before" displacements of the gear were recorded with 5 decimals only. The meshes are not bit for bit the same: HXT and Delaunay place their nodes differently, hence the small differences. On the fine gear, the direct and the iterative solver were compared on the same input file: maximum displacement within 0.006 %, maximum von Mises stress within 0.05 %.

Up to ~30 000 elements, the time is mostly CalculiX itself (factorization on one thread). The gain there is in memory and in repeated runs.

### Repeated runs (same part)

| Change | Gear, 1 mm | Bracket, 1.5 mm |
|---|---|---|
| First run | 38.9 s | 13.4 s |
| Force × 2 and another E | **0.12 s**, same digits as a full solve | **0.05 s**, same digits |
| Another force direction | 39.9 s: mesh reused, new solve | 13.3 s |

### Accuracy levels compared with a fine reference

The references use a very fine mesh: 0.7 mm for the beam (126 000 elements), 0.9 mm for the bracket (129 000), 0.8 mm for the gear (236 000).

| Part | Level | Time | Elements | Tip deflection (error) | von Mises 99th percentile (error) |
|---|---|---|---|---|---|
| beam | old default (1/20 of the size) | 1.5 s | 640 | 13.306 mm (+2.4 %) | 54.29 MPa (+3.0 %) |
| beam | fast | 0.5 s | 1 300 | 13.313 mm (+2.5 %) | 51.82 MPa (−1.7 %) |
| beam | balanced | 1.4 s | 4 300 | 13.012 mm (+0.17 %) | 52.20 MPa (−0.9 %) |
| beam | precise | 8.9 s | 18 800 | 13.040 mm (+0.38 %) | 52.84 MPa (+0.3 %) |
| beam | reference | — | 126 000 | 12.990 mm (analytical, beam theory: 13.33 mm) | 52.69 MPa |
| bracket | old default | 1.5 s | 5 600 | 1.3168 mm (−1.9 %) | 9.60 MPa (−12.9 %) |
| bracket | fast | 1.2 s | 4 300 | 1.3152 mm (−2.0 %) | 9.26 MPa (−16.0 %) |
| bracket | balanced | 4.5 s | 14 000 | 1.3377 mm (−0.36 %) | 10.69 MPa (−3.0 %) |
| bracket | precise | 45.1 s | 60 000 | 1.3432 mm (+0.05 %) | 10.94 MPa (−0.7 %) |
| bracket | reference | — | 129 000 | 1.3425 mm | 11.02 MPa |
| gear | old default | 4.0 s | 13 800 | 6.0 × 10⁻⁴ mm (rounded) | 0.254 MPa (+9 %) |
| gear | fast | 4.1 s | 13 600 | 6.03 × 10⁻⁴ mm (−0.7 %) | 0.254 MPa (+9 %) |
| gear | balanced | 9.4 s | 25 700 | 6.04 × 10⁻⁴ mm (−0.5 %) | 0.249 MPa (+7 %) |
| gear | precise | 23.5 s | 82 300 | 6.07 × 10⁻⁴ mm (−0.05 %) | 0.239 MPa (+2.6 %) |
| gear | reference | — | 236 000 | 6.07 × 10⁻⁴ mm | 0.233 MPa |

"Balanced" is the default. It costs a few more seconds than the old default on parts with thin walls, which the old default under-meshed: 3 mm elements in a 5 mm wall. In exchange, its stress error drops from −13 % to −3 % on the bracket.

The maximum von Mises value is not used to compare levels. It sits on a single integration point at the clamped edge or at a sharp corner (a singularity) and keeps growing as the mesh gets finer. This is why the result also shows the 99th percentile.

## Reliability

- **Direct solver on one thread.** The same input file, solved 12 times with the multithreaded direct solver (`CCX_NPROC_EQUATION_SOLVER` = 4, CalculiX 2.21), gave 12 different results. Some were plainly wrong: tip deflection 0.25 mm or 12.8 mm instead of 13.03 mm, peak stress 3 156 MPa instead of 80 MPa. There was no error message, and the total reaction force was still correct. On one thread, and for the assembly, the results and the iterative solver on 4 threads, 12 runs out of 12 were bitwise identical. The old setting (`OMP_NUM_THREADS` = 2, the default thread count of the direct solver) was exposed to the same issue.
- **Same mesh on every run.** gmsh runs on one thread: HXT on 4 threads gave 5 different meshes in 5 runs, for 0.4 s saved.
- **Fallbacks.** If one solver fails (no convergence, not enough memory), the other is tried and the result says which one was used. If HXT refuses the surface, Delaunay is tried; a surface that is still refused gives the "Repair" message.
- **Exact reuse only.** A stored solution is reused only for the same surface, mesh size, element order, supports, load zone, Poisson ratio and force direction. Everything else is solved again.

- **Every closed part is read.** gmsh could not open some simple parts with a corner at the origin (20 of 190 boxes and cylinders tried), because the header of the file it was given was empty. The header now holds a text: 190 of 190.

## Past runs

The panel lists the simulations already made for the part: open one again, or delete it. From PRINT OS Cloud, the same panel has them computed by a computer of the workshop ([how](saas/architecture.md#simulation)).

## Settings

- CalculiX (`ccx`) is not bundled. Install it separately (calculix.de, or the one shipped with PrePoMax on Windows) and give its path in **Settings › Simulation**, or put it on the `PATH`.
- The cache lives in `simulation/_cache` in the data folder. It is not included in backups and is rebuilt when needed.

[← Back to the README](../README.md)
