"""Slicing with OrcaSlicer: engine detection, system presets, PRINT OS presets, links, jobs, outputs.

Runs against tests/fake_orca.py (the OrcaSlicer 2.5 command line as observed with the real 2.5.2).
test_real_orcaslicer runs the same flow against a real OrcaSlicer when PRINTOS_TEST_ORCA_PATH
(and, if the profiles are not next to it, PRINTOS_TEST_ORCA_PROFILES) are set.
"""
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pytest

FAKE = Path(__file__).with_name("fake_orca.py")

ACME = {"presets": [
    {"type": "machine", "name": "Acme One 0.4 nozzle",
     "values": {"printable_area": ["0x0", "200x0", "200x200", "0x200"], "printable_height": "180",
                "nozzle_diameter": ["0.4"], "printer_model": "Acme One"}},
    {"type": "process", "name": "0.20mm Standard @Acme One", "compatible_printers": ["Acme One 0.4 nozzle"],
     "values": {"layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%", "enable_support": "0"}},
    {"type": "process", "name": "0.20mm Standard @Other One", "compatible_printers": ["Other One 0.4 nozzle"],
     "values": {"layer_height": "0.2"}},
    {"type": "filament", "name": "Acme PLA @Acme One",
     "values": {"nozzle_temperature": ["210"], "filament_cost": ["20"], "filament_type": ["PLA"]}},
]}
LIBRARY = {"presets": [
    {"type": "filament", "name": "Generic PLA @System",
     "values": {"nozzle_temperature": ["205"], "filament_cost": ["20"], "filament_diameter": ["1.75"],
                "filament_density": ["1.24"], "filament_type": ["PLA"]}},
    {"type": "filament", "name": "Generic PETG @System", "values": {"nozzle_temperature": ["240"]}},
]}


