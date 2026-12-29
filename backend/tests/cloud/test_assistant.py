"""The AI assistant of a workspace: whose key, whose conversation, what it may do and how much.

No AI provider is called: a small server of this file speaks the same protocol (OpenAI Chat Completions), so the
provider's library, the guarded connection and the whole loop are the real ones."""
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
import pytest

from .conftest import APP, OWNER, PASSWORD, kept, url_for
from .test_link import LIVE, R
from .test_prints import opened

KEY = "sk-very-secret-0123456789"


class Model:
    """Answers each request with the next line of `script`: a text, or tool calls [(name, arguments)]."""

    def __init__(self) -> None:
        me = self
        self.script, self.seen, self.hold, self.usage = [], [], None, {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, data, status=200, **headers):
                raw = json.dumps(data).encode()
                self.send_response(status)
                for k, v in ({"Content-Type": "application/json", "Content-Length": str(len(raw))} | headers).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                me.seen.append({"path": self.path, "key": self.headers.get("Authorization")})
                self.reply({"object": "list", "data": [{"id": "small", "object": "model", "created": 0, "owned_by": "x"}]})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                me.seen.append({"path": self.path, "key": self.headers.get("Authorization"), "org": self.headers.get("OpenAI-Organization"), **body})
                if me.hold:
                    me.hold.wait(20)
                if "lentement" in str(body["messages"][-1].get("content")):
                    time.sleep(3)
                step = me.script.pop(0) if me.script else "Fini."
                m = {"role": "assistant", "content": step if isinstance(step, str) else None}
                if not isinstance(step, str):
                    m["tool_calls"] = [{"id": f"c{len(me.seen)}_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                                       for i, (n, a) in enumerate(step)]
                self.reply({"id": "x", "object": "chat.completion", "created": 0, "model": body["model"], "usage": me.usage,
                            "choices": [{"index": 0, "message": m, "finish_reason": "stop" if isinstance(step, str) else "tool_calls"}]})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def offered(self, i=-1):
        return {t["function"]["name"] for t in self.seen[i].get("tools", [])}


@pytest.fixture()
def model():
    m = Model()
    yield m
    if m.hold:
        m.hold.set()
    m.server.shutdown()
    m.server.server_close()


@pytest.fixture()
def rules(app):
    app.state.service.settings.private_webhooks = True          # the model above is on this computer
    return app.state.service.assistant


def provider(url, **more):
    return {"id": "mine", "type": "openai_compatible", "name": "Le mien", "model": "small", "base_url": url, "enabled": True} | more


def setup(who, model, key=KEY, **more):
    r = who.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(model.url)], "max_steps": 5} | more)
    assert r.status_code == 200, r.text
    if key:
        r = who.call("PUT", "/settings/ai/mine/api-key", json={"value": key})
        assert r.status_code == 200 and key not in r.text
    return who


def ready(who, cid, ws=None):
    """The conversation, once the answer is written."""
    until = time.monotonic() + 15
    while (c := who.get(f"/assistant/conversations/{cid}", ws))["working"]:
        assert time.monotonic() < until, "no answer"
        time.sleep(0.02)
    return c


def ask(who, text="Bonjour", cid=None, ws=None, **more):
    cid = cid or who.post("/assistant/conversations", ws=ws)["id"]
    assert who.post(f"/assistant/conversations/{cid}/messages", {"text": text} | more, ws) == {"status": "working"}
    return ready(who, cid, ws)


def join(host, guest, role):
    with host.http.app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET plan = 'business' WHERE organization_id = %s", (host.org,))
    link = host.post("/cloud/invitations", {"email": guest.email, "role": role})["link"]
    assert guest.http.post("/api/invitations/accept", json={"token": link.split("token=")[1]}).status_code == 200


def roles(c):
    return [m["role"] for m in c["messages"]]


# ------------------------------------------------------------------ keys

def test_a_key_is_used_but_never_shown(person, rules, model, database, caplog):
    ada, eve = setup(person("ada"), model), person("eve")
    ask(ada)
    assert model.seen[-1]["key"] == f"Bearer {KEY}"
    s = ada.get("/settings")["ai"]
    assert s["providers"][0]["api_key"] == {"configured": True, "hint": "…6789"}
    texts = [json.dumps(ada.get(p)) for p in ("/settings", "/cloud", "/cloud/export", "/cloud/security-log", "/cloud/assistant/usage")]
    assert not any(KEY in t or "0123456" in t for t in texts) and KEY not in caplog.text
    assert {"ai.settings", "ai.key"} <= {x["action"] for x in ada.get("/cloud/security-log")}
    assert eve.get("/settings")["ai"]["providers"][0]["id"] == "anthropic" and KEY[-4:] not in json.dumps(eve.get("/settings"))
    with psycopg.connect(url_for(database, OWNER)) as c:
        sealed = bytes(c.execute("SELECT value FROM cloud.workspace_secrets").fetchone()[0])
        assert KEY.encode() not in sealed and b"0123456" not in sealed
        # copied into another workspace, it opens nothing
        c.execute("INSERT INTO cloud.workspace_secrets(workspace_id, name, value) VALUES (%s, 'ai:mine:api_key', %s)", (eve.ws, sealed))
    r = eve.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(model.url)]})
    assert r.status_code == 200 and eve.get("/settings")["ai"]["providers"][0]["api_key"] == {"configured": False}
    n = len(model.seen)
    ask(eve)
    assert "Bearer sk" not in str(model.seen[n:])
    assert ada.call("DELETE", "/settings/ai/mine/api-key").status_code == 200
    assert ada.get("/settings")["ai"]["providers"][0]["api_key"] == {"configured": False}


