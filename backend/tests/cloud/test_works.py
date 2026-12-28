"""Slicing asked from a workspace, on the service's side (the Bridge is played by the test). What the Bridge does with
it: tests/test_bridge_works.py; both together: test_bridge_process.py."""
import base64
import hashlib
import io
import json
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from printos.bridge import protocol as p
from printos.core import tenancy
from tests.test_slicing import cube

from .conftest import HEADERS, accepted_before_429
from .test_accounts import invite
from .test_assistant import ask, model, ready, rules, setup  # noqa: F401 - fixtures
from .test_link import Bridge, eventually
from .test_prints import Workshop, opened

ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": True, "computing": True}
SLICER = {"available": True, "compatible": True, "version": "2.5.2", "min_version": "2.5.0", "tested_versions": ["2.5.2"]}
CATALOG = {"version": "2.5.2", "vendors": ["Acme", "OrcaFilamentLibrary"], "keytypes": {"layer_height": False, "nozzle_temperature": True}, "presets": [
    {"type": "machine", "name": "Acme One 0.4 nozzle", "vendor": "Acme"},
    {"type": "process", "name": "0.20mm Standard @Acme One", "vendor": "Acme"}, {"type": "process", "name": "0.16mm Fine @Acme One", "vendor": "Acme"},
    {"type": "filament", "name": "Generic PLA @System", "vendor": "OrcaFilamentLibrary"}]}
VALUES = {"layer_height": "0.2", "printable_area": ["0x0", "200x0", "200x200", "0x200"], "printable_height": "180", "filament_type": ["PLA"], "nozzle_temperature": ["210"]}
PRESETS = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One", "filament": "system:Generic PLA @System"}
GCODE = b"; estimated printing time (normal mode) = 1h 0m 0s\nG28\n" * 100
SUMMARY = {"time_s": 3600.0, "weight_g": 12.5, "layers": 100, "cost": 0.3, "length_mm": 4000.0, "source": "statistics", "features": {"Outer wall": {"time_s": 60.0, "weight_g": 1.0}}}
PREVIEW = (lambda h: len(h).to_bytes(4, "little") + h)(json.dumps({"version": 2, "layers": []}).encode())
OUT = {"plate_1.gcode": GCODE, "plate_1.statistics.json": b'{"version": 1}', "settings.json": json.dumps(VALUES).encode(), "preview_plate_1.bin": PREVIEW}
OUTCOME = {"kind": "slice", "engine_version": "2.5.2", "plates": [{"index": 1, "summary": SUMMARY}], "warnings": ["floating regions"]}


@pytest.fixture()
def settings(settings, tmp_path):
    """One megabyte of files in the free plan."""
    from printos_cloud import entitlements
    plans = json.loads((entitlements.Path(entitlements.__file__).with_name("plans.json")).read_text(encoding="utf-8"))
    plans["free"]["limits"] |= {"storage_mb": 1, "bridges": 5}
    (tmp_path / "plans.json").write_text(json.dumps(plans), encoding="utf-8")
    return settings.model_copy(update={"plans_file": tmp_path / "plans.json"})


class Computer(Workshop):
    """A workshop whose computer has OrcaSlicer."""

    @staticmethod
    def adopt(w: Workshop) -> "Computer":
        w.__class__ = Computer
        w.slicer, w.catalog, w.values, w.said, w.answer = dict(SLICER), CATALOG, VALUES, {}, w.reply
        return w

    def reply(self, cmd):
        if (said := self.said.get(cmd["name"])) is not None:
            return said(cmd["args"]) if callable(said) else said
        return {"status": "ok"} | {"compute.describe": lambda: {"computer": {"slicer": self.slicer}}, "slicer.catalog": lambda: {"packed": p.pack(self.catalog)},
                                   "slicer.resolve": lambda: {"packed": p.pack(self.values)}}.get(cmd["name"], dict)()

    def asked(self, name) -> list[dict]:
        return [c["args"] for c in self.commands if c["name"] == name]

    def model(self, name="cube.stl", content=None, who=None) -> dict:
        r = (who or self.who).call("POST", "/models", files={"file": (name, content or cube(), "model/stl")})
        assert r.status_code == 201, r.text
        return r.json()

    def slice(self, start=True, status=201, who=None, **changes):
        body = {"models": [{"model_id": changes.pop("model", None) or self.model()["id"], "copies": 2}], "presets": PRESETS, "start": start} | changes
        r = (who or self.who).call("POST", "/slicing/jobs", json=body)
        assert r.status_code == status, r.text
        return r.json()

    def job(self, j) -> dict:
        return self.who.get(f"/slicing/jobs/{j['id']}")

    def ask(self, work: str, step: str, data: bytes = b"", bridge=None, device=None, key=None, audience="http://testserver", signed=None, sha256=None, **headers):
        b = bridge or self.b
        sha256 = sha256 if sha256 is not None else hashlib.sha256(data).hexdigest() if data else ""
        s = (key or b.key).sign(p.signed_work(audience, device or b.id, work, signed or step, sha256))
        method = "GET" if step.startswith("inputs") else "PUT" if step.startswith("outputs") else "POST"
        return b.http.request(method, p.WORK_PATH.format(job=work, step=step), content=data, headers=HEADERS | {
            "X-Bridge": device or b.id, "X-Bridge-Signature": base64.b64encode(s).decode(), "X-Content-SHA256": sha256} | headers)

    def announce(self, work, files=None, **changes):
        files = OUT if files is None else files
        return self.ask(work, "announce", json.dumps({"files": [{"name": n, "size": len(c), "sha256": hashlib.sha256(c).hexdigest()} | changes for n, c in files.items()]}).encode())

    def bring(self, work, files=None, outcome=None, piece=2000):
        """As the Bridge does; the last answer."""
        files = OUT if files is None else files
        r = self.announce(work, files)
        if r.status_code != 200:
            return r
        for name, content in files.items():
            have = r.json()["received"][name]
            while have < len(content):
                x = self.ask(work, f"outputs/{name}/{have}", content[have:have + piece])
                if x.status_code != 200:
                    return x
                have = x.json()["received"]
        return self.ask(work, "end", json.dumps({"outcome": outcome or OUTCOME}).encode())

    def works(self) -> list[tuple]:
        with self.who.http.app.state.service.db.tx(workspace=self.who.ws) as c:
            return [(r["kind"], r["status"], r["message"]) for r in c.execute("SELECT kind, status, message FROM cloud.works ORDER BY created_at").fetchall()]


