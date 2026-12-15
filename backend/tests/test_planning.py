"""Print queue, maintenance tracking, post-processing timers."""
import os
import time

import pytest

from .conftest import drain
from .test_send import SpecBoard, _job, _saturn, _wait


def _notes(client, source):
    return [n for n in client.get("/api/notifications?limit=200").json()["items"] if n["source"] == source]


# ------------------------------------------------------------------ queue

@pytest.fixture()
def board(client):
    from printos.printers import adapters
    from printos.printers.monitor import monitor
    b = SpecBoard()
    adapters.SdcpAdapter.refresh_interval = 0.4
    monitor.enabled = True
    yield b
    monitor.stop_all()
    monitor.enabled = False
    b.close()


def _wait_drain(fn, timeout=30):
    def step():
        drain()
        return fn()
    return _wait(step, timeout)


def test_queue_send_copies_and_next_suggestion(client, board):
    p = _saturn(client, board)
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 500}).json()
    item = client.post("/api/queue", json={"name": "Bracket", "printer_id": p["id"], "quantity": 2,
                                           "material_id": m["id"], "material_estimate": 10,
                                           "duration_estimate_s": 3600}).json()
    assert item["kind"] == "resin" and item["status"] == "queued"
    other = client.post("/api/queue", json={"name": "Figurine", "kind": "resin"}).json()
    # no file yet: "send" is refused with a clear message
    r = client.post(f"/api/queue/{item['id']}/launch", json={"printer_id": p["id"], "mode": "send"})
    assert r.status_code == 400 and "fichier" in r.json()["detail"]
    payload = os.urandom(300_000)
    r = client.post(f"/api/queue/{item['id']}/file", files={"file": ("bracket.goo", payload, "application/octet-stream")})
    assert r.status_code == 200 and r.json()["file_size"] == len(payload)
    assert client.get("/api/queue").json()[0]["has_file"] is True

    # copy 1: upload + start, adopted by the monitor, success
    r = client.post(f"/api/queue/{item['id']}/launch", json={"printer_id": p["id"], "mode": "send"})
    assert r.status_code == 200, r.text
    first_print = r.json()["print_id"]
    assert r.json()["item"]["status"] == "launching"
    assert _job(client, r.json()["job"]["id"])["status"] == "done"
    assert board.files["/local/bracket.goo"] == payload
    # a second launch on the same machine is refused while this one runs
    r2 = client.post(f"/api/queue/{other['id']}/launch", json={"printer_id": p["id"], "mode": "manual"})
    assert r2.status_code == 400
    it = _wait_drain(lambda: (x := client.get("/api/queue").json()[0]) and x["done_count"] == 1 and x)
    assert it["status"] == "queued" and it["last_result"] == "success" and it["printer_file"] == "/local/bracket.goo"
    pr = client.get(f"/api/prints/{first_print}").json()
    assert pr["status"] == "success" and pr["name"] == "Bracket (1/2)" and pr["params"]["queue_item_id"] == item["id"]
    assert pr["params"]["layers_printed"] == 4          # recorded for maintenance counters
    assert pr["material_used"] == 10
    nxt = _wait_drain(lambda: [n for n in _notes(client, "queue") if "prochaine impression" in n["title"]])
    assert nxt[0]["data"]["queue_item_id"] == item["id"]   # same item first (one copy left)

    # copy 2: file already on the printer, no new upload
    posts = len(board.posts)
    r = client.post(f"/api/queue/{item['id']}/launch", json={"printer_id": p["id"], "mode": "printer_file"})
    assert r.status_code == 200, r.text
    assert board.start_requests[-1] == "bracket.goo" and len(board.posts) == posts   # bare name first (spec)
    it = _wait_drain(lambda: (x := client.get("/api/queue?include_finished=true").json())
                     and [i for i in x if i["id"] == item["id"] and i["status"] == "done"])
    assert it[0]["done_count"] == 2 and it[0]["file_name"] is None   # stored file removed when done
    assert [i["id"] for i in client.get("/api/queue").json()] == [other["id"]]
    assert len(client.get(f"/api/prints?printer_id={p['id']}").json()["items"]) == 2


