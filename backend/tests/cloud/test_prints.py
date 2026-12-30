"""Queue, prints sent to a Bridge and workshop plan, on the service's side (the Bridge is played by the test)."""
import base64
import hashlib
import threading
import time
import uuid
from contextlib import contextmanager

import pytest

from printos.bridge import protocol as p

from .conftest import HEADERS
from .test_accounts import invite
from .test_link import LIVE, Bridge, R, eventually, printer

GCODE = b"; estimated printing time (normal mode) = 1h 30m 0s\nG28\n" * 50
IDLE = {"state": "idle", "state_label": "Libre", "progress": None, "filename": None, "commands": [], "accepts": ["gcode"]}
ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": True}


class Workshop:
    """A connected Bridge with one free printer, and the person who prints."""

    def __init__(self, who, bridge, ws) -> None:
        self.who, self.b, self.ws, self.seq, self.commands = who, bridge, ws, 0, []
        self.answer = lambda cmd: {"status": "ok"}
        self._acks, self._stop = threading.Condition(), False
        self.acked = 0
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        while True:
            try:
                m = self.ws.receive_json()
            except Exception:  # noqa: BLE001 - closed
                return
            if m["type"] == "ack":
                with self._acks:
                    self.acked = m["seq"]
                    self._acks.notify_all()
            elif m["type"] == "command":
                self.commands.append(m)
                if (r := self.answer(m)) is not None:
                    self.ws.send_json({"type": "result", "id": m["id"], **r})

    def event(self, type_: str, **data) -> None:
        """Sent like everything that happened in the workshop; back once the service has applied it."""
        self.seq += 1
        self.ws.send_json({"type": "events", "items": [{"seq": self.seq, "ts": time.time(), "type": type_, "data": data}]})
        with self._acks:
            assert self._acks.wait_for(lambda: self.acked >= self.seq, 10)

    def print_event(self, i: int, status: str, name="support.gcode", **data) -> None:
        self.event("print", **({"id": R(i), "printer": R(1), "name": name, "status": status, "started_at": time.time()} | data))

    def state(self, **live) -> None:
        self.ws.send_json({"type": "status", "printer": R(1), "live": LIVE | IDLE | live})

    @property
    def printer(self) -> int:
        return self.who.get("/printers")[0]["id"]

    def part(self, name="Support", quantity=1, content=GCODE, file="support.gcode", **more) -> dict:
        it = self.who.post("/queue", {"name": name, "kind": "fdm", "quantity": quantity, **more})
        if content is not None:
            r = self.who.call("POST", f"/queue/{it['id']}/file", files={"file": (file, content)})
            assert r.status_code == 200, r.text
            it = r.json()
        return it

    def launch(self, item: dict, mode="send", who=None):
        return (who or self.who).call("POST", f"/queue/{item['id']}/launch", json={"printer_id": self.printer, "mode": mode})

    def item(self, item: dict) -> dict | None:
        return next((x for x in self.who.get("/queue") if x["id"] == item["id"]), None)

    def ask(self, job: str, step: str, bridge=None, signed_step=None, device=None, **headers):
        b = bridge or self.b
        s = b.key.sign(p.signed_request("http://testserver", device or b.id, job, signed_step or step))
        return b.http.request("GET" if step == "file" else "POST", p.PRINT_PATH.format(job=job, step=step), headers=HEADERS | {
            "X-Bridge": device or b.id, "X-Bridge-Signature": base64.b64encode(s).decode()} | headers)


@contextmanager
def opened(who, server, policy=ALLOWED, **live):
    b = Bridge(server, who.post("/cloud/bridges/codes")["code"])
    who.post(f"/cloud/bridges/{b.id}/approve")
    with b.connect(policy=policy) as ws:
        ws.send_json({"type": "printers", "items": [printer(**(IDLE | live))]})
        eventually(lambda: who.get("/printers"))
        yield Workshop(who, b, ws)


@pytest.fixture()
def shop(person, server):
    with opened(person("ada"), server) as w:
        yield w


def sent(w) -> dict:
    return [c for c in w.commands if c["name"] == "print.send"][-1]["args"]