def cube(size=20.0, height=None):
    h = size if height is None else height
    v = [(0, 0, 0), (size, 0, 0), (size, size, 0), (0, size, 0), (0, 0, h), (size, 0, h), (size, size, h), (0, size, h)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
             (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    lines = ["solid t"]
    for f in faces:
        lines += ["facet normal 0 0 0", "outer loop"] + [f"vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in f] + ["endloop", "endfacet"]
    return ("\n".join(lines + ["endsolid t"]) + "\n").encode()


def reset_engine():
    from printos.slicing.orca import orca
    orca._status, orca._status_key, orca._catalog = None, None, None


@pytest.fixture()
def orca_env(client, tmp_path, monkeypatch):
    from printos.slicing.orca import OrcaSlicerAdapter
    prof = tmp_path / "Orca Slicer" / "resources" / "profiles"
    prof.mkdir(parents=True)
    (prof / "Acme.opc").write_text(json.dumps(ACME), "utf-8")
    (prof / "OrcaFilamentLibrary.opc").write_text(json.dumps(LIBRARY), "utf-8")
    exe = tmp_path / "Orca Slicer" / "orca-slicer.exe"
    exe.write_text("fake", "utf-8")
    monkeypatch.setattr(OrcaSlicerAdapter, "_argv0", lambda self, path: [sys.executable, str(FAKE)])
    monkeypatch.delenv("FAKE_ORCA_DELAY", raising=False)
    reset_engine()
    r = client.put("/api/slicing/settings", json={"orca_path": str(exe)})
    assert r.status_code == 200, r.text
    yield {"client": client, "profiles": prof, "exe": exe}
    reset_engine()


def _setup_workshop(c, build_z=180):
    pr = c.post("/api/printers", json={"name": "Acme atelier", "kind": "fdm", "manufacturer": "Acme", "model": "One",
                                       "build_x": 200, "build_y": 200, "build_z": build_z}).json()
    mat = c.post("/api/materials", json={"kind": "filament", "name": "PLA noir", "material_type": "PLA",
                                         "diameter_mm": 1.75, "density_g_cm3": 1.25, "price": 25,
                                         "package_size": 1000}).json()
    mod = c.post("/api/models", files={"file": ("cube test.stl", cube(), "model/stl")}).json()
    return pr, mat, mod


def _wait(c, jid, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/slicing/jobs/{jid}").json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.1)
    raise AssertionError("slice job did not finish")


# ------------------------------------------------------------------ units
def test_exit_codes_catalog_log_and_values():
    from printos.slicing.orca import OrcaSlicerAdapter, normalize_rc, parse_catalog_log, version_tuple
    assert normalize_rc(0) == 0 and normalize_rc(251) == -5 and normalize_rc(206) == -50
    assert normalize_rc(4294967291) == -5 and normalize_rc(-9) == -9 and normalize_rc(None) is None
    assert version_tuple("2.5.2") == (2, 5, 2) and version_tuple("2.10.0") > version_tuple("2.9.9")
    text = ("commit_vendor_preset, got preset 0.20mm Standard @Creality Ender3V2, filament_id , from "
            "C:\\Users\\a b\\PrintOS\\slicing\\tmp\\x\\orca-data\\system\\Creality\\process\\0.20mm Standard @Creality Ender3V2.json\n"
            "commit_vendor_preset, got preset Generic PLA @System, filament_id OFabc, from "
            "/data/orca-data/system/OrcaFilamentLibrary/filament/Generic PLA @System.json\n"
            "noise line\n"
            "commit_vendor_preset, got preset Generic PLA @System, filament_id OFabc, from "
            "/data/orca-data/system/OrcaFilamentLibrary/filament/Generic PLA @System.json\n")
    assert parse_catalog_log(text) == [
        {"type": "filament", "name": "Generic PLA @System", "vendor": "OrcaFilamentLibrary"},
        {"type": "process", "name": "0.20mm Standard @Creality Ender3V2", "vendor": "Creality"}]
    a = OrcaSlicerAdapter()
    enc = a.encode({"layer_height": 0.28, "nozzle_temperature": 212, "enable_support": True, "wall_loops": 3,
                    "sparse_infill_density": "25%", "filament_cost": [24.5]},
                   {"layer_height": False, "nozzle_temperature": True, "enable_support": False, "filament_cost": True})
    assert enc == {"layer_height": "0.28", "nozzle_temperature": ["212"], "enable_support": "1", "wall_loops": "3",
                   "sparse_infill_density": "25%", "filament_cost": ["24.5"]}
    assert a.setting_type("layer_height") == "process" and a.setting_type("nozzle_temperature") == "filament"
    assert a.setting_type("printable_area") == "machine" and a.setting_type("nope") is None
    assert {"post_process", "filename_format"} <= a.blocked_keys()


# ------------------------------------------------------------------ engine
def test_engine_detection_versions_and_catalog(orca_env, monkeypatch):
    c = orca_env["client"]
    e = c.get("/api/slicing/engines").json()[0]
    assert e["id"] == "orca" and e["compatible"] and e["version"] == "2.5.2" and e["source"] == "settings"
    assert e["profiles_dir"] == str(orca_env["profiles"]) and e["warnings"] == [] and "AGPL" in e["license"]
    cat = c.get("/api/slicing/orca/catalog").json()
    assert cat["version"] == "2.5.2" and cat["vendors"] == ["Acme", "OrcaFilamentLibrary"] and cat["total"] == 6
    assert c.get("/api/slicing/orca/catalog?type=process&q=acme").json()["presets"] == [
        {"type": "process", "name": "0.20mm Standard @Acme One", "vendor": "Acme"}]
    from printos.slicing.orca import orca
    assert orca.catalog()["keytypes"]["printable_area"] is True and orca.catalog()["keytypes"]["layer_height"] is False
    # newer version: usable with a warning; older than 2.5.0: refused
    monkeypatch.setenv("FAKE_ORCA_VERSION", "2.6.0")
    e = c.get("/api/slicing/engines?refresh=true").json()[0]
    assert e["compatible"] and "2.6.0" in e["warnings"][0]
    monkeypatch.setenv("FAKE_ORCA_VERSION", "2.3.1")
    e = c.get("/api/slicing/engines?refresh=true").json()[0]
    assert not e["compatible"] and "2.5.0" in e["problems"][0]
    monkeypatch.delenv("FAKE_ORCA_VERSION")
    # wrong path, profiles missing
    c.put("/api/slicing/settings", json={"orca_path": str(orca_env["exe"]) + ".missing"})
    e = c.get("/api/slicing/engines").json()[0]
    assert not e["available"] and any("introuvable" in p for p in e["problems"])
    other = orca_env["exe"].parent.parent / "elsewhere" / "bin" / "orca-slicer.exe"
    other.parent.mkdir(parents=True)
    other.write_text("x")
    c.put("/api/slicing/settings", json={"orca_path": str(other)})
    e = c.get("/api/slicing/engines").json()[0]
    assert e["available"] and not e["compatible"] and any(".opc" in p for p in e["problems"])
    c.put("/api/slicing/settings", json={"orca_path": str(other), "orca_profiles_dir": str(orca_env["profiles"])})
    assert c.get("/api/slicing/engines").json()[0]["compatible"]


# ------------------------------------------------------------------ presets
def test_presets_validation_import_export_and_engine_update(orca_env):
    c = orca_env["client"]
    base = {"type": "process", "name": "Rapide", "inherits": "0.20mm Standard @Acme One"}
    r = c.post("/api/slicing/orca/presets", json=base | {"overrides": {"layer_height": 0.28, "wall_loops": 3}})
    assert r.status_code == 201 and r.json()["status"] == "ok" and r.json()["overrides"]["layer_height"] == 0.28
    pid = r.json()["id"]
    assert c.post("/api/slicing/orca/presets", json=base).status_code == 400              # same name
    bad = c.post("/api/slicing/orca/presets", json=base | {"name": "B", "overrides": {
        "nozzle_temperature": 230, "post_process": ["calc.exe"], "inherits": "x", "zzz_unknown": 1}})
    assert bad.status_code == 400
    for word in ("nozzle_temperature", "filament", "post_process", "inherits", "zzz_unknown"):
        assert word in bad.json()["detail"]
    r = c.post("/api/slicing/orca/presets", json=base | {"name": "C", "inherits": "0.20mm Standard @Nowhere"})
    assert r.status_code == 400 and "introuvable" in r.json()["detail"]
    r = c.post("/api/slicing/orca/presets", json={"type": "filament", "name": "D", "inherits": "0.20mm Standard @Acme One"})
    assert r.status_code == 400                                                           # a process, not a filament
    assert c.patch(f"/api/slicing/orca/presets/{pid}", json={"overrides": {"layer_height": 0.12}}).json()["overrides"] == {"layer_height": 0.12}

    # export in OrcaSlicer's user preset format
    ex = c.get(f"/api/slicing/orca/presets/{pid}/export")
    assert ex.status_code == 200 and 'filename="Rapide.json"' in ex.headers["content-disposition"]
    assert ex.json() == {"type": "process", "name": "Rapide", "from": "User", "version": "2.5.2",
                         "is_custom_defined": "0", "inherits": "0.20mm Standard @Acme One", "layer_height": "0.12"}

    # import: a chain of user presets is flattened, dangerous / misplaced keys dropped with a warning
    parent = {"type": "process", "name": "Mon parent", "from": "User", "inherits": "0.20mm Standard @Acme One",
              "wall_loops": "4", "post_process": ["/usr/bin/evil"], "version": "2.5.2.0"}
    child = {"type": "process", "name": "Mon enfant", "from": "User", "inherits": "Mon parent", "layer_height": "0.16",
             "nozzle_temperature": ["250"]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("process/parent.json", json.dumps(parent))
        z.writestr("process/child.json", json.dumps(child))
        z.writestr("bundle_structure.json", "{}")
        z.writestr("readme.txt", "x")
    rep = c.post("/api/slicing/orca/presets/import", files={"file": ("bundle.orca_printer", buf.getvalue())}).json()
    assert [(i["name"], i["status"]) for i in rep["imported"]] == [("Mon parent", "ok"), ("Mon enfant", "ok")]
    assert any("post_process" in w for w in rep["warnings"]) and any("nozzle_temperature" in w for w in rep["warnings"])
    kid = next(p for p in c.get("/api/slicing/orca/presets?type=process").json() if p["name"] == "Mon enfant")
    assert kid["inherits"] == "0.20mm Standard @Acme One" and kid["overrides"] == {"wall_loops": "4", "layer_height": "0.16"}
    # same file again: renamed, not overwritten
    one = c.post("/api/slicing/orca/presets/import", files={"file": ("p.json", json.dumps(parent).encode())}).json()
    assert one["imported"][0]["name"] == "Mon parent (2)" and one["imported"][0]["renamed"]
    assert c.post("/api/slicing/orca/presets/import", files={"file": ("x.json", b"not json")}).status_code == 400
    # a parent missing from the engine: imported but flagged
    lost = {"type": "filament", "name": "Vieux PLA", "inherits": "Old PLA @Gone", "nozzle_temperature": ["200"]}
    assert c.post("/api/slicing/orca/presets/import", files={"file": ("f.json", json.dumps(lost).encode())}).json()["imported"][0]["status"] == "broken"

    # engine update removes a system preset: the stored presets are re-checked
    acme = json.loads(json.dumps(ACME))
    acme["presets"] = [p for p in acme["presets"] if p["name"] != "0.20mm Standard @Acme One"]
    (orca_env["profiles"] / "Acme.opc").write_text(json.dumps(acme), "utf-8")
    reset_engine()
    res = c.post("/api/slicing/refresh").json()[0]
    assert res["presets"] == 5 and res["checked"]["broken"] >= 3
    p = c.get(f"/api/slicing/orca/presets/{pid}").json()
    assert p["status"] == "broken" and "0.20mm Standard @Acme One" in p["status_message"]


# ------------------------------------------------------------------ links, suggestions, resolved settings
def test_links_suggestions_and_resolve(orca_env):
    c = orca_env["client"]
    pr, mat, _ = _setup_workshop(c, build_z=200)
    sg = c.get(f"/api/slicing/orca/suggest?printer_id={pr['id']}&material_id={mat['id']}").json()
    assert sg["machine"][0] == "Acme One 0.4 nozzle" and sg["process"] == ["0.20mm Standard @Acme One"]
    assert sg["filament"][:2] == ["Acme PLA @Acme One", "Generic PLA @System"]
    assert [n["key"] for n in sg["material_values"]] == ["filament_diameter", "filament_density", "filament_cost"]
    r = c.put(f"/api/slicing/orca/links/printer/{pr['id']}", json={"presets": {
        "machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One"}})
    assert r.status_code == 200 and r.json()["machine"]["name"] == "Acme One 0.4 nozzle"
    assert c.put(f"/api/slicing/orca/links/printer/{pr['id']}", json={"presets": {"machine": "system:Nope"}}).status_code == 400
    assert c.put(f"/api/slicing/orca/links/material/{mat['id']}", json={"presets": {"filament": "system:0.20mm Standard @Acme One"}}).status_code == 400
    c.put(f"/api/slicing/orca/links/material/{mat['id']}", json={"presets": {"filament": "system:Generic PLA @System"}})
    res = c.post("/api/slicing/orca/resolve", json={"printer_id": pr["id"], "material_id": mat["id"],
                                                     "overrides": {"process": {"layer_height": 0.3}}}).json()
    v = res["values"]
    assert v["layer_height"] == "0.3" and v["nozzle_temperature"] == ["205"] and v["post_process"] == []
    assert v["filament_cost"] == ["25"] and v["filament_density"] == ["1.25"]          # from the PRINT OS material
    assert res["types"]["layer_height"] == "process" and res["presets"]["filament"] == "system:Generic PLA @System"
    assert len(res["warnings"]) == 1 and "hauteur" in res["warnings"][0] and "180" in res["warnings"][0]
    # links removed
    c.put(f"/api/slicing/orca/links/material/{mat['id']}", json={"presets": {"filament": None}})
    assert c.get(f"/api/slicing/orca/links/material/{mat['id']}").json() == {}
    # resins are refused
    resin = c.post("/api/materials", json={"kind": "resin", "name": "Grise"}).json()
    r = c.put(f"/api/slicing/orca/links/material/{resin['id']}", json={"presets": {"filament": "system:Generic PLA @System"}})
    assert r.status_code == 400 and "résine" in r.json()["detail"]


# ------------------------------------------------------------------ jobs
def test_slice_job_outputs_queue_and_send(orca_env, monkeypatch):
    c = orca_env["client"]
    pr, mat, mod = _setup_workshop(c)
    c.put(f"/api/slicing/orca/links/printer/{pr['id']}", json={"presets": {
        "machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One"}})
    c.put(f"/api/slicing/orca/links/material/{mat['id']}", json={"presets": {"filament": "system:Generic PLA @System"}})
    # draft with missing presets is refused clearly
    r = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}]})
    assert r.status_code == 400 and "profil" in r.json()["detail"]
    r = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"], "copies": 2}], "printer_id": pr["id"],
                                          "material_id": mat["id"], "overrides": {"process": {"layer_height": 0.25}}})
    job = r.json()
    assert r.status_code == 201 and job["status"] == "draft" and job["name"] == "cube test"
    assert job["presets"] == {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
                              "filament": "system:Generic PLA @System"}
    started = c.post(f"/api/slicing/jobs/{job['id']}/start").json()
    assert started["status"] in ("queued", "running") and started["job_id"]
    j = _wait(c, job["id"])
    assert j["status"] == "done", j
    s = j["stats"]["summary"]
    assert s["plates"] == 1 and s["layers"] == 80 and s["time_s"] == 60 * 80 * 2 and s["weight_g"] == 40
    assert j["outputs"]["project_3mf"] == "project.3mf" and j["outputs"]["settings"] == "settings.json"
    assert "It seems object has floating regions" in j["warnings"] and j["engine_version"] == "2.5.2"
    g = c.get(f"/api/slicing/jobs/{job['id']}/files/plate_1.gcode")
    assert g.status_code == 200 and b"; layer_height = 0.25" in g.content and "cube%20test.gcode" in g.headers["content-disposition"]
    settings = c.get(f"/api/slicing/jobs/{job['id']}/files/settings.json").json()
    assert settings["filament_cost"] == ["25"] and settings["printer_settings_id"].startswith("Acme One")
    assert c.get(f"/api/slicing/jobs/{job['id']}/plates/1/statistics").json()["summary"]["layer_count"] == 80
    for bad in ("..%2F..%2Fprintos.db", "orca.log", "x.gcode"):
        assert c.get(f"/api/slicing/jobs/{job['id']}/files/{bad}").status_code in (400, 404)
    from printos.core.config import get_settings
    left = sorted(p.name for p in (get_settings().slicing_dir / "jobs" / str(job["id"])).iterdir())
    assert left == ["engine-log.txt", "out"]                                   # engine data and inputs removed
    # into the queue: the duration is read from the G-code
    q = c.post(f"/api/slicing/jobs/{job['id']}/queue", json={"quantity": 3}).json()
    assert q["file_name"] == "cube test.gcode" and q["duration_source"] == "gcode" and q["duration_estimate_s"] == 9600
    assert q["printer_id"] == pr["id"] and q["material_estimate"] == 40 and q["quantity"] == 3

    # send to a printer through the existing transfer job
    sent = {}

    class Ops:
        can_upload, can_start, formats = True, True, ["gcode"]

        def upload(self, src, target, progress, cancelled):
            sent["data"], sent["target"] = Path(src).read_bytes(), target
            return {"path": target}

        def start(self, path):
            sent["started"] = path
            return True

    from printos.printers.monitor import monitor
    monkeypatch.setattr(monitor, "file_ops", lambda pid: Ops())
    r = c.post(f"/api/slicing/jobs/{job['id']}/send", json={"printer_id": pr["id"], "start": True})
    assert r.status_code == 202 and r.json()["print_id"]
    t0 = time.time()
    while "started" not in sent and time.time() - t0 < 20:
        time.sleep(0.05)
    assert sent["target"] == "cube test.gcode" and sent["started"] == "cube test.gcode" and sent["data"] == g.content
    p = c.get(f"/api/prints/{r.json()['print_id']}").json()
    assert p["material_used"] == 40 and p["params"]["slice_job_id"] == job["id"]
    Ops.formats = ["goo"]
    assert c.post(f"/api/slicing/jobs/{job['id']}/send", json={"printer_id": pr["id"]}).status_code == 409

    # re-run after a change, then delete
    assert c.patch(f"/api/slicing/jobs/{job['id']}", json={"options": {"export_3mf": False}}).json()["status"] == "draft"
    c.post(f"/api/slicing/jobs/{job['id']}/start")
    j = _wait(c, job["id"])
    assert j["status"] == "done" and j["outputs"]["project_3mf"] is None and j["outputs"]["settings"] is None
    assert c.delete(f"/api/slicing/jobs/{job['id']}").status_code == 200
    assert not (get_settings().slicing_dir / "jobs" / str(job["id"])).exists()


