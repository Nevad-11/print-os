"""3D analysis, repair and reports computed by the service: in a process of its own, limited, in turn, for one workspace."""
import io
import subprocess
import sys
import threading
import time
import zipfile

import pytest
import trimesh

from .test_library import on_disk, send, usage


def stl(mesh=None):
    return (mesh or trimesh.creation.box((20, 20, 20))).export(file_type="stl")


def holed():
    m = trimesh.creation.icosphere(3, radius=10)
    return trimesh.Trimesh(m.vertices, m.faces[12:], process=False)


def finish(who, job, ws=None, within=40.0):
    end = time.time() + within
    while time.time() < end:
        j = who.get(f"/jobs/{job['id']}", ws)
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError(f"still {j}")


def test_analyse_and_repair(person, settings):
    ada, eve = person("ada"), person("eve")
    m = send(ada, stl(holed()), "boule.stl").json()
    job = ada.post(f"/models/{m['id']}/analyze", {"min_wall_mm": 0.8})
    assert eve.call("GET", f"/jobs/{job['id']}").status_code == 404 and eve.call("POST", f"/jobs/{job['id']}/cancel").status_code == 404 and eve.get("/jobs") == []
    r = finish(ada, job)
    assert r["status"] == "done", r
    assert not r["result"]["checks"]["watertight"] and r["result"]["file"] == m["file_path"].rsplit("/")[-1]
    assert ada.get(f"/models/{m['id']}")["analysis"]["score"] == r["result"]["score"]
    drawn = ada.get(f"/analysis/{r['result']['overlay_key']}/overlays")
    assert drawn["open_edges"] and f"analysis/model-{m['id']}.json" in on_disk(settings, ada.ws)
    # nobody else's: same number, other workspace
    send(eve, stl())
    assert eve.call("GET", f"/analysis/model-{m['id']}/overlays").status_code == 404
    assert ada.call("GET", "/analysis/..%2Fx/overlays").status_code in (400, 404) and ada.call("GET", "/analysis/model-x/overlays").status_code == 400
    # repaired as a new model, counted, analysed
    fixed = finish(ada, ada.post(f"/models/{m['id']}/repair", {}))
    assert fixed["status"] == "done", fixed
    new = fixed["result"]["model_id"]
    assert fixed["result"]["after"]["watertight"] and ada.get(f"/models/{new}")["analysis"]["checks"]["watertight"]
    assert ada.call("GET", f"/models/{m['id']}/file").content == stl(holed())
    assert usage(ada) == pytest.approx(sum((settings.data_dir / "workspaces" / ada.ws / p).stat().st_size for p in on_disk(settings, ada.ws)))
    # the report, read like any other
    name = ada.post(f"/models/{m['id']}/report")["name"]
    assert "boule" in ada.call("GET", f"/reports/file/{name}").text and [x["name"] for x in ada.get("/reports")] == [name] and eve.get("/reports") == []
    assert eve.call("DELETE", f"/reports/file/{name}").status_code == 404 and ada.call("DELETE", f"/reports/file/{name}").status_code == 200 and ada.get("/reports") == []
    for x in (m["id"], new):
        assert ada.call("DELETE", f"/models/{x}").status_code == 200
    assert on_disk(settings, ada.ws) == [] and not list((settings.data_dir / "incoming").glob("*"))


