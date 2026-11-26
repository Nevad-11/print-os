"""A stand-in for the OrcaSlicer 2.5 command line, used by the automated tests on Windows and Linux.

It reproduces what PRINT OS relies on, as observed with the real OrcaSlicer 2.5.2:
- `--help` prints "OrcaSlicer-2.5.2:" first;
- system presets are read from <datadir>/system/<Vendor>.opc (here: JSON written by the tests);
  with --debug 5 each one is logged as "commit_vendor_preset, got preset <name>, filament_id , from <path>";
- user presets must sit in <datadir>/user/default/<type>/ with "from": "User" and a "version";
  their parent must exist, keys of another preset type are ignored;
- a process preset whose "compatible_printers" does not list the machine fails with -17;
- a model larger than the printable area fails with -50;
- progress goes to --logfile as "default_status_callback: percent=…, warning_step=…, message=…, message_type=0";
- outputs: plate_1.gcode, plate_1.statistics.json, the --export-3mf project, --export-settings JSON;
- exit codes are negative (POSIX shows them modulo 256).
FAKE_ORCA_DELAY (seconds per progress step) slows it down for the cancel / timeout tests.
"""
import json
import os
import struct
import sys
import time
import zipfile
from pathlib import Path

KEYS = json.loads((Path(__file__).resolve().parents[1] / "printos" / "slicing" / "orca_keys.json").read_text("utf-8"))
TYPE_OF = {k: t for t in ("machine", "process", "filament") for k in KEYS[t]}


def die(code, msg=""):
    if msg:
        sys.stderr.write(msg + "\n")
    sys.stderr.write(f"run found error, return {code}, exit...\n")
    sys.stderr.flush()
    sys.exit(code if os.name == "nt" else code & 0xFF)


def args():
    a, i, out = [x for x in sys.argv[1:] if not x.startswith("fake-orca-")], 0, {"files": []}
    flags = {"--export-statistics", "--allow-rotations", "--help", "--info"}
    while i < len(a):
        k = a[i]
        if k in flags:
            out[k] = True
            i += 1
        elif k.startswith("--"):
            out[k] = a[i + 1]
            i += 2
        else:
            out["files"].append(a[i])
            i += 1
    return out


def stl_bbox(path):
    data = Path(path).read_bytes()
    pts = []
    if data[:5] == b"solid" and b"facet" in data[:400]:
        for line in data.decode("ascii", "replace").splitlines():
            parts = line.split()
            if parts[:1] == ["vertex"]:
                pts.append(tuple(float(x) for x in parts[1:4]))
    else:
        n = struct.unpack("<I", data[80:84])[0]
        for i in range(n):
            o = 84 + i * 50 + 12
            for j in range(3):
                pts.append(struct.unpack("<3f", data[o + 12 * j:o + 12 * j + 12]))
    return [max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)]