@pytest.fixture()
def shop(person, server):
    with opened(person("ada"), server, policy=ALLOWED) as w:
        yield Computer.adopt(w)


def incoming(settings) -> list[str]:
    return sorted(f.name for f in (settings.data_dir / "incoming").iterdir()) if (settings.data_dir / "incoming").is_dir() else []


def test_from_the_page_to_the_queue(shop, settings):
    ada = shop.who
    e, = ada.get("/slicing/engines")
    assert (e["compatible"], e["version"], e["path"], e["profiles_dir"], e["problems"]) == (True, "2.5.2", None, None, [])
    cat = ada.get("/slicing/orca/catalog?type=process&q=fine")
    assert (cat["total"], cat["presets"][0]["name"], cat["version"]) == (1, "0.16mm Fine @Acme One", "2.5.2")
    r = ada.post("/slicing/orca/resolve", {"presets": PRESETS, "overrides": {"process": {"layer_height": 0.3}}, "printer_id": shop.printer})
    assert (r["values"]["layer_height"], r["types"]["layer_height"], r["engine_version"]) == ("0.2", "process", "2.5.2")
    assert shop.asked("slicer.resolve")[0]["process"] == {"name": "0.20mm Standard @Acme One", "inherits": "0.20mm Standard @Acme One", "values": {"layer_height": 0.3}}
    m = shop.model()
    j = shop.slice(model=m["id"], printer_id=shop.printer, overrides={"process": {"layer_height": 0.3}}, options={"orient": True}, name="Cube")
    work = j["job_id"]
    args, = shop.asked("work.start")
    # what the Bridge is told: models by their content, presets by their name and typed values
    assert args == {"job": work, "label": "Cube", "spec": {
        "kind": "slice", "machine": {"name": "Acme One 0.4 nozzle", "inherits": "Acme One 0.4 nozzle", "values": {}},
        "process": {"name": "0.20mm Standard @Acme One", "inherits": "0.20mm Standard @Acme One", "values": {"layer_height": 0.3}},
        "filament": {"name": "Generic PLA @System", "inherits": "Generic PLA @System", "values": {}},
        "models": [{"name": m["name"], "format": "stl", "size": len(cube()), "sha256": hashlib.sha256(cube()).hexdigest(), "copies": 2}],
        "orient": True, "allow_rotations": False, "export_3mf": True}}
    assert j["status"] == "queued" and ada.get(f"/jobs/{work}")["status"] == "running" and ada.get("/jobs")[0]["id"] == work
    assert ada.call("POST", f"/slicing/jobs/{j['id']}/start").status_code == 400 and ada.call("DELETE", f"/slicing/jobs/{j['id']}").status_code == 400
    # its models, whole or from where a transfer stopped
    assert shop.ask(work, "inputs/0").content == cube()
    r = shop.ask(work, "inputs/0", Range="bytes=100-")
    assert (r.status_code, r.content) == (206, cube()[100:])
    shop.ws.send_json({"type": "work_progress", "job": work, "step": "run", "progress": 0.5, "message": "Slicing mesh"})
    eventually(lambda: shop.job(j)["status"] == "running")
    assert (ada.get(f"/jobs/{work}")["progress"], ada.get(f"/jobs/{work}")["message"], shop.job(j)["message"]) == (0.475, "Slicing mesh", "Slicing mesh")
    assert shop.bring(work).json() == {"received": True}
    j = shop.job(j)
    assert (j["status"], j["progress"], j["engine_version"], j["warnings"]) == ("done", 1.0, "2.5.2", ["floating regions", *j["warnings"][1:]]) and "largeur" in j["warnings"][1]
    assert j["stats"]["summary"] == {"plates": 1, "time_s": 3600.0, "weight_g": 12.5, "length_mm": 4000.0, "cost": 0.3, "layers": 100}
    done = ada.get(f"/jobs/{work}")
    assert (done["status"], done["result"]["slice_job_id"]) == ("done", j["id"]) and shop.works() == [("slice", "done", None)] and incoming(settings) == []
    # everything the page and the viewer read
    assert ada.call("GET", f"/slicing/jobs/{j['id']}/files/plate_1.gcode").content == GCODE
    r = ada.call("GET", f"/slicing/jobs/{j['id']}/files/plate_1.gcode")
    assert "attachment" in r.headers["content-disposition"] and "Cube.gcode" in r.headers["content-disposition"]
    assert ada.call("GET", f"/slicing/jobs/{j['id']}/plates/1/preview").content == PREVIEW
    assert ada.get(f"/slicing/jobs/{j['id']}/plates/1/statistics") == {"version": 1}
    assert ada.call("GET", f"/slicing/jobs/{j['id']}/files/engine-log.txt").status_code == 400
    # to the queue, with its duration, then to a machine like any other file
    it = ada.post(f"/slicing/jobs/{j['id']}/queue", {})
    it = shop.item(it)
    assert (it["name"], it["has_file"], it["duration_estimate_s"], it["material_estimate"], it["printer_id"]) == ("Cube", True, 3600, 12.5, shop.printer)
    assert shop.launch(it).status_code == 200
    assert shop.asked("print.send")[0]["sha256"] == hashlib.sha256(GCODE).hexdigest()
    # the journal of the Bridge's commands does not repeat the settings; nor is a repeated request accepted
    with ada.http.app.state.service.db.tx(workspace=ada.ws) as c:
        assert c.execute("SELECT args FROM cloud.device_commands WHERE name = 'work.start'").fetchone()["args"] == {"job": work, "label": "Cube", "kind": "slice"}
    for step in ("inputs/0", "announce", "end"):
        assert shop.ask(work, step, b"{}" if step != "inputs/0" else b"").status_code in (409, 422)
    assert shop.bring(work).status_code == 409
    # deleted with its files
    before = ada.get("/cloud")["usage"]["storage_mb"] if "usage" in ada.get("/cloud") else None
    assert ada.call("DELETE", f"/slicing/jobs/{j['id']}").status_code == 200
    assert not list((settings.data_dir / "workspaces" / ada.ws).glob("slicing/jobs/*/out/*")) and (before is None or before > 0)


