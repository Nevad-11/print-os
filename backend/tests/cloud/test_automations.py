"""Automations in the service: what they may send, to whom, and what happens when it does not go through."""
import datetime as dt
import json
import socket
import smtplib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from .conftest import kept
from .test_accounts import invite
from .test_assistant import join
from .test_link import Bridge, eventually
from .test_prints import opened

EVENT = {"type": "event", "event": "stock.low"}


class Receiver:
    """Someone's server: keeps what it gets, answers what the test wants."""

    def __init__(self, tls=None) -> None:
        self.got, self.status, self.slow = [], 200, 0.0
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                me.got.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                if me.slow:                         # one byte at a time, never the end
                    try:
                        for ch in b"HTTP/1.1 200 OK\r\n" * 50:
                            self.wfile.write(bytes([ch]))
                            time.sleep(me.slow)
                    except OSError:
                        return
                self.send_response(me.status)
                if me.status == 302:
                    self.send_header("Location", me.url("/private"))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        if tls:
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, path="/hook") -> str:
        return f"http://127.0.0.1:{self.port}{path}"


@pytest.fixture()
def receiver():
    r = Receiver()
    yield r
    r.server.shutdown()
    r.server.server_close()


@pytest.fixture()
def by_hand(app):
    """The service without its workers: the test sends one message at a time."""
    s = app.state.service

    class Hand:
        mail, sql = s.mailer, staticmethod(lambda ws, q, *a: _sql(s, ws, q, *a))

        def stop(self):
            s.automations.stop()

        def work(self):
            return any(s.automations.work(kind) for kind in ("email", "webhook"))

        def all(self) -> int:
            n = 0
            while self.work():
                n += 1
            return n

        def later(self, ws):
            _sql(s, ws, "UPDATE cloud.outgoing SET next_at = now() - interval '1 second' WHERE done_at IS NULL")
    return Hand()


def _sql(s, ws, q, *args):
    with s.db.tx(workspace=ws) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else cur.rowcount


def confirmed(app, *people) -> None:
    with app.state.service.db.tx() as c:
        for x in people:
            c.execute("UPDATE cloud.users SET email_verified_at = now() WHERE email = %s", (x.email,))


def scenario(who, *actions, trigger=EVENT, name="Essai", **more) -> dict:
    return who.post("/automations", {"name": name, "trigger": trigger, "actions": list(actions), **more})


def last_run(who, a) -> dict:
    return who.get(f"/automations/{a['id']}/runs")[0]


EMAIL = {"type": "email", "title": "Stock bas : {name}", "body": "Il reste {quantity} {unit}."}


# ------------------------------------------------------------------ addresses

def test_only_public_servers(monkeypatch):
    from printos_cloud import webhooks as w
    for url in ("http://example.com/", "https://u:p@example.com/", "https://", "file:///etc/passwd", "https://exa mple.com/", "https://example.com:22/",
                "https://127.0.0.1/", "https://10.1.2.3/", "https://169.254.169.254/latest/meta-data", "https://[::1]/", "https://[::ffff:10.0.0.1]/",
                "https://[64:ff9b::7f00:1]/", "https://[2002:7f00:1::]/", "https://[fd00::1]/", "https://0.0.0.0/", "https://100.64.1.1/", None, 3):
        with pytest.raises(ValueError):
            w.split(url)
    assert w.split("https://hooks.example.com:8443/a?b=c#d") == ("https", "hooks.example.com", 8443, "/a?b=c")
    assert not any(w.is_public(a) for a in ("2002:7f00:1::", "2001:0:7f00:1::", "fe80::1", "::7f00:1", "224.0.0.1", "192.0.2.1")) and w.is_public("2606:4700::1111")
    # a name is judged by what it gives, at the time of the call; one private address among others is enough
    given = []
    monkeypatch.setattr(w.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (x, 443)) for x in given])
    called = []
    monkeypatch.setattr(w.socket, "create_connection", lambda address, timeout: called.append(address) or (_ for _ in ()).throw(OSError()))
    for given[:] in (["127.0.0.1"], ["93.184.216.34", "10.0.0.5"], ["::1"], ["169.254.169.254"], []):
        with pytest.raises(w.Failed) as e:
            w.post("https://hooks.example.com/x", {}, "1")
        assert "non public" in str(e.value) and not called
    given[:] = ["93.184.216.34"]
    with pytest.raises(w.Failed) as e:
        w.post("https://hooks.example.com/x", {}, "1")
    # the address that was checked, not the name again; the reason says nothing of the network
    assert called == [("93.184.216.34", 443)] and str(e.value) == "Le serveur n'a pas répondu." and not e.value.for_good
    # written differently, still this computer
    monkeypatch.undo()
    for url in ("https://2130706433/", "https://0x7f.1/", "https://localhost/"):
        with pytest.raises(w.Failed):
            w.post(url, {}, "1")