def test_slice_errors_cancel_and_recovery(orca_env, monkeypatch):
    c = orca_env["client"]
    pr, mat, mod = _setup_workshop(c)
    big = c.post("/api/models", files={"file": ("tour.stl", cube(50, 300), "model/stl")}).json()
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    j = c.post("/api/slicing/jobs", json={"models": [{"model_id": big["id"]}], "presets": presets, "start": True}).json()
    j = _wait(c, j["id"])
    assert j["status"] == "error" and j["error_code"] == -50 and "volume d'impression" in j["error"]
    assert "No object is fully inside" in (j["message"] or "")
    wrong = dict(presets, process="system:0.20mm Standard @Other One")
    j = _wait(c, c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": wrong,
                                                    "start": True}).json()["id"])
    assert j["status"] == "error" and j["error_code"] == -17 and "compatible" in j["error"]
    # cancel stops the engine
    monkeypatch.setenv("FAKE_ORCA_DELAY", "3")
    j = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets, "start": True}).json()
    t0 = time.time()
    while c.get(f"/api/slicing/jobs/{j['id']}").json()["status"] != "running" and time.time() - t0 < 20:
        time.sleep(0.05)
    assert c.get(f"/api/slicing/jobs/{j['id']}").json()["status"] == "running"
    time.sleep(0.5)
    t0 = time.time()
    assert c.post(f"/api/slicing/jobs/{j['id']}/cancel").status_code == 200
    j = _wait(c, j["id"], timeout=20)
    assert j["status"] == "cancelled" and time.time() - t0 < 10
    assert c.post(f"/api/slicing/jobs/{j['id']}/cancel").status_code == 400
    # cancelled while still waiting behind another slice: closed at once, never run
    from printos.slicing.manager import manager
    assert manager.jobs._slot.acquire(timeout=5)
    try:
        w = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets, "start": True}).json()
        assert c.post(f"/api/slicing/jobs/{w['id']}/cancel").json()["status"] in ("cancelled", "queued", "running")
    finally:
        manager.jobs._slot.release()
    assert _wait(c, w["id"], timeout=20)["status"] == "cancelled"
    monkeypatch.delenv("FAKE_ORCA_DELAY")
    # resin printers / materials refused; unknown model
    resin = c.post("/api/printers", json={"name": "Saturn", "kind": "resin"}).json()
    r = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets, "printer_id": resin["id"]})
    assert r.status_code == 400 and "FDM" in r.json()["detail"]
    assert c.post("/api/slicing/jobs", json={"models": [{"model_id": 999}], "presets": presets}).status_code == 404
    # a job left running by a crash is marked as interrupted at start-up
    from printos.modules import registry
    from printos.slicing.manager import manager
    stuck = registry.slice_jobs.create({"engine": "orca", "name": "x", "status": "running", "models": []})
    manager.jobs.recover()
    assert registry.slice_jobs.get(stuck["id"])["status"] == "error"