def test_a_file_sent_to_the_assistant(person, app, settings):
    """What is drawn over it is as private as the conversation, and goes with it."""
    from printos.assistant import tools
    from printos.core import tenancy
    ada, bob = person("ada"), person("bob")
    link = ada.post("/cloud/invitations", {"email": bob.email, "role": "admin"})["link"]
    assert bob.http.post("/api/invitations/accept", json={"token": link.split("token=")[1]}).status_code == 200
    c = ada.post("/assistant/conversations")
    a = ada.call("POST", f"/assistant/attachments?conversation_id={c['id']}", files={"file": ("x.stl", stl())}).json()
    s = app.state.service
    with tenancy.use(s.tenant(ada.ws, "fr", user_id=ada.me()["user"]["id"])):
        assert tools.t_analyze_mesh(attachment_id=a["id"])["printable"]
    assert ada.call("GET", f"/analysis/att-{a['id']}/overlays").status_code == 200 and bob.call("GET", f"/analysis/att-{a['id']}/overlays", ada.ws).status_code == 404
    names = zipfile.ZipFile(io.BytesIO(bob.call("GET", "/cloud/export/files", ada.ws).content)).namelist()
    assert not [n for n in names if n.startswith(("analysis", "attachments"))], names
    assert len(on_disk(settings, ada.ws)) == 2
    with s.db.tx(workspace=ada.ws, user=ada.me()["user"]["id"]) as db:          # as when its author leaves
        db.execute("DELETE FROM workshop.conversations")
    s.files.clean(ada.ws)
    assert on_disk(settings, ada.ws) == []


def test_reports_asked_for(person):
    ada = person("ada")
    ada.post("/materials", {"name": "PLA", "kind": "filament", "quantity": 5, "low_stock_threshold": 100})
    a, b = ada.post("/reports/stock"), ada.post("/reports/activity?days=30")
    assert "PLA" in ada.call("GET", f"/reports/file/{a['name']}").text and {r["name"] for r in ada.get("/reports")} == {a["name"], b["name"]}
    assert ada.call("POST", "/reports/other").status_code == 404 and ada.call("DELETE", "/reports/file/..%2f..%2fx.html").status_code == 404


def test_who_may(person, app, monkeypatch):
    from printos_cloud import access
    ada = person("ada")
    m = send(ada, stl()).json()
    job = ada.post(f"/models/{m['id']}/analyze", {})
    finish(ada, job)
    name = ada.post("/reports/stock")["name"]
    monkeypatch.setitem(access.ROLES, "admin", access.ROLES["admin"] - {access.WRITE})
    for method, path in (("POST", f"/models/{m['id']}/analyze"), ("POST", f"/models/{m['id']}/repair"), ("POST", f"/models/{m['id']}/report"),
                         ("POST", "/reports/stock"), ("DELETE", f"/reports/file/{name}"), ("POST", f"/jobs/{job['id']}/cancel")):
        assert ada.call(method, path, json={}).status_code == 403, path
    assert ada.call("GET", f"/analysis/model-{m['id']}/overlays").status_code == 200 and len(ada.get("/reports")) == 1


def test_a_damaged_file(person):
    ada = person("ada")
    for content, name in ((b"solid nothing", "a.stl"), (b"\0" * 80 + b"\xff\xff\xff\x7f" + b"x" * 60, "b.stl"), (b"PK\x03\x04 broken", "c.3mf"), (b"f 1 2 3\n", "d.obj")):
        j = finish(ada, ada.post(f"/models/{send(ada, content, name).json()['id']}/analyze", {}))
        assert j["status"] == "error" and j["error"] and "Traceback" not in j["error"], (name, j)


def test_a_file_that_asks_too_much(person, app):
    """The process dies or gives up; the service and its next analysis do not."""
    ada = person("ada")
    compute = app.state.service.compute
    n = 1_200_000
    heavy = send(ada, b"\0" * 80 + n.to_bytes(4, "little") + (b"\0" * 12 + b"\0\0\x80?" + b"\0" * 34) * n, "lourd.stl").json()
    ok = send(ada, stl()).json()
    was, compute.memory_mb = compute.memory_mb, 700
    j = finish(ada, ada.post(f"/models/{heavy['id']}/analyze", {}))
    assert j["status"] == "error" and ("mémoire" in j["error"] or "trop lourd" in j["error"]), j
    compute.memory_mb = was
    assert finish(ada, ada.post(f"/models/{ok['id']}/analyze", {}))["status"] == "done"