def test_what_the_other_server_answers(receiver, monkeypatch, tmp_path):
    from printos_cloud import webhooks as w
    assert w.post(receiver.url("/a?b=1"), {"x": "é"}, "42", private=True) == 200
    path, headers, body = receiver.got[0]
    assert (path, body, headers["X-PrintOS-Delivery"], headers["Host"]) == ("/a?b=1", {"x": "é"}, "42", f"127.0.0.1:{receiver.port}")
    for status, for_good in ((302, True), (404, True), (410, True), (429, False), (500, False), (503, False)):
        receiver.status = status
        with pytest.raises(w.Failed) as e:
            w.post(receiver.url(), {}, "1", private=True)
        assert e.value.for_good is for_good and str(status) in str(e.value)
    assert {p for p, _, _ in receiver.got[1:]} == {"/hook"}                        # the redirection was not followed
    receiver.slow = 0.05
    monkeypatch.setattr(w, "WHOLE", 0.6)
    t = time.monotonic()
    with pytest.raises(w.Failed):
        w.post(receiver.url(), {}, "1", private=True)
    assert time.monotonic() - t < 3
    # a name with several addresses: the next one is tried when the first is closed
    monkeypatch.setattr(w, "WHOLE", 20)
    receiver.slow, receiver.status = 0.0, 200
    known = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: known("127.0.0.2" if host == "several.test" else host, port, *a, **k)
                        + (known("127.0.0.1", port, *a, **k) if host == "several.test" else []))
    assert w.post(f"http://several.test:{receiver.port}/several", {}, "7", private=True) == 200
    assert receiver.got[-1][0] == "/several" and receiver.got[-1][1]["Host"] == f"several.test:{receiver.port}"
    # the certificate must be the one of the name
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(dt.datetime(2020, 1, 1)).not_valid_after(dt.datetime(2040, 1, 1)).sign(key, hashes.SHA256()))
    (tmp_path / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "c.pem")
    r = Receiver(tls)
    with pytest.raises(w.Failed) as e:
        w.post(f"https://localhost:{r.port}/", {}, "1", private=True)
    assert "Certificat" in str(e.value) and r.got == []
    r.server.shutdown()


# ------------------------------------------------------------------ scenarios

