"""The commands of a machine and the files it keeps, asked from a workspace, on the service's side (the Bridge is played
by the test). What the Bridge does with them: tests/test_bridge_machines.py; both together: test_bridge_process.py."""
import threading
import time

import pytest

from .test_accounts import invite
from .test_link import R, eventually
from .test_prints import Workshop, opened

ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": True, "manual_control": True, "printer_files": True}
STORAGE = {"list": True, "delete": True, "start": True, "locations": ["local", "usb"]}
MACHINE = {"available": True, "protocol": "moonraker", "state": "idle", "axes": ["x", "y", "z"], "jog_steps": [1, 10], "homed": "xyz", "position": [1, 2, 3], "home": True,
           "heaters": [{"id": "extruder", "label": "Buse", "current": 24.1, "target": 0, "max": 300, "off_in": None}], "macros": [{"name": "PARK", "description": None}],
           "emergency_stop": True}
FILE = {"path": "séries/vis.gcode", "name": "vis.gcode", "kind": "file", "size": 7, "modified": 1700000000.0, "location": "local"}


class Machine(Workshop):
    """Answers like a Bridge; what was asked is kept in `commands`."""

    @staticmethod
    def adopt(w: Workshop) -> "Machine":
        w.__class__ = Machine
        w.task, w.said, w.answer = {"status": "running"}, {}, w.reply
        return w

    def reply(self, cmd):
        if cmd["name"] in self.said:
            return self.said[cmd["name"]]
        return {"status": "ok"} | {"machine.describe": {"machine": MACHINE}, "machine.task": {"task": self.task}, "files.list": {"files": [FILE]},
                                   "files.delete": {"failed": []}, "machine.control": {"started": "abc123"} if cmd["args"].get("action") in ("home", "macro") else {}}.get(cmd["name"], {})

    def asked(self, name) -> list[dict]:
        return [c["args"] for c in self.commands if c["name"] == name]

    def control(self, action, who=None, **args):
        return (who or self.who).call("POST", f"/printers/{self.printer}/control", json={"action": action, "args": args})

    def recorded(self) -> list[tuple]:
        with self.who.http.app.state.service.db.tx(workspace=self.who.ws) as c:
            return [(r["name"], r["status"]) for r in c.execute("SELECT name, status FROM cloud.device_commands ORDER BY created_at").fetchall()]


def shop_of(who, server, policy=ALLOWED, **live):
    return opened(who, server, policy=policy, storage=STORAGE, **live)


@pytest.fixture()
def shop(person, server):
    with shop_of(person("ada"), server) as w:
        yield Machine.adopt(w)


def test_machine_page(shop):
    d = shop.who.get(f"/printers/{shop.printer}/controls")
    assert (d["available"], d["axes"], d["heaters"][0]["max"], d["macros"][0]["name"], d["console"]) == (True, ["x", "y", "z"], 300, "PARK", None)
    # two people looking at it ask the machine once, and leave no trace
    n = len(shop.asked("machine.describe"))
    looks = [threading.Thread(target=shop.who.get, args=(f"/printers/{shop.printer}/controls",)) for _ in range(5)]
    [t.start() for t in looks], [t.join() for t in looks]
    assert len(shop.asked("machine.describe")) <= n + 1 and shop.recorded() == []


def test_commands(shop):
    ada = shop.who
    assert shop.control("jog", axis="x", distance=10).json() == {"ok": True}
    assert shop.asked("machine.control") == [{"printer": R(1), "action": "jog", "axis": "x", "distance": 10} | {k: None for k in ("axes", "heater", "target", "fan", "speed", "light", "value", "id", "name")}]
    # a long one goes on after the answer: asked to the Bridge, not kept here
    job = shop.control("macro", name="PARK").json()["job"]
    assert (job["status"], job["label"]) == ("running", "Neptune 4 : macro")
    assert ada.get(f"/jobs/{job['id']}")["status"] == "running"
    shop.task = {"status": "done", "responses": ["// ok"]}
    eventually(lambda: ada.get(f"/jobs/{job['id']}")["status"] == "done")
    assert ada.get(f"/jobs/{job['id']}")["result"] == {"responses": ["// ok"]}
    for said, error in (({"status": "failed", "message": "Must home axis first"}, "Must home"), ({"status": "unknown"}, "vérifiez la machine")):
        shop.task = said
        eventually(lambda: error in str(ada.get(f"/jobs/{job['id']}")["error"]))
    # refused there
    shop.said["machine.control"] = {"status": "error", "message": "Axe X non référencé"}
    r = shop.control("jog", axis="x", distance=10)
    assert r.status_code == 409 and r.json()["detail"] == "Axe X non référencé"
    assert [x for x in shop.recorded()] == [("machine.control", "ok")] * 2 + [("machine.control", "error")]
    # never sent at all
    n = len(shop.commands)
    for action, args in (("gcode", {"script": "M112"}), ("jog", {"axis": "e", "distance": 1}), ("jog", {"axis": "x", "distance": 500}), ("macro", {"name": "x" * 200}),
                         ("macro", {"name": "PARK", "script": "M112"}), ("home", {"printer": "9-9"}), ("set_temp", {"heater": "extruder", "target": 900})):
        r = shop.control(action, **args)
        assert r.status_code == 422 or args.get("printer"), (action, r.text)
    assert [c for c in shop.commands[n:] if c["args"]["printer"] != R(1)] == []
    assert ada.call("GET", f"/printers/{shop.printer}/raw").status_code == 404