def test_timeout_stops_the_engine(orca_env, monkeypatch):
    from printos.core.config import get_settings
    from printos.slicing.base import SlicerError
    from printos.slicing.orca import orca
    monkeypatch.setenv("FAKE_ORCA_DELAY", "5")
    pr, mat, mod = _setup_workshop(orca_env["client"])
    from printos.slicing.base import EnginePreset, ModelInput, SliceRequest
    work = get_settings().slicing_dir / "tmp" / "to"
    work.mkdir(parents=True)
    (work / "m.stl").write_bytes(cube())
    req = SliceRequest([ModelInput(work / "m.stl")], EnginePreset("machine", "m", "Acme One 0.4 nozzle"),
                       EnginePreset("process", "p", "0.20mm Standard @Acme One"),
                       EnginePreset("filament", "f", "Generic PLA @System"), work, timeout_s=1)
    t0 = time.time()
    with pytest.raises(SlicerError, match="n'a pas fini"):
        orca.slice(req, lambda v, m: None, lambda: False)
    assert time.time() - t0 < 5


# ------------------------------------------------------------------ real OrcaSlicer (optional)
@pytest.mark.skipif(not os.environ.get("PRINTOS_TEST_ORCA_PATH"), reason="set PRINTOS_TEST_ORCA_PATH to test a real OrcaSlicer")
def test_real_orcaslicer(client):
    reset_engine()
    body = {"orca_path": os.environ["PRINTOS_TEST_ORCA_PATH"]}
    if os.environ.get("PRINTOS_TEST_ORCA_PROFILES"):
        body["orca_profiles_dir"] = os.environ["PRINTOS_TEST_ORCA_PROFILES"]
    e = client.put("/api/slicing/settings", json=body).json()["engines"][0]
    assert e["compatible"] and e["presets"] > 1000, e
    cat = client.get("/api/slicing/orca/catalog?type=machine&q=Ender-3 V2 0.4").json()["presets"]
    assert cat and cat[0]["name"] == "Creality Ender-3 V2 0.4 nozzle"
    pr = client.post("/api/printers", json={"name": "Ender", "kind": "fdm", "manufacturer": "Creality", "model": "Ender-3 V2",
                                            "build_x": 220, "build_y": 220, "build_z": 250}).json()
    mod = client.post("/api/models", files={"file": ("cube.stl", cube(), "model/stl")}).json()
    presets = {"machine": "system:Creality Ender-3 V2 0.4 nozzle", "process": "system:0.20mm Standard @Creality Ender3V2",
               "filament": "system:Generic PLA @System"}
    j = client.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"], "copies": 2}], "presets": presets,
                                               "printer_id": pr["id"], "overrides": {"process": {"layer_height": 0.28}},
                                               "start": True}).json()
    j = _wait(client, j["id"], timeout=300)
    assert j["status"] == "done", j
    assert j["stats"]["summary"]["time_s"] > 0 and j["stats"]["summary"]["weight_g"] > 0 and j["warnings"] == []
    g = client.get(f"/api/slicing/jobs/{j['id']}/files/plate_1.gcode").content
    assert b"; layer_height = 0.28" in g and b"; post_process = " in g
    # the layer preview finds the layers OrcaSlicer counted
    r = client.get(f"/api/slicing/jobs/{j['id']}/plates/1/preview").content
    n = int.from_bytes(r[:4], "little")
    h = json.loads(r[4:4 + n])
    assert len(h["layers"]) == j["stats"]["summary"]["layers"] and "Outer wall" in h["types"] and h["bed"]["x1"] == 220
    reset_engine()