def test_the_ones_a_workspace_starts_with(person, server):
    ada = person("ada")
    d = ada.get("/automations")
    names = {x["name"]: x["enabled"] for x in d["items"]}
    assert names["Alerte d'échec d'impression"] == 1 and names["Bridge hors ligne"] == 0 and "Sauvegarde quotidienne" not in names
    assert "backup" not in d["action_types"] and "email" in d["action_types"]
    assert "backup.completed" not in d["event_types"] and d["event_types"]["bridge.offline"] == "Bridge hors ligne depuis 10 minutes"
    for bad, why in (({"actions": [{"type": "backup"}]}, "Action inconnue"), ({"trigger": {"type": "event", "event": "backup.failed"}}, "Événement inconnu"),
                     ({"trigger": {"type": "schedule", "every_minutes": 1}}, "5 minutes"), ({"actions": [{"type": "email", "title": " "}]}, "objet"),
                     ({"actions": [EMAIL | {"to": ["ada@example.org"]}]}, "Destinataires"), ({"actions": [{"type": "webhook", "url": "http://x.example"}]}, "https"),
                     ({"actions": [{"type": "webhook", "url": "https://192.168.1.10/hook"}]}, "non public"), ({"actions": [EMAIL] * 21}, "20"),
                     ({"actions": [EMAIL | {"body": "x" * 2001}]}, "trop long")):
        r = ada.call("POST", "/automations", json={"name": "x", "trigger": EVENT, "actions": [EMAIL]} | bad)
        assert r.status_code == 400 and why in r.json()["detail"], (bad, r.text)
    a = scenario(ada, EMAIL)
    r = ada.call("PATCH", f"/automations/{a['id']}", json={"actions": [{"type": "webhook", "url": "https://localhost:22/"}]})
    assert r.status_code == 400
    ada.call("DELETE", f"/automations/{a['id']}")
    for x in range(100 - len(d["items"])):
        scenario(ada, EMAIL, name=f"n{x}")
    assert ada.call("POST", "/automations", json={"name": "x", "trigger": EVENT, "actions": [EMAIL]}).status_code == 400


def test_events_of_the_workshop(person, server):
    ada = person("ada")
    with opened(ada, server, state="printing") as shop:
        shop.print_event(1, "printing")
        shop.print_event(1, "failed", failure_reason="buse bouchée")
        shop.event("printer_log", printer=_printer(), kind="printer.offline", message="Injoignable")

        def titles():
            return [n["title"] for n in ada.get("/notifications")["items"]]
        eventually(lambda: {"Impression interrompue", "Imprimante injoignable"} <= set(titles()))
        n = next(x for x in ada.get("/notifications")["items"] if x["title"] == "Impression interrompue")
        assert n["body"] == "support.gcode — Neptune 4 (échouée) buse bouchée"
        # told an hour late, because the workshop was cut off: in the history, not an alert
        shop.seq += 1
        shop.ws.send_json({"type": "events", "items": [{"seq": shop.seq, "ts": time.time() - 3600, "type": "printer_log",
                                                        "data": {"printer": _printer(), "kind": "printer.error", "message": "Surchauffe"}}]})
        eventually(lambda: any(e["message"] == "Surchauffe" for e in ada.get(f"/printers/{shop.printer}/events")))
        time.sleep(0.3)
        assert "Erreur imprimante" not in titles()


def _printer() -> str:
    from .test_link import R
    return R(1)


def test_a_bridge_that_leaves(person, server, app):
    ada, s = person("ada"), app.state.service
    a = next(x for x in ada.get("/automations")["items"] if x["name"] == "Bridge hors ligne")
    ada.call("PATCH", f"/automations/{a['id']}", json={"enabled": True})
    scenario(ada, {"type": "notify", "title": "{name} est revenu"}, trigger={"type": "event", "event": "bridge.online"})
    tick, told = app.state.scheduler.automations, lambda: [n["title"] for n in ada.get("/notifications")["items"]]
    b = Bridge(server, ada.post("/cloud/bridges/codes")["code"])
    ada.post(f"/cloud/bridges/{b.id}/approve")
    old = "UPDATE cloud.devices SET last_seen_at = now() - interval '11 minutes'"
    app.state.scheduler._since -= 700
    with b.connect():
        time.sleep(0.3)                                     # its arrival is written down
        _sql(s, ada.ws, old)
        assert tick() == 0                                  # connected for a long time is not away
    eventually(lambda: not s.hub.links)
    time.sleep(0.2)
    assert tick() == 0                                      # it has just left
    app.state.scheduler._since += 700
    _sql(s, ada.ws, old)
    assert tick() == 0                                      # the service itself has just started: Bridges have time to come back
    app.state.scheduler._since -= 700
    assert (tick(), tick()) == (1, 0)
    eventually(lambda: told() == ["Atelier injoignable"])
    with b.connect():
        eventually(lambda: any(x.endswith("est revenu") for x in told()))
    assert len(told()) == 2
    eventually(lambda: not s.hub.links)
    time.sleep(0.2)
    with b.connect():                                       # a short cut is not told, going or coming
        time.sleep(0.3)
    assert len(told()) == 2
    eventually(lambda: not s.hub.links)
    time.sleep(0.2)
    _sql(s, ada.ws, old)
    assert tick() == 1                                      # gone again: told again