def test_cancelled_and_stopped(person, app, monkeypatch):
    from printos_cloud import compute as c
    real = subprocess.Popen
    monkeypatch.setattr(c.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-c", "import time; time.sleep(60)"], **kw))
    ada = person("ada")
    m = send(ada, stl()).json()
    compute = app.state.service.compute
    first, second = ada.post(f"/models/{m['id']}/analyze", {}), ada.post(f"/models/{m['id']}/analyze", {})
    end = time.time() + 10
    while not compute._processes and time.time() < end:
        time.sleep(0.02)
    assert len(compute._processes) == 1                     # one at a time for a workspace
    assert {x["id"] for x in ada.get("/jobs")} == {first["id"], second["id"]}
    assert ada.post(f"/jobs/{second['id']}/cancel") == {"ok": True} and finish(ada, second, within=5)["status"] == "cancelled"
    assert ada.post(f"/jobs/{first['id']}/cancel") == {"ok": True} and finish(ada, first, within=5)["status"] == "cancelled"
    assert not compute._processes
    third = ada.post(f"/models/{m['id']}/analyze", {})
    while not compute._processes and time.time() < end + 10:
        time.sleep(0.02)
    t = time.time()
    compute.stop()
    assert finish(ada, third, within=5)["status"] == "cancelled" and time.time() - t < 3


def test_the_process_receives_no_secret(person, app, monkeypatch):
    from printos_cloud import compute as c
    seen, real = {}, subprocess.Popen

    def look(cmd, **kw):
        seen.update(kw["env"])
        return real(cmd, **kw)
    monkeypatch.setenv("PRINTOS_CLOUD_SECRET_KEY", "x")
    monkeypatch.setattr(c.subprocess, "Popen", look)
    ada = person("ada")
    assert finish(ada, ada.post(f"/models/{send(ada, stl()).json()['id']}/analyze", {}))["status"] == "done"
    assert seen and not [k for k in seen if k.startswith(("PRINTOS", "PATH", "HOME"))]


def test_each_workspace_in_turn():
    from printos.core.jobs import Cancelled
    from printos_cloud.compute import Turns
    turns, order, now, most = Turns(at_once=2, waiting=5), [], [], []
    go = threading.Event()

    def work(who, n):
        with turns.turn(who, lambda: False):
            now.append(who)
            most.append((len(now), now.count(who)))
            order.append((who, n))
            go.wait(5)
            time.sleep(0.05)
            now.remove(who)
    threads = []
    for who, n in (("a", 1), ("b", 1), ("a", 2), ("a", 3), ("a", 4), ("c", 1), ("b", 2)):
        threads.append(threading.Thread(target=work, args=(who, n)))
        threads[-1].start()
        time.sleep(0.05)
    for _ in range(2):
        threads.append(threading.Thread(target=work, args=("a", 5)))
        threads[-1].start()
    time.sleep(0.1)
    with pytest.raises(RuntimeError), turns.turn("a", lambda: False):
        pass
    with pytest.raises(Cancelled), turns.turn("d", lambda: True):
        pass
    go.set()
    for t in threads:
        t.join(10)
    assert max(m[0] for m in most) == 2 and max(m[1] for m in most) == 1
    assert order[:2] == [("a", 1), ("b", 1)] and order.index(("c", 1)) < order.index(("a", 3)), order
    assert not turns._queues and not turns._running


def test_the_assistant_uses_the_same(person, app):
    """run_sync goes through the same turns, in the same process."""
    from printos.assistant import tools
    from printos.core import tenancy
    ada = person("ada")
    m = send(ada, stl()).json()
    s = app.state.service
    with tenancy.use(s.tenant(ada.ws, "fr", user_id=ada.me()["user"]["id"])):
        r = tools.t_analyze_mesh(model_id=m["id"])
    assert r["printable"] and r["metrics"]["volume_cm3"] == pytest.approx(8)