def main():
    o = args()
    if o.get("--help"):
        print(f"OrcaSlicer-{os.environ.get('FAKE_ORCA_VERSION', '2.5.2')}:\nUsage: orca-slicer [ OPTIONS ] [ file.3mf/file.stl ... ]")
        return 0
    logf = open(o.get("--logfile", "fake-orca.log"), "a", encoding="utf-8")

    def log(line):
        logf.write(line + "\n")
        logf.flush()

    log("cli mode, Current OrcaSlicer Version 2.5.2")
    if o.get("--info"):
        return 0
    datadir = Path(o["--datadir"])
    system = {}
    for opc in sorted((datadir / "system").glob("*.opc")):
        d = json.loads(opc.read_text("utf-8"))
        for p in d["presets"]:
            system[(p["type"], p["name"])] = p
            if o.get("--debug") == "5":
                log(f"commit_vendor_preset, got preset {p['name']}, filament_id , from "
                    f"{datadir}{os.sep}system{os.sep}{opc.stem}{os.sep}{p['type']}{os.sep}{p['name']}.json")

    def load(path, want):
        f = Path(path)
        if not f.exists():
            die(-3, f"can not find setting file: {path}")
        if f.parent != datadir / "user" / "default" / want:
            die(-5, f"can not resolve preset {path}: Preset was not found in the loaded bundle")
        d = json.loads(f.read_text("utf-8"))
        if d.get("from") not in ("User", "user", "system") or not d.get("version"):
            die(-5, f"can not resolve preset {path}: Preset was not found in the loaded bundle")
        values = {}
        if d.get("inherits"):
            parent = system.get((want, d["inherits"]))
            if parent is None:
                die(-5, f"can not resolve preset {path}: Preset was not found in the loaded bundle")
            values.update(parent["values"])
        values.update({k: v for k, v in d.items() if TYPE_OF.get(k) == want})
        return d, values, system.get((want, d.get("inherits")))

    m_file, p_file = o["--load-settings"].split(";")
    md, mv, msys = load(m_file, "machine")
    pd, pv, psys = load(p_file, "process")
    fd, fv, _ = load(o["--load-filaments"], "filament")
    merged = {**mv, **pv, **fv, "printer_settings_id": md["name"], "print_settings_id": pd["name"],
              "filament_settings_id": [fd["name"]], "post_process": pv.get("post_process", [])}
    # checked before --export-settings too: the real OrcaSlicer 2.5.2 refuses the combination there as well
    if psys and psys.get("compatible_printers") and md.get("inherits") not in psys["compatible_printers"]:
        die(-17, "The selected printer is not compatible with the process preset in the 3mf.")
    if o.get("--export-settings"):
        Path(o["--export-settings"]).write_text(json.dumps(merged, indent=1), "utf-8")
        return 0
    size = merged.get("printable_area", ["0x0", "200x0", "200x200", "0x200"])
    bed_w = max(float(p.split("x")[0]) for p in size)
    bed_h = float(merged.get("printable_height", 200))
    for f in o["files"]:
        w, d, h = stl_bbox(f)
        if max(w, d) > bed_w or h > bed_h:
            die(-50, "plate 1: No object is fully inside the print volume.")
    delay = float(os.environ.get("FAKE_ORCA_DELAY", "0"))
    layer_h = float(merged.get("layer_height", "0.2"))
    layers = max(1, int(round(max(stl_bbox(f)[2] for f in o["files"]) / layer_h)))
    for pct, msg in ((5, "Slicing mesh"), (50, "Checking support necessity"), (75, "Optimizing toolpath")):
        log(f"default_status_callback: percent={pct}, warning_step=-1, message={msg}, message_type=0")
        time.sleep(delay)
    if merged.get("enable_support") == "0" and o.get("--debug"):
        log("default_status_callback: percent=60, warning_step=2, message=It seems object has floating regions, message_type=1")
    for i in range(1, layers + 1):
        log(f"default_status_callback: percent=80, warning_step=-1, message=Generating G-code: layer {i}, message_type=0")
    time.sleep(delay)
    out = Path(o["--outputdir"])
    out.mkdir(parents=True, exist_ok=True)
    copies = [int(x) for x in o.get("--clone-objects", ",".join("1" for _ in o["files"])).split(",")]
    t = 60.0 * layers * sum(copies)
    g = ["; generated by OrcaSlicer 2.5.2 (fake)", f"; layer_height = {layer_h}",
         f"; nozzle_temperature = {merged.get('nozzle_temperature', ['200'])[0]}"]
    for i in range(1, layers + 1):
        g += [";LAYER_CHANGE", f";Z:{i * layer_h:.2f}", f"G1 X10 Y10 Z{i * layer_h:.2f}", ";TYPE:Outer wall",
              f"G1 X30 Y10 E{2 * i - 1}", f"G1 X30 Y30 E{2 * i}"]
    g += [f"; estimated printing time (normal mode) = {int(t // 60)}m {int(t % 60)}s",
          f"; total filament used [g] = {0.5 * layers:.2f}"]
    (out / "plate_1.gcode").write_text("\n".join(g) + "\n", "utf-8")
    if o.get("--export-statistics"):
        stats = {"version": 1, "generator": "OrcaSlicer 2.5.2", "summary": {
            "time": t, "prepare_time": 10.0, "layer_count": layers, "weight": 0.5 * layers, "volume": 400.0 * layers,
            "filament_cost": round(0.5 * layers * float(merged.get("filament_cost", ["20"])[0]) / 1000, 2),
            "filaments": [{"id": 1, "length": 160.0 * layers, "weight": 0.5 * layers}],
            "features": {"Outer wall": {"time": t * 0.6, "weight": 0.3 * layers},
                         "Sparse infill": {"time": t * 0.4, "weight": 0.2 * layers}}},
            "layers": [{"z": i * layer_h, "time": 60.0} for i in range(1, layers + 1)], "objects": []}
        (out / "plate_1.statistics.json").write_text(json.dumps(stats), "utf-8")
    if o.get("--export-3mf"):
        with zipfile.ZipFile(out / o["--export-3mf"], "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps(merged))
            z.writestr("Metadata/plate_1.gcode", "\n".join(g))
    return 0


if __name__ == "__main__":
    sys.exit(main())