def test_from_the_queue_to_the_machine(shop):
    ada = shop.who
    m = ada.post("/materials", {"kind": "filament", "name": "PETG", "quantity": 1000})
    it = shop.part(quantity=2, material_id=m["id"], material_estimate=30)
    assert (it["file_name"], it["duration_estimate_s"], it["duration_source"]) == ("support.gcode", 5400, "gcode")
    caps = ada.get(f"/printers/{shop.printer}/files/capabilities")
    assert (caps["available"], caps["upload"], caps["start"], caps["list"], caps["delete"], caps["formats"]) == (True, True, True, False, False, ["gcode"])
    r = shop.launch(it).json()
    job = r["job"]["id"]
    args = sent(shop)
    # what the Bridge is told: a file by its content, never where to find it
    assert args == {"printer": R(1), "job": job, "name": "Support (1/2)", "file": "support.gcode", "size": len(GCODE), "sha256": hashlib.sha256(GCODE).hexdigest()}
    now = shop.item(it)
    assert (now["status"], now["job_id"], now["active_printer_id"], now["has_file"]) == ("launching", job, shop.printer, True)
    assert ada.get("/jobs")[0]["id"] == job and ada.get(f"/jobs/{job}")["status"] == "running"
    shop.ws.send_json({"type": "print_progress", "job": job, "step": "send", "progress": 0.5})
    eventually(lambda: ada.get(f"/jobs/{job}")["progress"] == 0.75)
    # the file, whole or from where a transfer stopped
    assert shop.ask(job, "file").content == GCODE
    r = shop.ask(job, "file", Range="bytes=1000-")
    assert (r.status_code, r.content, r.headers["content-range"]) == (206, GCODE[1000:], f"bytes 1000-{len(GCODE) - 1}/{len(GCODE)}")
    # nothing about the launch can be changed under the Bridge's feet
    assert ada.call("POST", f"/queue/{it['id']}/file", files={"file": ("b.gcode", b"x")}).status_code == 400
    assert ada.call("DELETE", f"/queue/{it['id']}").status_code == 400
    assert shop.launch(it).status_code == 400
    assert shop.ask(job, "start").json() == {"start": True} == shop.ask(job, "start").json()       # the answer was lost: same answer
    shop.event("print_job", job=job, status="started")
    assert shop.item(it)["status"] == "printing" and ada.get(f"/jobs/{job}")["status"] == "done"
    # the machine reports its print: the one prepared here goes on, with its material
    shop.print_event(7, "printing", job=job)
    shop.state(state="printing")
    pr, = ada.get("/prints")["items"]
    assert (pr["name"], pr["status"], pr["material_id"], pr["printer_id"]) == ("Support (1/2)", "printing", m["id"], shop.printer)
    shop.print_event(7, "success", job=job, ended_at=time.time(), duration_s=5000)
    eventually(lambda: shop.item(it)["status"] == "queued")
    assert shop.item(it)["done_count"] == 1 and ada.get(f"/materials/{m['id']}")["quantity"] == 970
    eventually(lambda: "Support" in str(ada.get("/notifications")))                               # what comes next on this machine
    # second copy, then the file is no longer kept
    shop.state()
    job2 = shop.launch(it).json()["job"]["id"]
    assert job2 != job and sent(shop)["name"] == "Support (2/2)" and shop.ask(job2, "start").status_code == 200
    shop.print_event(8, "printing", job=job2)
    shop.print_event(8, "success", job=job2)
    eventually(lambda: shop.item(it) is None)
    assert [x["status"] for x in ada.get("/prints")["items"]] == ["success", "success"]
    assert eventually(lambda: ada.get("/cloud")["usage"]["storage_mb"] == 0)
    for step in ("file", "start"):
        assert shop.ask(job2, step).status_code == 409


