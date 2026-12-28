"""Simulations of a workspace, computed by a computer of the workshop. The Bridge is played by the test, which signs its
requests like the real one; with the real engine: tests/cloud/test_bridge_process.py."""
import json
import time

import pytest

from printos.simulation import field

from .test_assistant import join, model, ready, rules, setup  # noqa: F401 - fixtures
from .test_link import Bridge, eventually
from .test_prints import opened
from .test_works import ALLOWED, Computer, incoming, settings  # noqa: F401 - fixture

FIELD = {"positions": [0, 0, 0, 10, 0, 0, 0, 10, 0, 0, 0, 40], "indices": [0, 1, 2, 0, 1, 3], "von_mises": [0.5, 1, 2, 4.25], "displacement": [0, 0, 0.001, 0.0125]}
OUT = {"field.bin": field.pack(FIELD)}
OUTCOME = {"kind": "simulate", "elapsed_s": 3.2, "timings": {"mesh": 1.0, "solve": 2.0},
           "mesh": {"nodes": 1200, "elements": 600, "element_type": "C3D10", "mesh_size_mm": 2.5, "sizing": {"mode": "auto", "quality": "balanced", "size": 2.5}, "algorithm": "hxt",
                    "fixed_nodes": 60, "loaded_nodes": 61, "loaded_area_mm2": 100.0},
           "results": {"von_mises_max_mpa": 4.25, "von_mises_p99_mpa": 3.9, "displacement_max_mm": 0.0125, "safety_factor": 9.4, "safety_factor_p99": 10.2, "max_stress_location": [1, 2, 3]},
           "solver": {"name": "direct", "threads": 8}, "reuse": {"mesh": False, "solution": None}}
CASE = {"youngs_modulus_mpa": 2400, "poisson_ratio": 0.35, "strength_mpa": 40, "force_n": [0, 0, -50], "material_label": "PLA noir"}


@pytest.fixture()
def shop(person, server):
    with opened(person("ada"), server, policy=ALLOWED) as w:
        c = Computer.adopt(w)
        c.simulator = {"gmsh": "4.13", "ccx": True, "threads": 8}
        usual = c.reply
        c.answer = lambda cmd: {"status": "ok", "computer": {"slicer": c.slicer, "simulator": c.simulator}} if cmd["name"] == "compute.describe" and "compute.describe" not in c.said else usual(cmd)
        yield c


def simulate(shop, who=None, status=200, model=None, **changes):
    m = model or shop.model("poteau.stl")["id"]
    r = (who or shop.who).call("POST", f"/models/{m}/simulate", json=CASE | changes)
    assert r.status_code == status, r.text
    return r.json()


def bring(shop, work, files=None, outcome=None):
    return shop.bring(work, OUT if files is None else files, outcome or OUTCOME)


def contents(shop, settings) -> list[str]:  # noqa: F811
    root = settings.data_dir / "workspaces" / shop.who.ws / "simulation"
    return sorted(f.name for f in root.rglob("*") if f.is_file()) if root.exists() else []


