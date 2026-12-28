"""SDCP monitoring against a fake mainboard (per the published V3 spec), mesh analysis and FEA."""
import json
import subprocess
import sys
import threading
import time

import pytest
import trimesh

from .conftest import drain


class FakeMainboard:
    """Minimal SDCP v3 mainboard: answers Cmd 0/1, plays a 3-step print then completes."""

    def __init__(self):
        from websockets.sync.server import serve
        self.layer = 0
        self.total = 3
        self.done = False
        self.server = serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def status(self):
        printing = not self.done
        return {"Status": {"CurrentStatus": [1] if printing else [0], "PreviousStatus": 0,
                           "PrintInfo": {"Status": 3 if printing else 9, "CurrentLayer": self.layer,
                                         "TotalLayer": self.total, "CurrentTicks": self.layer * 1000,
                                         "TotalTicks": self.total * 1000, "Filename": "dragon.goo",
                                         "TaskId": "task-42", "ErrorNumber": 0},
                           "TempOfUVLED": 31.5},
                "MainboardID": "abc123", "TimeStamp": int(time.time()), "Topic": "sdcp/status/abc123"}

    def handler(self, ws):
        for raw in ws:
            if raw == "ping":
                ws.send("pong")
                continue
            msg = json.loads(raw)
            cmd = msg["Data"]["Cmd"]
            if cmd == 1:
                ws.send(json.dumps({"Attributes": {"Name": "Saturn", "MachineName": "Saturn 4 Ultra",
                                                   "BrandName": "ELEGOO", "MainboardID": "abc123",
                                                   "Capabilities": ["FILE_TRANSFER", "PRINT_CONTROL", "VIDEO_STREAM"],
                                                   "CameraStatus": 1, "FirmwareVersion": "V1.0"},
                                    "MainboardID": "abc123", "Topic": "sdcp/attributes/abc123"}))
            elif cmd == 0:
                if not self.done:
                    self.layer += 1
                    if self.layer >= self.total:
                        self.done = True
                ws.send(json.dumps(self.status()))
            elif cmd == 386:
                ws.send(json.dumps({"Id": "x", "Data": {"Cmd": 386, "RequestID": msg["Data"]["RequestID"],
                                                        "MainboardID": "abc123",
                                                        "Data": {"Ack": 0, "VideoUrl": "rtsp://127.0.0.1/live"}},
                                    "Topic": "sdcp/response/abc123"}))

    def close(self):
        self.server.shutdown()


def test_sdcp_monitor_creates_and_closes_print(client):
    from printos.printers import adapters
    from printos.printers.monitor import monitor
    board = FakeMainboard()
    adapters.SdcpAdapter.refresh_interval = 0.2
    monitor.enabled = True
    try:
        p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin",
                                               "connection": {"type": "sdcp", "host": "127.0.0.1", "port": board.port}}).json()
        end = time.time() + 15
        prints = []
        while time.time() < end:
            prints = client.get(f"/api/prints?printer_id={p['id']}").json()["items"]
            if prints and prints[0]["status"] == "success":
                break
            time.sleep(0.2)
        assert prints and prints[0]["status"] == "success", prints
        assert prints[0]["name"] == "dragon.goo" and prints[0]["source"] == "sdcp"
        assert prints[0]["external_task_id"] == "task-42"
        live = client.get(f"/api/printers/{p['id']}").json()["live"]
        assert live["online"] and live["state"] == "finished" and live["device"]["MachineName"] == "Saturn 4 Ultra"
        assert "camera_on" in live["commands"]
        cam = client.post(f"/api/printers/{p['id']}/command/camera_on").json()
        assert cam["video_url"] == "rtsp://127.0.0.1/live"
        # stop is not offered when the printer is idle
        assert client.post(f"/api/printers/{p['id']}/command/stop").status_code == 409
        drain()
        events = [e["kind"] for e in client.get(f"/api/printers/{p['id']}/events").json()]
        assert "print.printing" in events and "print.success" in events
    finally:
        monitor.stop_all()
        monitor.enabled = False
        board.close()