# ------------------------------------------------------------------ layer preview
GCODE = """; generated by test
M82
G90
G92 E0
G1 X0 Y0 Z0.3 F3000
G1 X10 Y0 E1 ; purge line before the first layer
;LAYER_CHANGE
;Z:0.2
;TYPE:Outer wall
G1 X0 Y0 Z0.2
G1 X10 Y0 E2
G1 X20 Y0 E3
G1 X20 Y10 E4
G0 X50 Y50
;TYPE:Sparse infill
G1 X60 Y60 E5
G1 X60 Y60 E5
;LAYER_CHANGE
;Z:0.4
G1 Z0.4
M83
G1 X70 Y60 E0.5
G91
G1 X0 Y10 E0.5
G90
G1 X60 Y70 E-1
G2 X60 Y50 I0 J-10 E0.8
;LAYER_CHANGE
;Z:0.6
G1 Z0.6
"""


def test_gcode_layer_preview_bambu_and_cura_markers(tmp_path):
    """Bambu Lab profiles (OrcaSlicer, Bambu Studio) write "; FEATURE:" / "; CHANGE_LAYER" / "; Z_HEIGHT:";
    Cura writes ";LAYER:" and its own feature names: all read as features and layers, not as "Other"."""
    from printos.slicing import preview
    g = tmp_path / "b.gcode"
    g.write_text("M83\nG1 X10 Y1 E2\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\nG1 Z.2\n"
                 "; FEATURE: Outer wall\nG1 X0 Y0\nG1 X10 Y0 E.5\nG1 X10 Y10 E.5\n; FEATURE: Sparse infill\n"
                 "G1 X0 Y10 E.5\n; CHANGE_LAYER\n; Z_HEIGHT: 0.4\nG1 Z.4\n; FEATURE: Outer wall\nG1 X0 Y0 E.5\n")
    d = preview.parse(g)
    assert d["types"] == ["Other", "Outer wall", "Sparse infill"]
    assert d["layers"] == [(0, 0.2), (4, 0.4)] and [s[6] for s in d["segments"]] == [0, 1, 1, 2, 1]
    g.write_text("M83\n;LAYER:0\n;TYPE:WALL-OUTER\nG1 X0 Y0 Z0.2\nG1 X10 Y0 E.5\n;TYPE:FILL\nG1 X10 Y10 E.5\n"
                 ";LAYER:1\n;TYPE:WALL-OUTER\nG1 X0 Y0 Z0.4\nG1 X0 Y10 E.5\n")
    d = preview.parse(g)
    assert d["types"] == ["Outer wall", "Sparse infill"] and [s for s, _ in d["layers"]] == [0, 2]