def test_cancelled_here(shop, app):
    it = shop.part()
    job = shop.launch(it).json()["job"]["id"]
    shop.who.post(f"/queue/{it['id']}/reset")
    assert (shop.item(it)["status"], shop.item(it)["job_id"]) == ("queued", None) and shop.who.get("/prints")["items"] == []
    eventually(lambda: shop.commands[-1]["name"] == "print.cancel")
    assert shop.commands[-1]["args"] == {"job": job}
    for step in ("file", "start"):                                              # even if the Bridge never hears about it
        assert shop.ask(job, step).status_code == 409
    shop.event("print_job", job=job, status="cancelled", message="Lancement annulé")
    assert shop.item(it)["last_result"] == "Lancement annulé" and shop.who.get("/notifications")["items"] == []
    # through its job, as the interface does
    job = shop.launch(it).json()["job"]["id"]
    assert shop.who.post(f"/jobs/{job}/cancel") == {"ok": True} and shop.who.post(f"/jobs/{job}/cancel") == {"ok": False}
    assert shop.ask(job, "start").status_code == 409
    # too late once the start was given: the machine is moving
    job = shop.launch(it).json()["job"]["id"]
    assert shop.ask(job, "start").status_code == 200
    r = shop.who.call("POST", f"/queue/{it['id']}/reset")
    assert r.status_code == 409 and "en train de démarrer" in r.json()["detail"] and shop.item(it)["status"] == "launching"
    # no news since: the person decides; the late answer then changes nothing
    with app.state.service.db.tx(workspace=shop.who.ws) as c:
        c.execute("UPDATE cloud.print_jobs SET start_at = now() - interval '4 minutes' WHERE id = %s", (job,))
    assert shop.ask(job, "start").status_code == 409
    shop.who.post(f"/queue/{it['id']}/reset")
    other = shop.launch(it).json()["job"]["id"]
    shop.event("print_job", job=job, status="failed", message="trop tard")
    assert shop.item(it)["job_id"] == other and shop.item(it)["status"] == "launching"


def test_a_cancellation_and_a_start_at_the_same_time(shop):
    """Whoever is first wins; never both."""
    it = shop.part()
    for _ in range(12):
        job = shop.launch(it).json()["job"]["id"]
        gate, out = threading.Barrier(2), {}

        def go(name, fn):
            gate.wait()
            out[name] = fn().status_code
        two = [threading.Thread(target=go, args=x) for x in (("start", lambda: shop.ask(job, "start")),
                                                             ("reset", lambda: shop.who.call("POST", f"/queue/{it['id']}/reset")))]
        [t.start() for t in two]
        [t.join() for t in two]
        assert out in ({"start": 200, "reset": 409}, {"start": 409, "reset": 200}), out
        if out["start"] == 200:
            shop.event("print_job", job=job, status="failed", message="essai")
        assert shop.item(it)["status"] == "queued"


def test_refusals_come_back_to_the_person(person, server):
    ada = person("ada")
    with opened(ada, server, policy=ALLOWED | {"remote_prints": False}) as w:
        it = w.part()

        def refused(text, status=400):
            r = w.launch(it)
            assert r.status_code == status and text in r.json()["detail"], r.text
            assert w.item(it)["status"] == "queued" and ada.get("/prints")["items"] == []
        refused("n'est pas autorisé par « Atelier »")
        assert ada.get(f"/printers/{w.printer}/files/capabilities")["available"] is False
        assert w.commands == []
    with w.b.connect(policy=ALLOWED) as ws:
        w = Workshop(ada, w.b, ws)
        w.state(accepts=None)
        eventually(lambda: "ne permet pas" in str(ada.get(f"/printers/{w.printer}/files/capabilities").get("reason")))
        refused("ne permet pas l'envoi")
        w.state(state="printing")
        eventually(lambda: ada.get("/printers")[0]["live"]["state"] == "printing")
        refused("déjà en train d'imprimer")
        w.state()
        eventually(lambda: ada.get("/printers")[0]["live"]["state"] == "idle")
        other = w.part("Résine", file="piece.ctb")
        assert "Format .ctb" in w.launch(other).json()["detail"]
        nothing = w.part("Sans fichier", content=None)
        assert "Aucun fichier" in w.launch(nothing).json()["detail"]
        assert w.launch(w.part("Vide", content=b"")).status_code == 400
        assert w.launch(it, "printer_file").status_code == 400
        assert not [c for c in w.commands if c["name"] == "print.send"]
        w.answer = lambda cmd: {"status": "refused", "message": "« Neptune 4 » n'est pas libre (en préparation)"}
        refused("en préparation")
        assert w.item(it)["last_result"].endswith("(en préparation)")
        assert w.ask(sent(w)["job"], "start").status_code == 409                   # it said no: it cannot change its mind
        # no answer: maybe received, so the start is refused from now on
        w.answer = lambda cmd: threading.Timer(0.1, ws.close).start()
        refused("n'a pas répondu")
        assert w.ask(sent(w)["job"], "file").status_code == w.ask(sent(w)["job"], "start").status_code == 409
    eventually(lambda: not ada.get("/cloud/bridges")[0]["online"])
    refused("Bridge hors ligne")
    by_hand = ada.post("/printers", {"name": "Ender", "kind": "fdm"})
    r = ada.call("POST", f"/queue/{it['id']}/launch", json={"printer_id": by_hand["id"], "mode": "send"})
    assert r.status_code == 400 and "aucun Bridge" in r.json()["detail"]