def test_a_key_does_not_follow_to_another_server(person, rules, model):
    ada = setup(person("ada"), model)
    other = provider("http://127.0.0.1:9/v1")
    for change in (other, provider(None, type="openai"), provider(model.url, id="renamed")):
        setup(ada, model)
        r = ada.call("PUT", "/settings/ai", json={"default_provider": change["id"], "providers": [change]})
        assert r.status_code == 200 and r.json()["forgotten"] == ["mine"], r.text
        r = ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(model.url)]})
        assert ada.get("/settings")["ai"]["providers"][0]["api_key"] == {"configured": False}, change
    setup(ada, model)
    r = ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(model.url, name="Autre nom", model="big")]})
    assert r.json()["forgotten"] == [] and ada.get("/settings")["ai"]["providers"][0]["api_key"]["configured"]


def test_printer_codes_are_still_refused(person, rules, app):
    from printos.core import tenancy
    from printos.core.secrets import secrets_store
    ada = person("ada")
    with tenancy.use(app.state.service.tenant(ada.ws, "fr", user_id=ada.me()["user"]["id"])):
        with pytest.raises(ValueError, match="Bridge"):
            secrets_store.set("printer:1:api_key", "x" * 10)
        assert secrets_store.get("printer:1:api_key") is None


def test_changing_the_key_of_the_service(person, rules, model, database, settings, monkeypatch, capsys):
    from printos_cloud import vault
    from printos_cloud.__main__ import main
    ada = setup(person("ada"), model)
    old, new = settings.secret_key, base64.b64encode(b"n" * 32).decode()
    read = lambda keys: vault.Vault(vault.read_keys(keys)).open(ada.ws, "ai:mine:api_key", sealed())  # noqa: E731

    def sealed():
        with psycopg.connect(url_for(database, OWNER)) as c:
            return bytes(c.execute("SELECT value FROM cloud.workspace_secrets").fetchone()[0])
    assert read(old) == read(f"{new}, {old}") == KEY and read(new) is None
    for k, v in {"ENV": "development", "DATABASE_URL": settings.database_url, "OWNER_DATABASE_URL": url_for(database, OWNER), "SECRET_KEY": new}.items():
        monkeypatch.setenv(f"PRINTOS_CLOUD_{k}", v)
    assert main(["rekey"]) == 1 and "unreadable with any key given: 1" in capsys.readouterr().out and read(old) == KEY      # nothing lost
    monkeypatch.setenv("PRINTOS_CLOUD_SECRET_KEY", f"{new},{old}")
    assert main(["rekey"]) == 0 and read(new) == KEY and read(old) is None
    for bad in ("short", "x" * 44, base64.b64encode(b"x" * 16).decode()):
        monkeypatch.setenv("PRINTOS_CLOUD_SECRET_KEY", bad)
        assert main(["rekey"]) == 2 and bad not in capsys.readouterr().err


def test_no_assistant_without_a_key_to_encrypt(settings, server):
    from fastapi.testclient import TestClient
    from printos_cloud.app import create_app

    from .conftest import HEADERS, Person
    app = create_app(settings.model_copy(update={"secret_key": ""}))
    with TestClient(app, headers=HEADERS):
        ada = Person(app, "ada")
        assert "assistant" not in ada.get("/cloud")["modules"] and "ai" not in ada.get("/settings")
        assert ada.call("GET", "/assistant/conversations").status_code == ada.call("POST", "/assistant/conversations", json={}).status_code == 404
        assert ada.call("PUT", "/settings/ai/anthropic/api-key", json={"value": KEY}).status_code == 404
        ada.post("/materials", {"kind": "resin", "name": "Grise", "quantity": 1})


# ------------------------------------------------------------------ which servers

def test_only_public_servers_are_called(person, app, model, monkeypatch):
    from printos_cloud import webhooks
    ada = person("ada")
    put = lambda **p: ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider("https://ai.example.org/v1") | p]})  # noqa: E731
    for bad in (model.url, "http://ai.example.org/v1", "https://127.0.0.1/v1", "https://169.254.169.254/v1", "https://[::1]/v1", "https://10.0.0.8:8443/v1",
                "https://user:pw@ai.example.org/v1", "https://ai.example.org:22/v1", "file:///etc/passwd", "", None):
        r = put(base_url=bad)
        assert r.status_code == 400 and "joignable depuis Internet" in r.text, bad
    assert put().status_code == 200
    # a name is judged by what it gives at the time of the call
    asked = []
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda host, port, **_: asked.append(host) or [(2, 1, 6, "", ("127.0.0.1", model.server.server_port))])
    c = ask(ada)
    assert roles(c) == ["user", "error"] and "joignable depuis Internet" in c["messages"][-1]["content"]["text"]
    assert ada.post("/settings/ai/mine/test")["ok"] is False
    r = ada.call("GET", "/settings/ai/mine/models")
    assert r.status_code == 502 and set(asked) == {"ai.example.org"} and model.seen == []