def test_what_the_bridge_refuses(shop):
    ada = shop.who
    shop.said["work.start"] = {"status": "error", "message": "Espace disque insuffisant"}
    r = shop.slice(status=409)
    assert "Espace disque" in r["detail"]
    j, = ada.get("/slicing/jobs")
    assert (j["status"], j["error"]) == ("error", "Espace disque insuffisant") and shop.works()[0][1] == "failed"
    del shop.said["work.start"]
    # one that fails there: its reason, its code and its details
    j = shop.slice(model=j["models"][0]["model_id"])
    assert shop.ask(j["job_id"], "end", json.dumps({"error": "Hors du plateau", "code": -50, "details": "plate 1: too large"}).encode()).status_code == 200
    j = shop.job(j)
    assert (j["status"], j["error"], j["error_code"], j["message"]) == ("error", "Hors du plateau", -50, "plate 1: too large")
    assert ada.get(f"/jobs/{j['job_id']}")["error"] == "Hors du plateau"
    # started again: another work
    again = ada.post(f"/slicing/jobs/{j['id']}/start")
    assert again["status"] == "queued" and again["job_id"] != j["job_id"] and shop.bring(again["job_id"]).status_code == 200
    # settings that would run a program, name a file or a server of the workshop never leave
    n = len(shop.asked("work.start"))
    for t, key in (("process", "post_process"), ("process", "filename_format"), ("machine", "print_host"), ("machine", "printhost_password"), ("machine", "bed_custom_model")):
        assert key in shop.slice(status=400, overrides={t: {key: "x"}})["detail"]
        assert ada.call("POST", "/slicing/orca/presets", json={"type": t, "name": "x", "inherits": PRESETS[t][7:], "overrides": {key: "x"}}).status_code == 400
    assert len(shop.asked("work.start")) == n