def test_who_may(shop, app):
    w = shop.printer
    viewer = invite(app, shop.who, "vera", "viewer")
    paths = (("GET", f"/printers/{w}/controls", None), ("POST", f"/printers/{w}/control", {"action": "home"}), ("GET", f"/printers/{w}/files", None),
             ("POST", f"/printers/{w}/files/delete", {"paths": ["a"]}), ("POST", f"/printers/{w}/print", {"path": "a"}))
    for method, path, body in paths:
        assert viewer.call(method, path, json=body).status_code == 403, path
    assert shop.commands == []
    assert viewer.call("GET", "/jobs/machine-1-abc123").status_code == 404
    member = next(m for m in shop.who.get("/cloud/members")["members"] if m["email"].startswith("vera"))
    shop.who.call("PATCH", f"/cloud/members/{member['id']}", json={"role": "operator"}).raise_for_status()
    assert [viewer.call(m, path, json=body).status_code for m, path, body in paths] == [200] * 5


@pytest.mark.parametrize("policy", [{}, ALLOWED | {"manual_control": False, "printer_files": False, "remote_prints": False}])
def test_not_allowed_there(person, server, policy):
    with shop_of(person("ada"), server, policy={"discovery": True, "machine_control": True, "remote_prints": False} | policy) as w:
        w = Machine.adopt(w)
        ada, pid = w.who, w.printer
        assert "pas autorisées par « Atelier »" in ada.get(f"/printers/{pid}/controls")["reason"]
        caps = ada.get(f"/printers/{pid}/files/capabilities")
        assert (caps["available"], caps["list"], caps["stored"]["available"]) == (False, False, False) and "pas partagés" in caps["stored"]["reason"]
        for method, path, body in (("POST", "control", {"action": "emergency_stop"}), ("GET", "files", None), ("POST", "files/delete", {"paths": ["a"]}), ("POST", "print", {"path": "a"})):
            assert ada.call(method, f"/printers/{pid}/{path}", json=body).status_code == 409, path
        assert w.commands == [] and ada.get("/prints")["items"] == []


def test_files(shop):
    ada, base = shop.who, f"/printers/{shop.printer}"
    caps = ada.get(base + "/files/capabilities")
    assert (caps["available"], caps["list"], caps["delete"], caps["locations"], caps["stored"]) == (True, True, True, ["local", "usb"], {"available": True, "start": True})
    assert ada.get(base + "/files") == [FILE]
    assert ada.call("GET", base + "/files?location=../etc").status_code == 422
    ada.get(base + "/files?location=usb")
    assert [a["location"] for a in shop.asked("files.list")] == ["local", "usb"]
    shop.said["files.delete"] = {"status": "ok", "failed": ["b"]}
    assert ada.post(base + "/files/delete", {"paths": ["a", "b"]}) == {"deleted": ["a"], "failed": ["b"]}
    assert shop.asked("files.delete") == [{"printer": R(1), "paths": ["a", "b"]}]
    ada.get(base + "/files")
    assert len(shop.asked("files.list")) == 3                       # read again after a deletion


def test_only_listing(person, server):
    """The files are shared, not the right to print."""
    with shop_of(person("ada"), server, policy=ALLOWED | {"remote_prints": False}) as w:
        caps = Machine.adopt(w).who.get(f"/printers/{w.printer}/files/capabilities")
        assert (caps["available"], caps["list"], caps["stored"]) == (False, True, {"available": True, "start": False})