def test_queue_manual_on_monitored_printer_adopts_job(client, board):
    p = _saturn(client, board)
    item = client.post("/api/queue", json={"name": "Started on the machine", "printer_id": p["id"]}).json()
    r = client.post(f"/api/queue/{item['id']}/launch", json={"printer_id": p["id"], "mode": "manual"}).json()
    assert r["item"]["status"] == "launching" and "machine" in r["item"]["last_result"]
    assert client.get("/api/queue").json()[0]["waiting_for_machine"] is True
    # the user starts a file from the printer's own screen
    board.files["/local/vase.goo"] = b"v"
    board.printing, board.layer, board.done = "vase.goo", 0, False
    it = _wait_drain(lambda: (x := client.get(f"/api/queue?include_finished=true").json()[0])["status"] == "done" and x)
    pr = client.get(f"/api/prints/{r['print_id']}").json()
    assert pr["status"] == "success" and pr["external_task_id"] == "task-vase.goo"
    assert "adopt_any" not in pr["params"] and pr["params"]["sent_file"] == "vase.goo"
    assert len(client.get(f"/api/prints?printer_id={p['id']}").json()["items"]) == 1   # no duplicate record
    assert it["done_count"] == 1


def test_queue_manual_unmonitored_order_and_failures(client):
    fdm = client.post("/api/printers", json={"name": "Prusa", "kind": "fdm"}).json()
    resin = client.post("/api/printers", json={"name": "Mono", "kind": "resin"}).json()
    a = client.post("/api/queue", json={"name": "A", "kind": "fdm", "quantity": 2}).json()
    b = client.post("/api/queue", json={"name": "B", "kind": "fdm"}).json()
    c = client.post("/api/queue", json={"name": "C", "kind": "fdm", "urgent": True}).json()
    assert client.post("/api/queue", json={"name": "X"}).status_code == 400   # printer or technology required
    assert [i["name"] for i in client.get("/api/queue").json()] == ["C", "A", "B"]   # urgent first
    client.post("/api/queue/reorder", json={"ids": [b["id"], a["id"], c["id"]]})
    assert [i["name"] for i in client.get("/api/queue").json()] == ["C", "B", "A"]
    assert client.get(f"/api/queue/next/{fdm['id']}").json()["name"] == "C"
    assert client.get(f"/api/queue/next/{resin['id']}").json() is None
    # wrong technology
    r = client.post(f"/api/queue/{a['id']}/launch", json={"printer_id": resin["id"], "mode": "manual"})
    assert r.status_code == 400
    r = client.post(f"/api/queue/{a['id']}/launch", json={"printer_id": fdm["id"], "mode": "manual"}).json()
    assert r["item"]["status"] == "printing"
    assert client.get(f"/api/prints/{r['print_id']}").json()["status"] == "printing"
    assert [i for i in client.get("/api/queue").json() if i["id"] == a["id"]][0]["active_printer_id"] == fdm["id"]
    assert client.delete(f"/api/queue/{a['id']}").status_code == 400          # in progress
    # failure: back in the queue, nothing counted
    it = client.post(f"/api/queue/{a['id']}/finish", json={"result": "failed", "notes": "décollé"}).json()
    assert it["status"] == "queued" and it["done_count"] == 0 and "décollé" in it["last_result"]
    drain()
    assert any("Prusa est libre" in n["title"] for n in _notes(client, "queue"))
    # two successes complete the item
    for _ in range(2):
        client.post(f"/api/queue/{a['id']}/launch", json={"printer_id": fdm["id"], "mode": "manual"})
        it = client.post(f"/api/queue/{a['id']}/finish", json={"result": "success"}).json()
    assert it["status"] == "done" and it["done_count"] == 2
    # deleting the print record of an active item puts it back in the queue
    r = client.post(f"/api/queue/{b['id']}/launch", json={"printer_id": fdm["id"], "mode": "manual"}).json()
    client.delete(f"/api/prints/{r['print_id']}")
    it = [i for i in client.get("/api/queue").json() if i["id"] == b["id"]][0]
    assert it["status"] == "queued" and "supprimée" in it["last_result"]
    # raising the quantity of a finished item re-queues it
    assert client.patch(f"/api/queue/{a['id']}", json={"quantity": 3}).json()["status"] == "queued"
    assert client.patch(f"/api/queue/{a['id']}", json={"quantity": 1}).status_code == 400
    # global search and dashboard
    assert any(r["kind"] == "queue" for r in client.get("/api/search?q=urgent C").json() + client.get("/api/search?q=C").json())
    d = client.get("/api/dashboard").json()
    assert d["queue_total"] == 3 and {"maintenance", "timers", "postprocess_todo"} <= d.keys()
    drain()