def test_from_the_page_and_back(shop, settings):  # noqa: F811
    ada = shop.who
    st = ada.get("/simulation/status")
    assert st["ready"] and st["computer"] == "Atelier" and st["gmsh"]["version"] == "4.13" and st["ccx"]["path"] is None
    m = shop.model("poteau.stl")
    job = simulate(shop, model=m["id"])
    a = eventually(lambda: shop.asked("work.start"))[0]
    assert a["job"] == job["id"] and job["status"] == "running" and job["label"] == "Simulation de poteau"
    # the part by its content, the case by its values, nothing else
    assert a["spec"]["models"] == [{"name": "poteau", "format": "stl", "size": m["size"] if "size" in m else a["spec"]["models"][0]["size"], "sha256": m["sha256"], "copies": 1}]
    assert a["spec"]["params"]["force_n"] == [0, 0, -50] and "material_label" not in a["spec"]["params"]
    assert shop.ask(job["id"], "inputs/0").status_code == 200
    shop.ws.send_json({"type": "work_progress", "job": job["id"], "step": "run", "progress": 0.5, "message": "Étape 3/5"})
    eventually(lambda: ada.get(f"/jobs/{job['id']}")["message"] == "Étape 3/5")
    assert bring(shop, job["id"]).status_code == 200
    j = ada.get(f"/jobs/{job['id']}")
    run = j["result"]["run_id"]
    assert (j["status"], j["result"]) == ("done", {"run_id": run})
    r, = ada.get(f"/simulation/runs?model_id={m['id']}")
    assert (r["run_id"], r["model_name"], r["model_id"], r["params"]["material_label"], r["results"]["safety_factor"]) == (run, "poteau", m["id"], "PLA noir", 9.4)
    assert abs(r["created_at"] - time.time()) < 60 and "field" not in r and any("isotrope" in x for x in r["assumptions"])
    whole = ada.get(f"/simulation/runs/{run}")
    assert whole["field"] == FIELD and {k: v for k, v in whole.items() if k != "field"} == r
    page = ada.post(f"/simulation/runs/{run}/report")["name"]
    assert "PLA noir" in ada.call("GET", f"/reports/file/{page}").text
    # another load on the same part, asked twice at once: these are two runs
    two = [simulate(shop, model=m["id"], force_n=[f, 0, 0])["id"] for f in (10, 20)]
    assert [bring(shop, w).status_code for w in two] == [200, 200] and len(ada.get("/simulation/runs")) == 3 == len(contents(shop, settings))
    assert incoming(settings) == []
    with ada.http.app.state.service.db.tx(workspace=ada.ws) as c:
        assert c.execute("SELECT count(*) AS n FROM workshop.files WHERE key LIKE 'simulation/%%' AND size > 50").fetchone()["n"] == 3
    # deleted alone, then with its model
    assert ada.call("DELETE", f"/simulation/runs/{run}").json() == {"ok": True} and ada.call("DELETE", f"/simulation/runs/{run}").status_code == 404
    assert ada.call("GET", f"/simulation/runs/{run}").status_code == 404 and len(contents(shop, settings)) == 2
    assert ada.call("DELETE", f"/models/{m['id']}").status_code == 200
    assert ada.get("/simulation/runs") == [] and eventually(lambda: contents(shop, settings) == [])


def test_no_computer_for_it(shop, plan):
    ada = shop.who
    m = shop.model()["id"]
    shop.simulator = {"gmsh": "4.13", "ccx": False, "threads": 8}
    ada.http.app.state.service.computers._said.clear()
    st = ada.get("/simulation/status")
    assert not st["ready"] and st["help"] == "Sur « Atelier » : gmsh ou CalculiX n'y est pas installé." and ada.get("/slicing/engines")[0]["compatible"]
    assert simulate(shop, model=m, status=409)["detail"] == st["help"] and shop.asked("work.start") == [] == shop.works()
    # a Bridge that says nothing about it (an earlier version)
    shop.said = {"compute.describe": {"status": "ok", "computer": {"slicer": shop.slicer}}}
    ada.http.app.state.service.computers._said.clear()
    assert not ada.get("/simulation/status")["ready"]


def test_another_computer_that_can(shop, server):
    """The one that has CalculiX simulates, the one that has OrcaSlicer slices."""
    ada = shop.who
    shop.simulator = {"gmsh": None, "ccx": False, "threads": 2}
    b2 = Bridge(server, ada.post("/cloud/bridges/codes")["code"], "Zone B")
    ada.post(f"/cloud/bridges/{b2.id}/approve")
    with b2.connect(policy=ALLOWED):
        links = ada.http.app.state.service.hub.links
        seen = eventually(lambda: links.get(b2.id))
        computers = ada.http.app.state.service.computers
        real = computers._ask
        from printos.bridge import protocol as p
        computers._ask = lambda link, name, args, timeout: p.Result(id="x", status="ok", computer=p.Computer(slicer=p.Slicer(), simulator=p.Simulator(gmsh="4.12", ccx=True, threads=4))) \
            if link is seen and name == "compute.describe" else real(link, name, args, timeout)
        assert ada.get("/simulation/status")["computer"] == "Zone B" and ada.get("/slicing/engines")[0]["source"] == "Atelier"
        asked, hub = [], ada.http.app.state.service.hub
        hub.ask = lambda workspace, device, name, args, user: asked.append((name, device))
        simulate(shop)
        assert asked == [("work.start", b2.id)]


