"""Regressions found by the review of 1.9.1."""
import threading
import time

import httpx
import pytest

from tests.test_autostart import _connected, _setup


class Ops:
    can_start = can_upload = True
    formats = ["gcode"]

    def upload(self, path, target, progress, cancelled):
        return {"path": target}

    def start(self, path):
        return True


@pytest.fixture()
def online(client, monkeypatch):
    """A connected printer whose file operations can be replaced."""
    from printos.printers.monitor import monitor
    box = {"ops": Ops(), "status": {"online": True, "state": "idle"}}
    monkeypatch.setattr(monitor, "status", lambda _: box["status"])
    monkeypatch.setattr(monitor, "file_ops", lambda _: box["ops"])
    printer, item = _setup(client)
    _connected(client, printer)
    client.post(f"/api/queue/{item['id']}/file", files={"file": ("a.gcode", b"G28\n")})
    return client, printer, item, box


def wait(cond, t=8.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------- phone
def test_phone_cannot_change_what_the_computer_runs(client):
    from fastapi.testclient import TestClient
    from printos.core.remote import SCOPE_FLAG, remote

    async def via_phone(scope, receive, send):
        await client.app({**scope, SCOPE_FLAG: True}, receive, send)
    phone = TestClient(via_phone, headers={"Authorization": f"Bearer {remote.key()}"})
    for method, path in (("PUT", "/api/slicing/settings"), ("PUT", "/api/settings/ai"), ("PUT", "/api/settings/simulation"),
                         ("PUT", "/api/settings/ai/openai/api-key"), ("DELETE", "/api/settings/ai/openai/api-key"),
                         ("POST", "/api/backups/x.zip/restore"), ("POST", "/api/backups/import"), ("DELETE", "/api/backups/x.zip"),
                         ("GET", "/api/backups/x.zip/download"), ("GET", "/api/remote")):
        assert phone.request(method, path, json={}).status_code == 403, (method, path)
    for path in ("/api/queue", "/api/settings", "/api/backups", "/api/planner/plan", "/api/slicing/settings"):
        assert phone.get(path).status_code == 200, path
    assert client.put("/api/settings/simulation", json={"ccx_path": None}).status_code == 200     # the computer still can


def test_non_ascii_key_is_refused_cleanly(client):
    from printos.core.remote import remote
    client.headers.pop("Authorization")
    assert client.get("/api/printers", params={"token": "é"}).status_code == 401
    assert remote.check("é") is False


def test_restore_keeps_this_computers_phone_access(client):
    from printos.core.db import set_setting
    from printos.core.remote import load_settings
    from printos.modules import backup
    b = backup.create_backup()
    set_setting("remote", {"enabled": True, "port": 8799, "tailscale": False})
    backup.restore(backup.backup_path(b["name"]))
    assert load_settings()["enabled"] is True and load_settings()["port"] == 8799


# ---------------------------------------------------------------- launches
def test_transfer_cancelled_before_it_runs_frees_the_part(online):
    from printos.core.jobs import jobs
    from printos.modules import registry
    client, p, it, _ = online
    gate = threading.Event()
    for _ in range(2):
        jobs.submit("backup", "busy", lambda ctx: gate.wait(10))
    try:
        r = client.post(f"/api/queue/{it['id']}/launch", json={"printer_id": p["id"], "mode": "send"}).json()
        client.post(f"/api/queue/{it['id']}/reset")          # the queue's "cancel the launch"
        q = registry.queue_items.get(it["id"])
        assert q["status"] == "queued" and q["current_print_id"] is None and "annulé" in q["last_result"]
        assert jobs.get(r["job"]["id"]).status == "cancelled" and registry.prints.list() == []
    finally:
        gate.set()


def test_cancel_during_the_transfer_never_starts_the_print(online):
    from printos.modules import registry
    client, p, it, box = online
    sending, go, started = threading.Event(), threading.Event(), []

    class Slow(Ops):
        def upload(self, path, target, progress, cancelled):
            sending.set()
            go.wait(5)
            return {"path": target}

        def start(self, path):
            started.append(path)
    box["ops"] = Slow()
    client.post(f"/api/queue/{it['id']}/launch", json={"printer_id": p["id"], "mode": "send"})
    assert sending.wait(5)
    client.post(f"/api/queue/{it['id']}/reset")
    go.set()
    assert wait(lambda: registry.queue_items.get(it["id"])["status"] == "queued")
    assert started == [] and registry.prints.list() == []


def test_printer_that_does_not_answer_leaves_no_stray_record(online):
    from printos.modules import registry
    client, p, it, box = online

    class Dead(Ops):
        def start(self, path):
            raise httpx.ReadTimeout("timeout")
    box["ops"] = Dead()
    registry.queue_items.update(it["id"], {"printer_file": "a.gcode", "printer_file_printer_id": p["id"]})
    r = client.post(f"/api/queue/{it['id']}/launch", json={"printer_id": p["id"], "mode": "printer_file"})
    assert r.status_code == 400 and "écran" in r.json()["detail"]
    assert registry.prints.list() == [] and registry.queue_items.get(it["id"])["status"] == "queued"


def test_slow_printer_does_not_lock_the_queue(online):
    from printos.modules import registry
    client, p, it, box = online
    other = client.post("/api/queue", json={"name": "autre", "kind": "fdm"}).json()
    entered, go = threading.Event(), threading.Event()

    class Slow(Ops):
        def start(self, path):
            entered.set()
            go.wait(5)
    box["ops"] = Slow()
    registry.queue_items.update(it["id"], {"printer_file": "a.gcode", "printer_file_printer_id": p["id"]})
    out = {}
    t = threading.Thread(target=lambda: out.update(r=client.post(f"/api/queue/{it['id']}/launch",
                                                                 json={"printer_id": p["id"], "mode": "printer_file"})))
    t.start()
    assert entered.wait(5)
    t0 = time.monotonic()
    assert client.patch(f"/api/queue/{other['id']}", json={"name": "x"}).status_code == 200
    assert time.monotonic() - t0 < 2
    go.set()
    t.join(5)
    assert out["r"].status_code == 200 and registry.queue_items.get(it["id"])["status"] == "printing"


def test_launch_restored_from_a_backup_is_not_stuck(online):
    from printos.api.printfiles import _planned
    from printos.modules import backup, registry
    client, p, it, _ = online
    pr = _planned(p["id"], "a.gcode", "x", None, None, None, source="queue")
    registry.queue_items.update(it["id"], {"status": "launching", "current_print_id": pr["id"]})
    b = backup.create_backup()
    backup.restore(backup.backup_path(b["name"]))
    assert registry.queue_items.get(it["id"])["status"] == "queued"


# ---------------------------------------------------------------- queue
def test_no_copy_left_cannot_be_launched(online):
    from printos.modules import printqueue, registry
    client, p, it, _ = online
    client.patch(f"/api/queue/{it['id']}", json={"quantity": 3})
    registry.queue_items.update(it["id"], {"done_count": 2})
    assert client.patch(f"/api/queue/{it['id']}", json={"quantity": 2}).json()["status"] == "done"
    assert client.post(f"/api/queue/{it['id']}/launch", json={"printer_id": p["id"], "mode": "manual"}).status_code == 400
    assert client.patch(f"/api/queue/{it['id']}", json={"quantity": 3}).json()["status"] == "queued"
    # left over by an earlier version
    registry.queue_items.update(it["id"], {"quantity": 2, "status": "queued"})
    assert printqueue.list_items() == [] and registry.queue_items.get(it["id"])["status"] == "done"


def test_split_prints_the_same_part_on_two_machines(online):
    from printos.modules import autostart, printqueue, registry
    client, p, it, _ = online
    registry.queue_items.update(it["id"], {"printer_id": None, "quantity": 2})
    p2 = client.post("/api/printers", json={"name": "B", "kind": registry.queue_items.get(it["id"])["kind"]}).json()
    _connected(client, p2)
    last = client.post("/api/queue", json={"name": "dernier", "kind": "fdm"}).json()
    for x in (p, p2):
        autostart.set_mode(x["id"], "confirm")
    start = time.time() + 3600
    autostart.program(p["id"], it["id"], start, plate_confirmed=True)
    with pytest.raises(autostart.AutostartError, match="Séparer un exemplaire"):
        autostart.program(p2["id"], it["id"], start, plate_confirmed=True)
    assert client.post(f"/api/queue/{it['id']}/split", json={}).status_code == 409      # programmed: cancel first
    autostart.cancel(autostart.schedule()[0]["id"])
    new = client.post(f"/api/queue/{it['id']}/split", json={}).json()
    assert new["quantity"] == 1 and registry.queue_items.get(it["id"])["quantity"] == 1
    assert printqueue.stored_file(new).read_bytes() == b"G28\n"
    assert [i["id"] for i in printqueue.list_items()] == [it["id"], new["id"], last["id"]]
    autostart.program(p["id"], it["id"], start, plate_confirmed=True)
    autostart.program(p2["id"], new["id"], start, plate_confirmed=True)
    assert client.post(f"/api/queue/{last['id']}/split", json={}).status_code == 400     # a single copy


def test_deleting_a_printer_cancels_its_start(online):
    from printos.modules import autostart, registry
    client, p, it, _ = online
    registry.queue_items.update(it["id"], {"printer_id": None})
    autostart.set_mode(p["id"], "confirm")
    autostart.program(p["id"], it["id"], time.time() + 3600, plate_confirmed=True)
    assert client.delete(f"/api/printers/{p['id']}").status_code == 200
    assert autostart.schedule() == [] and autostart.modes() == {}
    assert client.patch(f"/api/queue/{it['id']}", json={"name": "libre"}).status_code == 200


# ---------------------------------------------------------------- prints that ended while PRINT OS was closed
def _worker(printer, record=None):
    from printos.printers.adapters import BaseAdapter
    from printos.printers.monitor import _Worker

    class A(BaseAdapter):
        protocol = "moonraker"

        def __init__(self):
            pass

        def job_record(self, task):
            return record
    return _Worker(printer, A())


def _left_open(client, p, it, *, started_ago=7200, estimate=None, task="a.gcode"):
    from printos.modules import registry, services
    m = client.post("/api/materials", json={"name": "PLA", "kind": "filament", "quantity": 1000}).json()
    pr = services.create_print({"name": "x", "printer_id": p["id"], "status": "printing", "started_at": time.time() - started_ago,
                                "external_task_id": task, "material_id": m["id"], "material_used": 100,
                                "params": {"duration_estimate_s": estimate} if estimate else {}})
    registry.queue_items.update(it["id"], {"status": "printing", "current_print_id": pr["id"], "quantity": 2})
    return pr, m


def _status(state, **kw):
    return {"online": True, "state": state, **kw}


@pytest.mark.parametrize("status,record,estimate,expected,done,hours,notified", [
    (_status("finished", filename="a.gcode", elapsed_s=3600), None, None, "success", 1, 1.0, False),
    (_status("idle"), {"result": "success", "duration_s": 1800}, None, "success", 1, 0.5, False),
    (_status("idle"), {"result": "failed", "duration_s": 1800}, None, "failed", 0, 0.5, False),
    (_status("idle"), {"result": "success", "ended_at": 1.0}, None, "cancelled", 0, 0, True),       # an older run
    (_status("idle"), None, 7200, "success", 1, 2.0, True),
    (_status("idle"), None, None, "cancelled", 0, 0, True),
    (_status("printing", filename="b.gcode", elapsed_s=60), {"result": "success", "duration_s": 3600}, None, "success", 1, 1.0, False),
])
def test_print_ended_while_closed(online, status, record, estimate, expected, done, hours, notified):
    from printos.modules import registry
    from printos.printers.monitor import monitor
    client, p, it, _ = online
    pr, m = _left_open(client, p, it, estimate=estimate)
    monitor._transitions(_worker(registry.printers.get(p["id"]), record), status)
    out = registry.prints.get(pr["id"])
    assert out["status"] == expected
    from tests.conftest import drain
    drain()
    from printos.modules import printqueue
    printqueue.reconcile()
    q = registry.queue_items.get(it["id"])
    assert (q["status"], q["done_count"]) == ("queued", done)
    assert registry.materials.get(m["id"])["quantity"] == 900
    assert registry.printers.get(p["id"])["hours_used"] == pytest.approx(hours, abs=0.01)
    titles = [n["title"] for n in client.get("/api/notifications").json()["items"]]
    assert any("à vérifier" in t for t in titles) is notified


def test_print_still_running_is_kept(online):
    from printos.modules import registry
    from printos.printers.monitor import monitor
    client, p, it, _ = online
    pr, _m = _left_open(client, p, it)
    w = _worker(registry.printers.get(p["id"]))
    monitor._transitions(w, _status("printing", filename="a.gcode", elapsed_s=7000))
    assert w.current_print_id == pr["id"] and registry.prints.get(pr["id"])["status"] == "printing"
    assert len(registry.prints.list()) == 1


def test_print_started_long_after_the_launch_is_linked(online):
    from printos.core.db import transaction
    from printos.modules import registry
    from printos.printers.monitor import monitor
    client, p, it, _ = online
    r = client.post(f"/api/queue/{it['id']}/launch", json={"printer_id": p["id"], "mode": "manual"}).json()
    with transaction() as c:
        c.execute("UPDATE prints SET created_at = created_at - 30000")
    monitor._transitions(_worker(registry.printers.get(p["id"])), _status("printing", filename="z.gcode", elapsed_s=5))
    assert [x["id"] for x in registry.prints.list()] == [r["print_id"]]
    assert registry.prints.get(r["print_id"])["status"] == "printing"


# ---------------------------------------------------------------- assistant
def test_approved_action_runs_once(client, monkeypatch):
    from printos.assistant import agent
    from printos.modules import registry
    mat = client.post("/api/materials", json={"name": "R", "kind": "resin", "quantity": 1000}).json()

    class P:
        key, id = "k", "p"

        def tool_results(self, r):
            return []
    monkeypatch.setattr(agent, "get_provider", lambda _=None: P())
    monkeypatch.setattr(agent, "_loop", lambda *a: {"status": "done"})
    real = agent.execute
    monkeypatch.setattr(agent, "execute", lambda n, a: (time.sleep(0.3), real(n, a))[1])
    conv = client.post("/api/assistant/conversations").json()
    registry.conversations.update(conv["id"], {"native_provider": "k", "native": [], "pending": {"done": [], "calls": [
        {"id": "1", "name": "update_material_stock", "input": {"material_id": mat["id"], "delta": -100, "reason": "x"}}]}})
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(client.post(
        f"/api/assistant/conversations/{conv['id']}/decide", json={"decisions": {"1": True}}).status_code)) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 400]
    assert registry.materials.get(mat["id"])["quantity"] == 900