def test_mesh_defects(tmp_path):
    from printos.mesh.analysis import analyze
    b = trimesh.creation.box((20, 20, 20))
    o = b.copy(); o.faces = o.faces[1:]
    b2 = b.copy(); b2.apply_translation((7, 5, 3))
    cases = {
        "ok.stl": (b, set()),
        "open.stl": (o, {"open_edges"}),
        "inter.stl": (trimesh.util.concatenate([b, b2]), {"self_intersections", "multiple_shells"}),
        "thin.stl": (trimesh.creation.box((40, 40, 0.3)), {"thin_walls"}),
    }
    flip = b.copy(); f = flip.faces.copy(); f[0] = f[0][::-1]; flip.faces = f
    cases["flip.stl"] = (flip, {"inconsistent_normals"})
    inv = b.copy(); inv.faces = inv.faces[:, ::-1]
    cases["inv.stl"] = (inv, {"inverted_normals"})
    for name, (mesh, expected) in cases.items():
        p = tmp_path / name
        mesh.export(p)
        r = analyze(p, min_wall_mm=0.8)
        got = {i["type"] for i in r["issues"]}
        assert got == expected, (name, got)
    r = analyze(tmp_path / "ok.stl")
    assert r["metrics"]["volume_cm3"] == pytest.approx(8.0)
    assert r["metrics"]["dimensions_mm"] == [20, 20, 20]
    s = trimesh.creation.icosphere(subdivisions=4, radius=10)
    s.export(tmp_path / "s.obj")
    r = analyze(tmp_path / "s.obj")
    assert r["checks"]["watertight"] and r["metrics"]["volume_cm3"] == pytest.approx(4 / 3 * 3.14159 * 1, rel=0.01)


def test_fea_matches_analytical(data_dir, tmp_path):
    from printos.core.db import init_db
    from printos.simulation.fea import SimParams, run_static, tools_status
    init_db()
    if not tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    col = trimesh.creation.box((10, 10, 50)); col.apply_translation((0, 0, 25))
    col.export(tmp_path / "col.stl")
    # axial: delta = F L / (E A) = 1000*50/(2000*100) = 0.25 mm, sigma = 10 MPa
    r = run_static(tmp_path / "col.stl", SimParams(youngs_modulus_mpa=2000, poisson_ratio=0.35, strength_mpa=50,
                                                   force_n=[0, 0, -1000], mesh_size_mm=2.5))
    assert r["results"]["displacement_max_mm"] == pytest.approx(0.25, rel=0.05)
    assert r["results"]["von_mises_p99_mpa"] == pytest.approx(10, rel=0.1)
    # cantilever: delta = F L^3 / (3 E I) = 0.25 mm, sigma_max = 3 MPa
    r = run_static(tmp_path / "col.stl", SimParams(youngs_modulus_mpa=2000, poisson_ratio=0.35,
                                                   force_n=[10, 0, 0], mesh_size_mm=2.5))
    assert r["results"]["displacement_max_mm"] == pytest.approx(0.25, rel=0.05)
    assert r["results"]["von_mises_max_mpa"] == pytest.approx(3.0, rel=0.1)


@pytest.mark.skipif(sys.platform == "win32", reason="signals of macOS and Linux")
def test_a_mesh_leaves_the_signals_alone(tmp_path):
    """gmsh resets them for the whole process: a closed page would then end the application, and a clean stop would be lost."""
    pytest.importorskip("gmsh")
    trimesh.creation.box((10, 10, 10)).export(tmp_path / "box.stl")
    script = """
import os, signal, socket, sys, threading
from pathlib import Path
from printos.simulation import fea
said = []
signal.signal(signal.SIGTERM, lambda *a: said.append("stop"))
done = []
t = threading.Thread(target=lambda: done.append(fea._tet_mesh(Path(sys.argv[1]), 5, 1)))
t.start(); t.join()
assert len(done[0][1]) > 0
a, b = socket.socketpair()
b.close()
try:
    a.send(b"x")
except BrokenPipeError:
    said.append("closed")
os.kill(os.getpid(), signal.SIGTERM)
print(said)
"""
    r = subprocess.run([sys.executable, "-c", script, str(tmp_path / "box.stl")], capture_output=True, text=True, timeout=60)
    assert (r.returncode, r.stdout.strip()) == (0, "['closed', 'stop']"), r.stderr