@pytest.mark.parametrize("wrong", [{"youngs_modulus_mpa": 1e12}, {"force_n": [0, 0, 1e30]}, {"fixed_side": "z"}, {"load_side": "z-"}, {"poisson_ratio": 0.5}, {"youngs_modulus_mpa": None},
                                   {"mesh_size_mm": 1e9}, {"force_n": [1]}, {"solver": "calc.exe"}])
def test_values_that_make_no_sense(shop, wrong):
    r = shop.who.call("POST", f"/models/{shop.model()['id']}/simulate", json=CASE | wrong)
    assert r.status_code in (400, 422), r.text
    assert shop.asked("work.start") == [] == shop.works()


def test_only_what_a_simulation_gives(shop, settings):  # noqa: F811
    job = simulate(shop)["id"]
    raw = OUT["field.bin"]
    far = raw[:-4] + b"\x09\0\0\0"
    nan = raw[:12] + b"\0\0\xc0\x7f" + raw[16:]
    for files in ({"plate_1.gcode": b"G28"}, {"field.bin.exe": raw}, {"result.json": b"{}"}):
        assert shop.announce(job, files).status_code == 422, files
    for content in (b"x", raw[:-1], raw + b"0", far, nan, b"\x1f\x8b" + raw):
        assert bring(shop, job, {"field.bin": content}).status_code == 422, content[:8]
    assert bring(shop, job, outcome={"kind": "slice", "plates": [{"index": 1, "summary": {}}]}).status_code == 422
    assert shop.announce(job, {}).status_code == 422
    other = simulate(shop)["id"]                 # its end, without the file
    assert shop.ask(other, "end", json.dumps({"outcome": OUTCOME}).encode()).status_code == 422
    for part, value in (("elapsed_s", -1), ("solver", {"name": "x" * 50, "threads": 1}), ("timings", {"mesh": "<b>"}), ("path", "C:/"), ("mesh", OUTCOME["mesh"] | {"element_type": "<script>"}),
                        ("results", OUTCOME["results"] | {"von_mises_max_mpa": None})):
        assert bring(shop, job, outcome=OUTCOME | {part: value}).status_code == 422, part
    assert shop.who.get("/simulation/runs") == [] == contents(shop, settings) and shop.who.get(f"/jobs/{job}")["status"] == "running"
    assert bring(shop, job).status_code == 200


def test_cancelled_failed_or_without_its_model(shop, settings):  # noqa: F811
    ada = shop.who
    job = simulate(shop)["id"]
    assert ada.post(f"/jobs/{job}/cancel") == {"ok": True} and ada.get(f"/jobs/{job}")["status"] == "cancelled"
    eventually(lambda: shop.asked("work.cancel") == [{"job": job}])
    assert bring(shop, job).status_code == 409 and ada.post(f"/jobs/{job}/cancel") == {"ok": False}
    job = simulate(shop)["id"]
    assert shop.ask(job, "end", json.dumps({"error": "Maillage impossible : la surface est ouverte"}).encode()).status_code == 200
    assert (ada.get(f"/jobs/{job}")["status"], ada.get(f"/jobs/{job}")["error"]) == ("error", "Maillage impossible : la surface est ouverte")
    m = shop.model()["id"]
    job = simulate(shop, model=m)["id"]
    ada.call("DELETE", f"/models/{m}")
    assert bring(shop, job).status_code == 409 and ada.get(f"/jobs/{job}")["error"] == "Le modèle n'existe plus."
    assert ada.get("/simulation/runs") == [] == contents(shop, settings) == incoming(settings)


def test_storage_limit(shop, settings):  # noqa: F811
    """A megabyte in the free plan: what is kept counts, and is larger than what travels."""
    n = 30_000
    big = {"positions": [0.1234] * 3 * n, "indices": [0, 1, 2] * n, "von_mises": [1.0] * n, "displacement": [0.001] * n}
    job = simulate(shop)["id"]
    r = bring(shop, job, {"field.bin": field.pack(big)}) if len(field.pack(big)) < 1 << 20 else None
    assert r is not None and r.status_code == 402, r and r.text
    j = shop.who.get(f"/jobs/{job}")
    assert j["status"] == "error" and "Mo" in j["error"] and shop.who.get("/simulation/runs") == [] == contents(shop, settings) == incoming(settings)