def test_no_answer(shop, monkeypatch):
    from printos_cloud.prints import NoAnswer
    hub = shop.who.http.app.state.service.hub
    ask = hub.ask
    monkeypatch.setattr(hub, "ask", lambda ws, device, name, *a: ask(ws, device, name, *a) and (_ for _ in ()).throw(NoAnswer("perdu")) if name == "work.start" else ask(ws, device, name, *a))
    shop.slice(status=409)
    work = shop.asked("work.start")[0]["job"]
    assert shop.who.get("/slicing/jobs")[0]["status"] == "error" and shop.ask(work, "inputs/0").status_code == 409


def test_cancelled(shop, settings):
    ada = shop.who
    j = shop.slice()
    work = j["job_id"]
    shop.announce(work)
    shop.ask(work, "outputs/plate_1.gcode/0", GCODE[:100])
    assert len(incoming(settings)) == 1
    ada.post(f"/slicing/jobs/{j['id']}/cancel")
    assert shop.job(j)["status"] == "cancelled" and ada.get(f"/jobs/{work}")["status"] == "cancelled" and incoming(settings) == []
    eventually(lambda: shop.asked("work.cancel") == [{"job": work}])
    # whatever the Bridge says after that changes nothing
    shop.ws.send_json({"type": "work_progress", "job": work, "step": "run", "progress": 0.9, "message": "x"})
    assert shop.bring(work).status_code == 409 == shop.ask(work, "inputs/0").status_code and shop.ask(work, "end", b'{"error": "x"}').status_code == 409
    time.sleep(0.2)
    assert (shop.job(j)["status"], shop.job(j)["error"]) == ("cancelled", None)
    # nor a failure noticed at the same instant
    works = shop.who.http.app.state.service.hub.works
    with tenancy.use(shop.who.http.app.state.service.background_tenant(ada.ws)):
        assert works._close(work, "trop tard") is False
    assert ada.get(f"/jobs/{work}")["status"] == "cancelled" and shop.job(j)["error"] is None
    # from the list of jobs
    j = ada.post(f"/slicing/jobs/{j['id']}/start")
    assert ada.post(f"/jobs/{j['job_id']}/cancel") == {"ok": True} and shop.job(j)["status"] == "cancelled"
    assert ada.post(f"/jobs/{j['job_id']}/cancel") == {"ok": False}


def test_an_outcome_against_a_cancellation(shop):
    """Whichever comes first, the job and the work say the same."""
    ada = shop.who
    m = shop.model()["id"]
    for _ in range(6):
        j = shop.slice(model=m)
        work = j["job_id"]
        shop.announce(work)
        for n, c in OUT.items():
            shop.ask(work, f"outputs/{n}/0", c)
        with ThreadPoolExecutor(2) as pool:
            a = pool.submit(shop.ask, work, "end", json.dumps({"outcome": OUTCOME}).encode())
            b = pool.submit(ada.call, "POST", f"/slicing/jobs/{j['id']}/cancel")
        now, w = shop.job(j), ada.get(f"/jobs/{work}")
        assert now["status"] == w["status"] and now["status"] == ("done" if a.result().status_code == 200 else "cancelled")
        assert b.result().status_code in (200, 400) and bool(now["outputs"]) == (now["status"] == "done")


def test_only_this_bridge(shop, person, server):
    work = shop.slice()["job_id"]
    n = "outputs/plate_1.gcode/0"
    shop.announce(work)
    with opened(person("eve"), server, policy=ALLOWED) as other:
        Computer.adopt(other)
        for step, data in (("inputs/0", b""), ("announce", b"{}"), (n, b"x"), ("end", b"{}")):
            assert shop.ask(work, step, data, key=Ed25519PrivateKey.generate()).status_code == 401
            assert shop.ask(work, step, data, audience="https://other.example").status_code == 401
            assert shop.ask(work, step, data, signed="end" if step != "end" else "announce").status_code == 401
            assert shop.ask(work, step, data, device=str(uuid.uuid4())).status_code == 401
            assert shop.ask(work, step, data, device=other.b.id).status_code == 401
            # its own signature, for the work of someone else
            valid = {"announce": json.dumps({"files": [{"name": "plate_1.gcode", "size": 1, "sha256": "0" * 64}]}).encode(), "end": b'{"error": "x"}'}.get(step, data)
            assert shop.ask(work, step, valid, bridge=other.b).status_code == 409
        # nor is a film's signature one for a work
        s = shop.b.key.sign(p.signed_film("http://testserver", shop.b.id, work, "inputs/0", ""))
        assert server.get(p.WORK_PATH.format(job=work, step="inputs/0"), headers=HEADERS | {"X-Bridge": shop.b.id, "X-Bridge-Signature": base64.b64encode(s).decode()}).status_code == 401
        other.ws.send_json({"type": "work_progress", "job": work, "step": "run", "progress": 0.9, "message": "piraté"})
        time.sleep(0.2)
        # nothing of it can be seen or changed from another workspace
        eve = other.who
        assert eve.get("/slicing/jobs") == [] and eve.call("GET", f"/jobs/{work}").status_code == 404 and eve.get("/jobs") == []
        jid = shop.who.get("/slicing/jobs")[0]["id"]
        for method, path in (("GET", ""), ("DELETE", ""), ("POST", "/start"), ("POST", "/cancel"), ("GET", "/files/plate_1.gcode"), ("GET", "/plates/1/preview"), ("POST", "/queue")):
            assert eve.call(method, f"/slicing/jobs/{jid}{path}", json={} if path == "/queue" else None).status_code == 404
        assert eve.call("POST", f"/jobs/{work}/cancel").status_code == 404
        # nor sliced with a model of someone else
        mine = shop.who.get("/models")
        mid = (mine["items"] if isinstance(mine, dict) else mine)[0]["id"]
        assert eve.call("POST", "/slicing/jobs", json={"models": [{"model_id": mid}], "presets": PRESETS}).status_code == 404
    j = shop.who.get("/slicing/jobs")[0]
    assert j["status"] == "queued" and "piraté" not in str(j)
    # a content that is not what was signed
    assert shop.ask(work, n, GCODE[:10], sha256=hashlib.sha256(b"x").hexdigest()).status_code == 400
    assert accepted_before_429(lambda: shop.ask(work, "inputs/0", key=Ed25519PrivateKey.generate()), 600) >= 100


