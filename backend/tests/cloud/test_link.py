"""The conversation between the cloud and a Bridge, message by message (the Bridge is played by the test)."""
import base64
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.websockets import WebSocketDisconnect

from printos.bridge import protocol as p

from .conftest import accepted_before_429

LIVE = {"online": True, "state": "printing", "state_label": "printing", "progress": 0.4, "filename": "a.gcode", "commands": ["pause", "stop"]}


class Bridge:
    """Speaks the protocol by hand, to be able to misbehave."""

    def __init__(self, server, code: str, name: str = "Atelier") -> None:
        self.http, self.key, self.epoch = server, Ed25519PrivateKey.generate(), uuid.uuid4().hex
        self.public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.r = server.post("/api/bridge/pair", json={"code": code, "public_key": self.public, "name": name, "app_version": "t", "platform": "t"})
        self.id = self.r.json().get("device_id")

    @contextmanager
    def connect(self, key=None, audience="http://testserver", policy=None, device=None, epoch=None):
        with self.http.websocket_connect(p.LINK_PATH) as ws:
            ws.send_json({"type": "hello", "v": p.VERSION, "device_id": device or self.id, "app_version": "t", "platform": "t"})
            nonce = ws.receive_json()["nonce"]
            s = (key or self.key).sign(p.signed_text(audience, device or self.id, nonce))
            ws.send_json({"type": "proof", "signature": base64.b64encode(s).decode(), "epoch": epoch or self.epoch,
                          "policy": policy or {"discovery": True, "machine_control": False}})
            ws.first = ws.receive_json()
            yield ws


def R(i):
    return f"{i}-1700000000000"


def printer(i=1, name="Neptune 4", **live):
    return {"id": R(i), "name": name, "kind": "fdm", "manufacturer": "Elegoo", "model": "Neptune 4", "build": [225, 225, 265], "live": LIVE | live}


def record(seq, i=7, status="printing", **data):
    return {"seq": seq, "ts": 1000.0 + seq, "type": "print",
            "data": {"id": R(i), "printer": R(1), "name": "Support", "status": status, "started_at": 1000.0} | data}


def sync(ws, seq, *more):
    """Sends events and waits for the acknowledgement: everything sent before has been handled."""
    ws.send_json({"type": "events", "items": [record(seq), *more]})
    return ws.receive_json()


