"""The assistant of a workspace answered by the AI models of a computer of its workshop, on the service's side (the Bridge
is played by the test). What the Bridge does with a question: tests/test_bridge_ai.py; both together: test_bridge_process.py."""
import base64
import hashlib
import json
import threading
import time
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from printos.bridge import protocol as p

from .conftest import HEADERS
from .test_assistant import ask, join, provider, ready, roles, setup
from .test_link import eventually
from .test_prints import opened

@pytest.fixture()
def settings(settings):
    """Several computers in one workspace."""
    return settings.model_copy(update={"default_plan": "business"})


LENT = {"discovery": True, "machine_control": False, "assistant": True}


def said(text="Fini.", **more):
    m = {"role": "assistant", "content": text} | more
    return {"body": {"id": "x", "object": "chat.completion", "created": 0, "model": "small", "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                     "choices": [{"index": 0, "message": m, "finish_reason": "tool_calls" if "tool_calls" in more else "stop"}]}}


def calls(name, **args):
    return said(None, tool_calls=[{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}])


class Computer:
    """A connected Bridge that lends its models: fetches each question and answers with the next line of `script`."""

    def __init__(self, w, http, models=("small",)) -> None:
        self.w, self.http, self.models, self.script, self.questions, self.hold = w, http, {"models": list(models), "servers": 1}, [], [], False
        self.id, self.codes = w.b.id, []
        w.answer = self.command

    def call(self, method, job, step, data=b"", key=None, device=None, sha256=None, body=None):
        sha256 = sha256 or (hashlib.sha256(data).hexdigest() if data else "")
        signature = (key or self.w.b.key).sign(p.signed_ask("http://testserver", device or self.id, job, step, sha256))
        return self.http.request(method, f"/api/bridge/asks/{job}/{step}", content=data if body is None else body, headers={
            "X-PrintOS-Request": "bridge", "X-Bridge": device or self.id, "X-Bridge-Signature": base64.b64encode(signature).decode(), "X-Content-SHA256": sha256})

    def command(self, cmd):
        if cmd["name"] == "ai.models":
            return {"status": "ok", "ai": self.models}
        if cmd["name"] == "ai.ask" and not self.hold:
            threading.Thread(target=self.reply, args=(cmd["args"],), daemon=True).start()
        return {"status": "ok"}

    def reply(self, a):
        r = self.call("GET", a["job"], "question")
        assert r.status_code == 200 and len(r.content) == a["size"] and hashlib.sha256(r.content).hexdigest() == a["sha256"], r.text
        self.questions.append(p.AiQuestion.model_validate_json(r.content).model_dump())
        line = self.script.pop(0) if self.script else said()
        self.codes.append(self.call("POST", a["job"], "answer", json.dumps(line).encode()).status_code)

    def asked(self):
        return [c for c in self.w.commands if c["name"] == "ai.ask"]


def use(who, model="small", **more):
    mine = provider(None, type="workshop", model=model)
    r = who.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [mine], "max_steps": 5} | more)
    assert r.status_code == 200, r.text
    return who


@pytest.fixture()
def shop(person, server):
    with opened(use(person("ada")), server, LENT) as w:
        yield Computer(w, server)


def last(c):
    """What the conversation ends with, an answer or the reason why there is none."""
    return c["messages"][-1]["content"]["text"]


def test_an_answer_from_the_workshop(shop, database, settings):
    import psycopg

    from .conftest import OWNER, url_for
    ada = shop.w.who
    assert ada.get("/settings/ai/mine/models") == ["small"]
    r = ada.post("/settings/ai/mine/test")
    assert r["ok"] and r["model"] == "small", r
    # the whole loop, tools included, exactly as with another provider
    shop.script = [calls("list_printers"), said("Une imprimante est libre.")]
    c = ask(ada, "Quelle machine est libre ?")
    assert last(c) == "Une imprimante est libre." and roles(c).count("user") == 1
    first, second = shop.questions[-2:]
    assert first["model"] == "small" and "list_printers" in {t["function"]["name"] for t in first["tools"]}
    assert "Neptune 4" in json.dumps(second["messages"][-1]) and second["messages"][-1]["role"] == "tool"
    assert set(shop.codes) == {200}
    # counted like the others, and the question itself is written nowhere but in the conversation
    u = ada.get("/cloud/assistant/usage")
    assert (u["messages"], u["tokens_in"], u["tokens_out"]) == (1, 300, 60)
    with psycopg.connect(url_for(database, OWNER)) as c:
        rows = str(c.execute("SELECT name, args FROM cloud.device_commands").fetchall())
    assert "ai.ask" in rows and "libre" not in rows and "libre" not in json.dumps(ada.get("/cloud/security-log"))