def test_official_providers_only_at_their_address(person, app, model, monkeypatch):
    """Neither the person nor the environment of the service changes where a key goes."""
    ada, rules = person("ada"), app.state.service.assistant
    monkeypatch.setenv("OPENAI_BASE_URL", model.url)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", model.url)
    for kind, host in (("openai", "api.openai.com"), ("anthropic", "api.anthropic.com")):
        r = ada.call("PUT", "/settings/ai", json={"default_provider": "x", "providers": [provider(model.url, id="x", type=kind)]})
        assert r.status_code == 200 and r.json()["providers"][0]["base_url"] is None
        cfg = ada.get("/settings")["ai"]["providers"][0]
        from printos.assistant.providers import AnthropicProvider, OpenAIProvider
        monkeypatch.setattr("printos.assistant.providers.secrets_store.get", lambda name: KEY)
        monkeypatch.setattr("printos.assistant.providers.rules", lambda: rules)
        made = (AnthropicProvider if kind == "anthropic" else OpenAIProvider)(cfg)._client()
        assert made.base_url.host == host and made.base_url.scheme == "https"


def test_a_server_that_redirects_or_never_ends(rules, monkeypatch):
    """The guard under the provider's library: no redirection, one whole time, one size."""
    import httpx2

    from printos_cloud import outside

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/private")
                self.end_headers()
                return
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(100 << 20))
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"x" * (1 if self.path == "/slow" else 1 << 20))
                    if self.path == "/slow":
                        time.sleep(0.1)
            except OSError:
                gone.append(self.path)
    hits, gone = [], []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        with outside.client(1.0, private=True) as c:
            assert c.get(f"{base}/redirect").status_code == 302 and hits == []
            with monkeypatch.context() as m:              # the first address of the name is closed
                m.setattr(outside.webhooks, "_addresses", lambda host, port, private: ["127.0.0.2", "127.0.0.1"])
                assert c.get(f"{base}/redirect").status_code == 302
                m.setattr(outside.webhooks, "_addresses", lambda host, port, private: ["127.0.0.2", "127.0.0.3"])
                with pytest.raises(httpx2.ConnectError):
                    c.get(f"{base}/redirect")
            t = time.monotonic()
            with pytest.raises(httpx2.TransportError):
                c.get(f"{base}/slow")
            assert 0.8 < time.monotonic() - t < 4
        with outside.client(30.0, private=True) as c, pytest.raises(httpx2.ReadError, match="too long"):
            c.get(f"{base}/big")
        with outside.client(1.0) as c, pytest.raises(httpx2.ConnectError):
            c.get(f"{base}/private")
        assert hits == ["/slow", "/big"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_certificate_is_the_one_of_the_name(monkeypatch, tmp_path):
    """Connected to the checked address, the server must still prove that it is the name that was typed."""
    import datetime
    import ssl

    import httpx2
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from printos_cloud import outside, webhooks
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ai.example.org")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("ai.example.org")]), False)
            .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    (tmp_path / "c.pem").write_bytes(pem + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            hosts.append(self.headers["Host"])
            self.send_response(204)
            self.end_headers()
    hosts, tls = [], ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "c.pem")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.socket = tls.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(webhooks, "_addresses", lambda host, port, private: ["127.0.0.1"])
    try:
        with outside.client(5.0) as c, pytest.raises(httpx2.ConnectError):          # signed by nobody we know
            c.get(f"https://ai.example.org:{srv.server_port}/")
        trusted = ssl.create_default_context(cadata=pem.decode())
        whole = outside.Guarded(5.0)
        whole._pool = httpx2.HTTPTransport(verify=trusted)._pool
        with httpx2.Client(transport=whole) as c:
            assert c.get(f"https://ai.example.org:{srv.server_port}/").status_code == 204 and hosts == [f"ai.example.org:{srv.server_port}"]
            with pytest.raises(httpx2.ConnectError):
                c.get(f"https://other.example.org:{srv.server_port}/")
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ what it may do

def test_an_action_waits_for_confirmation(person, rules, model):
    ada = setup(person("ada"), model)
    m = ada.post("/materials", {"kind": "resin", "name": "Grise", "quantity": 100})
    model.script = [[("list_materials", {}), ("update_material_stock", {"material_id": m["id"], "delta": 500, "reason": "bouteille"})], "Stock à jour."]
    c = ask(ada, "J'ai reçu une bouteille")
    assert roles(c) == ["user", "tool", "confirm"] and [x["name"] for x in c["pending"]["calls"]] == ["update_material_stock"]
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 100
    assert ada.call("POST", f"/assistant/conversations/{c['id']}/messages", json={"text": "?"}).status_code == 400
    cid = c["pending"]["calls"][0]["id"]
    assert ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {cid: True}}) == {"status": "working"}
    c = ready(ada, c["id"])
    assert roles(c)[3:] == ["tool", "assistant"] and c["pending"] is None and ada.get(f"/materials/{m['id']}")["quantity"] == 600
    assert ada.call("POST", f"/assistant/conversations/{c['id']}/decide", json={"decisions": {cid: True}}).status_code == 400
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 600
    results = [x for x in model.seen[-1]["messages"] if x["role"] == "tool"]
    assert len(results) == 2 and "Grise" in results[0]["content"]
    # refused: nothing happens, and the model is told
    model.script = [[("update_material_stock", {"material_id": m["id"], "delta": -600, "reason": "x"})], "D'accord."]
    c = ask(ada, "vide-la", c["id"])
    ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {}})
    ready(ada, c["id"])
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 600 and "declined" in model.seen[-1]["messages"][-1]["content"]