def test_queue_file_kept_in_backup(client, data_dir):
    item = client.post("/api/queue", json={"name": "Part", "kind": "resin"}).json()
    client.post(f"/api/queue/{item['id']}/file", files={"file": ("part.goo", b"sliced", "application/octet-stream")})
    from printos.modules.backup import create_backup
    import zipfile
    info = create_backup("test")
    with zipfile.ZipFile(data_dir / "backups" / info["name"]) as z:
        assert f"queue/{item['id']}/part.goo" in z.namelist()
    assert client.delete(f"/api/queue/{item['id']}").status_code == 200
    assert not (data_dir / "queue" / str(item["id"])).exists()


# ------------------------------------------------------------------ maintenance

def _print(client, printer_id, hours=None, layers=None, status="success"):
    body = {"name": "p", "status": status, "printer_id": printer_id, "started_at": time.time() - 10}
    if hours:
        body["duration_s"] = hours * 3600
    if layers:
        body["params"] = {"layers_printed": layers}
    return client.post("/api/prints", json=body).json()


def test_maintenance_counters_notifications_and_done(client):
    p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin", "hours_used": 10}).json()
    cons = client.post("/api/consumables", json={"name": "Film FEP", "quantity": 2, "low_stock_threshold": 1}).json()
    tpl = client.get("/api/maintenance/templates").json()
    assert any(t["component"] == "fep" for t in tpl["templates"]["resin"])
    assert all("interval" not in t for t in tpl["templates"]["resin"])          # no invented lifetimes
    t = client.post("/api/maintenance/tasks", json={"printer_id": p["id"], "name": "Écran LCD", "metric": "hours",
                                                    "interval": 20, "used_since": 5}).json()
    assert t["used"] == 5 and t["state"] == "ok" and t["remaining"] == 15
    _print(client, p["id"], hours=13)
    drain()
    t = client.get(f"/api/maintenance/tasks?printer_id={p['id']}").json()[0]
    assert t["used"] == pytest.approx(18) and t["state"] == "soon"
    assert [n["title"] for n in _notes(client, "maintenance")] == ["Entretien bientôt : Écran LCD"]
    _print(client, p["id"], hours=3)
    drain()
    assert client.get(f"/api/maintenance/tasks?printer_id={p['id']}").json()[0]["state"] == "due"
    _print(client, p["id"], hours=1)
    drain()
    titles = [n["title"] for n in _notes(client, "maintenance")]
    assert titles.count("Entretien à faire : Écran LCD") == 1 and len(titles) == 2   # notified once per level
    # film tracked by layers, with a spare part in stock
    fep = client.post("/api/maintenance/tasks", json={"printer_id": p["id"], "name": "Film FEP", "metric": "layers",
                                                      "interval": 1000, "consumable_id": cons["id"]}).json()
    _print(client, p["id"], layers=600)
    drain()
    f = [x for x in client.get("/api/maintenance/tasks").json() if x["id"] == fep["id"]][0]
    assert f["used"] == 600 and "coverage_note" in f            # 3 earlier prints have no layer data
    done = client.post(f"/api/maintenance/tasks/{fep['id']}/done", json={"notes": "film neuf", "cost": 12,
                                                                         "consume": True}).json()
    assert done["used"] == 0 and done["state"] == "ok" and done["last_done_at"]
    assert client.get("/api/consumables").json()[0]["quantity"] == 1
    log = client.get(f"/api/maintenance/log?printer_id={p['id']}").json()
    assert log[0]["usage"] == 600 and log[0]["cost"] == 12 and log[0]["consumable_id"] == cons["id"]
    ev = client.get(f"/api/printers/{p['id']}/events").json()
    assert any(e["kind"] == "maintenance" and "film neuf" in e["message"] for e in ev)
    # prints counter and calendar counter
    pt = client.post("/api/maintenance/tasks", json={"printer_id": p["id"], "name": "Bac", "metric": "prints",
                                                     "interval": 2}).json()
    _print(client, p["id"], status="failed")
    assert client.get(f"/api/maintenance/tasks?printer_id={p['id']}").json()
    pt = [x for x in client.get("/api/maintenance/tasks").json() if x["id"] == pt["id"]][0]
    assert pt["used"] == 1
    days = client.post("/api/maintenance/tasks", json={"printer_id": p["id"], "name": "Filtre", "metric": "days",
                                                       "interval": 2, "used_since": 3}).json()
    assert days["state"] == "due" and days["used"] == pytest.approx(3, abs=0.01)
    # disabling silences a task; editing the interval re-evaluates it
    off = client.patch(f"/api/maintenance/tasks/{days['id']}", json={"enabled": False}).json()
    assert off["state"] == "off"
    lcd = client.patch(f"/api/maintenance/tasks/{t['id']}", json={"interval": 100}).json()
    assert lcd["state"] == "ok"
    d = client.get("/api/dashboard").json()
    assert all(x["state"] in ("due", "soon") for x in d["maintenance"])
    drain()


