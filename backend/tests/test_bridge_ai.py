"""The AI models of this computer lent to the assistant of the workspace, on the Bridge's side: the cloud and the model
server are played by the test."""
import base64
import hashlib
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

QUESTION = {"model": "small", "messages": [{"role": "system", "content": "…"}, {"role": "user", "content": "Bonjour", "name": None}],
            "tools": [{"type": "function", "function": {"name": "list_printers", "parameters": {"type": "object"}}}]}
ANSWER = {"id": "x", "object": "chat.completion", "model": "small", "choices": [{"index": 0, "message": {"role": "assistant", "content": "Bonjour."}, "finish_reason": "stop"}]}


class Server:
    """Answers (method, path) with `say`: (code, body), or a function that gives it. Everything received is in `seen`."""

    def __init__(self, check=lambda h, data: None) -> None:
        self.seen, self.say = [], {}
        me = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                check(self, data)
                me.seen.append((self.command, self.path, data, dict(self.headers)))
                code, body, *head = next((v() if callable(v) else v for k, v in me.say.items() if re.fullmatch(k, f"{self.command} {self.path}")), (404, {}))
                if code == "cut":
                    self.close_connection = True
                    return
                self.send_response(code)
                if isinstance(body, list) and body and isinstance(body[0], bytes):       # little by little
                    self.end_headers()
                    for piece in body:
                        self.wfile.write(piece)
                        self.wfile.flush()
                        threading.Event().wait(0.3)
                    self.close_connection = True
                    return
                out = body if isinstance(body, bytes) else json.dumps(body).encode()
                for k, v in head:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            do_GET = do_POST = answer  # noqa: N815

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def asked(self, what: str) -> list:
        return [x for x in self.seen if x[1].endswith(what)]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def shop(client, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge import ai
    from printos.bridge import protocol as p
    from printos.bridge.ai import Models
    from printos.bridge.commands import CommandRunner
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.core.secrets import secrets_store
    key, device = Ed25519PrivateKey.generate(), str(uuid.uuid4())

    def signed(h, data):
        job, step = re.fullmatch(r"/api/bridge/asks/([0-9a-f-]{36})/(question|answer)", h.path).groups()
        text = "\n".join(("printos-bridge-ask-v1", cloud.url, device, job, step, hashlib.sha256(data).hexdigest() if data else ""))
        key.public_key().verify(base64.b64decode(h.headers["X-Bridge-Signature"]), text.encode())
    cloud, server = Server(signed), Server()
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": device})
    store.allow("assistant", True)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    s = SimpleNamespace(cloud=cloud, server=server, store=store, client=client, models=Models(store), p=p, device=device)
    s.runner = CommandRunner(store, None, None, None, None, None, s.models)
    server.say = {"GET /v1/models": (200, {"object": "list", "data": [{"id": "small"}, {"id": "big"}]}), "POST /v1/chat/completions": (200, ANSWER)}

    def providers(*more, url=None, **changes):
        mine = {"id": "ollama", "type": "openai_compatible", "name": "Ollama", "model": "", "base_url": url or server.url + "/v1/", "enabled": True} | changes
        r = client.put("/api/settings/ai", json={"default_provider": "ollama", "providers": [mine, *more], "max_steps": 5})
        assert r.status_code == 200, r.text

    def run(name, expect="ok", **args):
        r = s.runner.run(p.Command(id=str(uuid.uuid4()), name=name, by="Ada", expires_in=15, args=args), time.monotonic())
        assert r.status == expect, r
        return r

    def ask(question=QUESTION, expect="ok", wait=True, seconds=20, **changes):
        data = question if isinstance(question, bytes) else json.dumps(question).encode()
        cloud.say = {"GET .*/question": (200, data), "POST .*/answer": (200, {"ok": True})} | cloud.say
        n, job = len(cloud.asked("/answer")), str(uuid.uuid4())
        r = run("ai.ask", expect, **({"job": job, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "seconds": seconds} | changes))
        if expect != "ok" or not wait:
            return r
        until = time.monotonic() + 10
        while s.models.running():
            assert time.monotonic() < until
            threading.Event().wait(0.01)
        got = cloud.asked("/answer")[n:]
        cloud.say = {}
        return json.loads(got[-1][2]) if got else None
    s.providers, s.run, s.ask = providers, run, ask
    providers()
    yield s
    store.close()
    cloud.close()
    server.close()


def test_a_question_and_its_answer(shop):
    seen = shop.run("ai.models").ai
    assert (seen.models, seen.servers, seen.silent) == (["big", "small"], 1, [])
    assert shop.ask() == {"body": ANSWER}
    (_, path, data, head), = shop.server.asked("/chat/completions")
    assert path == "/v1/chat/completions" and json.loads(data) == QUESTION and "Authorization" not in head
    # who asked is in the log of this computer, what was asked is not
    text = shop.client.get("/api/audit").text
    assert "bridge.ai.ask" in text and "cloud:Ada" in text and "Bonjour" not in text


def test_only_what_was_set_here_and_allowed(shop):
    from printos.core.secrets import secrets_store
    shop.store.allow("assistant", False)
    assert "Non autorisé" in shop.run("ai.models", "refused").message
    assert "Non autorisé" in shop.ask(expect="refused").message
    shop.store.allow("assistant", True)
    # the accounts of this person at a provider are never lent, nor a server they turned off
    secrets_store.set("ai:openai:api_key", "sk-of-the-person")
    openai = {"id": "openai", "type": "openai", "name": "OpenAI", "model": "gpt", "base_url": shop.server.url + "/paid", "enabled": True}
    shop.providers(openai, enabled=False)
    seen = shop.run("ai.models", refresh=True).ai
    assert (seen.models, seen.servers) == ([], 0)
    assert "n'est plus sur cet ordinateur" in shop.ask()["problem"] and not shop.server.seen
    # a command names neither an address nor anything more than a question
    for more in ({"url": shop.server.url}, {"server": "ollama"}, {"job": "../x"}):
        with pytest.raises(ValueError):
            shop.p.AskArgs.model_validate({"job": str(uuid.uuid4()), "size": 1, "sha256": "0" * 64, "seconds": 5} | more)
    shop.providers()
    for bad in (QUESTION | {"stream": True}, QUESTION | {"base_url": "http://192.168.1.1"}, {"model": "small"}, b"[]", b"not json"):
        assert shop.ask(bad)["problem"] == "Question illisible."
    assert not shop.server.asked("/chat/completions")


def test_what_arrives_is_what_was_announced(shop):
    for changes in ({"sha256": "0" * 64}, {"size": 5}, {"size": 10_000}):
        assert "altéré" in shop.ask(**changes)["problem"]
    shop.cloud.say = {"GET .*/question": (404, {"detail": "no"})}
    assert "404" in shop.ask()["problem"]
    shop.cloud.say = {"GET .*/question": ("cut", b"")}
    assert "recevoir la question" in shop.ask()["problem"]
    assert not shop.server.asked("/chat/completions")


def test_the_server_of_the_workshop_misbehaves(shop):
    chat = "POST /v1/chat/completions"
    usual = dict(shop.server.say)
    for say, words in (((500, {"error": "out of memory in /home/ada/models/small.gguf at " + shop.server.url}), "a répondu une erreur (500)"), ((200, {"error": "no model"}), "autre chose"), ((200, b"<html>"), "autre chose"), ((200, []), "autre chose"),
                       (("cut", b""), "ne répond pas"), ((200, b" " * (shop.p.MAX_ANSWER + 1)), "trop longue")):
        shop.server.say = usual | {chat: say}
        problem = shop.ask()["problem"]
        assert words in problem and "/home/ada" not in problem and "127.0.0.1" not in problem, problem
    # sent elsewhere: not followed
    other = Server()
    shop.server.say = usual | {chat: (307, b"", ("Location", other.url + "/v1/chat/completions"))}
    assert "(307)" in shop.ask()["problem"] and not other.seen
    other.close()
    # too slow for whoever waits
    shop.server.say = usual | {chat: lambda: threading.Event().wait(3) or (200, ANSWER)}
    assert "à temps" in shop.ask(seconds=1)["problem"]
    shop.server.say = usual | {chat: (200, [b" "] * 8 + [json.dumps(ANSWER).encode()])}             # never silent for long, but never done
    assert "à temps" in shop.ask(seconds=1)["problem"]
    # one that is off, beside one that works
    shop.server.say = usual
    shop.providers({"id": "lm", "type": "openai_compatible", "name": "LM Studio", "model": "", "base_url": "http://127.0.0.1:9/v1", "enabled": True})
    seen = shop.run("ai.models").ai
    assert (seen.models, seen.servers, seen.silent) == (["big", "small"], 2, ["LM Studio"])
    assert shop.ask() == {"body": ANSWER}


def test_its_key_and_a_model_installed_meanwhile(shop):
    assert shop.client.put("/api/settings/ai/ollama/api-key", json={"value": "secret-of-the-server"}).status_code == 200
    assert "big" in shop.run("ai.models").ai.models and "new" not in shop.run("ai.models").ai.models
    n = len(shop.server.asked("/models"))
    shop.run("ai.models")
    assert len(shop.server.asked("/models")) == n                                        # said again for a moment without asking
    shop.server.say["GET /v1/models"] = (200, {"data": [{"id": "new"}, {"id": 5}]})
    assert "new" not in shop.run("ai.models").ai.models
    assert shop.ask(QUESTION | {"model": "new"}) == {"body": ANSWER}
    assert {x[3]["Authorization"] for x in shop.server.asked("/chat/completions")} == {"Bearer secret-of-the-server"}
    shop.server.say["GET /v1/models"] = (200, {"data": "?"})
    assert shop.run("ai.models", refresh=True).ai.silent == ["Ollama"]


def test_withdrawn_or_dissociated_while_it_answers(shop):
    for stop in (lambda: shop.store.allow("assistant", False), lambda: shop.store.associate({"cloud": shop.cloud.url, "device_id": str(uuid.uuid4())})):
        shop.store.allow("assistant", True)
        shop.server.say["POST /v1/chat/completions"] = lambda s=stop: (s(), (200, ANSWER))[1]
        shop.cloud.say = {}
        assert "Non autorisé" in shop.ask()["problem"]


def test_several_at_once_and_a_cloud_that_stumbles(shop):
    go = threading.Event()
    shop.server.say["POST /v1/chat/completions"] = lambda: go.wait(10) and (200, ANSWER)
    for _ in range(3):
        shop.ask(wait=False)
    assert shop.models.running() == 3 and "plusieurs questions" in shop.ask(expect="refused").message
    go.set()
    until = time.monotonic() + 10
    while shop.models.running() and time.monotonic() < until:
        threading.Event().wait(0.01)
    assert len(shop.cloud.asked("/answer")) == 3 and shop.models.running() == 0
    # the answer is brought again after a cut or an error of the service, not after a refusal
    codes = [("cut", b""), (503, {}), (200, {"ok": True})]
    shop.cloud.say = {"POST .*/answer": lambda: codes.pop(0)}
    assert shop.ask() == {"body": ANSWER} and not codes
    n = len(shop.cloud.asked("/answer"))
    shop.cloud.say = {"POST .*/answer": (404, {"detail": "no"})}
    assert shop.ask() == {"body": ANSWER} and len(shop.cloud.asked("/answer")) == n + 1


def test_the_bridge_on_its_own(shop, capsys):
    from printos.bridge.setup import use_models
    from printos.core.secrets import secrets_store
    use_models(shop.server.url + "/v1", "a-key-of-its-own")
    assert "big, small" in capsys.readouterr().out and shop.ask() == {"body": ANSWER}
    assert shop.server.asked("/chat/completions")[0][3]["Authorization"] == "Bearer a-key-of-its-own"
    use_models("http://127.0.0.1:9/v1")
    assert "ne répond pas" in capsys.readouterr().out and secrets_store.get("ai:local:api_key") is None      # not given to another server
    for bad in ("localhost:11434", "file:///etc/passwd", "http://"):
        with pytest.raises(ValueError):
            use_models(bad)
    use_models(None)
    assert shop.run("ai.models", refresh=True).ai.servers == 0