def test_only_the_computer_it_was_given_to(shop, server):
    """Another Bridge of the same workspace is not concerned either."""
    ada = shop.who
    j = shop.slice()
    work = j["job_id"]
    b2 = Bridge(server, ada.post("/cloud/bridges/codes")["code"], "Bureau")
    ada.post(f"/cloud/bridges/{b2.id}/approve")
    with b2.connect(policy=ALLOWED) as ws2:
        for step, data in (("inputs/0", b""), ("announce", json.dumps({"files": [{"name": "plate_1.gcode", "size": 1, "sha256": "0" * 64}]}).encode()), ("end", b'{"error": "x"}')):
            assert shop.ask(work, step, data, bridge=b2).status_code == 409, step
        ws2.send_json({"type": "work_progress", "job": work, "step": "run", "progress": 0.9, "message": "piraté"})
        time.sleep(0.2)
        assert ada.get(f"/jobs/{work}")["message"] != "piraté" and shop.job(j)["status"] == "queued"
    assert shop.bring(work).status_code == 200


def test_only_results_of_a_slicing(shop, settings):
    work = shop.slice()["job_id"]
    for bad in ({"../x.gcode": b"x"}, {"run.exe": b"x"}, {"plate_0.gcode": b"x"}, {"plate_1.gcode.exe": b"x"}, {"project.3MF": b"x"}, {}):
        assert shop.announce(work, bad).status_code == 422
    assert shop.announce(work, {"settings.json": b"{}"}, size=17 << 20).status_code == 422
    twice = [{"name": "plate_1.gcode", "size": 1, "sha256": c * 64} for c in "ab"]
    assert shop.ask(work, "announce", json.dumps({"files": twice}).encode()).status_code == 422
    assert shop.ask(work, "outputs/plate_1.gcode/0", b"x").status_code == 422            # nothing announced
    shop.announce(work)
    assert shop.ask(work, "outputs/plate_2.gcode/0", b"x").status_code == 422
    # pieces out of order, or more than announced: not taken
    assert shop.ask(work, "outputs/plate_1.gcode/10", b"x").json() == {"received": 0}
    assert shop.ask(work, "outputs/plate_1.gcode/0", GCODE + b"x").json() == {"received": 0}
    # incomplete, altered
    assert shop.ask(work, "end", json.dumps({"outcome": OUTCOME}).encode()).status_code == 422
    r = shop.announce(work, {"plate_1.gcode": GCODE})
    shop.ask(work, "outputs/plate_1.gcode/0", GCODE[:-1] + b"!")
    assert r.status_code == 200 and shop.ask(work, "end", json.dumps({"outcome": OUTCOME}).encode()).status_code == 422 and incoming(settings) == []
    # an outcome that names a plate which did not come, or twice the same, or nothing that can be read
    plate = OUTCOME["plates"][0]
    for plates in ([plate | {"index": 2}], [plate, plate], []):
        assert shop.bring(work, outcome=OUTCOME | {"plates": plates}).status_code == 422
    assert shop.ask(work, "end", b'{"outcome": {"kind": "slice", "command": "x"}}').status_code == 422 == shop.ask(work, "end", b"{").status_code
    assert shop.bring(work, outcome=OUTCOME | {"plates": [plate | {"summary": SUMMARY | {"time_s": -1}}]}).status_code == 422
    assert shop.who.get("/slicing/jobs")[0]["status"] == "queued"
    assert shop.bring(work).status_code == 200