def test_hours_of_the_workshop(person, server, app):
    from printos.core import tenancy
    from printos.modules.automation import Engine
    daily = {"daily_at": "08:00"}
    at = dt.datetime(2026, 7, 1, 6, 30, tzinfo=dt.timezone.utc).timestamp()               # 08:30 in Paris, 02:30 in New York
    for zone, due in (("Europe/Paris", True), ("America/New_York", False), ("UTC", False)):
        with tenancy.use(app.state.service.tenant("00000000-0000-4000-8000-000000000001", "fr", zone)):
            assert Engine.due(daily, None, at) is due, zone
    ada = person("ada")
    a = scenario(ada, {"type": "stock_check"}, trigger={"type": "schedule", "every_minutes": 5})
    assert app.state.scheduler.automations() == 1 and app.state.scheduler.automations() == 0
    assert last_run(ada, a)["status"] == "ok"
    ada.call("PATCH", f"/automations/{a['id']}", json={"enabled": False})
    _sql(app.state.service, ada.ws, "UPDATE workshop.automations SET last_run_at = 0")
    assert app.state.scheduler.automations() == 0


# ------------------------------------------------------------------ e-mails

def test_who_is_written_to(person, server, app, by_hand, plan):
    by_hand.stop()
    ada = person("ada")
    plan(ada.org, "business")
    eve, bob = person("eve"), invite(app, ada, "bob", "viewer")
    a = scenario(ada, EMAIL)
    r = ada.post(f"/automations/{a['id']}/run")
    assert r["status"] == "error" and "personne à qui écrire" in r["message"]              # nobody confirmed an address
    confirmed(app, ada, bob, eve)
    m = ada.post("/materials", {"kind": "filament", "name": "PETG", "quantity": 1000, "low_stock_threshold": 200})
    ada.post(f"/materials/{m['id']}/stock", {"delta": -850, "reason": "essai"})
    eventually(lambda: last_run(ada, a)["status"] == "pending")
    assert "e-mail à 2 membre(s)" in last_run(ada, a)["message"]
    assert by_hand.all() == 2 and by_hand.all() == 0
    assert {(to, subject) for to, subject, _ in by_hand.mail.sent} >= {("ada@example.org", "Stock bas : PETG"), ("bob@example.org", "Stock bas : PETG")}
    assert not any(to == eve.email and "Stock" in s for to, s, _ in by_hand.mail.sent)
    text = by_hand.mail.sent[-1][2]
    assert text.startswith("Il reste 150 g.") and "« Essai »" in text and "« Atelier ada »" in text and "Pour ne plus recevoir les e-mails de cet espace : http" in text
    assert last_run(ada, a)["status"] == "ok" == next(x for x in ada.get("/automations")["items"] if x["id"] == a["id"])["last_status"]
    assert by_hand.sql(ada.ws, "SELECT content FROM cloud.outgoing WHERE done_at IS NOT NULL")[0]["content"] == {}          # not kept
    # one person only, whoever they chose; someone else's account cannot be reached
    ids = {p["name"]: p["id"] for p in ada.get("/cloud/members")["members"]}
    ada.call("PATCH", f"/automations/{a['id']}", json={"actions": [EMAIL | {"to": [ids["Bob"], eve.me()["user"]["id"]]}]})
    n = len(by_hand.mail.sent)
    ada.post(f"/automations/{a['id']}/run")
    assert by_hand.all() == 1 and [x[0] for x in by_hand.mail.sent[n:]] == ["bob@example.org"]
    # refused by the person themself, even between the run and the sending
    ada.post(f"/automations/{a['id']}/run")
    assert bob.get("/cloud", ada.ws)["emails"] is True
    assert bob.call("PUT", "/cloud/emails", ada.ws, json={"receive": False}).status_code == 200
    assert bob.get("/cloud", ada.ws)["emails"] is False and ada.get("/cloud")["emails"] is True
    assert {p["name"]: p["emails"] for p in ada.get("/cloud/members")["members"]} == {"Ada": True, "Bob": False}
    assert "emails" not in bob.get("/cloud/members", ada.ws)["members"][0]
    assert [x["name"] for x in bob.http.get("/api/me/export").json()["emails_refused"]] == ["Atelier ada"]
    n = len(by_hand.mail.sent)
    by_hand.all()
    assert len(by_hand.mail.sent) == n and last_run(ada, a)["status"] == "ok"
    assert ada.post(f"/automations/{a['id']}/run")["status"] == "error"
    bob.call("PUT", "/cloud/emails", ada.ws, json={"receive": True})
    assert ada.post(f"/automations/{a['id']}/run")["status"] == "pending"
    assert ada.call("DELETE", f"/cloud/members/{ids['Bob']}").status_code == 200           # left meanwhile
    by_hand.all()
    assert len(by_hand.mail.sent) == n