def test_what_is_refused_is_said(shop, server, person):
    ada = shop.w.who

    def problem():
        return last(ask(ada))
    shop.script = [{"problem": "« Ollama » ne répond pas : est-il démarré ?"}]
    assert "Sur « Atelier » : « Ollama » ne répond pas" in problem()
    use(ada, "other")
    assert "n'est sur aucun ordinateur connecté" in problem()
    shop.models = {"models": ["small"], "servers": 2, "silent": ["LM Studio"]}
    assert "« LM Studio » ne répond pas" in problem()
    shop.models = {"models": [], "servers": 0}
    assert "aucun serveur de modèles" in problem()
    r = ada.call("GET", "/settings/ai/mine/models")
    assert r.status_code == 400 and "aucun serveur de modèles" in r.json()["detail"]
    shop.models = {"models": ["other"], "servers": 1}                          # installed a moment ago: asked again before saying no
    assert problem() == "Fini."
    use(ada)
    shop.w.answer = lambda cmd: {"status": "refused", "message": "Non autorisé sur ce Bridge"}
    assert "Sur « Atelier » : Non autorisé" in problem()
    # nobody lends anything
    eve = use(person("eve"))
    assert "Aucun ordinateur de l'atelier" in last(ask(eve))
    with opened(eve, server, LENT | {"assistant": False}) as w:
        assert "Aucun ordinateur de l'atelier" in last(ask(eve)) and not w.commands


def test_a_question_waits_for_one_bridge_only(shop, server, person):
    ada, eve = shop.w.who, person("eve")
    shop.hold = True
    cid = ada.post("/assistant/conversations")["id"]
    ada.post(f"/assistant/conversations/{cid}/messages", {"text": "Le secret de fabrication"})
    job = eventually(shop.asked)[0]["args"]["job"]
    with opened(eve, server, LENT) as w, opened(ada, server, LENT) as second:
        for other in (Computer(w, server), Computer(second, server)):           # of another workspace; of this one, but not asked
            assert other.call("GET", job, "question").status_code == 404
            assert other.call("POST", job, "answer", json.dumps(said("Piraté")).encode()).status_code == 404
        assert shop.call("GET", job, "question", key=Ed25519PrivateKey.generate()).status_code == 401
        assert shop.call("GET", str(uuid.uuid4()), "question").status_code == 404
        data = json.dumps(said("Bonne réponse")).encode()
        assert shop.call("POST", job, "answer", data, body=data.replace(b"Bonne", b"Autre")).status_code == 400          # not what was signed
        assert shop.call("POST", job, "answer", b'{"run": "x"}').status_code == 422
        assert shop.call("POST", job, "answer", b'{"problem": "' + b"x" * p.FILM_PART + b'"}').status_code == 413
        assert server.get(f"/api/bridge/asks/{job}/question", headers=HEADERS).status_code == 401
        assert b"secret de fabrication" in shop.call("GET", job, "question").content
        assert shop.call("GET", job, "question").status_code == 200              # again after a cut
        assert shop.call("POST", job, "answer", data).status_code == 200
        assert last(ready(ada, cid)) == "Bonne réponse"
        assert shop.call("GET", job, "question").status_code == 404 and shop.call("POST", job, "answer", data).status_code == 404