def test_storage_limit(shop, settings):
    ada = shop.who
    big = OUT | {"plate_1.gcode": GCODE[:50] * 30_000}
    j = shop.slice()
    r = shop.bring(j["job_id"], big, piece=1 << 20)
    assert r.status_code == 402 and "Mo de fichiers" in r.json()["detail"]
    assert shop.job(j)["status"] == "error" and "Mo de fichiers" in shop.job(j)["error"] and incoming(settings) == []
    # the room taken by something else during the transfer
    j = ada.post(f"/slicing/jobs/{j['id']}/start")
    fits = OUT | {"plate_1.gcode": GCODE[:50] * 12_000}
    assert shop.announce(j["job_id"], fits).status_code == 200
    for n, c in fits.items():
        shop.ask(j["job_id"], f"outputs/{n}/0", c)
    shop.model("big.stl", cube() + b"\n" * 600_000)
    assert shop.ask(j["job_id"], "end", json.dumps({"outcome": OUTCOME}).encode()).status_code == 402
    assert shop.job(j)["status"] == "error" and incoming(settings) == [] and not list((settings.data_dir / "workspaces" / ada.ws).glob("slicing/jobs/*/out/*"))


def test_which_computer(person, server, plan):
    ada = person("ada")
    from .test_prints import ALLOWED as NOT_ALLOWED
    assert "Aucun ordinateur" in ada.get("/slicing/engines")[0]["problems"][0]
    with opened(ada, server, policy=NOT_ALLOWED) as w:
        w = Computer.adopt(w)
        # connected, but its owner did not allow it: nothing is asked of it
        e, = ada.get("/slicing/engines")
        assert not e["compatible"] and "Aucun ordinateur" in e["problems"][0] and w.commands == []
        assert ada.call("GET", "/slicing/orca/catalog").status_code == 409
        w.slice(status=400, model=w.model()["id"])
        # another one, whose slicer is too old, then a third one that can
        b2 = Bridge(server, ada.post("/cloud/bridges/codes")["code"], "Bureau")
        ada.post(f"/cloud/bridges/{b2.id}/approve")
        with b2.connect(policy=ALLOWED) as ws2:
            old = Computer.adopt(Workshop(ada, b2, ws2))
            old.slicer = {"available": True, "compatible": False, "version": "2.3.0", "problems": ["trop ancien"]}
            e = eventually(lambda: (x := ada.get("/slicing/engines")[0])["version"] and x)
            assert not e["compatible"] and e["problems"] == ["Sur « Bureau » : trop ancien"]
            b3 = Bridge(server, ada.post("/cloud/bridges/codes")["code"], "Cave")
            ada.post(f"/cloud/bridges/{b3.id}/approve")
            with b3.connect(policy=ALLOWED) as ws3:
                good = Computer.adopt(Workshop(ada, b3, ws3))
                e = eventually(lambda: (x := ada.get("/slicing/engines")[0])["compatible"] and x)
                assert e["source"] == "Cave"
                good.slice(model=ada.get("/slicing/jobs")[0]["models"][0]["model_id"] if ada.get("/slicing/jobs") else good.model()["id"])
                assert len(good.asked("work.start")) == 1 and old.asked("work.start") == [] and w.commands == []
            eventually(lambda: not ada.get("/slicing/engines")[0]["compatible"])


def test_asked_once_for_everyone(shop):
    ada, app = shop.who, shop.who.http.app
    gate = threading.Event()
    shop.said["slicer.catalog"] = lambda a: gate.wait(5) and {"status": "ok", "packed": p.pack(CATALOG)}
    with ThreadPoolExecutor(3) as pool:
        looks = [pool.submit(ada.get, "/slicing/orca/catalog") for _ in range(3)]
        time.sleep(0.3)
        gate.set()
        assert {x.result()["total"] for x in looks} == {4}
    assert len(shop.asked("slicer.catalog")) == 1 and len(shop.asked("compute.describe")) == 1
    # asked again only when someone wants it
    e, = ada.post("/slicing/refresh")
    assert (e["presets"], e["checked"]) == (4, {"ok": 0, "broken": 0, "unchecked": 0})
    assert [a["refresh"] for a in shop.asked("slicer.catalog")] == [False, True]
    # a thread of the service is never held by a workspace that asks too much
    computers = app.state.service.computers
    for _ in range(4):
        computers.waiting.start(ada.ws)
    r = ada.call("POST", "/slicing/orca/resolve", json={"presets": PRESETS})
    assert r.status_code == 409 and "en même temps" in r.json()["detail"]
    for _ in range(4):
        computers.waiting.end(ada.ws)


