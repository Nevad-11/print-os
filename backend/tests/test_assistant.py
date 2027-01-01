"""Assistant: tool loop + confirmation, and the real Anthropic SDK request against a local fake server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from printos.assistant.providers import ToolCall, Turn


class FakeProvider:
    """Scripted provider: asks for a read tool + a sensitive tool, then answers."""
    id = "fake"
    key = "fake:fake:model"

    def __init__(self, material_id):
        self.material_id = material_id
        self.calls = 0
        self.seen_results = []

    def user_message(self, text, atts):
        return {"role": "user", "content": text}

    def text_message(self, role, text):
        return {"role": role, "content": text}

    def tool_results(self, results):
        self.seen_results.append(results)
        return [{"role": "tool", "content": json.dumps([r[0] for r in results])}]

    def complete(self, stable, dynamic, messages, tools):
        self.calls += 1
        assert "PRINT OS" in stable and "Contexte de l'atelier" in dynamic
        if self.calls == 1:
            return Turn({"role": "assistant", "content": "x"}, "Je vérifie le stock.", [
                ToolCall("c1", "list_materials", {"kind": "resin"}),
                ToolCall("c2", "update_material_stock", {"material_id": self.material_id, "delta": 500,
                                                         "reason": "Nouvelle bouteille"}),
            ], "tool_use", "fake-model")
        return Turn({"role": "assistant", "content": "ok"}, "Stock mis à jour.", [], "end_turn", "fake-model")


def test_sensitive_action_requires_confirmation(client, monkeypatch):
    from printos.assistant import agent
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 100}).json()
    fake = FakeProvider(m["id"])
    monkeypatch.setattr(agent, "get_provider", lambda *_a, **_k: fake)
    conv = client.post("/api/assistant/conversations").json()
    r = client.post(f"/api/assistant/conversations/{conv['id']}/messages",
                    json={"text": "J'ai reçu une bouteille de résine grise"}).json()
    assert r["status"] == "pending" and r["calls"][0]["name"] == "update_material_stock"
    assert "Ajouter 500" in r["calls"][0]["summary"]
    # nothing changed yet
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == 100
    # cannot send while pending
    assert client.post(f"/api/assistant/conversations/{conv['id']}/messages", json={"text": "?"}).status_code == 400
    r2 = client.post(f"/api/assistant/conversations/{conv['id']}/decide", json={"decisions": {"c2": True}}).json()
    assert r2["status"] == "done"
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == 600
    # both results (read + approved) were returned together in one batch
    assert [r[0] for r in fake.seen_results[-1]] == ["c1", "c2"]
    msgs = client.get(f"/api/assistant/conversations/{conv['id']}").json()["messages"]
    assert [x["role"] for x in msgs] == ["user", "assistant", "tool", "confirm", "tool", "assistant"]
    audit = client.get("/api/audit").json()
    assert any(a["action"] == "assistant.action.approved" for a in audit)


def test_declined_action_is_not_executed(client, monkeypatch):
    from printos.assistant import agent
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 100}).json()
    fake = FakeProvider(m["id"])
    monkeypatch.setattr(agent, "get_provider", lambda *_a, **_k: fake)
    conv = client.post("/api/assistant/conversations").json()
    client.post(f"/api/assistant/conversations/{conv['id']}/messages", json={"text": "stock"})
    client.post(f"/api/assistant/conversations/{conv['id']}/decide", json={"decisions": {"c2": False}})
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == 100
    assert fake.seen_results[-1][1][1]["declined"] is True


def test_an_action_is_never_done_twice(client, monkeypatch):
    """Everything stops while an accepted action runs: it is not offered again, and the model learns that nobody knows."""
    from printos.assistant import agent
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 100}).json()
    fake = FakeProvider(m["id"])
    monkeypatch.setattr(agent, "get_provider", lambda *_a, **_k: fake)
    cid = client.post("/api/assistant/conversations").json()["id"]
    client.post(f"/api/assistant/conversations/{cid}/messages", json={"text": "stock"})
    real = agent.execute

    def stop(name, args):
        real(name, args)
        raise KeyboardInterrupt
    monkeypatch.setattr(agent, "execute", stop)
    with pytest.raises(KeyboardInterrupt):
        agent.decide(cid, {"c2": True})
    monkeypatch.setattr(agent, "execute", real)
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == 600
    conv = client.get(f"/api/assistant/conversations/{cid}").json()
    assert conv["pending"]["calls"] == [] and not conv["working"]
    assert client.post(f"/api/assistant/conversations/{cid}/decide", json={"decisions": {"c2": True}}).json()["status"] == "done"
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == 600
    assert [r[0] for r in fake.seen_results[-1]] == ["c1", "c2"] and "inconnu" in fake.seen_results[-1][1][1]["error"]


def test_one_answer_at_a_time(client, monkeypatch):
    from printos.assistant import agent
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 100}).json()
    fake, busy, go = FakeProvider(m["id"]), threading.Event(), threading.Event()
    real = fake.complete

    def slow(*a):
        busy.set()
        assert go.wait(10)
        return real(*a)
    fake.complete = slow
    monkeypatch.setattr(agent, "get_provider", lambda *_a, **_k: fake)
    cid, other = (client.post("/api/assistant/conversations").json()["id"] for _ in range(2))
    url = f"/api/assistant/conversations/{cid}"
    t = threading.Thread(target=lambda: client.post(f"{url}/messages", json={"text": "stock"}))
    t.start()
    assert busy.wait(10)
    assert client.get(url).json()["working"] and [x["working"] for x in client.get("/api/assistant/conversations").json() if x["id"] == other] == [False]
    r = client.post(f"{url}/messages", json={"text": "stock"})
    assert r.status_code == 400 and "déjà en cours" in r.text and client.delete(url).status_code == 400
    go.set()
    t.join(10)
    assert fake.calls == 1 and client.get(url).json()["working"] is False
    # a double click on the confirmation: one of them only
    codes = []
    clicks = [threading.Thread(target=lambda: codes.append(client.post(f"{url}/decide", json={"decisions": {"c2": True}}).status_code)) for _ in range(4)]
    [c.start() for c in clicks]
    [c.join(20) for c in clicks]
    assert sorted(codes) == [200, 400, 400, 400] and client.get(f"/api/materials/{m['id']}").json()["quantity"] == 600


def test_an_answer_that_ends_while_it_is_read(client, monkeypatch):
    """Its last action must not be missed: either it is still going on, or what it waits for is there."""
    from contextlib import contextmanager

    from printos.assistant import agent
    from printos.assistant.rules import Place
    conv = client.post("/api/assistant/conversations", json={}).json()["id"]
    place, connect = Place(conv), agent.connect

    class Ends:
        def __init__(self, c): self.c = c

        def execute(self, *a):
            rows = self.c.execute(*a)
            place.leave()
            return rows

    @contextmanager
    def reading(*a, **k):
        with connect(*a, **k) as c:
            yield Ends(c)
    monkeypatch.setattr(agent, "connect", reading)
    assert agent.conversation(conv)["working"] is True
    place = Place(conv)
    assert [x["working"] for x in agent.conversations() if x["id"] == conv] == [True]
    assert agent.conversation(conv)["working"] is False


def test_a_conversation_goes_with_its_files(client, data_dir, monkeypatch):
    from printos.assistant import agent
    fake = FakeProvider(1)
    fake.complete = lambda *a: Turn({"role": "assistant", "content": ""}, "", [], "end_turn", "fake-model")
    monkeypatch.setattr(agent, "get_provider", lambda *_a, **_k: fake)
    kept, gone = (client.post("/api/assistant/conversations").json()["id"] for _ in range(2))
    up = lambda q, data=b"texte": client.post(f"/api/assistant/attachments{q}", files={"file": ("note.txt", data, "text/plain")})  # noqa: E731
    here = lambda: sorted(p.read_bytes() for p in (data_dir / "attachments").rglob("*") if p.is_file())  # noqa: E731
    ids = [up(f"?conversation_id={gone}").json()["id"], up(f"?conversation_id={kept}", b"autre").json()["id"]]
    assert up("?conversation_id=99999").status_code == 404 and here() == [b"autre", b"texte"]
    assert client.get(f"/api/assistant/attachments/{ids[0]}").content == b"texte"
    # a model that says nothing: said
    assert client.post(f"/api/assistant/conversations/{gone}/messages", json={"text": "?", "attachment_ids": [ids[0]]}).json() == {"status": "done"}
    assert client.get(f"/api/assistant/conversations/{gone}").json()["messages"][-1]["content"]["text"] == "Le modèle n'a rien répondu."
    assert client.delete(f"/api/assistant/conversations/{gone}").status_code == 200
    assert here() == [b"autre"] and client.get(f"/api/assistant/attachments/{ids[0]}").status_code == 404
    assert client.get(f"/api/assistant/attachments/{ids[1]}").content == b"autre"


def test_skill_selection():
    from printos.assistant.skills import select
    names = [s.name for s in select("Mes impressions résine se décollent du plateau, exposition ?")]
    assert names[0] == "resine"
    assert "vision" in [s.name for s in select("regarde", has_image=True)]
    assert "finances" in [s.name for s in select("combien coûte cette pièce en PLA ?")]


class _FakeAnthropic(BaseHTTPRequestHandler):
    requests: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        _FakeAnthropic.requests.append({"path": self.path, "body": body,
                                        "headers": {k.lower(): v for k, v in self.headers.items()}})
        if len(_FakeAnthropic.requests) == 1:
            content = [{"type": "thinking", "thinking": "", "signature": "sig123"},
                       {"type": "text", "text": "Je regarde."},
                       {"type": "tool_use", "id": "toolu_1", "name": "list_printers", "input": {}}]
            stop = "tool_use"
        else:
            content = [{"type": "text", "text": "Aucune imprimante enregistrée."}]
            stop = "end_turn"
        resp = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": content,
                "stop_reason": stop, "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0}}
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def fake_anthropic():
    _FakeAnthropic.requests = []
    srv = HTTPServer(("127.0.0.1", 0), _FakeAnthropic)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_anthropic_provider_wire_format(client, fake_anthropic):
    from printos.core.db import set_setting
    from printos.core.secrets import secrets_store
    set_setting("ai", {"default_provider": "anthropic", "providers": [
        {"id": "anthropic", "type": "anthropic", "name": "Claude", "model": "claude-opus-5-5", "effort": "medium",
         "base_url": fake_anthropic, "enabled": True}]})
    secrets_store.set("ai:anthropic:api_key", "sk-ant-test")
    conv = client.post("/api/assistant/conversations").json()
    r = client.post(f"/api/assistant/conversations/{conv['id']}/messages", json={"text": "Quelles imprimantes ?"})
    assert r.json() == {"status": "done"}, r.text
    first, second = _FakeAnthropic.requests
    b = first["body"]
    assert b["model"] == "claude-opus-5-5"
    assert b["thinking"] == {"type": "adaptive"} and b["output_config"] == {"effort": "medium"}
    assert b["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in first["headers"].get("anthropic-beta", "")
    h = first["headers"]
    assert h.get("x-api-key") == "sk-ant-test" or h.get("authorization") == "Bearer sk-ant-test"
    assert b["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert any(t["name"] == "update_material_stock" for t in b["tools"])
    # thinking block passed back unchanged, tool result in the next user turn
    msgs = second["body"]["messages"]
    assert msgs[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig123"}
    assert msgs[2]["content"][0]["type"] == "tool_result" and msgs[2]["content"][0]["tool_use_id"] == "toolu_1"
    out = client.get(f"/api/assistant/conversations/{conv['id']}").json()["messages"]
    assert out[-1]["content"]["text"] == "Aucune imprimante enregistrée."


def test_tool_arguments_are_checked_against_the_schema(client):
    """Wrong types never reach the database; "5" for 5 and null for an optional argument are accepted."""
    from printos.assistant.tools import execute
    from printos.modules import registry
    mat = client.post("/api/materials", json={"kind": "filament", "name": "PLA", "quantity": 500}).json()
    r, err = execute("create_print_record", {"name": "x", "status": "success", "material_id": mat["id"],
                                             "material_used": "../../etc/passwd"})
    assert err and "material_used" in r["error"]
    r, err = execute("create_print_record", {"name": "x", "status": "success", "material_id": mat["id"],
                                             "material_used": [1]})
    assert err and registry.prints.list() == []
    r, err = execute("update_material", {"material_id": mat["id"], "fields": {"price": {"a": 1}}})
    assert err and registry.materials.get(mat["id"])["price"] is None
    r, err = execute("create_print_record", {"name": "x", "status": "success", "material_id": str(mat["id"]),
                                             "material_used": "12.5", "printer_id": None})
    assert not err and r["material_used"] == 12.5
    assert registry.materials.get(mat["id"])["quantity"] == 487.5        # stock deducted once, as a number
    r, err = execute("get_statistics", {"days": None})
    assert not err and r["days"] == 30
    r, err = execute("list_materials", {"kind": "metal"})
    assert err and "resin" in r["error"]


def test_skills_catalogue_is_complete_and_consistent():
    import re as _re
    from printos.assistant.skills import load_all
    from printos.assistant.tools import TOOLS
    sk = load_all()
    expected = {"diagnostic", "fdm", "finances", "geometrie", "materiaux", "resine", "tranchage", "vision",
                "simulation", "entretien", "planification", "postprocess", "machines", "conception"}
    assert expected <= set(sk)
    for s in sk.values():
        if s.source != "builtin":
            continue
        assert s.description and len(s.keywords) >= 15, s.name
        assert all(r in sk for r in s.related), s.name
        # every `identifier` must be a real tool, a tool argument or a known slicer setting (nothing invented)
        known = set(TOOLS) | {"filament_max_volumetric_speed", "xy_hole_compensation", "trusted_clients"}
        def walk(schema):
            for k, v in (schema.get("properties") or {}).items():
                known.add(k)
                walk(v if isinstance(v, dict) else {})
                walk(v.get("items") or {} if isinstance(v, dict) else {})
            for e in schema.get("enum") or []:
                known.add(str(e))
        for t in TOOLS.values():
            walk(t.schema)
        for name in _re.findall(r"`([a-z]+_[a-z_0-9]+)`", s.body):
            assert name in known, f"{s.name}: {name}"
        assert "load_skill" in TOOLS


def test_skill_selection_scenarios():
    from printos.assistant.skills import select
    names = lambda *a, **k: [s.name for s in select(*a, **k)]  # noqa: E731
    assert names("Ma pièce PETG fait du stringing et les coins se décollent")[0] == "fdm"
    assert "tranchage" in names("Comment réduire le temps d'impression dans OrcaSlicer ?")
    assert "simulation" in names("Est-ce que ce support mural tiendra une charge de 5 kg ?")
    assert "entretien" in names("Quand dois-je changer le FEP ? quel entretien est en retard")
    assert "planification" in names("Que dois-je lancer ce soir ? la file d'attente est longue")
    assert "postprocess" in names("Combien de temps de lavage IPA et de polymérisation ?")
    assert "machines" in names("Mon OctoPrint ne se connecte pas, clé API ?")
    assert "conception" in names("Quel jeu prévoir pour un clip encliquetable ?")
    assert "geometrie" in names("analyse ce fichier", has_3d=True)
    # stems: "décollent" matches "décoll*"
    assert "resine" in names("les pièces se décollent du plateau de la Saturn")
    # English and Spanish keywords
    assert "fdm" in names("my first layer does not stick, nozzle too close?")
    assert "finances" in names("¿cuánto cuesta esta pieza? precio")
    # a follow-up without keywords keeps the context of the conversation
    assert "resine" in names("et si je baisse à 2 s ?", history=["Mes impressions résine se décollent, exposition ?"],
                             previous=["resine"])
    assert names("bonjour") == []
    assert len(select("résine fdm tranchage coût photo simulation entretien file d'attente")) <= 3