def test_assistant_places_a_print_in_the_plan(client):
    from datetime import datetime, timedelta
    from printos.assistant import tools
    from printos.modules import planner
    p, it = _setup(client)
    at = (datetime.now() + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    out, err = tools.execute("place_print", {"item_id": it["id"], "printer_id": p["id"], "start": at.isoformat()})
    assert not err, out
    later = at + timedelta(hours=1)
    out, err = tools.execute("place_print", {"item_id": it["id"], "start": later.isoformat()})   # moved, not added
    assert not err and [x["start_at"] for x in planner.load_pins()] == [later.timestamp()]
    assert tools.TOOLS["place_print"].sensitive      # asks for confirmation
    assert tools.execute("place_print", {"item_id": it["id"], "start": "jeudi"})[1] is True
    out, err = tools.execute("place_print", {"item_id": it["id"], "release": True})
    assert not err and planner.load_pins() == []


# ---------------------------------------------------------------- values, engine
def test_empty_or_unknown_values_are_explained(client):
    p = client.post("/api/printers", json={"name": "a", "kind": "fdm"}).json()
    m = client.post("/api/materials", json={"name": "a", "kind": "resin"}).json()
    pr = client.post("/api/prints", json={"name": "a"}).json()
    for url, body in ((f"/api/printers/{p['id']}", {"hours_used": None}), (f"/api/materials/{m['id']}", {"quantity": None}),
                      (f"/api/prints/{pr['id']}", {"status": None}), (f"/api/prints/{pr['id']}", {"printer_id": 999})):
        r = client.patch(url, json=body)
        assert r.status_code == 400 and isinstance(r.json()["detail"], str), (body, r.text)


def test_one_engine_per_data_folder(tmp_path):
    import subprocess
    import sys
    code = ("import sys;from pathlib import Path;from printos.main import lock_data_dir;"
            "print(lock_data_dir(Path(sys.argv[1]),0.3),flush=True);sys.stdin.read()")
    run = lambda: subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdin=subprocess.PIPE,  # noqa: E731
                                   stdout=subprocess.PIPE, text=True)
    a = run()
    assert a.stdout.readline().strip() == "True"
    b = run()
    assert b.stdout.readline().strip() == "False"
    a.communicate("")
    b.communicate("")
    c = run()
    assert c.stdout.readline().strip() == "True"      # released with the first engine
    c.communicate("")


def test_tailscale_expiry_reminder_once(client, monkeypatch):
    from printos.core.remote import remote
    from printos.core.tailnet import tailnet
    exp = int(time.time() + 30 * 86400)
    monkeypatch.setattr(tailnet, "status", lambda: {"key_expiry": exp})
    remote.check_key_expiry()
    assert client.get("/api/notifications").json()["items"] == []
    exp = int(time.time() + 3 * 86400)
    remote.check_key_expiry()
    remote.check_key_expiry()
    assert len(client.get("/api/notifications").json()["items"]) == 1
