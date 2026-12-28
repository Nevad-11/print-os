"""The AI models of this computer, for the assistant of the workspace.

Refused unless the permission "assistant" was given on this Bridge. The only servers called are those set here (Settings ›
AI of the application, or `printos-bridge ai`) that run models of their own behind the protocol of OpenAI: Ollama,
LM Studio, vLLM. The cloud names a model, never an address; the accounts at Anthropic and at OpenAI set here are never
used for it. A question is fetched from the cloud and its answer brought back by signed requests (transfer.py); nothing
of either is written on this computer.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any

import httpx
from pydantic import ValidationError

from ..assistant.providers import ai_config, secret_name
from ..core.i18n import tr
from ..core.secrets import secrets_store
from . import protocol as p
from .computing import without_paths
from .prints import Refused, without_address
from .store import BridgeStore
from .transfer import ask, headers
from .pairing import tls

log = logging.getLogger("printos.bridge")
AT_ONCE = 3
LOOK = 5.0                      # seconds for a server of this network to say what it has
FRESH = 30.0


def servers() -> list[dict[str, Any]]:
    return [x for x in ai_config()["providers"] if x["type"] == "openai_compatible" and x.get("enabled", True) and x.get("base_url")]


class _Unusable(Exception):
    """Said to the person who asked."""


def _call(server: dict[str, Any], method: str, path: str, timeout: float, body: bytes | None = None) -> httpx.Response:
    """A server of this network answers for itself: no proxy, no redirection to somewhere else, a bounded answer."""
    key = secrets_store.get(secret_name(server["id"]))
    head = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=LOOK), trust_env=False) as c, \
            c.stream(method, server["base_url"].rstrip("/") + path, content=body, headers=head) as r:
        data, until = b"", time.monotonic() + timeout
        for chunk in r.iter_bytes():
            data += chunk
            if len(data) > p.MAX_ANSWER:
                raise _Unusable(tr("Réponse trop longue."))
            if time.monotonic() > until:
                raise httpx.ReadTimeout("too long", request=r.request)
        return httpx.Response(r.status_code, content=data, request=r.request)


class Models:
    def __init__(self, store: BridgeStore) -> None:
        self.store = store
        self._seen: tuple[float, list[str], dict[str, dict[str, Any]], list[str]] | None = None
        self._lock, self._running = threading.Lock(), 0

    def running(self) -> int:
        """Answers being written now, for the person in the workshop."""
        return self._running

    def look(self, refresh: bool = False) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """(model -> its server, names of the servers that do not answer)."""
        have, seen = servers(), self._seen
        which = [json.dumps(x, sort_keys=True) for x in have]
        if seen and not refresh and seen[1] == which and time.monotonic() - seen[0] < FRESH:
            return seen[2], seen[3]
        found: dict[str, dict[str, Any]] = {}
        silent = []
        for server in have:
            try:
                r = _call(server, "GET", "/models", LOOK)
                for m in r.raise_for_status().json()["data"]:
                    if isinstance(m["id"], str) and 0 < len(m["id"]) <= 200:
                        found.setdefault(m["id"], server)
            except (httpx.HTTPError, httpx.InvalidURL, _Unusable, ValueError, KeyError, TypeError) as e:
                log.info("models of %s: %s", server["id"], type(e).__name__)
                silent.append(str(server.get("name") or server["id"])[:80])
        self._seen = (time.monotonic(), which, found, silent)
        return found, silent

    def describe(self, refresh: bool = False) -> p.AiModels:
        found, silent = self.look(refresh)
        return p.AiModels(models=sorted(found)[:p.MAX_MODELS], servers=len(servers()), silent=silent[:20])

    # ---------------------------------------------------------------- one question
    def accept(self, a: p.AskArgs) -> None:
        link = self.store.link
        if not link:
            raise Refused(tr("Non associé"))
        with self._lock:
            if self._running >= AT_ONCE:
                raise Refused(tr("Les modèles de cet ordinateur répondent déjà à plusieurs questions : réessayez dans un instant."))
            self._running += 1
        threading.Thread(target=self._run, args=(link, a), name="bridge-ai", daemon=True).start()

    def _allowed(self, link: dict[str, Any]) -> bool:
        now = self.store.link
        return bool(now and now["device_id"] == link["device_id"] and self.store.policy["assistant"])

    def _run(self, link: dict[str, Any], a: p.AskArgs) -> None:
        try:
            try:
                answer = self._answer(a, self._question(link, a))
            except _Unusable as e:
                answer = p.AiAnswer(problem=str(e)[:500])
            except httpx.HTTPError as e:
                log.info("question %s: %s", a.job, type(e).__name__)
                answer = p.AiAnswer(problem=tr("L'ordinateur de l'atelier n'a pas pu recevoir la question."))
            except Exception:  # noqa: BLE001 - someone waits for an answer; the details stay in the local log
                log.exception("question %s", a.job)
                answer = p.AiAnswer(problem=tr("Erreur interne du Bridge : voir son journal."))
            if not self._allowed(link):
                answer = p.AiAnswer(problem=tr("Non autorisé sur ce Bridge : à activer sur le Bridge lui-même."))
            self._bring(link, a, p.dump(answer).encode())
        finally:
            with self._lock:
                self._running -= 1

    def _question(self, link: dict[str, Any], a: p.AskArgs) -> bytes:
        path = p.ASK_PATH.format(job=a.job, step="question")
        signed = p.signed_ask(link["cloud"], link["device_id"], a.job, "question", "")
        with httpx.stream("GET", link["cloud"] + path, headers=headers(link, signed), timeout=60, verify=tls()) as r:
            if r.status_code != 200:
                raise _Unusable(tr("Le cloud a répondu {0}", r.status_code))
            data = b""
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > a.size:
                    break
        if len(data) != a.size or hashlib.sha256(data).hexdigest() != a.sha256:
            raise _Unusable(tr("Contenu altéré pendant l'envoi."))
        return data

    def _answer(self, a: p.AskArgs, data: bytes) -> p.AiAnswer:
        try:
            q = p.AiQuestion.model_validate_json(data)
        except ValidationError as e:
            raise _Unusable(tr("Question illisible.")) from e
        server = self.look()[0].get(q.model) or self.look(True)[0].get(q.model)
        if not server:
            raise _Unusable(tr("Le modèle « {0} » n'est plus sur cet ordinateur.", q.model))
        name = server.get("name") or server["id"]
        try:
            r = _call(server, "POST", "/chat/completions", a.seconds, json.dumps(q.model_dump(exclude_unset=True)).encode())
        except httpx.TimeoutException:
            raise _Unusable(tr("« {0} » n'a pas fini de répondre à temps.", name)) from None
        except httpx.HTTPError as e:
            log.info("model %s: %s", q.model, type(e).__name__)
            raise _Unusable(tr("« {0} » ne répond pas : est-il démarré ?", name)) from None
        if r.status_code != 200:
            raise _Unusable(tr("« {0} » a répondu une erreur ({1}) : {2}", name, r.status_code, without_paths(without_address(r.text[:300], {"connection": server}))))
        try:
            body = r.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("choices"), list) or not body["choices"]:
            raise _Unusable(tr("« {0} » a répondu autre chose que ce qui était attendu.", name))
        return p.AiAnswer(body=body)

    def _bring(self, link: dict[str, Any], a: p.AskArgs, data: bytes) -> None:
        for wait in (1, 5, 0):
            try:
                r = ask(link, "POST", p.ASK_PATH.format(job=a.job, step="answer"),
                        lambda sha256: p.signed_ask(link["cloud"], link["device_id"], a.job, "answer", sha256), data)
                if r.status_code < 500:
                    return                           # received, or nobody waits for it any more
            except (httpx.HTTPError, ValueError) as e:
                log.info("answer to %s: %s", a.job, type(e).__name__)
            time.sleep(wait)