def test_starting_a_stored_file(shop):
    ada = shop.who
    m = ada.post("/materials", {"kind": "filament", "name": "PETG", "quantity": 1000})
    r = ada.post(f"/printers/{shop.printer}/print", {"path": "séries/vis.gcode", "name": "Vis", "material_id": m["id"], "material_used": 12})
    a, = shop.asked("files.start")
    assert (a["path"], a["name"]) == ("séries/vis.gcode", "Vis")
    assert ada.get(f"/jobs/{a['job']}")["status"] == "done" and ada.get(f"/jobs/{a['job']}")["label"] == "Lancement de vis.gcode sur Neptune 4"
    # the print of the workshop is the one prepared here: its material is kept, and counted at the end
    shop.event("print_job", job=a["job"], status="started")
    shop.print_event(7, "printing", name="vis.gcode", job=a["job"])
    one, = ada.get("/prints")["items"]
    assert (one["id"], one["name"], one["status"], one["material_id"]) == (r["print_id"], "Vis", "printing", m["id"])
    # refused by the machine: nothing stays
    shop.said["files.start"] = {"status": "error", "message": "Ce fichier n'est plus sur l'imprimante : a"}
    assert "n'est plus" in ada.call("POST", f"/printers/{shop.printer}/print", json={"path": "a"}).json()["detail"]
    assert len(ada.get("/prints")["items"]) == 1


@pytest.mark.parametrize("outcome", ["started", "failed"])
def test_a_start_whose_answer_is_lost(shop, monkeypatch, outcome):
    """The journal of the Bridge says what happened."""
    from printos_cloud import bridges

    class Hurried(bridges.Future):
        def result(self, timeout=None):
            return super().result(0.2)
    monkeypatch.setattr(bridges, "Future", Hurried)
    ada = shop.who
    shop.answer = lambda cmd: None
    r = ada.call("POST", f"/printers/{shop.printer}/print", json={"path": "a.gcode"})
    assert r.status_code == 409 and "vérifiez la machine" in r.json()["detail"]
    job = shop.asked("files.start")[0]["job"]
    assert ada.get("/prints")["items"][0]["status"] == "planned" and ada.get(f"/jobs/{job}")["status"] == "error"
    shop.event("print_job", job=job, status=outcome, **({"message": "Refusé"} if outcome == "failed" else {}))
    assert ada.get(f"/jobs/{job}")["status"] == ("done" if outcome == "started" else "error")
    assert [x["status"] for x in ada.get("/prints")["items"]] == (["planned"] if outcome == "started" else [])
    assert any("non lancée" in n["title"] for n in ada.get("/notifications")["items"]) == (outcome == "failed")


def test_a_stop_passes_before_the_others(shop):
    """Commands that never end keep neither the page nor the emergency stop from working."""
    from printos_cloud import bridges
    release = threading.Event()

    def slow(cmd):
        if cmd["args"].get("action") == "emergency_stop":
            return {"status": "ok"}
        threading.Thread(target=lambda: (release.wait(20), shop.ws.send_json({"type": "result", "id": cmd["id"], "status": "ok", "started": "x"})), daemon=True).start()
        return None
    shop.answer = slow
    waiting = [threading.Thread(target=shop.control, args=("macro",), kwargs={"name": "PARK"}) for _ in range(bridges.AT_ONCE)]
    [t.start() for t in waiting]
    eventually(lambda: len(shop.asked("machine.control")) == bridges.AT_ONCE)
    assert "Trop de commandes" in shop.control("home").json()["detail"]
    t0 = time.monotonic()
    assert shop.control("emergency_stop").status_code == 200 and time.monotonic() - t0 < 3
    release.set()
    [t.join(10) for t in waiting]


def test_another_workspace_gets_nothing(shop, person, server):
    """Its own Bridge or not, a machine is only reached from the workspace that follows it."""
    job = shop.control("macro", name="PARK").json()["job"]["id"]
    n = len(shop.commands)
    eve = person("eve")
    for method, path, body in (("GET", "controls", None), ("POST", "control", {"action": "home"}), ("GET", "files", None), ("GET", "files/capabilities", None),
                               ("POST", "files/delete", {"paths": ["a"]}), ("POST", "print", {"path": "a"})):
        r = eve.call(method, f"/printers/{shop.printer}/{path}", json=body)
        assert r.status_code == 404 or r.json().get("available") is False and "Bridge" not in r.text, (path, r.text)
    assert eve.call("GET", f"/jobs/{job}").status_code == 404
    assert len(shop.commands) == n