def test_gcode_layer_preview(tmp_path):
    from printos.slicing import preview
    g = tmp_path / "p.gcode"
    g.write_text(GCODE)
    d = preview.parse(g)
    segs, layers = d["segments"], d["layers"]
    assert d["types"] == ["Other", "Outer wall", "Sparse infill"]
    # the purge line belongs to layer 1; the empty layer 3 is dropped
    assert [(s, z) for s, z in layers] == [(0, 0.2), (4, 0.4)]
    # collinear moves of one feature merged; travel, zero-length and retraction moves left out
    assert segs[0][:6] == (0, 0, 0.3, 10, 0, 0.3) and segs[1][:6] == (0, 0, 0.2, 20, 0, 0.2)
    assert segs[2][:6] == (20, 0, 0.2, 20, 10, 0.2) and segs[3][:6] == (50, 50, 0.2, 60, 60, 0.2)
    # relative extrusion (M83) and relative positioning (G91), then a clockwise arc split into chords
    assert segs[4][:6] == (60, 60, 0.4, 70, 60, 0.4) and segs[5][:6] == (70, 60, 0.4, 70, 70, 0.4)
    arc = segs[6:]
    assert len(arc) > 10 and arc[0][:2] == (60, 70) and arc[-1][3:5] == (60, 50)
    assert max(a[0] for a in arc) == pytest.approx(70, abs=0.2)       # bulges to X+10 (clockwise from the top)
    out = preview.build(g, tmp_path / "p.bin", {"x0": 0, "y0": 0, "x1": 220, "y1": 220, "z": 250})
    h = preview.read_header(out)
    assert h["segments"] == len(segs) and h["layers"][0] == {"z": 0.2, "start": 0, "count": 4}
    assert h["bed"]["x1"] == 220 and not h["simplified"]
    raw = out.read_bytes()
    n = int.from_bytes(raw[:4], "little")
    assert len(raw) == 4 + n + h["segments"] * 25
    # simplification keeps every layer
    preview.MAX_SEGMENTS, old = 5, preview.MAX_SEGMENTS
    try:
        h2 = preview.read_header(preview.build(g, tmp_path / "s.bin"))
    finally:
        preview.MAX_SEGMENTS = old
    assert h2["simplified"] and h2["segments"] <= 6 + 2 and len(h2["layers"]) == 2 and all(l["count"] > 0 for l in h2["layers"])
    assert preview.bed_from_settings({"printable_area": ["0x0", "220x0", "220x220", "0x220"], "printable_height": "250"}) == \
        {"x0": 0, "y0": 0, "x1": 220, "y1": 220, "z": 250}


# ------------------------------------------------------------------ assistant tools
def test_assistant_slicing_tools(orca_env):
    from printos.assistant.tools import TOOLS, execute
    c = orca_env["client"]
    pr, mat, mod = _setup_workshop(c)
    names = ["slicing_status", "slicing_find_presets", "slicing_check", "slicing_job", "slice_models",
             "save_slicer_preset", "add_slice_to_queue"]
    assert [TOOLS[n].sensitive for n in names] == [False, False, False, False, True, True, True]
    st, err = execute("slicing_status", {})
    assert not err and st["engines"][0]["compatible"] and st["printos_presets"] == []
    found, _ = execute("slicing_find_presets", {"type": "process", "printer_id": pr["id"], "material_id": mat["id"]})
    assert found["suggested"] == ["system:0.20mm Standard @Acme One"] and found["total_matches"] == 2
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    chk, _ = execute("slicing_check", {"presets": presets, "printer_id": pr["id"], "material_id": mat["id"],
                                       "overrides": {"process": {"wall_loops": 4}}, "keys": ["wall_loops", "filament_cost", "nope"]})
    assert chk["ok"] and chk["settings"] == {"wall_loops": "4", "filament_cost": "25"} and chk["warnings"] == []
    bad, _ = execute("slicing_check", {"presets": presets, "overrides": {"process": {"nozzle_temperature": 230}}})
    assert bad["ok"] is False and "filament" in bad["error"]
    # the confirmation card says what will happen
    card = TOOLS["slice_models"].summary({"models": [{"model_id": mod["id"], "copies": 2}], "presets": presets,
                                          "overrides": {"process": {"wall_loops": 4}}})
    assert "cube test ×2" in card and "wall_loops=4" in card and "Generic PLA @System" in card
    res, err = execute("slice_models", {"models": [{"model_id": mod["id"]}], "presets": presets, "material_id": mat["id"],
                                        "overrides": {"process": {"layer_height": 0.25}}})
    assert not err and res["status"] == "done" and res["summary"]["layers"] == 80
    assert res["settings_used"]["layer_height"] == "0.25" and res["plates"][0]["gcode"] == "plate_1.gcode"
    job, _ = execute("slicing_job", {"job_id": res["id"]})
    assert job["summary"]["weight_g"] == 40 and job["error"] is None
    q, err = execute("add_slice_to_queue", {"job_id": res["id"], "quantity": 2})
    assert not err and q["quantity"] == 2 and q["duration_source"] == "gcode" and q["kind"] == "fdm"
    p, err = execute("save_slicer_preset", {"type": "process", "name": "IA solide", "inherits": "system:0.20mm Standard @Acme One",
                                            "overrides": {"wall_loops": 4}})
    assert not err and p["status"] == "ok" and p["inherits"] == "0.20mm Standard @Acme One"
    big = c.post("/api/models", files={"file": ("tour.stl", cube(50, 300), "model/stl")}).json()
    res, err = execute("slice_models", {"models": [{"model_id": big["id"]}], "presets": presets})
    assert not err and res["status"] == "error" and res["error_code"] == -50 and res["engine_message"]
    from printos.assistant.skills import select
    assert select("Peux-tu trancher ce modèle plus vite avec OrcaSlicer ?")[0].name == "tranchage"


def test_preview_route(orca_env):
    c = orca_env["client"]
    _, _, mod = _setup_workshop(c)
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    j = _wait(c, c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets, "start": True}).json()["id"])
    r = c.get(f"/api/slicing/jobs/{j['id']}/plates/1/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    n = int.from_bytes(r.content[:4], "little")
    h = json.loads(r.content[4:4 + n])
    assert len(h["layers"]) == 100 and h["types"] == ["Outer wall"] and h["bed"] == {"x0": 0, "y0": 0, "x1": 200, "y1": 200, "z": 180}
    assert c.get(f"/api/slicing/jobs/{j['id']}/plates/2/preview").status_code == 400


def test_cancel_stops_a_launcher_and_its_child(orca_env, monkeypatch, tmp_path):
    """A launcher (AppImage, wrapper script) and the slicer it starts are both stopped on cancel."""
    import subprocess
    from printos.slicing.orca import OrcaSlicerAdapter
    if sys.platform == "win32":
        pytest.skip("process groups: POSIX only (Windows uses taskkill /T)")
    marker = f"fake-orca-{tmp_path.name}"
    wrap = tmp_path / "launcher.py"
    wrap.write_text("import subprocess, sys\nsys.exit(subprocess.call([sys.executable, %r, %r] + sys.argv[1:]))\n"
                    % (str(FAKE), marker), "utf-8")
    monkeypatch.setattr(OrcaSlicerAdapter, "_argv0", lambda self, path: [sys.executable, str(wrap)])
    monkeypatch.setenv("FAKE_ORCA_DELAY", "3")
    c = orca_env["client"]
    _pr, _mat, mod = _setup_workshop(c)
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    j = c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets, "start": True}).json()
    t0 = time.time()
    while c.get(f"/api/slicing/jobs/{j['id']}").json()["status"] != "running" and time.time() - t0 < 10:
        time.sleep(0.1)
    time.sleep(1)
    c.post(f"/api/slicing/jobs/{j['id']}/cancel")
    assert _wait(c, j["id"])["status"] == "cancelled"
    time.sleep(0.5)
    left = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout.split()
    for pid in left:
        os.kill(int(pid), 9)
    assert left == []