def test_a_command_to_a_machine(person, server, rules, model):
    """Asked for by the model, decided by the person, and in the end by the Bridge."""
    ada = setup(person("ada"), model)
    with opened(ada, server, {"discovery": True, "machine_control": True}, **(LIVE | {"accepts": ["gcode"]})) as w:
        pause = [("printer_command", {"printer_id": w.printer, "command": "pause"})]
        model.script = [pause, "En pause.", pause, "Refusé là-bas."]
        c = ask(ada, "mets en pause")
        assert c["pending"] and w.commands == []
        yes = lambda c: ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {c["pending"]["calls"][0]["id"]: True}})  # noqa: E731
        yes(c)
        ready(ada, c["id"])
        assert [(m["name"], m["args"], m["by"]) for m in w.commands] == [("printer.command", {"printer": R(1), "action": "pause"}, "Ada")]
        w.answer = lambda cmd: {"status": "refused", "message": "Non autorisé dans l'atelier"}
        yes(ask(ada, "encore", c["id"]))
        c = ready(ada, c["id"])
        assert c["messages"][-2]["content"]["error"] and "Non autorisé dans l'atelier" in c["messages"][-2]["content"]["preview"]
        assert "Non autorisé dans l'atelier" in model.seen[-1]["messages"][-1]["content"]
    log = ada.get("/cloud/export")["tables"]["audit_log"]
    assert [x["actor"] for x in log if x["action"] == "assistant.action.approved"] == ["user", "user"]


def test_what_was_refused_stays_private(person, rules, model):
    ada = setup(person("ada"), model)
    model.script = [[("remember", {"content": "secret zibeline", "category": "x"})], "D'accord."]
    c = ask(ada)
    ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {}})
    ready(ada, c["id"])
    log = [x for x in ada.get("/cloud/export")["tables"]["audit_log"] if x["action"] == "assistant.action.declined"]
    assert len(log) == 1 and "remember" in str(log) and "zibeline" not in str(log)


def test_every_tool_has_a_place():
    """A tool added to the engine is not offered here before someone says what it asks for."""
    from printos.assistant.tools import TOOLS
    from printos_cloud import assistant, modules
    from printos_cloud.access import ROLES
    assert set(assistant.TOOLS) | assistant.NOT_HERE == set(TOOLS) and not set(assistant.TOOLS) & assistant.NOT_HERE
    for name, (module, permission) in assistant.TOOLS.items():
        assert module in modules.SERVED and permission in ROLES["admin"], name
        assert not TOOLS[name].sensitive or permission in (assistant.WRITE, assistant.COMMAND), name


def test_tools_of_another_module_are_refused_even_if_asked(person, rules, model, monkeypatch):
    """As for a module of the engine that the service does not have yet."""
    from printos_cloud import assistant
    monkeypatch.setattr(assistant, "NOT_HERE", {"simulation_status", "run_simulation"})
    monkeypatch.setattr(assistant, "TOOLS", {k: v for k, v in assistant.TOOLS.items() if k not in assistant.NOT_HERE})
    ada = setup(person("ada"), model)
    model.script = [[("simulation_status", {"model_id": 1}), ("run_simulation", {"model_id": 1})]]
    c = ask(ada)
    from printos_cloud.assistant import NOT_HERE, TOOLS
    assert model.offered(0) == set(TOOLS)
    # a sensitive tool shows its card, but does nothing once accepted
    if c["pending"]:
        ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {x["id"]: True for x in c["pending"]["calls"]}})
        c = ready(ada, c["id"])
    done = [m["content"] for m in c["messages"] if m["role"] == "tool"]
    assert len(done) == 2 and all(d["error"] and "Outil inconnu" in d["preview"] for d in done)
    system = model.seen[0]["messages"][0]["content"]
    assert "PRINT OS Cloud" in system and all(n in system.split("Outils absents ici")[1].split("Ne les appelle pas")[0] for n in NOT_HERE)