def test_who_may(shop, person):
    ada, vic, eve = shop.who, person("vic"), person("eve")
    join(ada, vic, "viewer")
    m = shop.model()["id"]
    job = simulate(shop, model=m)["id"]
    bring(shop, job)
    run = ada.get("/simulation/runs")[0]["run_id"]
    assert vic.get("/simulation/runs", ada.ws)[0]["run_id"] == run and vic.get(f"/simulation/runs/{run}", ada.ws)["field"] == FIELD
    for method, path in (("POST", f"/models/{m}/simulate"), ("DELETE", f"/simulation/runs/{run}"), ("POST", f"/simulation/runs/{run}/report"), ("POST", f"/jobs/{job}/cancel")):
        assert vic.call(method, path, ada.ws, json=CASE).status_code == 403, path
        assert eve.call(method, path, ada.ws, json=CASE).status_code == 404, path
        assert eve.call(method, path, json=CASE).status_code in (404, 400) or eve.call(method, path, json=CASE).json() == {"ok": False}, path
    assert eve.get("/simulation/runs") == [] and eve.call("GET", f"/simulation/runs/{run}").status_code == 404


def test_asked_to_the_assistant(shop, rules, model, person, settings):  # noqa: F811
    """The result comes in the answer. For a file sent in a conversation, nobody else learns anything of it."""
    ada, bob = setup(shop.who, model), person("bob")
    join(ada, bob, "admin")
    m = shop.model("poteau.stl")["id"]

    def answered(cid, **part):
        before = len(shop.asked("work.start"))
        model.script = [[("run_simulation", CASE | part)], "Ça tient."]
        assert ada.post(f"/assistant/conversations/{cid}/messages", {"text": "Est-ce que ça tient ?"}) == {"status": "working"}
        asked = eventually(lambda: shop.asked("work.start")[before:])[0]
        label = [j["label"] for j in bob.get("/jobs", ada.ws) if j["id"] == asked["job"]][0]
        assert bring(shop, asked["job"]).status_code == 200
        c = ready(ada, cid)
        done = [x["content"] for x in c["messages"] if x["role"] == "tool"]
        assert not done[-1]["error"] and "von_mises_max_mpa" in json.dumps(model.seen[-1]["messages"]), done
        return asked, label
    _, label = answered(ada.post("/assistant/conversations")["id"], model_id=m)
    assert label == "Simulation de poteau" and len(bob.get("/simulation/runs", ada.ws)) == 1
    cid = ada.post("/assistant/conversations")["id"]
    att = ada.call("POST", f"/assistant/attachments?conversation_id={cid}", files={"file": ("zibeline.stl", ada.call("GET", f"/models/{m}/file").content, "model/stl")}).json()
    asked, label = answered(cid, attachment_id=att["id"])
    assert "zibeline" not in label + json.dumps(asked) and label == "Simulation de Fichier de l'assistant"
    mine = ada.get("/simulation/runs")
    assert [r["model_name"] for r in mine] == ["zibeline.stl", "poteau"] and [r["model_name"] for r in bob.get("/simulation/runs", ada.ws)] == ["poteau"]
    run = mine[0]["run_id"]
    assert bob.call("GET", f"/simulation/runs/{run}", ada.ws).status_code == 404 == bob.call("DELETE", f"/simulation/runs/{run}", ada.ws).status_code
    assert "zibeline" not in json.dumps(bob.get("/cloud/export", ada.ws)) and "zibeline" in json.dumps(ada.get("/cloud/export"))
    assert run.encode() not in bob.call("GET", "/cloud/export/files", ada.ws).content and run.encode() in ada.call("GET", "/cloud/export/files").content
    assert len(contents(shop, settings)) == 2
    ada.call("DELETE", f"/assistant/conversations/{cid}")
    assert len(ada.get("/simulation/runs")) == 1 and eventually(lambda: len(contents(shop, settings)) == 1)