def test_job_presets_follow_printer_and_download_names(orca_env):
    c = orca_env["client"]
    pr, _mat, mod = _setup_workshop(c)
    other = c.post("/api/printers", json={"name": "Autre", "kind": "fdm", "build_x": 200, "build_y": 200, "build_z": 180}).json()
    linked = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One"}
    c.put(f"/api/slicing/orca/links/printer/{pr['id']}", json={"presets": linked})
    j = c.post("/api/slicing/jobs", json={"name": "PLA 1/2", "models": [{"model_id": mod["id"]}], "printer_id": pr["id"],
                                          "presets": {"filament": "system:Generic PLA @System"}}).json()
    assert j["presets"]["machine"] == linked["machine"]
    # another printer: the presets that came from the first printer's links are not kept
    r = c.patch(f"/api/slicing/jobs/{j['id']}", json={"printer_id": other["id"]})
    assert r.status_code == 400 and "machine" in r.json()["detail"]
    # a preset chosen by hand, then cleared: the linked one is used again
    c.patch(f"/api/slicing/jobs/{j['id']}", json={"presets": {"process": "system:0.20mm Standard @Other One"}})
    r = c.patch(f"/api/slicing/jobs/{j['id']}", json={"presets": {"process": None}})
    assert r.status_code == 200 and r.json()["presets"]["process"] == linked["process"]
    c.post(f"/api/slicing/jobs/{j['id']}/start")
    assert _wait(c, j["id"])["status"] == "done"
    # a "/" in the job's name does not cut the file name
    r = c.get(f"/api/slicing/jobs/{j['id']}/files/plate_1.gcode")
    assert "PLA%201-2.gcode" in r.headers["content-disposition"]
    assert c.post(f"/api/slicing/jobs/{j['id']}/queue", json={}).json()["file_name"] == "PLA 1-2.gcode"


def test_waiting_slices_do_not_block_other_jobs(orca_env, monkeypatch):
    """Two slices (one running, one waiting) must leave the shared pool free for analysis, backups…"""
    from printos.core.jobs import jobs
    c = orca_env["client"]
    _pr, _mat, mod = _setup_workshop(c)
    monkeypatch.setenv("FAKE_ORCA_DELAY", "1")
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    ids = [c.post("/api/slicing/jobs", json={"models": [{"model_id": mod["id"]}], "presets": presets,
                                             "start": True}).json()["id"] for _ in range(3)]
    time.sleep(0.5)
    quick = jobs.submit("test", "quick", lambda ctx: 42)
    t0 = time.time()
    while quick.status != "done" and time.time() - t0 < 2:
        time.sleep(0.05)
    assert quick.status == "done"
    c.post(f"/api/slicing/jobs/{ids[2]}/cancel")
    assert [_wait(c, i)["status"] for i in ids] == ["done", "done", "cancelled"]


def test_process_suggestions_follow_series_and_nozzle():
    from printos.slicing.manager import _process_suggestions
    from printos.slicing.orca import parse_catalog_log
    log = ("commit_vendor_preset, got preset 0.16mm Optimal @Elegoo N4 0.4 nozzle, filament_id , from "
           "C:\\x\\orca-data\\system\\Elegoo\\process\\EN4SERIES\\0.16mm Optimal @Elegoo N4 0.4 nozzle.json\n"
           "commit_vendor_preset, got preset Elegoo Neptune 0.4 nozzle, filament_id , from "
           "/d/orca-data/system/Elegoo/machine/Elegoo Neptune 0.4 nozzle.json\n")
    assert parse_catalog_log(log) == [
        {"type": "machine", "name": "Elegoo Neptune 0.4 nozzle", "vendor": "Elegoo"},
        {"type": "process", "name": "0.16mm Optimal @Elegoo N4 0.4 nozzle", "vendor": "Elegoo", "group": "EN4SERIES"}]

    def m(name, vendor, group=None):
        return {"type": "machine", "name": name, "vendor": vendor, **({"group": group} if group else {})}

    def p(name, vendor, group=None):
        return {"type": "process", "name": name, "vendor": vendor, **({"group": group} if group else {})}
    cat = [m("Elegoo Neptune 4 0.4 nozzle", "Elegoo", "EN4SERIES"), m("Elegoo Neptune 0.4 nozzle", "Elegoo", "EN2SERIES"),
           p("0.16mm Optimal @Elegoo Neptune 0.4 nozzle", "Elegoo", "EN2SERIES"),
           p("0.16mm Optimal @Elegoo N4Max 0.4 nozzle", "Elegoo", "EN4SERIES"),
           p("0.16mm Optimal @Elegoo N4 0.4 nozzle", "Elegoo", "EN4SERIES"),
           p("0.24mm Optimal @Elegoo N4 0.6 nozzle", "Elegoo", "EN4SERIES"),
           m("Prusa MINIIS 0.6 nozzle", "Prusa"), p("0.15mm Standard @MINIIS", "Prusa"), p("0.15mm Standard @MINIIS 0.6", "Prusa"),
           m("Bambu Lab X1 Carbon 0.4 nozzle", "BBL"), p("0.20mm Standard @BBL X1C", "BBL"),
           p("0.20mm Standard @BBL A1M 0.6 nozzle", "BBL")]
    # the printer series decides ("Neptune 4" goes with "N4", not with the first Neptune), closest name first,
    # other nozzle sizes left out
    assert _process_suggestions(cat, "Elegoo Neptune 4 0.4 nozzle") == [
        "0.16mm Optimal @Elegoo N4 0.4 nozzle", "0.16mm Optimal @Elegoo N4Max 0.4 nozzle"]
    # a size written without "nozzle"; a preset without size is for 0.4 mm, so it comes after
    assert _process_suggestions(cat, "Prusa MINIIS 0.6 nozzle") == ["0.15mm Standard @MINIIS 0.6", "0.15mm Standard @MINIIS"]
    # no name in common: same vendor and nozzle
    assert _process_suggestions(cat, "Bambu Lab X1 Carbon 0.4 nozzle") == ["0.20mm Standard @BBL X1C"]