def test_a_role_changed_meanwhile_counts(person, rules, model):
    ada, vic = setup(person("ada"), model), person("vic", workspace=None)
    join(ada, vic, "operator")
    m = ada.post("/materials", {"kind": "resin", "name": "Grise", "quantity": 100})
    model.script = [[("update_material_stock", {"material_id": m["id"], "delta": 5, "reason": "x"})]]
    c = ask(vic, ws=ada.ws)
    assert c["pending"]
    me, call = vic.me()["user"]["id"], c["pending"]["calls"][0]["id"]
    assert ada.call("PATCH", f"/cloud/members/{me}", json={"role": "viewer"}).status_code == 200
    r = vic.call("POST", f"/assistant/conversations/{c['id']}/decide", ada.ws, json={"decisions": {call: True}})
    assert r.status_code == 403
    # accepted just before the change: the tool itself looks again
    from printos.assistant import agent, tools
    from printos.core import tenancy
    with tenancy.use(ada.http.app.state.service.tenant(ada.ws, "fr", user_id=me)):
        assert tools.execute("update_material_stock", {"material_id": m["id"], "delta": 5, "reason": "x"})[1] is True
        assert tools.tool_specs(rules.tools()) == []
        with pytest.raises(agent.ProviderError):
            rules.before_request()
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 100


def test_a_tool_asks_for_what_its_page_asks(person, rules, model, app, plan, monkeypatch):
    from dataclasses import replace

    from printos_cloud import access, assistant
    ada = setup(person("ada"), model)
    plans = app.state.service.plans
    from printos_cloud.modules import SERVED
    plans.all["noqueue"] = replace(plans.default, key="noqueue", modules=frozenset(SERVED) - {"queue"})
    plan(ada.org, "noqueue")
    monkeypatch.setitem(access.ROLES, "admin", access.ROLES["admin"] - {assistant.COMMAND})
    ask(ada)
    assert set(assistant.TOOLS) - model.offered() == {"list_queue", "add_to_queue", "update_queue_item", "reorder_queue", "remove_from_queue", "add_slice_to_queue", "printer_command"}


def test_who_may_use_it(person, rules, model):
    ada, vic, vue = setup(person("ada"), model), person("vic", workspace=None), person("vue", workspace=None)
    join(ada, vic, "operator")
    join(ada, vue, "viewer")
    assert "ai" not in vue.get("/settings", ada.ws)
    for method, path in (("GET", "/assistant/conversations"), ("POST", "/assistant/conversations"), ("GET", "/memory"), ("GET", "/assistant/skills"), ("POST", "/memory")):
        assert vue.call(method, path, ada.ws, json={}).status_code == 403, path
    # an operator uses it without seeing where it goes nor which key
    s = vic.get("/settings", ada.ws)["ai"]
    assert s["providers"] == [{"id": "mine", "type": "openai_compatible", "name": "Le mien", "model": "small", "enabled": True, "api_key": {"configured": True}}]
    for method, path, body in (("PUT", "/settings/ai", {"default_provider": "mine", "providers": [provider(model.url)]}), ("PUT", "/settings/ai/mine/api-key", {"value": KEY}),
                               ("DELETE", "/settings/ai/mine/api-key", None), ("GET", "/settings/ai/mine/models", None), ("POST", "/settings/ai/mine/test", None),
                               ("GET", "/cloud/assistant/usage", None)):
        assert vic.call(method, path, ada.ws, json=body).status_code == 403, path
    assert roles(ask(vic, ws=ada.ws)) == ["user", "assistant"]
    assert ada.get("/settings/ai/mine/models") == ["small"] and ada.post("/settings/ai/mine/test")["ok"] is True


def test_dates_are_those_of_the_workshop(person, rules, model):
    ada = setup(person("ada"), model)
    ada.call("PATCH", "/cloud", json={"timezone": "Pacific/Kiritimati"})            # UTC+14: another day than here
    p = ada.post("/printers", {"name": "Saturn", "kind": "resin"})
    q = ada.post("/queue", {"name": "Buste", "printer_id": p["id"], "duration_estimate_s": 3600})
    ada.call("PUT", "/planner/settings", json=ada.get("/planner/settings") | {"presence": {str(d): [{"start": "00:00", "end": "24:00"}] for d in range(7)}})
    import datetime
    from zoneinfo import ZoneInfo
    at = (datetime.datetime.now(ZoneInfo("Pacific/Kiritimati")) + datetime.timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
    model.script = [[("place_print", {"item_id": q["id"], "printer_id": p["id"], "start": at.strftime("%Y-%m-%dT%H:%M")})], "Placé."]
    c = ask(ada, "demain 9 h 30")
    assert at.strftime("%d/%m/%Y") in (datetime.datetime.now(ZoneInfo("Pacific/Kiritimati")) + datetime.timedelta(days=1)).strftime("%d/%m/%Y")
    assert datetime.datetime.now(ZoneInfo("Pacific/Kiritimati")).strftime("Date et heure locales : %d/%m/%Y") in model.seen[0]["messages"][0]["content"]
    ada.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {c["pending"]["calls"][0]["id"]: True}})
    c = ready(ada, c["id"])
    assert not c["messages"][-2]["content"]["error"], c["messages"][-2]
    assert [x["start_at"] for x in ada.get("/planner/plan")["pins"]] == [at.timestamp()]


