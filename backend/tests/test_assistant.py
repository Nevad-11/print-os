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