# ------------------------------------------------------------------ post-processing

def test_postprocess_steps_and_todo(client):
    from printos.modules import postprocess
    p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin"}).json()
    pr = _print(client, p["id"])
    fdm = client.post("/api/printers", json={"name": "Prusa", "kind": "fdm"}).json()
    _print(client, fdm["id"])
    todo = client.get("/api/postprocess/todo").json()
    assert [x["id"] for x in todo] == [pr["id"]]                   # resin prints only
    r = client.post("/api/postprocess/timers", json={"print_id": pr["id"], "steps": [
        {"step": "wash", "duration_s": 1}, {"step": "cure", "duration_s": 2}]})
    assert r.status_code == 201
    wash, cure = r.json()
    assert wash["status"] == "running" and cure["status"] == "pending" and wash["label"] == pr["name"]
    assert client.get("/api/postprocess/todo").json() == []
    assert postprocess.tick(at=time.time() + 1.5) == 1
    n = [x for x in _notes(client, "postprocess")][0]
    assert n["title"] == "Lavage terminé" and "Étape suivante : Polymérisation" in n["body"]
    assert n["data"]["next_timer_id"] == cure["id"]
    act = lambda tid, a, **k: client.post(f"/api/postprocess/timers/{tid}", json={"action": a, **k})  # noqa: E731
    assert act(wash["id"], "pause").status_code == 400
    c = act(cure["id"], "start").json()
    assert c["status"] == "running" and 1.5 < c["remaining_s"] <= 2
    c = act(cure["id"], "pause").json()
    assert c["status"] == "paused" and c["ends_at"] is None
    c = act(cure["id"], "extend", seconds=60).json()
    assert c["remaining_s"] > 60 and c["duration_s"] == 62
    c = act(cure["id"], "resume").json()
    assert c["status"] == "running" and c["remaining_s"] > 60
    c = act(cure["id"], "finish").json()
    assert c["status"] == "done" and "manuellement" in c["notes"]
    assert act(cure["id"], "cancel").status_code == 400
    hist = client.get(f"/api/postprocess/timers?active=false&print_id={pr['id']}").json()
    assert {h["status"] for h in hist} == {"done"}
    assert client.get("/api/postprocess/timers").json() == []
    # validation: no default duration, explicit only
    assert client.post("/api/postprocess/timers", json={"steps": [{"step": "wash"}]}).status_code == 422
    assert client.post("/api/postprocess/timers", json={"steps": [{"step": "bake", "duration_s": 5}]}).status_code == 422
    # dismiss a print that needs no post-processing
    pr2 = _print(client, p["id"])
    assert [x["id"] for x in client.get("/api/postprocess/todo").json()] == [pr2["id"]]
    client.post(f"/api/postprocess/todo/{pr2['id']}/dismiss")
    assert client.get("/api/postprocess/todo").json() == []
    drain()


def test_postprocess_presets_and_restart(client):
    from printos.modules import postprocess
    m = client.post("/api/materials", json={"kind": "resin", "name": "ABS-like"}).json()
    other = client.post("/api/materials", json={"kind": "resin", "name": "Water washable"}).json()
    client.post("/api/postprocess/presets", json={"name": "IPA générique", "step": "wash", "duration_s": 300})
    client.post("/api/postprocess/presets", json={"name": "Lavage eau", "step": "wash", "duration_s": 120,
                                                  "material_id": other["id"]})
    mine = client.post("/api/postprocess/presets", json={"name": "Cure ABS-like", "step": "cure", "duration_s": 480,
                                                         "material_id": m["id"]}).json()
    names = [x["name"] for x in client.get(f"/api/postprocess/presets?material_id={m['id']}").json()]
    assert names == ["Cure ABS-like", "IPA générique", "Lavage eau"]
    client.patch(f"/api/postprocess/presets/{mine['id']}", json={"duration_s": 600})
    assert client.delete(f"/api/postprocess/presets/{mine['id']}").status_code == 200
    # a timer that ended while the app was closed is completed and reported as such
    t = client.post("/api/postprocess/timers", json={"label": "Lot du matin", "steps": [
        {"step": "cure", "duration_s": 1}]}).json()[0]
    postprocess.tick(at=time.time() + 5, late=True)
    n = _notes(client, "postprocess")[0]
    assert n["title"] == "Polymérisation terminée"
    assert "fermé" in n["body"]
    assert client.delete(f"/api/postprocess/groups/{t['group_id']}").json() == {"deleted": 1}
    # the background service completes timers on time
    postprocess.service.start()
    try:
        t = client.post("/api/postprocess/timers", json={"steps": [{"step": "dry", "duration_s": 0.3}]}).json()[0]
        _wait(lambda: client.get(f"/api/postprocess/timers?active=false").json()[0]["status"] == "done", 5)
    finally:
        postprocess.service.stop()
    drain()


