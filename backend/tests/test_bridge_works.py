"""Slicing for the workspace with the OrcaSlicer of this computer, on the Bridge's side. The cloud is played by the test
and OrcaSlicer by fake_orca.py; both real programs together: tests/cloud/test_bridge_process.py."""
import base64
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from tests.test_bridge_prints import eventually
from tests.test_slicing import cube, orca_env  # noqa: F401

MACHINE = {"name": "Acme One 0.4 nozzle", "inherits": "Acme One 0.4 nozzle", "values": {}}
PROCESS = {"name": "Fin", "inherits": "0.20mm Standard @Acme One", "values": {"layer_height": 0.5}}
FILAMENT = {"name": "PLA noir", "inherits": "Acme PLA @Acme One", "values": {"filament_cost": 25}}


class Cloud:
    """Gives the models and receives what comes out. `say`: a step -> an answer that is not the usual one."""

    def __init__(self) -> None:
        self.key, self.device = None, ""
        self.models: list[bytes] = []
        self.fetched: list[tuple[int, int]] = []
        self.cut_after = 0
        self.announced, self.parts, self.ends, self.asked, self.say = {}, {}, {}, [], {}
        me = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                job, step = re.fullmatch(r"/api/bridge/works/([0-9a-f-]{36})/(inputs/\d+|announce|outputs/[\w.]+/\d+|end)", self.path).groups()
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                sha256 = hashlib.sha256(data).hexdigest() if data else ""
                assert self.headers["X-Bridge"] == me.device and self.headers["X-PrintOS-Request"] == "bridge"
                me.key.verify(base64.b64decode(self.headers["X-Bridge-Signature"]),
                              "\n".join(("printos-bridge-work-v1", me.url, me.device, job, step, sha256)).encode())
                me.asked.append(step)
                for pattern, say in me.say.items():
                    if re.fullmatch(pattern, step) and (code := say() if callable(say) else say):
                        if code == "cut":
                            self.close_connection = True
                            return None
                        return self.reply(code, {"detail": "no"})
                kind, *rest = step.split("/")
                if kind == "inputs":
                    return self.model(int(rest[0]))
                if kind == "announce":
                    me.announced[job] = {f["name"]: f for f in json.loads(data)["files"]}
                    return self.reply(200, {"received": {n: len(me.parts.get((job, n), b"")) for n in me.announced[job]}})
                if kind == "outputs":
                    have = me.parts.get((job, rest[0]), b"")
                    if int(rest[1]) == len(have):
                        have = me.parts[(job, rest[0])] = have + data
                    return self.reply(200, {"received": len(have)})
                me.ends[job] = json.loads(data)
                return self.reply(200, {"received": True})

            def model(self, n: int) -> None:
                at = int(self.headers["Range"].removeprefix("bytes=").rstrip("-")) if self.headers.get("Range") else 0
                me.fetched.append((n, at))
                part, me.cut_after = me.models[n][at:], (cut := me.cut_after) and 0
                self.send_response(206 if at else 200)
                self.send_header("Content-Length", str(len(part)))
                if at:
                    self.send_header("Content-Range", f"bytes {at}-{len(me.models[n]) - 1}/{len(me.models[n])}")
                self.end_headers()
                self.wfile.write(part[:cut] if cut else part)
                self.close_connection = True

            def reply(self, code: int, body: dict) -> None:
                out = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            do_GET = do_POST = do_PUT = answer  # noqa: N815

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture()
def shop(orca_env, data_dir, monkeypatch):  # noqa: F811
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge import worker, works
    from printos.bridge.ai import Models
    from printos.bridge.cameras import Cameras
    from printos.bridge.commands import CommandRunner
    from printos.bridge.films import Films
    from printos.bridge.library import LibraryCopy
    from printos.bridge.prints import PrintJobs
    from printos.bridge.protocol import Command
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.core.secrets import secrets_store
    monkeypatch.setattr(worker, "EVERY", 0.05)
    monkeypatch.setattr(worker, "WAIT", 0.05)
    cloud, key = Cloud(), Ed25519PrivateKey.generate()
    cloud.key, cloud.device = key.public_key(), str(uuid.uuid4())
    cloud.models = [cube()]
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": cloud.device})
    store.allow("computing", True)
    s = SimpleNamespace(cloud=cloud, store=store, client=orca_env["client"], dir=data_dir, monkeypatch=monkeypatch, online=True, profiles=orca_env["profiles"], exe=orca_env["exe"])

    def open_works():
        s.works = works.Works(store, lambda: s.online)
        s.runner = CommandRunner(store, PrintJobs(store), Cameras(store), Films(store, lambda: False), s.works, LibraryCopy(store, lambda: False), Models(store))
    open_works()

    def run(name, expect="ok", **args):
        s.answer = s.runner.run(Command(id=str(uuid.uuid4()), name=name, args=args, by="Ada", expires_in=15), time.monotonic())
        assert s.answer.status == expect, s.answer
        return s.answer

    def start(expect="ok", copies=1, **changes):
        job = str(uuid.uuid4())
        models = [{"name": f"Cube {i}", "format": "stl", "size": len(m), "sha256": hashlib.sha256(m).hexdigest(), "copies": copies} for i, m in enumerate(cloud.models)]
        run("work.start", expect, job=job, label="Cube", spec={"kind": "slice", "machine": MACHINE, "process": PROCESS, "filament": FILAMENT, "models": models} | changes)
        return job

    def ended(job, seconds=20):
        end = eventually(lambda: cloud.ends.get(job), seconds, "end")
        eventually(lambda: all(w["job"] != job for w in store.works()), what="forgotten")
        return end
    s.open_works, s.run, s.start, s.ended = open_works, run, start, ended
    yield s
    s.works.stop()
    store.close()
    cloud.server.shutdown()
    cloud.server.server_close()