def test_the_report_goes_with_the_message(person, server, app, by_hand):
    by_hand.stop()
    ada = person("ada")
    confirmed(app, ada)
    ada.post("/prints", {"name": "Boîtier <b>", "status": "success", "duration_s": 3600})
    a = scenario(ada, EMAIL | {"title": "Rapport\r\nBcc: x@y.z", "body": ""}, {"type": "report", "report": "activity", "days": 7})
    ada.post(f"/automations/{a['id']}/run")
    by_hand.all()
    (name, data), = by_hand.mail.files
    page = data.decode()
    assert by_hand.mail.sent[-1][1] == "Rapport Bcc: x@y.z" and "Boîtier &lt;b&gt;" in page and "<td class=ok>Réussie</td>" in page
    n = next(x for x in ada.get("/notifications")["items"] if x["data"].get("report"))
    assert n["data"]["report"] == name
    r = ada.call("GET", f"/reports/file/{name}")
    assert r.content == data and "style-src 'unsafe-inline'" in r.headers["content-security-policy"] and "sandbox" in r.headers["content-security-policy"]
    assert len(r.headers.get_list("content-security-policy")) == 1
    for bad in ("..%2Fx.html", "x.html", "a.txt"):
        assert ada.call("GET", f"/reports/file/{bad}").status_code == 404
    assert person("eve").call("GET", f"/reports/file/{name}").status_code == 404
    assert ada.get("/cloud")["usage"]["storage_mb"] > 0                                      # counted like any other file


def test_the_mail_server_is_down(person, server, app, by_hand, monkeypatch):
    by_hand.stop()
    ada = person("ada")
    confirmed(app, ada)
    send, down = by_hand.mail.send, [True]

    def failing(*a, **k):
        if down[0]:
            raise smtplib.SMTPServerDisconnected("mail.internal:25 refused")
        send(*a, **k)
    monkeypatch.setattr(by_hand.mail, "send", failing)
    a = scenario(ada, EMAIL)
    ada.post(f"/automations/{a['id']}/run")
    assert by_hand.all() == 1 and last_run(ada, a)["status"] == "pending"                    # not again at once
    by_hand.later(ada.ws)
    down[0] = False
    assert by_hand.all() == 1 and last_run(ada, a)["status"] == "ok"
    # for good
    down[0] = True
    for _ in range(2):
        ada.post(f"/automations/{a['id']}/run")
        for _ in range(4):
            assert last_run(ada, a)["status"] == "pending"
            by_hand.later(ada.ws)
            assert by_hand.all() == 1
        run = last_run(ada, a)
        assert run["status"] == "error" and "messagerie du service n'a pas répondu" in run["message"] and "internal" not in run["message"]
        by_hand.later(ada.ws)
        assert by_hand.all() == 0
    assert [n["title"] for n in ada.get("/notifications")["items"]] == ["Automatisation en échec : Essai"]        # said once, not every time