def test_what_goes_wrong_in_the_workshop(shop, app):
    ada, it = shop.who, shop.part()
    job = shop.launch(it).json()["job"]["id"]
    shop.event("print_job", job=job, status="failed", message="Plateau occupé")
    assert (shop.item(it)["status"], shop.item(it)["last_result"]) == ("queued", "Envoi échoué : Plateau occupé")
    assert ada.get(f"/jobs/{job}")["error"] == "Plateau occupé" and ada.get("/prints")["items"] == []
    n = ada.get("/notifications")["items"][0]
    assert n["title"] == "Impression non lancée sur Neptune 4" and "Plateau occupé" in n["body"]
    # stopped while starting: maybe it prints; the person looks, or the machine's own report settles it
    job = shop.launch(it).json()["job"]["id"]
    shop.ask(job, "start")
    shop.event("print_job", job=job, status="unknown")
    assert shop.item(it)["status"] == "launching" and "vérifiez la machine" in ada.get(f"/jobs/{job}")["error"]
    shop.print_event(3, "printing", job=job)
    eventually(lambda: shop.item(it)["status"] == "printing")
    shop.print_event(3, "cancelled", job=job, failure_reason="arrêtée")
    eventually(lambda: shop.item(it)["status"] == "queued")
    # stopped on the machine before the Bridge saw it print
    job = shop.launch(it).json()["job"]["id"]
    shop.ask(job, "start")
    shop.event("print_job", job=job, status="started")
    assert shop.item(it)["status"] == "printing"
    n = ada.get("/prints")["total"]
    shop.print_event(4, "cancelled", job=job, failure_reason="Annulée sur la machine")
    eventually(lambda: shop.item(it)["status"] == "queued")
    assert ada.get("/prints")["total"] == n and "Annulée sur la machine" in shop.item(it)["last_result"]
    # no news at all
    job = shop.launch(it).json()["job"]["id"]
    from printos_cloud.scheduler import Scheduler
    timers = Scheduler(app.state.service).timers
    timers()
    assert shop.item(it)["status"] == "launching"
    with app.state.service.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.print_jobs SET created_at = now() - interval '61 minutes' WHERE id = %s", (job,))
    assert shop.ask(job, "start").status_code == 409                               # too old to start, before being given up
    with app.state.service.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.print_jobs SET created_at = now() - interval '71 minutes' WHERE id = %s", (job,))
    timers()
    eventually(lambda: shop.item(it)["status"] == "queued")
    assert "plus donné de nouvelles" in shop.item(it)["last_result"]


def test_the_bridge_is_revoked(shop):
    ada, it = shop.who, shop.part()
    job = shop.launch(it).json()["job"]["id"]
    assert ada.call("DELETE", f"/cloud/bridges/{shop.b.id}").status_code == 200
    assert shop.item(it)["status"] == "queued" and "retiré de cet espace" in shop.item(it)["last_result"]
    for step in ("file", "start"):
        assert shop.ask(job, step).status_code == 401
    # nobody follows this machine any more: its prints are ended by hand
    assert ada.get("/printers")[0]["connection"] == {"type": "none"}
    assert shop.launch(it, "manual").status_code == 200 and shop.item(it)["status"] == "printing"
    ada.post(f"/queue/{it['id']}/finish", {"result": "success"})
    assert shop.item(it) is None


def test_started_on_the_machine_itself(shop):
    """"I start it from its screen": the next print of that machine is this part, not one that began before."""
    ada, it = shop.who, shop.part(content=None)
    assert shop.launch(it, "manual").status_code == 200
    now = shop.item(it)
    assert (now["status"], now["job_id"]) == ("launching", None) and shop.commands == []
    shop.print_event(1, "success", name="ancien.gcode", started_at=time.time() - 7200, ended_at=time.time() - 3600)
    assert shop.item(it)["status"] == "launching"
    shop.print_event(2, "printing", name="AAA.gcode")
    eventually(lambda: shop.item(it)["status"] == "printing")
    assert sorted(x["name"] for x in ada.get("/prints")["items"]) == ["Support", "ancien.gcode"]
    # a file sent but not started yet is not confused with it
    shop.print_event(2, "success")
    eventually(lambda: shop.item(it) is None)
    shop.state()
    b = shop.part("Boîtier")
    shop.launch(b)
    shop.print_event(4, "printing", name="support.gcode")
    assert shop.item(b)["status"] == "launching" and len(ada.get("/prints")["items"]) == 4