# ------------------------------------------------------------------ private to one person

def test_a_conversation_is_private(person, rules, model, database, app):
    from printos.core import tenancy
    from printos.core.events import bus
    ada, vic = setup(person("ada"), model), person("vic", workspace=None)
    join(ada, vic, "admin")
    heard = []

    class Screen:
        def put_nowait(self, m):
            heard.append(m)
    with tenancy.use(app.state.service.tenant(ada.ws, "fr")):
        bus.open_stream(Screen())
    model.script = ["Le prototype zibeline est secret."]
    cid = ada.post("/assistant/conversations")["id"]
    r = ada.call("POST", f"/assistant/attachments?conversation_id={cid}", files={"file": ("zibeline.txt", b"plan zibeline", "text/plain")})
    assert r.status_code == 201, r.text
    att = r.json()
    c = ask(ada, "Parle-moi de zibeline", cid, attachment_ids=[att["id"]])
    assert "plan zibeline" in json.dumps(model.seen[0], ensure_ascii=False) and roles(c) == ["user", "assistant"]
    bus.drain()
    assert {"type": "assistant", "conversation_id": cid} in heard and "zibeline" not in json.dumps(heard)
    assert [x["title"] for x in ada.get("/assistant/conversations")] == ["Parle-moi de zibeline"]
    assert any(x["kind"] == "conversation" for x in ada.get("/search?q=zibeline"))
    # another administrator of the same workspace
    ws = ada.ws
    assert vic.get("/assistant/conversations", ws) == [] and vic.get("/search?q=zibeline", ws) == []
    for method, path, body in (("GET", "", None), ("PATCH", "", {"title": "x"}), ("DELETE", "", None), ("POST", "/messages", {"text": "x"}), ("POST", "/decide", {"decisions": {}})):
        assert vic.call(method, f"/assistant/conversations/{cid}{path}", ws, json=body).status_code == 404, (method, path)
    assert vic.call("GET", f"/assistant/attachments/{att['id']}", ws).status_code == 404
    assert vic.call("POST", f"/assistant/attachments?conversation_id={cid}", ws, files={"file": ("x.txt", b"x")}).status_code == 404
    mine = vic.post("/assistant/conversations", ws=ws)["id"]
    assert vic.call("POST", f"/assistant/conversations/{mine}/messages", ws, json={"text": "x", "attachment_ids": [att["id"]]}).status_code == 404
    for x in ("/cloud/export", "/cloud/assistant/usage", "/notifications", "/dashboard"):
        assert "zibeline" not in json.dumps(vic.get(x, ws)), x
    assert b"zibeline" not in vic.call("GET", "/cloud/export/files", ws).content
    assert "zibeline" in json.dumps(ada.get("/cloud/export")) and b"plan zibeline" in ada.call("GET", "/cloud/export/files").content
    assert "zibeline" in ada.http.get("/api/me/export").text and "zibeline" not in vic.http.get("/api/me/export").text
    assert ada.call("GET", f"/assistant/attachments/{att['id']}").content == b"plan zibeline"
    # the database alone
    with psycopg.connect(url_for(database, APP), autocommit=True) as c:
        c.execute("SELECT set_config('app.workspace_id', %s, false), set_config('app.user_id', %s, false)", (ws, vic.me()["user"]["id"]))
        c.execute("SET search_path = workshop, public")
        assert [c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("conversations", "messages", "attachments")] == [1, 0, 0]
        assert c.execute("SELECT count(*) FROM search_index WHERE ref_id = %s AND kind = 'conversation'", (cid,)).fetchone()[0] == 0
        assert c.execute("UPDATE conversations SET title = 'x' WHERE id = %s", (cid,)).rowcount == 0
        for sql in ("INSERT INTO messages(conversation_id, role, content, created_at) VALUES (%s, 'user', '{}', 0)",
                    "INSERT INTO search_index(kind, ref_id, title, body) VALUES ('conversation', %s, 'x', 'x')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql, (cid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO conversations(owner_id, title, created_at, updated_at) VALUES (%s, 'x', 0, 0)", (ada.me()["user"]["id"],))