def test_sliced_with_the_engine_of_this_computer(shop, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_DELAY", "0.1")
    seen = []
    shop.cloud.say["(inputs|outputs)/.*"] = lambda: seen.extend(shop.works.progress(again=True))         # both may be over between two looks
    shop.works.start()
    job = shop.start(copies=2)
    eventually(lambda: seen.extend(shop.works.progress()) or shop.cloud.ends.get(job), 20)
    out = shop.ended(job)["outcome"]
    plate, = out["plates"]
    assert out["engine_version"] == "2.5.2" and plate["index"] == 1
    assert plate["summary"]["layers"] == 40 and plate["summary"]["time_s"] == 4800 and plate["summary"]["weight_g"] == 20
    assert set(plate["summary"]["features"]) == {"Outer wall", "Sparse infill"}
    names = {"plate_1.gcode", "plate_1.statistics.json", "preview_plate_1.bin", "settings.json", "project.3mf"}
    assert set(shop.cloud.announced[job]) == names
    for n, f in shop.cloud.announced[job].items():
        got = shop.cloud.parts[(job, n)]
        assert (len(got), hashlib.sha256(got).hexdigest()) == (f["size"], f["sha256"])
    preview = shop.cloud.parts[(job, "preview_plate_1.bin")]
    assert b"; layer_height = 0.5" in shop.cloud.parts[(job, "plate_1.gcode")] and preview[4:4 + int.from_bytes(preview[:4], "little")].startswith(b"{")
    # neither the paths of this computer nor its other data leave with the result
    whole = b"".join(v for k, v in shop.cloud.parts.items() if not k[1].endswith(".bin")) + json.dumps(shop.cloud.ends).encode()
    assert str(shop.dir).encode() not in whole
    assert [m.step for m in seen if m.job == job][0] == "fetch" and {"run", "send"} <= {m.step for m in seen}
    assert all(0 <= m.progress <= 1 for m in seen)
    # nothing stays here, and nothing of it appears in the workshop's own slicings
    eventually(lambda: list((shop.dir / "bridge-works").iterdir()) == [], 10)              # removed just after
    assert shop.client.get("/api/slicing/jobs").json() == []
    # written in the journal, without the list of settings
    row = next(r for r in shop.client.get("/api/audit").json() if r["action"].endswith("work.start"))
    assert "Cube" in str(row["details"]) and "layer_height" not in str(row["details"]) and "sha256" not in str(row["details"])


def test_only_if_allowed_and_known(shop):
    shop.store.allow("computing", False)
    shop.start("refused")
    shop.store.allow("computing", True)
    for t, values, word in (("process", {"post_process": "rm -rf /"}, "post_process"), ("process", {"filename_format": "../x"}, "filename_format"),
                            ("machine", {"print_host": "http://10.0.0.1"}, "print_host"), ("machine", {"bed_custom_model": "C:/x.stl"}, "bed_custom_model"),
                            ("process", {"nope": 1}, "nope"), ("process", {"nozzle_temperature": 1}, "nozzle_temperature")):
        base = {"machine": MACHINE, "process": PROCESS, "filament": FILAMENT}
        shop.start("error", **{t: base[t] | {"values": values}})
        assert word in shop.answer.message
        shop.run("slicer.resolve", "error", **base | {t: base[t] | {"values": values}})
        assert word in shop.answer.message
    for bad in ({"kind": "shell"}, {"models": []}, {"command": "x"}):
        shop.start("error", **bad)
    assert shop.store.works() == []
    # as many as it can hold, no more
    shop.monkeypatch.setattr("printos.bridge.works.MOST", 1)
    shop.start()
    shop.start("refused")
    assert "attendent déjà" in shop.answer.message and shop.works.status() == {"running": None, "progress": None, "waiting": 1}
    # no room on the disk
    shop.monkeypatch.setattr("printos.bridge.works.MOST", 9)
    shop.monkeypatch.setattr("printos.bridge.works.shutil.disk_usage", lambda p: SimpleNamespace(free=10))
    shop.start("refused")
    assert "Espace disque" in shop.answer.message


def test_what_it_says_of_its_engine(shop):
    from printos.bridge import protocol as p
    from printos.slicing.orca import orca
    c = shop.run("compute.describe").computer
    assert c.slicer.compatible and c.slicer.version == "2.5.2"
    cat = p.Catalog.model_validate(p.unpack(shop.run("slicer.catalog").packed, 64 << 20))
    assert [x.name for x in cat.presets if x.vendor == "Acme"] == ["Acme One 0.4 nozzle", "0.20mm Standard @Acme One", "0.20mm Standard @Other One", "Acme PLA @Acme One"] or len(cat.presets) == 6
    assert cat.keytypes["printable_area"] is True and "cache" not in p.unpack(shop.answer.packed, 64 << 20)
    values = p.unpack(shop.run("slicer.resolve", machine=MACHINE, process=PROCESS, filament=FILAMENT).packed, 64 << 20)
    assert values["layer_height"] == "0.5" and values["filament_cost"] == ["25"]
    assert str(shop.dir) not in json.dumps(values)
    # which presets do not go together is told by its code: the cloud chooses another one
    shop.run("slicer.resolve", "error", machine=MACHINE, process=PROCESS | {"inherits": "0.20mm Standard @Other One"}, filament=FILAMENT)
    assert shop.answer.code == -17 and str(shop.dir) not in shop.answer.message
    # without an engine: said, never where it was looked for
    shop.exe.unlink()
    orca._status = orca._status_key = orca._catalog = None
    c = shop.run("compute.describe", refresh=True).computer
    assert not c.slicer.available and c.slicer.problems and str(shop.exe.parent) not in " ".join(c.slicer.problems)
    shop.run("slicer.catalog", "error")
    shop.start("error")
    assert str(shop.exe.parent) not in shop.answer.message


def test_failures_told_as_they_are(shop):
    shop.works.start()
    shop.cloud.models = [cube(400)]
    end = shop.ended(shop.start())
    assert end["code"] == -50 and "outcome" not in end and end["error"] and str(shop.dir) not in json.dumps(end)
    # a preset this version of the engine does not have
    shop.cloud.models = [cube()]
    end = shop.ended(shop.start(process=PROCESS | {"inherits": "Ghost"}))
    assert end["error"] and str(shop.dir) not in json.dumps(end)
    # one that breaks the code: said, details stay here
    shop.monkeypatch.setattr("printos.bridge.computing.run", lambda *a: 1 / 0)
    assert "journal" in shop.ended(shop.start())["error"]


def test_models_checked_and_resumed(shop):
    shop.works.start()
    shop.cloud.models = [cube() + b"\n" * 400_000, cube(10)]
    shop.cloud.cut_after = 300_000
    assert "outcome" in shop.ended(shop.start())
    assert shop.cloud.fetched[::2] == [(0, 0), (1, 0)] and shop.cloud.fetched[1][1] > 0
    # something else than what was announced is never sliced
    shop.cloud.fetched.clear()
    good = shop.cloud.models
    shop.online = False
    job = shop.start()
    shop.cloud.models = [good[0], cube(11)]
    shop.online = True
    assert "Cube 1" in shop.ended(job)["error"] and "announce" not in shop.cloud.asked[-3:]


def test_damaged_refused_and_cut_results(shop):
    shop.works.start()
    left = ["cut", 503, None]
    shop.cloud.say = {r"outputs/plate_1.gcode/\d+": lambda: left.pop(0) if left else None}
    assert "outcome" in shop.ended(shop.start())
    # damaged on the way: sent again, then given up and said
    bad = [422]
    shop.cloud.say = {"end": lambda: bad.pop() if bad else None}
    assert "outcome" in shop.ended(shop.start())
    shop.cloud.say = {"announce": 422}
    end = shop.ended(shop.start())
    assert end == {"error": "Le résultat n'a pas pu être envoyé."} and shop.cloud.asked[-4:] == ["announce"] * 3 + ["end"]
    # it does not want it any more, or has no room for it: forgotten
    for code in (402, 409):
        shop.cloud.say = {"announce": code}
        job = shop.start()
        eventually(lambda: not shop.store.works())
        assert job not in shop.cloud.ends


def test_cancelled_stopped_and_forbidden(shop, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_DELAY", "0.4")
    shop.works.start()

    def under_way():
        return eventually(lambda: (n := shop.works._now) and n.step == "run" and n.progress > 0.1 and shop.works.status()["running"])
    # cancelled from the cloud
    job = shop.start()
    assert under_way() == "Cube"
    t0 = time.monotonic()
    shop.run("work.cancel", job=job)
    eventually(lambda: shop.works.status() == {"running": None, "progress": None, "waiting": 0})
    assert time.monotonic() - t0 < 3 and job not in shop.cloud.ends
    eventually(lambda: list((shop.dir / "bridge-works").iterdir()) == [])
    # stopped here in the middle: taken up again at the next start
    job = shop.start()
    under_way()
    shop.works.stop()
    assert [w["job"] for w in shop.store.works()] == [job] and job not in shop.cloud.ends
    shop.cloud.fetched.clear()
    shop.open_works()
    shop.works.start()
    assert "outcome" in shop.ended(job) and shop.cloud.fetched == []
    # no longer allowed: stopped, and the cloud knows why
    job = shop.start()
    under_way()
    shop.store.allow("computing", False)
    assert "atelier" in shop.ended(job)["error"] and not [k for k in shop.cloud.parts if k[0] == job]
    # the association ends: nothing leaves any more
    shop.store.allow("computing", True)
    job = shop.start()
    under_way()
    shop.store.forget()
    eventually(lambda: shop.works._now is None and list((shop.dir / "bridge-works").iterdir()) == [])
    assert job not in shop.cloud.ends and shop.store.works() == []


def test_one_at_a_time_with_the_workshop(shop, monkeypatch):
    """The slicings asked here and in the cloud take turns."""
    from printos.slicing.jobs import slicing_jobs
    with slicing_jobs.slot:
        shop.works.start()
        job = shop.start()
        eventually(lambda: (n := shop.works._now) and n.step == "wait")
        assert job not in shop.cloud.ends
    assert "outcome" in shop.ended(job)


def test_results_gone_from_the_disk(shop):
    """A folder emptied between the slicing and its delivery: sliced again, never an empty success."""
    shop.works.start()
    shop.cloud.say = {"announce": 503}
    job = shop.start()
    eventually(lambda: (w := shop.store.works()) and w[0]["outcome"], 20)
    shop.works.stop()
    shutil.rmtree(shop.dir / "bridge-works" / job / "work")
    shop.cloud.say = {}
    shop.open_works()
    shop.works.start()
    assert "outcome" in shop.ended(job) and shop.cloud.parts[(job, "plate_1.gcode")]


def test_paths_left_out():
    from printos.bridge.computing import without_paths
    for text, want in (("preset C:\\Users\\Ada B\\x\\Fin.json: not found", None), ("in /home/ada/PrintOS/tmp/x.json", "in x.json"),
                       ("read D:/data/orca/a.opc", "read a.opc"), (r"\\nas\share\p.3mf missing", "p.3mf missing"),
                       ("50 mm/s and 1/2", "50 mm/s and 1/2"), ("https://example.org/a/b", "https://example.org/a/b"), ("0.4 mm", "0.4 mm")):
        got = without_paths(text)
        assert got == want if want else "Users" not in got


# ------------------------------------------------------------------ simulation: gmsh and CalculiX

CASE = {"youngs_modulus_mpa": 2000, "poisson_ratio": 0.35, "strength_mpa": 40, "fixed_side": "z-", "load_side": "z+", "force_n": [0, 0, -100], "mesh_size_mm": 3}


def simulate(shop, expect="ok", params=CASE, **changes):
    job, m = str(uuid.uuid4()), shop.cloud.models[0]
    models = [{"name": "Poteau", "format": "stl", "size": len(m), "sha256": hashlib.sha256(m).hexdigest()}]
    shop.run("work.start", expect, job=job, label="Poteau", spec={"kind": "simulate", "models": models, "params": params} | changes)
    return job


@pytest.fixture()
def solver(shop, monkeypatch):
    """The engine's own calculation, replaced: what it was given, and what it answers."""
    from printos.simulation import fea
    seen = SimpleNamespace(params=[], folders=[], error=None, hold=None)

    def run_static(path, params, progress, cancelled, folder):
        assert path.read_bytes() == shop.cloud.models[0]
        seen.params.append(params.model_dump())
        folder.mkdir(parents=True)               # as the real one does
        seen.folders.append(folder)
        progress(0.5, f"Étape 3/5 — {folder}")
        while seen.hold and not seen.hold.is_set():
            if cancelled():
                raise fea.SimCancelled("Simulation annulée")
            time.sleep(0.02)
        if seen.error:
            raise seen.error
        return {"run_id": "x", "params": {}, "assumptions": ["a"], "elapsed_s": 1.5, "timings": {"mesh": 1.0}, "reuse": {"mesh": False, "solution": None}, "solver": {"name": "direct", "threads": 4},
                "mesh": {"nodes": 10, "elements": 5, "element_type": "C3D10", "mesh_size_mm": 3, "sizing": {"mode": "manual"}, "algorithm": "hxt", "fixed_nodes": 3, "loaded_nodes": 3, "loaded_area_mm2": 100.0},
                "results": {"von_mises_max_mpa": 1.0, "von_mises_p99_mpa": 0.9, "displacement_max_mm": 0.01, "safety_factor": 40.0, "safety_factor_p99": 44.0, "max_stress_location": [0, 0, 0]},
                "field": {"positions": [0, 0, 0, 1, 0, 0, 0, 1, 0], "indices": [0, 1, 2], "von_mises": [0, 1, 0.5], "displacement": [0, 0.01, 0]}}
    monkeypatch.setattr(fea, "run_static", run_static)
    monkeypatch.setattr(fea, "tools_status", lambda: {"gmsh": {"available": True, "version": "4.13"}, "ccx": {"available": True, "path": "C:/Users/moi/ccx.exe"}, "ready": True, "threads": 4})
    return seen


def test_simulated_with_the_engine_of_this_computer(shop, solver):
    from printos.simulation import field
    shop.works.start()
    r = shop.run("compute.describe")
    assert r.computer.simulator.model_dump() == {"gmsh": "4.13", "ccx": True, "threads": 4} and "moi" not in r.model_dump_json()
    seen = []
    job = simulate(shop)
    eventually(lambda: seen.extend(shop.works.progress()) or shop.cloud.ends.get(job), 20)
    out = shop.ended(job)["outcome"]
    assert (out["kind"], out["results"]["safety_factor"], out["solver"]["name"]) == ("simulate", 40.0, "direct") and not {"field", "run_id", "assumptions"} & out.keys()
    assert field.unpack(shop.cloud.parts[(job, "field.bin")])["indices"] == [0, 1, 2] and set(shop.cloud.announced[job]) == {"field.bin"}
    assert solver.params[0]["force_n"] == [0, 0, -100] and solver.params[0]["quality"] == "balanced"
    # away from this computer's own simulations, and gone afterwards
    assert shop.client.get("/api/simulation/runs").json() == [] and not solver.folders[0].exists() and list((shop.dir / "bridge-works").iterdir()) == []
    assert all(str(shop.dir) not in (m.message or "") for m in seen)


def test_simulation_refused_or_failed(shop, solver, monkeypatch):
    from printos.simulation import fea
    shop.works.start()
    for wrong in ({"params": CASE | {"ccx_path": "calc.exe"}}, {"params": CASE | {"fixed_side": "z"}}, {"params": CASE | {"force_n": [0, 0, 1e300]}}, {"params": CASE | {"element_order": 9}},
                  {"path": "C:/x.stl"}, {"kind": "run"}):
        simulate(shop, "error", **wrong)
    # the reasons it gives are for the person, without the folders of this computer
    solver.error = RuntimeError(f"Maillage impossible : la surface est ouverte ({shop.dir}/x/surface.stl)")
    end = shop.ended(simulate(shop))
    assert end["error"].startswith("Maillage impossible") and str(shop.dir) not in end["error"]
    solver.error = KeyError("secret")
    assert "secret" not in shop.ended(simulate(shop))["error"]
    solver.error = None
    # the permission withdrawn, then the program removed
    shop.store.allow("computing", False)
    simulate(shop, "refused")
    shop.store.allow("computing", True)
    monkeypatch.setattr(fea, "tools_status", lambda: {"gmsh": {"available": True, "version": "4.13"}, "ccx": {"available": False, "path": None}, "ready": False, "threads": 4})
    simulate(shop, "error")
    assert "CalculiX" in shop.answer.message


def test_simulation_cancelled_beside_a_slicing(shop, solver):
    """It does not wait for the slicer, and stops when it is asked to."""
    from printos.slicing.jobs import slicing_jobs
    solver.hold = threading.Event()
    shop.works.start()
    with slicing_jobs.slot:
        job = simulate(shop)
        eventually(lambda: solver.params, 10)
        shop.run("work.cancel", job=job)
        eventually(lambda: not shop.store.works() and not shop.works.status()["running"], 10)
    assert job not in shop.cloud.ends
    eventually(lambda: list((shop.dir / "bridge-works").iterdir()) == [], 10)


def test_simulation_with_the_real_programs(shop):
    import trimesh

    from printos.simulation import fea, field
    if not fea.tools_status()["ready"]:
        pytest.skip("gmsh/CalculiX indisponibles")
    shop.cloud.models = [trimesh.creation.box((10, 10, 40)).export(file_type="stl")]
    shop.works.start()
    job = simulate(shop)
    end = shop.ended(job, 60)
    assert "outcome" in end, end
    out = end["outcome"]
    # a post of 10 x 10 mm under 100 N: 1 MPa, and u = F L / (E A) = 0.02 mm
    assert out["results"]["von_mises_p99_mpa"] == pytest.approx(1, rel=0.25) and out["results"]["displacement_max_mm"] == pytest.approx(0.02, rel=0.1)
    drawn = field.unpack(shop.cloud.parts[(job, "field.bin")])
    assert max(drawn["displacement"]) == pytest.approx(out["results"]["displacement_max_mm"], rel=0.01)