def test_only_the_bridge_that_was_asked(shop, person, server):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    eve = person("eve")
    it = shop.part()
    job = shop.launch(it).json()["job"]["id"]
    with opened(eve, server) as hers:
        for step in ("file", "start"):
            assert hers.ask(job, step).status_code == 409                          # a real Bridge, but someone else's
            assert shop.ask(job, step, device=str(uuid.uuid4())).status_code == 401
            assert shop.ask(job, step, bridge=hers.b, device=shop.b.id).status_code == 401
            assert shop.ask(job, step, signed_step="start" if step == "file" else "file").status_code == 401
            assert shop.ask("x", step).status_code == 401 and shop.ask(str(uuid.uuid4()), step).status_code == 409
        fake = Bridge.__new__(Bridge)
        fake.http, fake.key, fake.id = server, Ed25519PrivateKey.generate(), shop.b.id
        assert shop.ask(job, "file", bridge=fake).status_code == 401
        assert server.get(p.PRINT_PATH.format(job=job, step="file")).status_code == 401
        # what she reports about it is about nothing
        hers.event("print_job", job=job, status="failed", message="eve")
        hers.print_event(1, "printing", job=job)
        hers.ws.send_json({"type": "print_progress", "job": job, "step": "start", "progress": 1})
        hers.event("print_job", job=job, status="started")
        assert eve.call("GET", f"/jobs/{job}").status_code == 404 and eve.get("/jobs") == [] and eve.get("/queue") == []
        assert eve.call("POST", f"/jobs/{job}/cancel").status_code == 404
        assert eve.call("POST", f"/queue/{it['id']}/reset").status_code == 404
        # her own part, his machine
        mine = hers.part("Eve")
        r = eve.call("POST", f"/queue/{mine['id']}/launch", json={"printer_id": shop.printer, "mode": "send"})
        assert r.status_code == 404
    assert shop.item(it)["job_id"] == job and shop.who.get(f"/jobs/{job}")["progress"] == 0
    assert [x["name"] for x in eve.get("/prints")["items"]] == ["support.gcode"]
    assert shop.ask(job, "file").content == GCODE


def test_another_bridge_of_the_same_workspace(shop, server, plan):
    """Same workspace, so the database shows it the request: it is still not the one that was asked."""
    plan(shop.who.org, "business")
    it = shop.part()
    job = shop.launch(it).json()["job"]["id"]
    with opened(shop.who, server) as other:
        for step in ("file", "start"):
            assert other.ask(job, step).status_code == 409
        other.event("print_job", job=job, status="failed", message="autre")
        other.ws.send_json({"type": "print_progress", "job": job, "step": "send", "progress": 1})
        other.event("print_job", job=job, status="started")
        assert shop.item(it)["status"] == "launching"
        j = shop.who.get(f"/jobs/{job}")
        assert (j["status"], j["progress"]) == ("running", 0)
    assert shop.ask(job, "file").content == GCODE and shop.ask(job, "start").status_code == 200


@pytest.mark.parametrize("status", ["cancelled", "failed", "started", "unknown"])
def test_a_closed_request_never_starts(shop, app, status):
    """Whatever the queue says: the request itself has to be waiting."""
    it = shop.part()
    job = shop.launch(it).json()["job"]["id"]
    with app.state.service.db.tx(workspace=shop.who.ws) as c:
        c.execute("UPDATE cloud.print_jobs SET status = %s, finished_at = now() WHERE id = %s", (status, job))
    assert shop.item(it)["status"] == "launching"
    for step in ("file", "start"):
        assert shop.ask(job, step).status_code == 409