def test_presets_follow_the_slicer(shop):
    """A preset saved here is checked against the list of the workshop's OrcaSlicer, which may change."""
    ada = shop.who
    mine = ada.post("/slicing/orca/presets", {"type": "process", "name": "Fin", "inherits": "0.16mm Fine @Acme One", "overrides": {"wall_loops": 4}})
    assert mine["status"] == "ok"
    ada.call("PUT", f"/slicing/orca/links/printer/{shop.printer}", json={"presets": {"machine": PRESETS["machine"], "process": f"printos:{mine['id']}"}})
    j = shop.slice(printer_id=shop.printer, presets={"filament": PRESETS["filament"]})
    assert shop.asked("work.start")[0]["spec"]["process"] == {"name": "Fin", "inherits": "0.16mm Fine @Acme One", "values": {"wall_loops": 4}}
    assert shop.job(j)["presets"]["process"] == f"printos:{mine['id']}"
    shop.slicer |= {"version": "2.6.0"}
    shop.catalog = CATALOG | {"version": "2.6.0", "presets": [x for x in CATALOG["presets"] if "Fine" not in x["name"]]}
    ada.post("/slicing/refresh")
    got, = ada.get("/slicing/orca/presets")
    assert (got["status"], got["checked_version"]) == ("broken", "2.6.0")
    # the tries of the search stop at the first one that goes with the machine
    shop.said["slicer.resolve"] = lambda a: {"status": "error", "message": "incompatible", "code": -17}
    assert ada.post("/slicing/orca/compatible-process", {"machine": PRESETS["machine"]})["process"] is None
    shop.said["slicer.resolve"] = {"status": "error", "message": "cassé", "code": -5}
    assert ada.call("POST", "/slicing/orca/compatible-process", json={"machine": PRESETS["machine"]}).status_code == 409


def test_answers_that_make_no_sense(shop):
    ada = shop.who
    for packed in ("", "not base64!", base64.b64encode(b"x").decode(), p.pack({"presets": "x"}), p.pack([1]), p.pack(CATALOG | {"cache": "C:/x"})):
        shop.said["slicer.catalog"] = {"status": "ok", "packed": packed}
        r = ada.call("GET", "/slicing/orca/catalog")
        assert (r.status_code, r.json()["detail"]) == (409, "Réponse inattendue du Bridge."), packed
    shop.said["slicer.catalog"] = {"status": "ok", "packed": p.pack({"presets": "x" * (17 << 20)})}      # small on the way, large once read
    assert ada.call("GET", "/slicing/orca/catalog").status_code == 409
    del shop.said["slicer.catalog"]
    for values in ([1], {"a": {"b": 1}}, {"k" * 81: "x"}, "x"):
        shop.said["slicer.resolve"] = {"status": "ok", "packed": p.pack(values)}
        assert ada.call("POST", "/slicing/orca/resolve", json={"presets": PRESETS}).status_code == 409


def test_who_may(shop, app, plan):
    ada = shop.who
    j = shop.slice()
    shop.bring(j["job_id"])
    plan(ada.org, "pro")
    vera, otto = invite(app, ada, "vera", "viewer"), invite(app, ada, "otto", "operator")
    paths = [("POST", "/slicing/refresh", None), ("POST", "/slicing/orca/resolve", {"presets": PRESETS}), ("POST", "/slicing/orca/presets", {"type": "process", "name": "v", "inherits": PRESETS["process"][7:]}),
             ("POST", "/slicing/jobs", {"models": j["models"], "presets": PRESETS}), ("POST", f"/slicing/jobs/{j['id']}/start", None), ("POST", f"/slicing/jobs/{j['id']}/queue", {}),
             ("DELETE", f"/slicing/jobs/{j['id']}", None), ("POST", f"/jobs/{j['job_id']}/cancel", None)]
    for method, path, body in paths:
        assert vera.call(method, path, json=body).status_code == 403, path
    assert vera.get("/slicing/jobs")[0]["status"] == "done" and vera.call("GET", f"/slicing/jobs/{j['id']}/plates/1/preview").status_code == 200
    assert vera.get("/slicing/engines")[0]["compatible"]
    assert otto.call("POST", "/slicing/jobs", json={"models": [{"model_id": j["models"][0]["model_id"]}], "presets": PRESETS, "start": True}).status_code == 201
    # what belongs to one computer is not here at all
    for method, path in (("GET", "/slicing/settings"), ("PUT", "/slicing/settings"), ("GET", "/slicing/orca/local-presets"), ("POST", "/slicing/orca/local-presets/import"), ("POST", f"/slicing/jobs/{j['id']}/send")):
        assert ada.call(method, path, json={}).status_code in (404, 405), path