def test_what_is_deleted_with_it(person, rules, model, app):
    ada, vic = setup(person("ada"), model), person("vic", workspace=None)
    join(ada, vic, "operator")
    count = lambda: len([k for k in kept(app.state.service.settings, ada.ws) if k.startswith("attachments/")])  # noqa: E731
    used = lambda: ada.get("/cloud")["usage"]["storage_mb"]  # noqa: E731

    def talk(who):
        cid = who.post("/assistant/conversations", ws=ada.ws)["id"]
        r = who.call("POST", f"/assistant/attachments?conversation_id={cid}", ada.ws, files={"file": ("photo.png", b"\x89PNG" + b"x" * (1 << 20), "image/png")})
        assert r.status_code == 201, r.text
        ask(who, "regarde", cid, ada.ws, attachment_ids=[r.json()["id"]])
        return cid
    start = used()
    cid = talk(ada)
    assert count() == 1 and 2.3 < used() - start < 2.5          # the file, and its copy in what is sent again to the model
    assert ada.call("DELETE", f"/assistant/conversations/{cid}").status_code == 200
    assert (count(), used() - start) == (0, 0) and ada.get("/search?q=regarde") == []
    # someone who leaves this workspace, and stays in another one of the same organisation
    second = ada.http.post("/api/workspaces", json={"organization_id": ada.org, "name": "Deux", "timezone": "Europe/Paris"}).json()["id"]
    link = ada.post("/cloud/invitations", {"email": vic.email, "role": "operator"}, second)["link"]
    assert vic.http.post("/api/invitations/accept", json={"token": link.split("token=")[1]}).status_code == 200
    vic.post("/assistant/conversations", ws=second)
    talk(vic)
    assert count() == 1 and used() > start
    assert ada.call("DELETE", f"/cloud/members/{vic.me()['user']['id']}").status_code == 200
    app.state.service.files.clean()
    assert (count(), used() - start) == (0, 0)
    assert len(vic.get("/assistant/conversations", second)) == 1
    # an account that is deleted
    join(ada, vic, "operator")
    talk(vic)
    assert vic.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    app.state.service.files.clean()
    assert (count(), used() - start) == (0, 0)
    assert ada.get("/cloud/assistant/usage")["messages"] == 3          # what was asked still counts


def test_attachments_have_limits(person, rules, model):
    from printos_cloud.modules import MAX_ATTACHMENT
    ada = setup(person("ada"), model)
    cid = ada.post("/assistant/conversations")["id"]
    to = f"/assistant/attachments?conversation_id={cid}"
    assert ada.call("POST", to, files={"file": ("a.bin", b"x" * (MAX_ATTACHMENT + 1))}).status_code == 400
    assert ada.call("POST", to, files={"file": ("a.bin", b"x" * (MAX_ATTACHMENT + (1 << 20)))}).status_code == 413
    assert ada.call("POST", "/assistant/attachments", files={"file": ("a.txt", b"x")}).status_code == 400            # of no conversation
    r = ada.call("POST", to, files={"file": ("../../x.html", b"<script>alert(1)</script>", "text/html")})
    assert r.status_code == 201 and r.json()["file_name"] == "x.html"
    r = ada.call("GET", f"/assistant/attachments/{r.json()['id']}")
    assert r.headers["content-disposition"].startswith("attachment") and "sandbox" in r.headers["content-security-policy"]
    rules.MAX_HISTORY = 3000
    assert ada.call("POST", f"/assistant/conversations/{cid}/messages", json={"text": "x" * 4000}).status_code == 400
    assert ada.get(f"/assistant/conversations/{cid}")["messages"] == [] and ada.get("/cloud/assistant/usage")["messages"] == 0


# ------------------------------------------------------------------ how much

def test_the_plan_limits_messages(person, rules, model, app, plan):
    from dataclasses import replace
    ada, eve = setup(person("ada"), model), person("eve")
    plans = app.state.service.plans
    plans.all["tiny"] = replace(plans.default, key="tiny", limits=plans.default.limits | {"assistant_messages": 2})
    plan(ada.org, "tiny")
    c = ask(ada)
    ask(ada, "encore", c["id"])
    r = ada.call("POST", f"/assistant/conversations/{c['id']}/messages", json={"text": "trois"})
    assert r.status_code == 402 and "2 messages" in r.text
    after = ada.get(f"/assistant/conversations/{c['id']}")
    assert len(after["messages"]) == 4 and not after["working"]
    assert ada.get("/cloud")["usage"]["assistant_messages"] == 2 and eve.get("/cloud")["usage"]["assistant_messages"] == 0
    with app.state.service.db.tx(workspace=ada.ws) as t:             # another month
        t.execute("UPDATE cloud.assistant_usage SET month = month - interval '1 month'")
    assert roles(ask(ada, "trois", c["id"]))[-1] == "assistant"


def test_a_ceiling_of_tokens(person, rules, model):
    ada = setup(person("ada"), model, monthly_tokens=1000)
    model.usage = {"prompt_tokens": 400, "completion_tokens": 100, "total_tokens": 500}
    model.script = [[("list_printers", {})], [("list_printers", {})], "jamais"]
    c = ask(ada)
    # reached between two steps: the answer stops there, and says why
    assert roles(c) == ["user", "tool", "tool", "error"] and "plafond" in c["messages"][-1]["content"]["text"] and len(model.seen) == 2
    u = ada.get("/cloud/assistant/usage")
    assert (u["tokens_in"], u["tokens_out"], u["messages"]) == (800, 200, 1) and u["people"][0]["name"] == "Ada"
    assert ada.call("POST", f"/assistant/conversations/{c['id']}/messages", json={"text": "x"}).status_code == 400
    setup(ada, model, None, monthly_tokens=5000)
    assert ada.get("/settings")["ai"]["monthly_tokens"] == 5000
    c = ask(ada, "suite", c["id"])
    assert c["messages"][-1]["role"] == "assistant"
    sent = model.seen[-1]["messages"]                 # what was done before the ceiling is not forgotten
    assert sum(x["role"] == "tool" for x in sent) == 2 and sent[-1]["content"] == "suite"
    for bad in (0, -5, 10**15):
        assert ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(model.url)], "monthly_tokens": bad}).status_code == 422