def test_who_may_start_a_machine(shop, app, plan):
    plan(shop.who.org, "business")
    viewer, operator = (invite(app, shop.who, r, r) for r in ("viewer", "operator"))
    it = shop.part()
    ws = shop.who.ws
    assert viewer.call("POST", f"/queue/{it['id']}/launch", ws, json={"printer_id": shop.printer, "mode": "send"}).status_code == 403
    assert viewer.call("POST", "/queue", ws, json={"name": "x", "kind": "fdm"}).status_code == 403
    assert [x["name"] for x in viewer.get("/queue", ws)] == ["Support"]
    r = operator.call("POST", f"/queue/{it['id']}/launch", ws, json={"printer_id": shop.printer, "mode": "send"})
    assert r.status_code == 200 and shop.commands[-1]["by"] == "Operator"
    job = r.json()["job"]["id"]
    assert viewer.get(f"/jobs/{job}", ws)["status"] == "running"
    assert viewer.call("POST", f"/jobs/{job}/cancel", ws).status_code == viewer.call("POST", f"/queue/{it['id']}/reset", ws).status_code == 403


def test_queue_files(shop):
    ada, it = shop.who, shop.part(quantity=3)
    new = ada.post(f"/queue/{it['id']}/split", {"quantity": 2})
    assert new["file_name"] == "support.gcode" and shop.item(new)["has_file"]
    ada.call("DELETE", f"/queue/{it['id']}")
    job = shop.launch(new).json()["job"]["id"]                                    # the copy has its own content and check
    assert sent(shop)["sha256"] == hashlib.sha256(GCODE).hexdigest() and shop.ask(job, "file").content == GCODE
    ada.post(f"/queue/{new['id']}/reset")
    r = ada.call("POST", f"/queue/{new['id']}/file", files={"file": ("../../b.gcode", b"G28\n")})
    assert r.json()["file_name"] == "b.gcode"
    job = shop.launch(new).json()["job"]["id"]
    assert shop.ask(job, "file").content == b"G28\n" and sent(shop)["size"] == 4


def test_the_plan(shop, app, monkeypatch):
    """Opening hours are those of the workshop, wherever the service runs."""
    from printos.modules import planner
    from printos_cloud.scheduler import Scheduler
    ada = shop.who
    assert ada.call("PATCH", "/cloud", json={"timezone": "Pacific/Auckland"}).status_code == 200
    s = ada.get("/planner/settings")
    every = {str(d): [{"start": "10:00", "end": "12:00"}] for d in range(7)}
    s = s["settings"] if "settings" in s else s
    r = ada.call("PUT", "/planner/settings", json={k: v for k, v in s.items() if k in planner.PlannerSettings.model_fields} | {
        "presence": every, "reminders": True})
    assert r.status_code == 200, r.text
    it = shop.part()
    plan = ada.get("/planner/plan")
    launch = next(a for a in plan["actions"] if a["kind"] in ("launch", "arm"))
    from datetime import datetime
    from zoneinfo import ZoneInfo
    assert 10 <= datetime.fromtimestamp(launch["at"], ZoneInfo("Pacific/Auckland")).hour <= 12
    assert launch["item_id"] == it["id"]
    # computed again only when something changed
    computed = []
    real = planner.compute
    monkeypatch.setattr(planner, "compute", lambda *a, **k: computed.append(1) or real(*a, **k))
    first = ada.get("/planner/plan")
    shop.state(progress=0.1)
    assert ada.get("/planner/plan") == first and len(computed) <= 1
    computed.clear()
    ada.call("PATCH", f"/queue/{it['id']}", json={"duration_estimate_s": 7200})
    assert next(j for j in ada.get("/planner/plan")["jobs"])["duration_s"] == 7200 and len(computed) == 1
    english = ada.http.get(f"/api/w/{ada.ws}/planner/plan", headers={"X-PrintOS-Lang": "en"}).json()
    assert [a["text"] for a in english["actions"]] != [a["text"] for a in ada.get("/planner/plan")["actions"]] and len(computed) == 2
    launch = next(a for a in ada.get("/planner/plan")["actions"] if a["kind"] in ("launch", "arm"))
    # reminded when its time comes, once; never started
    now = launch["at"] - 30
    monkeypatch.setattr(planner._time, "time", lambda: now)
    sched = Scheduler(app.state.service)
    assert sched.plans() == 1 and sched.plans() == 0
    monkeypatch.undo()
    assert [n["title"] for n in ada.get("/notifications")["items"]][0].startswith("Plan :")
    assert shop.commands == [] and shop.item(it)["status"] == "queued"
    for method, path in (("GET", "/planner/autostart"), ("PUT", f"/planner/autostart/printers/{shop.printer}"), ("POST", "/planner/autostart")):
        assert ada.call(method, path, json={}).status_code == 404