def eventually(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if r := check():
            return r
        time.sleep(0.03)
    raise AssertionError("did not happen in time")


@pytest.fixture()
def linked(person, server):
    ada = person("ada")
    b = Bridge(server, ada.post("/cloud/bridges/codes")["code"])
    ada.post(f"/cloud/bridges/{b.id}/approve")
    return ada, b


def test_pairing(person, server):
    ada, eve = person("ada"), person("eve")
    code = ada.post("/cloud/bridges/codes")["code"]
    shown = server.post("/api/bridge/pair/check", json={"code": code.lower().replace("-", " ")}).json()
    assert shown == {"workspace": "Atelier ada", "organization": "Ada"}
    b = Bridge(server, code)
    assert b.r.status_code == 200 and Bridge(server, code).r.status_code == 404            # the code works once
    assert Bridge(server, "AAAAA-AAAAA").r.status_code == 404
    d = ada.get("/cloud/bridges")[0]
    assert (d["status"], d["online"], d["fingerprint"]) == ("pending", False, p.fingerprint(b.public))
    assert eve.get("/cloud/bridges") == []
    with b.connect() as ws:                                                                 # not approved yet
        assert ws.first["type"] == "pending"
    assert eve.call("POST", f"/cloud/bridges/{b.id}/approve").status_code == 404
    ada.post(f"/cloud/bridges/{b.id}/approve")
    with b.connect() as ws:
        assert ws.first == {"type": "welcome", "workspace": "Atelier ada", "organization": "Ada", "acked": 0}
        eventually(lambda: ada.get("/cloud/bridges")[0]["online"])
    assert [x["action"] for x in ada.get("/cloud/security-log")] == ["bridge.approve", "bridge.pair", "workspace.create"]


def test_expired_code_and_guesses(person, server, app):
    ada = person("ada")
    code = ada.post("/cloud/bridges/codes")["code"]
    newer = ada.post("/cloud/bridges/codes")["code"]
    assert server.post("/api/bridge/pair/check", json={"code": code}).status_code == 404    # replaced by the next one
    with app.state.service.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.pairing_codes SET expires_at = now() - interval '1 second'")
    assert server.post("/api/bridge/pair/check", json={"code": newer}).status_code == 404
    assert accepted_before_429(lambda: server.post("/api/bridge/pair/check", json={"code": "AAAAA-00000"}), 20) >= 10


def test_only_the_key_opens_the_link(linked, server):
    _, b = linked
    for wrong in ({"key": Ed25519PrivateKey.generate()}, {"audience": "https://other.example"}, {"device": str(uuid.uuid4())}):
        with b.connect(**wrong) as ws:
            assert ws.first["type"] == "refused"
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == p.CLOSE_REFUSED
    for text in ("{}", "not json", '{"type":"hello","v":1}', '{"type":"events","items":[]}'):
        with server.websocket_connect(p.LINK_PATH) as ws, pytest.raises(WebSocketDisconnect) as e:
            ws.send_text(text)
            ws.receive_json()
        assert e.value.code == p.CLOSE_BAD


def test_state_and_prints_reach_the_workspace(linked):
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        assert sync(ws, 1) == {"type": "ack", "seq": 1}
        pr = ada.get("/printers")[0]
        assert (pr["name"], pr["connection"], pr["live"]["state"], pr["live"]["progress"]) == ("Neptune 4", {"type": "bridge"}, "printing", 0.4)
        assert pr["live"]["commands"] == [] and pr["live"]["control_locked"]             # not allowed on the Bridge
        ws.send_json({"type": "status", "printer": R(1), "live": LIVE | {"progress": 0.5}})
        job = ada.get("/prints")["items"][0]
        assert (job["name"], job["status"], job["printer_id"]) == ("Support", "printing", pr["id"])
        # completed here with what only a person knows
        m = ada.post("/materials", {"kind": "filament", "name": "PLA", "quantity": 1000})
        r = ada.call("PATCH", f"/prints/{job['id']}", json={"material_id": m["id"], "material_used": 40, "result_notes": "pièce client"})
        assert r.status_code == 200, r.text
        # sent twice (the acknowledgement was lost): applied once
        done = record(2, status="success", ended_at=4600.0, duration_s=3600)
        for _ in range(2):
            ws.send_json({"type": "events", "items": [done]})
            assert ws.receive_json()["seq"] == 2
        jobs = ada.get("/prints")["items"]
        assert len(jobs) == 1
        job = ada.get(f"/prints/{job['id']}")
        assert (job["status"], job["result_notes"], job["duration_s"]) == ("success", "pièce client", 3600)
        assert ada.get(f"/materials/{m['id']}")["quantity"] == 960
        assert ada.get("/printers")[0]["live"]["progress"] == 0.5
        ada.call("PATCH", f"/printers/{pr['id']}", json={"name": "La grande"})
        ws.send_json({"type": "printers", "items": [printer(name="Neptune 4 renommée")]})
        ws.send_json({"type": "events", "items": [record(3, 8)]})
        ws.receive_json()
        assert [x["name"] for x in ada.get("/printers")] == ["La grande"]                    # its sheet belongs to the cloud
        assert ada.call("DELETE", f"/printers/{pr['id']}").status_code == 409
    off = eventually(lambda: (s := ada.get("/printers")[0]["live"])["state"] == "bridge_offline" and s)
    assert off["online"] is None and off["last"]["progress"] == 0.4 and off["commands"] == []
    with b.connect() as ws:                      # it resumes where it was
        assert ws.first["acked"] == 3
    with b.connect(epoch=uuid.uuid4().hex) as ws:  # a new journal starts again from the beginning
        assert ws.first["acked"] == 0


def test_a_bridge_only_reaches_its_own_workspace(linked, person, server):
    ada, b = linked
    eve = person("eve")
    b2 = Bridge(server, eve.post("/cloud/bridges/codes")["code"])
    eve.post(f"/cloud/bridges/{b2.id}/approve")
    with b.connect() as ws, b2.connect() as ws2:
        ws.send_json({"type": "printers", "items": [printer()]})
        sync(ws, 1)
        ws2.send_json({"type": "printers", "items": [printer(name="Celle d'Eve")]})
        sync(ws2, 1)
        assert [x["name"] for x in ada.get("/printers")] == ["Neptune 4"] and [x["name"] for x in eve.get("/printers")] == ["Celle d'Eve"]
        assert len(ada.get("/prints")["items"]) == len(eve.get("/prints")["items"]) == 1
        for path, body in ((f"/cloud/bridges/{b.id}/scan", {}), (f"/cloud/bridges/{b.id}/printers", {"found": "xxxxxxxxxx", "name": "x", "kind": "fdm"})):
            assert eve.call("POST", path, json=body).status_code == 409
        assert eve.call("PATCH", f"/cloud/bridges/{b.id}", json={"name": "x"}).status_code == 404
        assert eve.call("DELETE", f"/cloud/bridges/{b.id}").status_code == 404
        assert ada.get("/cloud/bridges")[0]["online"]


def in_background(fn):
    out = {}
    t = threading.Thread(target=lambda: out.update(r=fn()))
    t.start()
    return lambda: (t.join(20), out["r"])[1]


def test_commands(linked, app):
    ada, b = linked
    with b.connect(policy={"discovery": True, "machine_control": True}) as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        sync(ws, 1)
        pid = ada.get("/printers")[0]["id"]
        assert ada.get("/printers")[0]["live"]["commands"] == ["pause", "stop"]
        for name in ("resume", "gcode", "reboot"):                                           # not offered now, or never
            assert ada.call("POST", f"/printers/{pid}/command/{name}").status_code in (404, 409, 422), name
        wait = in_background(lambda: ada.call("POST", f"/printers/{pid}/command/pause"))
        cmd = ws.receive_json()
        assert cmd["name"] == "printer.command" and cmd["args"] == {"printer": R(1), "action": "pause"} and cmd["by"] == "Ada"
        ws.send_json({"type": "result", "id": str(uuid.uuid4()), "status": "ok"})            # answer to nothing: ignored
        ws.send_json({"type": "result", "id": cmd["id"], "status": "ok"})
        assert wait().status_code == 200
        wait = in_background(lambda: ada.call("POST", f"/printers/{pid}/command/stop"))
        cmd = ws.receive_json()
        ws.send_json({"type": "result", "id": cmd["id"], "status": "refused", "message": "Non autorisé"})
        r = wait()
        assert (r.status_code, r.json()["detail"]) == (409, "Non autorisé")
        # the Bridge goes away while a command is under way: the outcome is said to be unknown, never a success
        wait = in_background(lambda: ada.call("POST", f"/printers/{pid}/command/stop"))
        ws.receive_json()
    r = wait()
    assert r.status_code == 409 and "vérifiez la machine" in r.json()["detail"]
    r = ada.call("POST", f"/printers/{pid}/command/stop")
    assert r.status_code == 409                                                              # offline: not kept for later
    with app.state.service.db.tx(workspace=ada.ws) as c:
        assert [x["status"] for x in c.execute("SELECT status FROM cloud.device_commands ORDER BY created_at")] == ["ok", "refused", "unknown"]
    assert {x["action"] for x in ada.get("/cloud/export")["tables"]["audit_log"]} >= {"printer.command"}


def test_revocation_is_immediate(linked):
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        sync(ws, 1)
        ada.call("DELETE", f"/cloud/bridges/{b.id}")
        assert ws.receive_json()["type"] == "revoked"
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == p.CLOSE_REFUSED
    with b.connect() as ws:
        assert ws.first["type"] == "revoked"
    assert ada.get("/cloud/bridges") == []
    assert ada.get("/printers")[0]["live"]["state"] == "unmonitored" and len(ada.get("/prints")["items"]) == 1     # nothing is lost
    assert ada.call("DELETE", f"/printers/{ada.get('/printers')[0]['id']}").status_code == 200


def test_a_bridge_that_sends_much_is_read_slowly(linked, monkeypatch):
    from printos_cloud import bridges
    monkeypatch.setattr(bridges, "MESSAGES_BURST", 20.0)
    monkeypatch.setattr(bridges, "MESSAGES_PER_S", 50.0)
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        t = time.monotonic()
        for i in range(70):
            ws.send_json({"type": "status", "printer": R(1), "live": LIVE | {"progress": i / 100}})
        assert sync(ws, 1)["seq"] == 1 and time.monotonic() - t > 0.9        # 72 messages: 20 at once, then 50 a second
        assert ada.get("/printers")[0]["live"]["progress"] == 0.69           # none lost, and still connected


def test_an_event_that_cannot_be_applied_does_not_hold_back_the_others(linked, monkeypatch, caplog):
    from printos_cloud import bridges
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        # some machines leave a null character in a name, and no database keeps one
        assert sync(ws, 1, record(2, 8, name="a\0b"))["seq"] == 2
    assert {x["name"] for x in ada.get("/prints")["items"]} == {"Support", "a\ufffdb"}
    apply = bridges.Hub._apply
    down = []

    def fails(self, c, link, ev):
        if down:
            raise sqlite3.OperationalError("the database is away")
        if ev.data.id == R(9):
            raise KeyError("a mistake of this service")
        return apply(self, c, link, ev)
    monkeypatch.setattr(bridges.Hub, "_apply", fails)
    told = [record(3, 9), record(4, 10, name="Après")]
    for attempt in range(bridges.EVENT_ATTEMPTS - 1):          # tried again at each connection: it may be a passing trouble
        with b.connect() as ws, pytest.raises(WebSocketDisconnect):
            ws.send_json({"type": "events", "items": told})
            ws.receive_json()
        assert ada.get("/prints")["total"] == 2, attempt
    down.append(True)
    for _ in range(5):                                         # the database says nothing against the event
        with b.connect() as ws, pytest.raises(WebSocketDisconnect):
            ws.send_json({"type": "events", "items": told})
            ws.receive_json()
    down.clear()
    with b.connect() as ws:
        ws.send_json({"type": "events", "items": told})
        assert ws.receive_json() == {"type": "ack", "seq": 4}
    assert {x["name"] for x in ada.get("/prints")["items"]} == {"Support", "a\ufffdb", "Après"}
    assert "left out" in caplog.text


def test_messages_outside_the_protocol_close_the_link(linked):
    ada, b = linked
    bad = ({"type": "printers", "items": [printer() | {"address": "192.168.1.3"}]}, {"type": "status", "printer": R(1), "live": LIVE | {"progress": "NaN"}},
           {"type": "command", "id": "x", "name": "printers.scan", "args": {}, "by": "x", "expires_in": 5}, {"type": "sql", "q": "x"},
           {"type": "events", "items": [record(1, status="planned")]}, {"type": "events", "items": [record(1) | {"type": "delete"}]})
    for m in bad:
        with b.connect() as ws, pytest.raises(WebSocketDisconnect) as e:
            ws.send_json(m)
            ws.receive_json()
        assert e.value.code == p.CLOSE_BAD, m
    assert ada.get("/printers") == [] and ada.get("/prints")["items"] == []


def test_the_plan_limits_printers_of_a_bridge(linked):
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer(i, f"P{i}") for i in range(1, 6)]})
        sync(ws, 1)
        ws.send_json({"type": "status", "printer": R(5), "live": LIVE})
        sync(ws, 2)
        assert [x["name"] for x in ada.get("/printers")] == ["P1", "P2", "P3"]
        assert ada.get("/cloud/bridges")[0]["skipped"] == ["P4", "P5"]
        assert any("P4, P5" in n["body"] for n in ada.get("/notifications")["items"])
        ws.send_json({"type": "printers", "items": [printer(i, f"P{i}") for i in (1, 2)]})    # P3 removed from the Bridge
        sync(ws, 3)
        assert [x["live"]["connection"] for x in ada.get("/printers")] == ["bridge", "bridge", "none"]


def test_newer_connection_replaces_the_older(linked):
    ada, b = linked
    with b.connect() as old:
        with b.connect() as new:
            with pytest.raises(WebSocketDisconnect) as e:
                old.receive_json()
            assert e.value.code == p.CLOSE_REPLACED
            new.send_json({"type": "printers", "items": [printer()]})
            sync(new, 1)
            assert ada.get("/cloud/bridges")[0]["online"] and ada.get("/printers")[0]["live"]["state"] == "printing"