def test_find_a_process_preset_the_engine_accepts(orca_env, monkeypatch):
    from printos.slicing import manager as mgr
    c = orca_env["client"]
    monkeypatch.setattr(mgr, "_process_suggestions",
                        lambda presets, machine: ["0.20mm Standard @Other One", "0.20mm Standard @Acme One"])
    r = c.post("/api/slicing/orca/compatible-process", json={"machine": "system:Acme One 0.4 nozzle"}).json()
    assert r == {"process": "system:0.20mm Standard @Acme One", "tried": 2, "candidates": 2}
    monkeypatch.setattr(mgr, "_process_suggestions", lambda presets, machine: ["0.20mm Standard @Other One"])
    r = c.post("/api/slicing/orca/compatible-process", json={"machine": "system:Acme One 0.4 nozzle"}).json()
    assert r["process"] is None and r["tried"] == 1
    assert c.post("/api/slicing/orca/compatible-process", json={"machine": "printos:1"}).status_code == 400


# ------------------------------------------------------------------ settings by category, materials <-> filament presets
def test_settings_catalog_only_known_settings(orca_env):
    c = orca_env["client"]
    cat = c.get("/api/slicing/orca/settings-catalog").json()
    ids = [x["id"] for x in cat["categories"]]
    assert ids[:3] == ["quality", "walls", "infill"] and "temperature" in ids and "retraction" in ids
    from printos.slicing.orca import OrcaSlicerAdapter
    eng = OrcaSlicerAdapter()
    by_key = {s["key"]: s for x in cat["categories"] for s in x["settings"]}
    assert len(by_key) == len(cat["keys"]) > 80
    for k, s in by_key.items():
        assert s["type"] == eng.setting_type(k), k          # each field goes to the right preset type
    assert by_key["retraction_length"]["type"] == "machine" and by_key["fan_max_speed"]["type"] == "filament"
    essentials = [k for k, s in by_key.items() if s["essential"]]
    assert {"layer_height", "wall_loops", "sparse_infill_density", "enable_support", "brim_type", "nozzle_temperature"} <= set(essentials)
    assert by_key["seam_position"]["options"][0] == ["aligned", "Alignée"]


def test_material_colour_temperatures_and_sync(orca_env):
    c = orca_env["client"]
    pr, mat, _ = _setup_workshop(c)
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    c.patch(f"/api/materials/{mat['id']}", json={"color_hex": "#ff8800", "properties": {"print_temp_c": 215, "bed_temp_c": 65}})
    body = {"presets": presets, "printer_id": pr["id"], "material_id": mat["id"]}
    # temperatures of the material only when asked (older jobs keep the preset's)
    r = c.post("/api/slicing/orca/resolve", json=body).json()
    assert r["values"]["nozzle_temperature"] == ["205"] and r["values"]["default_filament_colour"] == ["#FF8800"]
    assert r["material_has_temperatures"]
    r = c.post("/api/slicing/orca/resolve", json={**body, "material_temps": True}).json()
    assert r["values"]["nozzle_temperature"] == ["215"] and r["values"]["hot_plate_temp"] == ["65"]
    assert r["values"]["textured_plate_temp_initial_layer"] == ["65"]
    keys = [n["key"] for n in r["material_values"]]
    assert keys == ["filament_diameter", "filament_density", "filament_cost", "default_filament_colour", "nozzle_temperature", "hot_plate_temp"]
    # a value typed in the job still wins
    r = c.post("/api/slicing/orca/resolve", json={**body, "material_temps": True, "overrides": {"filament": {"nozzle_temperature": 220}}}).json()
    assert r["values"]["nozzle_temperature"] == ["220"]
    # the sync only proposes EMPTY fields, never changes one that has a value
    assert r["material_sync"]["fill"] == [] and r["material_sync"]["differences"] == []
    bare = c.post("/api/materials", json={"kind": "filament", "name": "Sans fiche"}).json()
    r = c.post("/api/slicing/orca/resolve", json={"presets": presets, "material_id": bare["id"]}).json()
    assert {f["field"]: f["value"] for f in r["material_sync"]["fill"]} == {
        "material_type": "PLA", "diameter_mm": 1.75, "density_g_cm3": 1.24, "print_temp_c": 205.0}
    out = c.post(f"/api/slicing/orca/materials/{bare['id']}/fill", json={"presets": presets}).json()
    assert out["filled"] == ["density_g_cm3", "diameter_mm", "material_type", "properties"]
    m = out["material"]
    assert m["material_type"] == "PLA" and m["diameter_mm"] == 1.75 and m["properties"] == {"print_temp_c": 205.0}
    # filled again: nothing left to fill, and a value set by hand is kept
    c.patch(f"/api/materials/{bare['id']}", json={"density_g_cm3": 1.3})
    assert c.post(f"/api/slicing/orca/materials/{bare['id']}/fill", json={"presets": presets}).json()["filled"] == []
    assert c.get(f"/api/materials/{bare['id']}").json()["density_g_cm3"] == 1.3
    # type mismatch: a warning, nothing changed
    petg = c.post("/api/materials", json={"kind": "filament", "name": "PETG gris", "material_type": "PETG"}).json()
    r = c.post("/api/slicing/orca/resolve", json={"presets": presets, "material_id": petg["id"]}).json()
    assert any("PETG" in w and "PLA" in w for w in r["warnings"])


def test_material_created_from_filament_preset(orca_env):
    c = orca_env["client"]
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One",
               "filament": "system:Generic PLA @System"}
    r = c.post("/api/slicing/orca/materials/from-preset", json={"presets": presets})
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["name"] == "Generic PLA" and m["kind"] == "filament" and m["quantity"] == 0
    assert m["material_type"] == "PLA" and m["diameter_mm"] == 1.75 and m["density_g_cm3"] == 1.24
    assert m["price"] == 20 and m["package_size"] == 1000 and m["properties"]["print_temp_c"] == 205
    assert "brand" not in m or not m["brand"]               # "OrcaFilamentLibrary" is not a brand
    links = c.get(f"/api/slicing/orca/links/material/{m['id']}").json()
    assert links["filament"]["ref"] == "system:Generic PLA @System"