def test_upgrade_from_schema_2_and_assistant_tools(data_dir):
    import sqlite3
    from printos.core import db
    from printos.core.config import get_settings
    get_settings().ensure()
    conn = sqlite3.connect(get_settings().db_path, isolation_level=None)
    for i, sql in enumerate(db.MIGRATIONS[:2], start=1):
        for stmt in db._split_sql(sql):
            conn.execute(stmt)
        conn.execute(f"PRAGMA user_version = {i}")
    conn.execute("INSERT INTO printers(name, kind, created_at, updated_at) VALUES ('Old', 'resin', 0, 0)")
    conn.close()
    db.init_db()
    assert db.schema_version() == len(db.MIGRATIONS) >= 4
    from printos.assistant import tools
    item, err = tools.execute("add_to_queue", {"name": "Pièce", "printer_id": 1, "quantity": 3})
    assert not err and item["kind"] == "resin"
    assert tools.TOOLS["add_to_queue"].sensitive and "3 ex." in tools.TOOLS["add_to_queue"].summary(
        {"name": "Pièce", "quantity": 3})
    q, err = tools.execute("list_queue", {})
    assert not err and q[0]["name"] == "Pièce"
    st, err = tools.execute("maintenance_status", {"printer_id": 1})
    assert not err and st["tasks"] == []
    r, err = tools.execute("start_postprocess_timer", {"steps": [{"step": "wash", "duration_s": 60}]})
    assert not err and r[0]["status"] == "running"
    assert "File d'attente : 1" in tools.workshop_snapshot() and "Post-traitement en cours" in tools.workshop_snapshot()
    from printos.core.events import bus
    bus.drain()


def test_queue_reduce_to_completed_count(client):
    from printos.modules import registry

    printer = client.post("/api/printers", json={"name": "Test", "kind": "fdm"}).json()
    item = client.post("/api/queue", json={"name": "Part", "kind": "fdm", "quantity": 2}).json()
    url = f"/api/queue/{item['id']}"
    launch = {"printer_id": printer["id"], "mode": "manual"}
    assert client.post(url + "/launch", json=launch).status_code == 200
    assert client.post(url + "/finish", json={"result": "success"}).json()["done_count"] == 1
    assert client.patch(url, json={"quantity": 1}).json()["status"] == "done"
    # Simulate a row left queued by an older version.
    registry.queue_items.update(item["id"], {"status": "queued"})
    assert client.post(url + "/launch", json=launch).status_code == 400
    assert client.get(f"/api/queue/next/{printer['id']}").json() is None
    assert client.get("/api/queue").json() == []
    assert client.patch(url, json={"quantity": 2}).json()["status"] == "queued"
    assert client.post(url + "/launch", json=launch).status_code == 200
    assert client.patch(url, json={"quantity": 1}).status_code == 400


def test_manual_launch_cancel_after_language_change(client, board):
    from printos.core.i18n import set_lang

    printer = _saturn(client, board)
    item = client.post("/api/queue", json={"name": "Part", "printer_id": printer["id"]}).json()
    url = f"/api/queue/{item['id']}"
    set_lang("es")
    client.post(url + "/launch", json={"printer_id": printer["id"], "mode": "manual"}).raise_for_status()
    set_lang("fr")
    waiting = client.get("/api/queue").json()[0]
    assert "máquina" in waiting["last_result"] and waiting["waiting_for_machine"]
    assert client.post(url + "/reset").json()["status"] == "queued"
    assert not client.get("/api/queue").json()[0]["waiting_for_machine"]