def test_fea_round_part_cancel_and_clear_errors(data_dir, tmp_path):
    from printos.core.db import init_db
    from printos.simulation.fea import SimCancelled, SimParams, run_static, tools_status
    init_db()
    if not tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    sp = dict(youngs_modulus_mpa=2000, poisson_ratio=0.35, force_n=[0, 0, -100])
    # curved part: quadratic elements used to fold (negative jacobian in CalculiX)
    trimesh.creation.torus(20, 5).export(tmp_path / "torus.stl")
    r = run_static(tmp_path / "torus.stl", SimParams(**sp))
    assert r["results"]["displacement_max_mm"] > 0
    # self-intersecting surface: clear message pointing to the repair tool
    u = trimesh.util.concatenate([trimesh.creation.box((20, 20, 20)),
                                  trimesh.creation.box((20, 20, 20)).apply_translation((10, 5, 3))])
    u.export(tmp_path / "overlap.stl")
    with pytest.raises(RuntimeError, match="Réparer"):
        run_static(tmp_path / "overlap.stl", SimParams(**sp))
    # cancel while the solver runs: the ccx process is killed
    col = trimesh.creation.box((10, 10, 50))
    col.export(tmp_path / "col.stl")
    seen = []
    with pytest.raises(SimCancelled):
        run_static(tmp_path / "col.stl", SimParams(**sp, mesh_size_mm=1.2), progress=lambda p, m: seen.append(m),
                   cancelled=lambda: any("CalculiX" in m for m in seen))
    # solver time limit
    with pytest.raises(RuntimeError, match="n'a pas fini"):
        run_static(tmp_path / "col.stl", SimParams(**sp, mesh_size_mm=1.2), timeout_s=0)


def test_job_queue_message_and_cancel_while_queued():
    import threading
    from printos.core.jobs import JobManager
    mgr = JobManager(workers=1)
    gate = threading.Event()
    a = mgr.submit("x", "Longue tâche", lambda ctx: gate.wait(10))
    b = mgr.submit("simulation", "Simulation", lambda ctx: 42)
    assert "En attente" in b.message and "Longue tâche" in b.message
    mgr.cancel(b.id)
    assert mgr.get(b.id).status == "cancelled"      # at once, not when a worker is free
    gate.set()
    deadline = time.time() + 10
    while mgr.get(a.id).status in ("queued", "running") and time.time() < deadline:
        time.sleep(0.05)
    assert mgr.get(a.id).status == "done" and mgr.get(b.id).status == "cancelled" and mgr.get(b.id).result is None