def test_a_computer_that_leaves(shop, monkeypatch, app):
    from printos_cloud import workshop_models
    ada = shop.w.who
    shop.hold = True
    monkeypatch.setattr(workshop_models, "AWAY", 0.5)
    cid = ada.post("/assistant/conversations")["id"]
    ada.post(f"/assistant/conversations/{cid}/messages", {"text": "Bonjour"})
    eventually(shop.asked)
    time.sleep(1.2)
    assert ada.get(f"/assistant/conversations/{cid}")["working"]                  # connected, still thinking
    shop.w.ws.close()
    assert "éteint ou en veille" in last(ready(ada, cid))
    assert not app.state.service.hub.models._asks


def test_too_long_or_too_slow(shop, monkeypatch, app):
    from printos_cloud import workshop_models
    ada = shop.w.who
    shop.hold = True
    monkeypatch.setattr(workshop_models, "WHOLE", -29.0)
    monkeypatch.setattr(workshop_models.WorkshopModels, "_send", lambda self, link, name, args, t, real=workshop_models.WorkshopModels._send: real(self, link, name, args | (
        {"seconds": 1} if name == "ai.ask" else {}), t))
    assert "n'a pas rendu sa réponse" in last(ask(ada))
    monkeypatch.setattr(p, "MAX_QUESTION", 100)
    assert "Conversation trop longue" in last(ask(ada))
    assert len(shop.asked()) == 1
    # the service stops: nobody waits for ten minutes
    monkeypatch.setattr(p, "MAX_QUESTION", 1 << 20)
    monkeypatch.setattr(workshop_models, "WHOLE", 600.0)
    cid = ada.post("/assistant/conversations")["id"]
    ada.post(f"/assistant/conversations/{cid}/messages", {"text": "Bonjour"})
    eventually(lambda: len(shop.asked()) == 2)
    began = time.monotonic()
    app.state.service.assistant.stop()
    assert time.monotonic() - began < 5 and "redémarre" in last(ready(ada, cid))


def test_the_computer_that_has_the_model(shop, server):
    ada = shop.w.who
    with opened(ada, server, LENT) as w:
        other = Computer(w, server, ("big", "small"))
        assert ada.get("/settings/ai/mine/models") == ["big", "small"]
        ask(use(ada, "big"))
        assert len(other.asked()) == 1 and not shop.asked()
        first = min((shop, other), key=lambda c: c.id)                              # same name: always the same one
        ask(use(ada, "small"))
        ask(ada)
        assert len(first.asked()) == (2 if first is shop else 3)
        # one that does not answer does not hide the others
        for c in (shop, other):
            c.w.answer, before = lambda cmd: {"status": "error", "message": "Erreur interne"}, c.w.answer
            assert ada.get("/settings/ai/mine/models") and last(ask(ada)) == "Fini."
            c.w.answer = before
        # nor one that has it, but is busy
        ask(ada)
        n, second = len(first.asked()), other if first is shop else shop
        m, usual = len(second.asked()), first.w.answer
        first.w.answer = lambda cmd: {"status": "refused", "message": "déjà occupé"} if cmd["name"] == "ai.ask" else usual(cmd)
        assert last(ask(ada)) == "Fini." and (len(first.asked()), len(second.asked())) == (n + 1, m + 1)
        second.w.answer = first.w.answer
        assert "déjà occupé" in last(ask(ada))


def test_who_chooses_it_and_where_it_goes(shop, person, server):
    ada, bob = shop.w.who, person("bob")
    join(ada, bob, "operator")
    mine = provider("http://192.168.1.10:11434/v1", type="workshop")
    assert bob.call("PUT", "/settings/ai", ada.ws, json={"default_provider": "mine", "providers": [mine]}).status_code == 403
    r = ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [mine]})
    assert r.status_code == 200 and r.json()["providers"][0]["base_url"] is None              # no address is kept: the workshop has its own
    assert last(ask(bob, ws=ada.ws)) == "Fini."
    assert ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(None, type="bridge")]}).status_code == 422
    # a key given for a server is not kept for the computers of the workshop, nor sent to them
    setup(ada, type("M", (), {"url": "https://ai.example.org/v1"}))
    assert ada.call("PUT", "/settings/ai", json={"default_provider": "mine", "providers": [provider(None, type="workshop")]}).json()["forgotten"] == ["mine"]