def test_a_worker_that_stopped_on_the_way(person, server, app, by_hand):
    by_hand.stop()
    ada, bob = person("ada"), person("bob")
    confirmed(app, ada, bob)
    for who in (ada, ada, bob):
        who.post(f"/automations/{scenario(who, EMAIL)['id']}/run")
    s = app.state.service

    def take():
        with s.db.tx() as c:
            return c.execute("SELECT * FROM cloud.next_outgoing('email', 120)").fetchone()
    first, second = take(), take()
    assert {first["workspace_id"], second["workspace_id"]} == {ada.ws, bob.ws} and take() is None      # one at a time per workspace
    assert not by_hand.work()
    by_hand.sql(ada.ws, "UPDATE cloud.outgoing SET working_until = now() - interval '1 second' WHERE working_until IS NOT NULL")
    assert by_hand.all() == 2 and [x[0] for x in by_hand.mail.sent if "Stock" in x[1]] == ["ada@example.org"] * 2


def test_a_scenario_that_runs_wild(person, server, app, by_hand, receiver, monkeypatch):
    from printos_cloud import automations
    monkeypatch.setattr(automations, "EMAILS_PER_DAY", 3)
    by_hand.stop()
    ada = person("ada")
    confirmed(app, ada)
    a = scenario(ada, EMAIL)
    got = [ada.post(f"/automations/{a['id']}/run") for _ in range(5)]
    assert [x["status"] for x in got] == ["pending"] * 3 + ["error"] * 2 and "Limite de 3 e-mails" in got[-1]["message"]
    assert by_hand.all() == 3


# ------------------------------------------------------------------ webhooks, rights

def test_a_webhook(person, server, app, receiver):
    app.state.service.settings.private_webhooks = True
    ada = person("ada")
    a = scenario(ada, {"type": "webhook", "url": receiver.url("/hook/secret")}, trigger={"type": "event", "event": "print.finished"})
    ada.post("/prints", {"name": "Boîtier", "status": "printing"})
    pr = ada.get("/prints")["items"][0]
    ada.call("PATCH", f"/prints/{pr['id']}", json={"status": "success"})
    eventually(lambda: receiver.got)
    path, headers, body = receiver.got[0]
    assert path == "/hook/secret" and (body["event"], body["name"], body["status"]) == ("print.finished", "Boîtier", "success") and "reports" not in body
    eventually(lambda: last_run(ada, a)["status"] == "ok")
    assert "secret" not in last_run(ada, a)["message"]
    receiver.status = 404
    ada.post(f"/automations/{a['id']}/run")
    eventually(lambda: last_run(ada, a)["status"] == "error")
    assert "a répondu 404" in last_run(ada, a)["message"] and len(receiver.got) == 2


def test_who_may_change_them(person, server, app, plan):
    ada = person("ada")
    plan(ada.org, "business")
    a = scenario(ada, {"type": "webhook", "url": "https://hooks.example.com/services/T0/secret"}, EMAIL)
    for name, role in (("bob", "viewer"), ("cleo", "operator")):
        who = invite(app, ada, name, role)
        x = next(x for x in who.get("/automations", ada.ws)["items"] if x["id"] == a["id"])
        assert x["actions"][0]["url"] == "https://hooks.example.com/…"
        assert "secret" not in json.dumps(who.get("/automations", ada.ws))
        body = {"name": "x", "trigger": EVENT, "actions": [EMAIL]}
        for method, path in (("POST", "/automations"), ("PATCH", f"/automations/{a['id']}"), ("DELETE", f"/automations/{a['id']}"), ("POST", f"/automations/{a['id']}/run")):
            assert who.call(method, path, ada.ws, json=body).status_code == 403
        assert who.get(f"/automations/{a['id']}/runs", ada.ws) == []
    ada.call("PATCH", f"/automations/{a['id']}", json={"enabled": False})
    assert next(x for x in ada.get("/automations")["items"] if x["id"] == a["id"])["actions"][0]["url"].endswith("/secret")
    ada.call("DELETE", f"/automations/{a['id']}")
    log = [x for x in ada.get("/cloud/security-log") if x["action"].startswith("automation.")]
    assert [x["action"] for x in log] == ["automation.delete", "automation.update", "automation.create"] and "secret" not in json.dumps(log)