def test_damaged_mesh_files_give_a_clear_message(tmp_path):
    """Damaged files: a message for the user, never a raw reader exception (IndexError, BadZipFile…)."""
    import struct
    from printos.core.jobs import JobManager
    from printos.mesh.analysis import load_mesh

    def stl(tris):
        out = b"\0" * 80 + struct.pack("<I", len(tris))
        for t in tris:
            out += struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v) for v in t) + b"\0\0"
        return out

    cases = {
        "nan.stl": (stl([[(float("nan"), 0, 0), (1, 0, 0), (0, 1, 0)]]), "NaN"),
        "inf.stl": (stl([[(float("inf"), 0, 0), (1, 0, 0), (0, 1, 0)]]), "NaN"),
        "bad_index.obj": (b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n", ""),
        "corrupt.3mf": (b"PK\x03\x04garbage", "3mf"),
        "lies.stl": (b"\0" * 80 + struct.pack("<I", 1000) + b"\0" * 50, "stl"),
    }
    for name, (data, word) in cases.items():
        f = tmp_path / name
        f.write_bytes(data)
        with pytest.raises(ValueError) as e:
            load_mesh(f)
        assert word in str(e.value), (name, str(e.value))
    # a job failing with such a message shows it as is, without the exception type
    j = JobManager(workers=1)
    job = j.submit("t", "t", lambda ctx: load_mesh(tmp_path / "nan.stl"))
    for _ in range(100):
        if job.status == "error":
            break
        time.sleep(0.02)
    assert job.status == "error" and not job.error.startswith("ValueError")
    boom = j.submit("t", "t", lambda ctx: {}["x"])
    for _ in range(100):
        if boom.status == "error":
            break
        time.sleep(0.02)
    assert boom.error.startswith("KeyError")


def test_fea_dat_reader_matches_line_reader(tmp_path):
    """The fast .dat reader (numpy) gives exactly what the line by line reader gives."""
    import numpy as np
    from printos.simulation.fea import _parse_dat, _parse_dat_slow
    dat = tmp_path / "job.dat"
    dat.write_text("\n displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
                   "         1 -1.000000E-03  2.500000E-02 -3.000000E+00\n"
                   "         2  0.000000E+00  1.000000D-04  4.000000E-01\n\n"
                   " stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  0.1000000E+01\n\n"
                   "         1   1  1.0E+00  2.0E+00  3.0E+00  4.0E-01  5.0E-01  6.0E-01\n"
                   "         1   2 -1.0E+00 -2.0E+00 -3.0E+00 -4.0E-01 -5.0E-01 -6.0E-01\n"
                   "         2   1  7.0E+00  0.0E+00  0.0E+00  0.0E+00  0.0E+00  0.0E+00\n", encoding="ascii")
    fast, slow = _parse_dat(dat, 2), _parse_dat_slow(dat, 2)
    for a, b in zip(fast, slow):
        assert np.array_equal(a, b)
    assert fast[0][1, 1] == 1e-4 and list(fast[1]) == [0, 0, 1] and fast[2][2, 0] == 7.0


def test_fea_mesh_size_levels_and_solver_choice(monkeypatch):
    from printos.simulation import fea
    # 100 x 10 x 10 bar: 2V/A = 4.76 mm; more elements across the wall for a finer level
    sizes = {q: fea.auto_mesh_size(10_000, 4_200, 100, q)["size"] for q in fea.QUALITY}
    assert sizes["fast"] > sizes["balanced"] > sizes["precise"]
    assert sizes["balanced"] == pytest.approx(4.762 / 2, rel=0.01)
    # a large thin plate (1000 x 1000 x 1 mm): the element cap limits the size
    big = fea.auto_mesh_size(1e6, 2e6, 1000, "precise")
    assert big["limited_by"] == "elements" and big["estimated_elements"] <= fea.QUALITY["precise"]["max_elements"] * 1.01
    # a chunky block: never coarser than 1/6 of the part
    assert fea.auto_mesh_size(1e6, 6e4, 100, "fast")["size"] == pytest.approx(100 / 6)
    monkeypatch.setattr(fea, "_available_memory_mb", lambda: 64_000)
    assert fea.choose_solver(20_000) == "direct" and fea.choose_solver(150_000) == "iterative"
    assert fea.choose_solver(20_000, "iterative") == "iterative"
    monkeypatch.setattr(fea, "_available_memory_mb", lambda: 500)   # direct solver would not fit
    assert fea.choose_solver(60_000) == "iterative"
    # the multithreaded direct solver is not reproducible: always one thread for it
    assert fea._solver_env("direct")["CCX_NPROC_EQUATION_SOLVER"] == "1"
    assert fea._solver_env("iterative")["CCX_NPROC_EQUATION_SOLVER"] == str(fea._threads())


def test_fea_cache_reuse_is_exact(data_dir, tmp_path):
    """Same part and supports: the mesh is reused; only force magnitude / E changed: the stored
    solution is scaled (linear elasticity) and equals a full solve."""
    import shutil
    from printos.core.db import init_db
    from printos.simulation import fea, runs
    init_db()
    if not fea.tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    col = trimesh.creation.box((10, 10, 40)); col.apply_translation((0, 0, 20))
    col.export(tmp_path / "col.stl")
    base = dict(poisson_ratio=0.35, mesh_size_mm=3, fixed_side="z-", load_side="z+")
    r1 = fea.run_static(tmp_path / "col.stl", fea.SimParams(youngs_modulus_mpa=2000, force_n=[0, 0, -100], **base))
    assert r1["reuse"] == {"mesh": False, "solution": None} and set(r1["timings"]) >= {"mesh", "solve", "read", "post"}
    r2 = fea.run_static(tmp_path / "col.stl", fea.SimParams(youngs_modulus_mpa=3000, force_n=[0, 0, -250], **base))
    assert r2["reuse"] == {"mesh": True, "solution": "scaled"}
    assert r2["results"]["von_mises_max_mpa"] == pytest.approx(r1["results"]["von_mises_max_mpa"] * 2.5, rel=1e-6)
    assert r2["results"]["displacement_max_mm"] == pytest.approx(r1["results"]["displacement_max_mm"] * 2.5 * 2000 / 3000, rel=1e-6)
    shutil.rmtree(fea._cache_dir())
    r3 = fea.run_static(tmp_path / "col.stl", fea.SimParams(youngs_modulus_mpa=3000, force_n=[0, 0, -250], **base))
    assert r3["reuse"]["solution"] is None
    assert r3["results"]["displacement_max_mm"] == pytest.approx(r2["results"]["displacement_max_mm"], rel=1e-5)
    assert r3["results"]["von_mises_max_mpa"] == pytest.approx(r2["results"]["von_mises_max_mpa"], rel=1e-5)
    # another force direction: mesh reused, new solve
    r4 = fea.run_static(tmp_path / "col.stl", fea.SimParams(youngs_modulus_mpa=3000, force_n=[10, 0, 0], **base))
    assert r4["reuse"] == {"mesh": True, "solution": None}
    # the cache is not listed as a run
    assert all(not r["run_id"].startswith("_") for r in runs.Here().list())


def test_simulations_asked_kept_and_deleted(client, tmp_path):
    """From the page: a job, then a run found again without what the viewer draws, whole when it is opened."""
    from printos.core.config import get_settings
    from printos.simulation import fea
    if not fea.tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    buf = trimesh.creation.box((10, 10, 40)).export(file_type="stl")
    ids = [client.post("/api/models", files={"file": (f"{n}.stl", buf)}, data={"meta": "{}"}).json()["id"] for n in ("poteau", "autre")]
    ask = {"youngs_modulus_mpa": 2000, "poisson_ratio": 0.35, "strength_mpa": 40, "mesh_size_mm": 3}
    assert "trop fin" in _wait(client, client.post(f"/api/models/{ids[0]}/simulate", json=ask | {"mesh_size_mm": 0.05}).json())["error"]
    job = _wait(client, client.post(f"/api/models/{ids[0]}/simulate", json=ask).json())
    assert job["status"] == "done" and "field" not in job["result"], job
    run = job["result"]["run_id"]
    listed = client.get(f"/api/simulation/runs?model_id={ids[0]}").json()
    assert [(r["run_id"], r["model_name"], "field" in r) for r in listed] == [(run, "poteau", False)]
    assert client.get(f"/api/simulation/runs?model_id={ids[1]}").json() == []
    # a run made by an earlier version has no summary of its own
    (get_settings().simulation_dir / run / "summary.json").unlink()
    assert client.get(f"/api/simulation/runs?model_id={ids[0]}").json() == listed
    whole = client.get(f"/api/simulation/runs/{run}").json()
    assert whole["field"]["indices"] and {k: v for k, v in whole.items() if k != "field"} == listed[0]
    assert client.post(f"/api/simulation/runs/{run}/report").status_code == 200
    for wrong in ("_cache", "..", "x"):
        assert client.delete(f"/api/simulation/runs/{wrong}").status_code in (404, 405)
    assert client.delete(f"/api/simulation/runs/{run}").json() == {"ok": True} and not (get_settings().simulation_dir / run).exists()
    assert client.get(f"/api/simulation/runs/{run}").status_code == 404 and (get_settings().simulation_dir / "_cache").exists()


def _wait(client, job):
    until = time.time() + 60
    while job["status"] in ("queued", "running"):
        assert time.time() < until, job
        time.sleep(0.1)
        job = client.get(f"/api/jobs/{job['id']}").json()
    return job


def test_what_the_viewer_draws_travels_whole():
    import numpy as np
    from printos.simulation import field
    f = {"positions": [0, 0, 0, 1.5, 0, 0, 0, 1.25, 0], "indices": [0, 1, 2], "von_mises": [1.5, 2.25, 0], "displacement": [0, 0.125, 1e-6]}
    raw = field.pack(f)
    assert field.unpack(raw) == f and len(raw) <= field.ROOM
    bad = np.frombuffer(raw, dtype="<f4").copy()
    bad[3] = np.nan
    far = raw[:-4] + b"\x03\0\0\0"
    for wrong in (b"", raw[:-1], raw + b"x", b"XXXX" + raw[4:], bad.tobytes(), far, raw[:4] + b"\xff" * 8 + raw[12:]):
        with pytest.raises(ValueError):
            field.unpack(wrong)


def test_a_part_with_a_corner_at_the_origin(client, tmp_path):
    """gmsh could not read some of them: the header of the file it was given was empty."""
    import trimesh

    from printos.simulation import fea
    if not fea.tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    b = trimesh.creation.box((10, 10, 40))
    b.apply_translation((5, 5, 20))
    corners = [(x, y, z) for z in (0, 40) for x, y in ((0, 0), (10, 0), (10, 10), (0, 10))]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    for i, part in enumerate((b, trimesh.Trimesh(corners, faces, process=False))):
        path = tmp_path / f"{i}.stl"
        part.export(path)
        r = fea.run_static(path, fea.SimParams(youngs_modulus_mpa=2000, poisson_ratio=0.35, force_n=[0, 0, -100], mesh_size_mm=3), folder=tmp_path / f"run{i}")
        assert r["results"]["displacement_max_mm"] == pytest.approx(0.02, rel=0.1)