def test_asked_to_the_assistant(shop, rules, model):  # noqa: F811
    """It slices like the person would: once accepted, on the workshop's computer, then into the queue."""
    ada = setup(shop.who, model)
    m = shop.model()["id"]
    model.script = [[("slicing_status", {}), ("slicing_find_presets", {"type": "process", "query": "fine"})],
                    [("slice_models", {"models": [{"model_id": m, "copies": 1}], "presets": PRESETS, "name": "Cube"})], [("add_slice_to_queue", {"job_id": 0})], "Fait."]
    c = ask(ada, "Tranche ce cube")
    assert [x["name"] for x in c["pending"]["calls"]] == ["slice_models"] and shop.asked("work.start") == []
    seen = str([x["content"] for x in c["messages"] if x["role"] == "tool"])
    assert "2.5.2" in seen and "0.16mm Fine @Acme One" in seen
    ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {x["id"]: True for x in c["pending"]["calls"]}})
    work = eventually(lambda: shop.asked("work.start"))[0]["job"]
    j = ada.get("/slicing/jobs")[0]
    model.script[0][0][1]["job_id"] = j["id"]
    assert shop.bring(work).status_code == 200
    c = ready(ada, c["id"])
    for _ in range(2):          # the queue asks as well
        if c["pending"]:
            ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {x["id"]: True for x in c["pending"]["calls"]}})
            c = ready(ada, c["id"])
    assert ada.get("/queue")[0]["name"] == "Cube" and ada.get("/queue")[0]["has_file"], c


def test_presets_imported(shop):
    ada = shop.who
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("process/Fin.json", json.dumps({"type": "process", "name": "Fin", "inherits": "0.16mm Fine @Acme One", "wall_loops": "4", "post_process": ["rm -rf /"]}))
        f.writestr("machine/Moi.json", json.dumps({"type": "machine", "name": "Moi", "inherits": "Acme One 0.4 nozzle", "print_host": "192.168.1.5", "printhost_apikey": "secret"}))
    r = ada.call("POST", "/slicing/orca/presets/import", files={"file": ("mine.zip", z.getvalue())})
    assert r.status_code == 200 and [x["name"] for x in r.json()["imported"]] == ["Fin", "Moi"]
    got = {x["name"]: x["overrides"] for x in ada.get("/slicing/orca/presets")}
    assert got == {"Fin": {"wall_loops": "4"}, "Moi": {}}


def test_given_up(shop, settings):
    ada, s = shop.who, shop.who.http.app.state.service
    m = shop.model()["id"]
    j = shop.slice(model=m)
    shop.announce(j["job_id"])
    shop.ask(j["job_id"], "outputs/plate_1.gcode/0", GCODE[:9])
    with s.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.works SET created_at = now() - interval '23 hours'")
    assert ada.http.app.state.scheduler.timers() == 0
    with s.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.works SET created_at = now() - interval '25 hours'")
    assert ada.http.app.state.scheduler.timers() == 1 and "nouvelles" in shop.job(j)["error"] and incoming(settings) == []
    # a model deleted before it was fetched
    j = shop.slice(model=m)
    ada.call("DELETE", f"/models/{m}")
    assert shop.ask(j["job_id"], "inputs/0").status_code == 409 and "n'existe plus" in shop.job(j)["error"]
    # the Bridge removed from the workspace
    j = shop.slice()
    assert ada.call("DELETE", f"/cloud/bridges/{shop.b.id}").status_code == 200
    assert "retiré" in shop.job(j)["error"] and shop.ask(j["job_id"], "inputs/0").status_code == 401
    assert not ada.get("/slicing/engines")[0]["compatible"]


def test_no_more_than_a_few_waiting(shop, monkeypatch):
    from printos_cloud import works
    monkeypatch.setattr(works, "AT_ONCE", 1)
    m = shop.model()["id"]
    shop.slice(model=m)
    assert "attendent déjà" in shop.slice(model=m, status=400)["detail"]
    assert [x["status"] for x in shop.who.get("/slicing/jobs")] == ["error", "queued"]
    # a list of settings too long for a command
    monkeypatch.setattr(works, "AT_ONCE", 9)
    monkeypatch.setattr(p, "MAX_SPEC", 100)
    assert "réglages" in shop.slice(model=m, status=400)["detail"]


def test_a_service_that_restarts(shop):
    """Nothing about a work is only in memory, except how far it is."""
    ada, hub = shop.who, shop.who.http.app.state.service.hub
    j = shop.slice()
    shop.announce(j["job_id"])
    shop.ask(j["job_id"], "outputs/plate_1.gcode/0", GCODE[:1000])
    from printos_cloud.works import Works
    hub.works = Works(hub.s, hub)
    from printos.slicing.jobs import slicing_jobs
    slicing_jobs.elsewhere = hub.works
    assert ada.get(f"/jobs/{j['job_id']}")["status"] == "running"
    assert shop.announce(j["job_id"]).json()["received"]["plate_1.gcode"] == 1000
    assert shop.bring(j["job_id"]).status_code == 200 and shop.job(j)["status"] == "done"