def test_not_in_the_plan(person, server, app):
    from dataclasses import replace
    ada, plans = person("ada"), app.state.service.plans
    scenario(ada, {"type": "notify", "title": "Stock"})
    free = plans.all["free"]
    plans.all["free"] = replace(free, modules=frozenset({"inventory", "notifications"}))
    m = ada.post("/materials", {"kind": "filament", "name": "PETG", "quantity": 1000, "low_stock_threshold": 200})
    ada.post(f"/materials/{m['id']}/stock", {"delta": -850, "reason": "essai"})
    assert ada.call("GET", "/automations").status_code == 402
    time.sleep(0.5)
    assert ada.get("/notifications")["items"] == []


def test_production_never_calls_its_own_network(settings):
    from printos_cloud.config import CloudSettings
    good = {"env": "production", "database_url": "x", "public_url": "https://print.example", "mailer": "smtp", "smtp_host": "h", "mail_from": "a@b.c"}
    CloudSettings(**good)
    with pytest.raises(ValueError):
        CloudSettings(**good, private_webhooks=True)


def test_old_runs_are_forgotten(person, server, app):
    ada = person("ada")
    a = scenario(ada, {"type": "stock_check"})
    ada.post(f"/automations/{a['id']}/run")
    ada.post(f"/automations/{a['id']}/run")
    _sql(app.state.service, ada.ws, "UPDATE workshop.automation_runs SET ts = ts - 91 * 86400 WHERE id = (SELECT min(id) FROM workshop.automation_runs)")
    old, new = (ada.post(f"/automations/{scenario(ada, {'type': 'report', 'report': 'stock'})['id']}/run")["message"].split()[-1] for _ in range(2))
    assert old != new                          # even within the same second
    _sql(app.state.service, ada.ws, "UPDATE workshop.files SET created_at = now() - interval '91 days' WHERE key = %s", f"reports/{old}")
    app.state.scheduler.slow()
    assert len(ada.get(f"/automations/{a['id']}/runs")) == 1
    assert [ada.call("GET", f"/reports/file/{x}").status_code for x in (old, new)] == [404, 200]
    assert len([k for k in kept(app.state.service.settings, ada.ws) if "/stock-" in k]) == 1


def test_what_leaves_by_the_mail_server(settings, monkeypatch):
    from printos_cloud import mailer
    got = []

    class Smtp:
        def __init__(self, host, port, timeout):
            self.log = [(host, port)]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def starttls(self, context):
            self.log.append("tls")

        def login(self, *a):
            self.log.append("login")

        def send_message(self, m):
            got.append((self.log, m))
    monkeypatch.setattr(mailer.smtplib, "SMTP", Smtp)
    s = settings.model_copy(update={"mailer": "smtp", "smtp_host": "smtp.example", "mail_from": "printos@print.example", "public_url": "https://print.example", "smtp_user": "u"})
    for _ in range(2):
        mailer.Mailer(s).send("ada@example.org", "Rapport é", "Bonjour", [("stock-1.html", b"<p>\xc3\xa9</p>")], "outgoing-7", "https://print.example/api/emails/refuse/1")
    log, m = got[0]
    assert log[1:] == ["tls", "login"] and (m["To"], m["Subject"]) == ("ada@example.org", "Rapport é")
    assert m["Message-ID"] == got[1][1]["Message-ID"] == "<outgoing-7@print.example>" and m["Auto-Submitted"] == "auto-generated"
    assert (m["List-Unsubscribe"], m["List-Unsubscribe-Post"]) == ("<https://print.example/api/emails/refuse/1>", "List-Unsubscribe=One-Click")
    mailer.Mailer(s).send("ada@example.org", "Mot de passe", "Bonjour")                       # what a person asked for: nothing to refuse
    assert got[2][1]["List-Unsubscribe"] is None
    part, = m.iter_attachments()
    assert (part.get_filename(), part.get_content_type(), part.get_content().strip()) == ("stock-1.html", "text/html", "<p>é</p>")