def test_full_storage_stops_it(person, rules, model, app, plan):
    from dataclasses import replace
    ada = setup(person("ada"), model)
    plans = app.state.service.plans
    plans.all["tiny"] = replace(plans.default, key="tiny", limits=plans.default.limits | {"storage_mb": 0})
    c = ask(ada)                                       # its history now weighs something
    plan(ada.org, "tiny")
    assert ada.call("POST", f"/assistant/conversations/{c['id']}/messages", json={"text": "x"}).status_code == 402


def test_one_answer_at_a_time(person, rules, model):
    ada, eve = setup(person("ada"), model), setup(person("eve"), model)
    model.hold = threading.Event()
    ids = [ada.post("/assistant/conversations")["id"] for _ in range(4)]
    say = lambda cid: ada.call("POST", f"/assistant/conversations/{cid}/messages", json={"text": "x"})  # noqa: E731
    assert say(ids[0]).json() == {"status": "working"}
    r = say(ids[0])
    assert r.status_code == 400 and "déjà en cours" in r.text
    assert ada.call("DELETE", f"/assistant/conversations/{ids[0]}").status_code == 400
    assert ada.get(f"/assistant/conversations/{ids[0]}")["working"] and [x["working"] for x in ada.get("/assistant/conversations")].count(True) == 1
    assert [say(i).status_code for i in ids[1:]] == [200, 200, 400]          # three for a workspace
    other = eve.post("/assistant/conversations")["id"]
    assert eve.post(f"/assistant/conversations/{other}/messages", {"text": "x"}) == {"status": "working"}
    # what goes on in a conversation of somebody else is not told, not even that it exists
    for method, path, body in (("POST", "/messages", {"text": "x"}), ("POST", "/decide", {"decisions": {}}), ("DELETE", "", None)):
        assert eve.call(method, f"/assistant/conversations/{ids[0]}{path}", json=body).status_code == 404
    model.hold.set()
    for i in ids[:3]:
        assert roles(ready(ada, i)) == ["user", "assistant"]
    assert ada.get(f"/assistant/conversations/{ids[3]}")["messages"] == [] and roles(ready(eve, other)) == ["user", "assistant"]
    assert say(ids[3]).status_code == 200 and rules.answers._now.keys() <= {ada.ws}
    ready(ada, ids[3])
    assert rules.answers._now == {}


def test_an_answer_that_fails(person, rules, model, app, monkeypatch, caplog):
    ada = setup(person("ada"), model)
    from printos.assistant import agent
    real = agent._loop
    monkeypatch.setattr(agent, "_loop", lambda *a: 1 / 0)
    c = ask(ada)
    assert c["messages"][-1]["role"] == "error" and "Erreur interne" in c["messages"][-1]["content"]["text"] and "division" not in json.dumps(c)
    monkeypatch.setattr(agent, "_loop", real)
    # the service stops while a model thinks: it does not go on, and the conversation can
    model.hold, model.script = threading.Event(), [[("list_printers", {})], "jamais"]
    n = len(model.seen)
    ada.post(f"/assistant/conversations/{c['id']}/messages", {"text": "encore"})
    until = time.monotonic() + 10
    while len(model.seen) == n and time.monotonic() < until:
        time.sleep(0.02)
    threading.Timer(0.3, model.hold.set).start()
    rules.stop(5)
    rules.closing = False
    c = ready(ada, c["id"])
    assert roles(c)[-2:] == ["tool", "error"] and "redémarre" in c["messages"][-1]["content"]["text"]
    assert roles(ask(ada, "alors ?", c["id"]))[-1] == "assistant"


def test_memory_is_shared_by_the_workspace(person, rules, model):
    ada, vic, eve = setup(person("ada"), model), person("vic", workspace=None), person("eve")
    join(ada, vic, "operator")
    model.script = [[("remember", {"content": "La Saturn aime 2,8 s", "category": "réglage"})], "Noté."]
    c = ask(vic, ws=ada.ws)
    vic.post(f"/assistant/conversations/{c['id']}/decide", {"decisions": {c["pending"]["calls"][0]["id"]: True}}, ada.ws)
    ready(vic, c["id"], ada.ws)
    assert [m["content"] for m in ada.get("/memory")] == ["La Saturn aime 2,8 s"] and eve.get("/memory") == []
    ask(ada, "?")
    assert "La Saturn aime 2,8 s" in model.seen[-1]["messages"][0]["content"]
    m = ada.get("/memory")[0]
    assert eve.call("PATCH", f"/memory/{m['id']}", json={"content": "x"}).status_code == 404 and eve.call("DELETE", f"/memory/{m['id']}").status_code in (200, 404)
    assert ada.get("/memory")[0]["content"] == "La Saturn aime 2,8 s"
