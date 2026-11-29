"""Layer preview of a G-code file: the extrusion moves, by layer and by feature, in a compact binary form.

Read from the G-code itself (any FDM slicer's output, OrcaSlicer's comments used when present):
- G0/G1 moves, G2/G3 arcs (I/J, split into short chords), G90/G91, M82/M83, G92;
- a move extrudes when E goes forward (absolute or relative extrusion);
- layers from ";LAYER_CHANGE" + ";Z:" comments (OrcaSlicer, PrusaSlicer), "; CHANGE_LAYER" + "; Z_HEIGHT:"
  (OrcaSlicer and Bambu Studio for Bambu Lab printers) or ";LAYER:" (Cura), else from a Z change between
  extrusions;
- feature from ";TYPE:" or "; FEATURE:" comments; Cura's names are mapped to the same features.
Travel moves are left out. Consecutive collinear moves of the same feature are merged; above
MAX_SEGMENTS the preview keeps every n-th move of each layer and says it is simplified.

Binary layout returned to the interface (little endian):
  uint32 header length, JSON header (padded to 4 bytes),
  float32[segments * 6] positions (x0, y0, z0, x1, y1, z1), uint8[segments] feature index.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np

MAX_SEGMENTS = 1_500_000
FORMAT_VERSION = 2

# Cura's ";TYPE:" names -> the OrcaSlicer names the interface colours
CURA_TYPES = {"WALL-OUTER": "Outer wall", "WALL-INNER": "Inner wall", "FILL": "Sparse infill",
              "SKIN": "Top surface", "SUPPORT": "Support", "SUPPORT-INTERFACE": "Support interface",
              "SKIRT": "Skirt", "PRIME-TOWER": "Prime tower"}


def _words(line: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for w in line.split()[1:]:
        if len(w) > 1 and w[0].isalpha():
            try:
                out[w[0].upper()] = float(w[1:])
            except ValueError:
                pass
    return out


def parse(path: Path) -> dict[str, Any]:
    types: list[str] = []
    type_idx: dict[str, int] = {}
    segs: list[tuple[float, float, float, float, float, float, int]] = []
    layer_starts: list[tuple[int, float]] = []
    x = y = z = e = 0.0
    abs_xyz, abs_e = True, True
    cur_type = -1
    pending_layer = False
    marker_layers = False
    last_extrude_z: float | None = None
    layer_z: float | None = None
    first_fold = False

    def tindex(name: str) -> int:
        if name not in type_idx:
            type_idx[name] = len(types)
            types.append(name)
        return type_idx[name]

    def new_layer(zv: float) -> None:
        if layer_starts and layer_starts[-1][0] == len(segs):
            layer_starts[-1] = (len(segs), zv)          # empty layer: replaced
        else:
            layer_starts.append((len(segs), zv))

    def add(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> None:
        nonlocal pending_layer, last_extrude_z
        t = cur_type if cur_type >= 0 else tindex("Other")
        if pending_layer or not layer_starts:
            new_layer(layer_z if layer_z is not None else z1)
            pending_layer = False
        elif not marker_layers and last_extrude_z is not None and abs(z1 - last_extrude_z) > 1e-6:
            new_layer(z1)
        last_extrude_z = z1
        if segs:
            px0, py0, pz0, px1, py1, pz1, pt = segs[-1]
            if pt == t and px1 == x0 and py1 == y0 and pz1 == z0 == z1 and len(segs) > layer_starts[-1][0]:
                # same direction: extend the previous segment
                ax, ay, bx, by = px1 - px0, py1 - py0, x1 - x0, y1 - y0
                cross = ax * by - ay * bx
                if abs(cross) <= 1e-4 * math.hypot(ax, ay) * math.hypot(bx, by) + 1e-12 and ax * bx + ay * by > 0:
                    segs[-1] = (px0, py0, pz0, x1, y1, z1, t)
                    return
        segs.append((x0, y0, z0, x1, y1, z1, t))

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line[0] == ";":
                c = line[1:].lstrip()   # "; FEATURE: x" (Bambu Lab profiles) as well as ";TYPE:x"
                if c.startswith(("TYPE:", "FEATURE:")):
                    name = c.split(":", 1)[1].strip()
                    cur_type = tindex(CURA_TYPES.get(name, name) or "Other")
                elif c.startswith(("LAYER_CHANGE", "CHANGE_LAYER", "LAYER:")):
                    # moves before the first marker (purge line of the start G-code) belong to the first layer
                    first_fold = not marker_layers and bool(layer_starts)
                    marker_layers, pending_layer = True, not first_fold
                elif c.startswith(("Z:", "Z_HEIGHT:")):
                    try:
                        layer_z = float(c.split(":", 1)[1])
                    except ValueError:
                        pass
                    if first_fold and layer_starts:
                        layer_starts[-1] = (layer_starts[-1][0], layer_z)
                        first_fold = False
                continue
            code = line.split(";", 1)[0].strip()
            if not code:
                continue
            head = code.split(None, 1)[0].upper()
            if head in ("G0", "G1", "G00", "G01"):
                w = _words(code)
                nx = (w["X"] if abs_xyz else x + w["X"]) if "X" in w else x
                ny = (w["Y"] if abs_xyz else y + w["Y"]) if "Y" in w else y
                nz = (w["Z"] if abs_xyz else z + w["Z"]) if "Z" in w else z
                extrude = False
                if "E" in w:
                    ne = w["E"] if abs_e else e + w["E"]
                    extrude = ne > e + 1e-9
                    e = ne
                if extrude and (nx != x or ny != y):
                    add(x, y, z, nx, ny, nz)
                x, y, z = nx, ny, nz
            elif head in ("G2", "G3", "G02", "G03"):
                w = _words(code)
                nx = (w["X"] if abs_xyz else x + w["X"]) if "X" in w else x
                ny = (w["Y"] if abs_xyz else y + w["Y"]) if "Y" in w else y
                nz = (w["Z"] if abs_xyz else z + w["Z"]) if "Z" in w else z
                extrude = False
                if "E" in w:
                    ne = w["E"] if abs_e else e + w["E"]
                    extrude = ne > e + 1e-9
                    e = ne
                cx, cy = x + w.get("I", 0.0), y + w.get("J", 0.0)
                r = math.hypot(x - cx, y - cy)
                a0, a1 = math.atan2(y - cy, x - cx), math.atan2(ny - cy, nx - cx)
                cw = head in ("G2", "G02")
                sweep = a1 - a0
                if cw and sweep >= 0:
                    sweep -= 2 * math.pi
                elif not cw and sweep <= 0:
                    sweep += 2 * math.pi
                n = max(1, min(64, int(abs(sweep) * r / 1.0)))
                px, py, pz = x, y, z
                for i in range(1, n + 1):
                    a = a0 + sweep * i / n
                    qx, qy = (cx + r * math.cos(a), cy + r * math.sin(a)) if i < n else (nx, ny)
                    qz = z + (nz - z) * i / n
                    if extrude and r > 0:
                        add(px, py, pz, qx, qy, qz)
                    px, py, pz = qx, qy, qz
                x, y, z = nx, ny, nz
            elif head == "G90":
                abs_xyz = True
            elif head == "G91":
                abs_xyz = False
            elif head == "M82":
                abs_e = True
            elif head == "M83":
                abs_e = False
            elif head == "G92":
                w = _words(code)
                if "E" in w:
                    e = w["E"]
                x, y, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
            elif head == "G28":
                x = y = z = 0.0
    return {"types": types, "segments": segs, "layers": layer_starts}


def build(gcode: Path, out: Path, bed: dict[str, float] | None = None) -> Path:
    data = parse(gcode)
    segs, starts = data["segments"], data["layers"]
    arr = np.asarray(segs, dtype=np.float64).reshape(-1, 7) if segs else np.zeros((0, 7))
    simplified = False
    if len(arr) > MAX_SEGMENTS:
        # keep every n-th segment of each layer, so that every layer stays visible
        step = math.ceil(len(arr) / MAX_SEGMENTS)
        keep = np.zeros(len(arr), dtype=bool)
        bounds = [s for s, _ in starts] + [len(arr)]
        new_starts = []
        for i, (s, zv) in enumerate(starts):
            idx = np.arange(s, bounds[i + 1], step)
            new_starts.append((int(keep.sum()), zv))
            keep[idx] = True
        arr, starts, simplified = arr[keep], new_starts, True
    counts = [(starts[i + 1][0] if i + 1 < len(starts) else len(arr)) - s for i, (s, _) in enumerate(starts)]
    header: dict[str, Any] = {
        "version": FORMAT_VERSION, "segments": int(len(arr)), "types": data["types"], "simplified": simplified,
        "layers": [{"z": round(zv, 4), "start": int(s), "count": int(c)} for (s, zv), c in zip(starts, counts)],
        "bounds": ([float(arr[:, [0, 3]].min()), float(arr[:, [1, 4]].min()), float(arr[:, [2, 5]].min()),
                    float(arr[:, [0, 3]].max()), float(arr[:, [1, 4]].max()), float(arr[:, [2, 5]].max())]
                   if len(arr) else None),
        "bed": bed,
    }
    hj = json.dumps(header, separators=(",", ":")).encode("utf-8")
    hj += b" " * (-len(hj) % 4)
    tmp = out.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        f.write(struct.pack("<I", len(hj)))
        f.write(hj)
        f.write(arr[:, :6].astype("<f4").tobytes())
        f.write(arr[:, 6].astype(np.uint8).tobytes())
    tmp.replace(out)
    return out


def read_header(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        n = struct.unpack("<I", f.read(4))[0]
        return json.loads(f.read(n))


def bed_from_settings(settings: dict[str, Any] | None) -> dict[str, float] | None:
    if not settings:
        return None
    try:
        pts = [tuple(float(c) for c in str(p).lower().split("x")) for p in settings.get("printable_area") or []]
        return {"x0": min(p[0] for p in pts), "y0": min(p[1] for p in pts), "x1": max(p[0] for p in pts),
                "y1": max(p[1] for p in pts), "z": float(settings.get("printable_height") or 0) or None}
    except (ValueError, IndexError, TypeError):
        return None