def test_refused_in_one_click(person, server, app, by_hand):
    """From the e-mail alone, as a mailbox does it: no session, no header of ours, a form of its own (RFC 8058)."""
    import uuid
    by_hand.stop()
    ada, bob = person("ada"), person("bob")
    join(ada, bob, "viewer")
    confirmed(app, ada)
    confirmed(app, bob)
    addresses = []
    send = by_hand.mail.send
    by_hand.mail.send = lambda *a: (addresses.append((a[0], a[-1])), send(*a))
    a = scenario(ada, EMAIL)
    for _ in range(2):
        ada.post(f"/automations/{a['id']}/run")
        by_hand.all()
    assert len(addresses) == 4 and len(set(addresses)) == 2                                   # one per person, the same each time
    url = dict(addresses)[bob.email]
    path = url.removeprefix(app.state.service.settings.public_url)
    assert [body for to, _, body in by_hand.mail.sent if to == bob.email][-1].endswith(f"/#/refuse?token={path.rsplit('/', 1)[1]}")
    mailbox = TestClient(app, follow_redirects=False)
    r = mailbox.get(path)
    assert r.status_code == 303 and r.headers["location"] == f"/#/refuse?token={path.rsplit('/', 1)[1]}"
    assert bob.get("/cloud", ada.ws)["emails"] is True                                        # opened by a program that checks links: nothing done
    for _ in range(2):
        r = mailbox.post(path, data={"List-Unsubscribe": "One-Click"}, headers={"Origin": "https://mail.example"})
        assert r.status_code == 200 and r.json() == {"workspace": "Atelier ada"}
    assert bob.get("/cloud", ada.ws)["emails"] is False and ada.get("/cloud")["emails"] is True and bob.get("/cloud")["emails"] is True
    ada.post(f"/automations/{a['id']}/run")
    by_hand.all()
    assert [to for to, _ in addresses[4:]] == [ada.email]
    # it opens nothing else, and another one is not one of ours
    assert mailbox.post(f"/api/emails/refuse/{uuid.uuid4()}").status_code == 404 and mailbox.post("/api/emails/refuse/1").status_code == 422
    assert mailbox.post("/api/emails/refuse/../auth/logout").status_code == 403
    # and each workspace only sees its own
    with app.state.service.db.tx(workspace=bob.ws) as c:
        assert c.execute("SELECT count(*) AS n FROM cloud.mail_links").fetchone()["n"] == 0
    assert bob.call("PUT", "/cloud/emails", ada.ws, json={"receive": True}).status_code == 200 and bob.get("/cloud", ada.ws)["emails"] is True


def test_a_failure_of_ours_is_said_too(person, server, app, by_hand, monkeypatch):
    by_hand.stop()
    ada = person("ada")
    confirmed(app, ada)
    monkeypatch.setattr(by_hand.mail, "send", lambda *a: 1 / 0)
    a = scenario(ada, EMAIL)
    ada.post(f"/automations/{a['id']}/run")
    for _ in range(4):
        by_hand.later(ada.ws)
        assert by_hand.all() == 1
    assert last_run(ada, a)["status"] == "error" and "Erreur interne" in last_run(ada, a)["message"]


def test_slow_servers_do_not_hold_up_the_mail(person, server, app, by_hand, receiver):
    by_hand.stop()
    app.state.service.settings.private_webhooks = True
    ada = person("ada")
    confirmed(app, ada)
    a = scenario(ada, {"type": "webhook", "url": receiver.url()}, EMAIL)
    ada.post(f"/automations/{a['id']}/run")
    s = app.state.service
    with s.db.tx() as c:
        assert c.execute("SELECT id FROM cloud.next_outgoing('webhook', 120)").fetchone()           # still being sent
    assert s.automations.work("email") and not s.automations.work("webhook")
    assert by_hand.mail.sent[-1][0] == "ada@example.org" and last_run(ada, a)["status"] == "pending"
