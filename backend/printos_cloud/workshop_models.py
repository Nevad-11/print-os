"""The AI models of the workshop's own computers, asked by the assistant of its workspace through a Bridge.

For the assistant it is a provider like the others (type "workshop"): the library that speaks to it is the usual one, on
a transport that goes through the Bridge instead of the network. The first connected computer, by name, that lends its
models, has the one wanted and accepts the question answers. The question waits here, in memory, until that Bridge fetches it, and nobody
else can; the answer comes back the same way. Neither is written, except in the conversation of the person who asked.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from printos.assistant.providers import ProviderError
from printos.bridge import protocol as p
from printos.core import tenancy
from printos.core.i18n import tr
from printos.printers.adapters import AdapterError

from .context import Service, service
from .prints import read_signed, signed_content

if TYPE_CHECKING:
    from .bridges import Hub, Link

log = logging.getLogger("printos.cloud")
KIND = "workshop"                     # type of the provider, in the settings of the workspace
URL = "http://workshop.invalid/v1"    # never resolved nor called: Transport answers
FRESH = 30.0
LIST = 20.0                           # seconds for a computer to say what it has
WHOLE, QUICK = 600.0, 100.0           # seconds for one answer: a computer of the workshop may have to load its model
AWAY = 60.0                           # seconds during which the Bridge may be cut from here and still bring its answer

public = APIRouter()                  # /api/bridge/asks/…, called by the Bridge itself


class _NotTaken(ProviderError):
    """This computer did not take the question: nothing of it runs there."""


@dataclass
class _Ask:
    device_id: str
    question: bytes
    answer: "Future[p.AiAnswer]" = field(default_factory=Future)


class WorkshopModels:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._asks: dict[str, _Ask] = {}
        self._said: dict[str, tuple["Link", float, p.AiModels]] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- which computer
    def _links(self) -> list["Link"]:
        t = tenancy.current()
        found = sorted((x for x in list(self.hub.links.values()) if t and x.workspace_id == t.id and x.policy.get("assistant")), key=lambda x: (x.name.lower(), x.device_id))
        if not found:
            raise ProviderError(tr("Aucun ordinateur de l'atelier ne prête ses modèles d'IA à cet espace : ouvrez PRINT OS dans l'atelier, puis autorisez-le dans Paramètres › PRINT OS Cloud."))
        return found

    def _describe(self, link: "Link", refresh: bool = False) -> p.AiModels:
        said = self._said.get(link.device_id)
        if said and said[0] is link and not refresh and time.monotonic() - said[1] < FRESH:
            return said[2]
        seen = self._send(link, "ai.models", {"refresh": refresh}, LIST).ai or p.AiModels()
        self._said = {k: v for k, v in self._said.items() if self.hub.links.get(k) is v[0]} | {link.device_id: (link, time.monotonic(), seen)}
        return seen

    def _all(self, links: list["Link"], refresh: bool) -> list[tuple["Link", p.AiModels]]:
        """What each of these computers has. One that does not answer does not hide the others."""
        out, failed = [], None
        for link in links:
            try:
                out.append((link, self._describe(link, refresh)))
            except ProviderError as e:
                failed = failed or e
        if failed and not any(x.models for _, x in out):
            raise failed
        return out

    def _send(self, link: "Link", name: str, args: dict[str, Any], timeout: float) -> p.Result:
        t = tenancy.current()
        try:
            return self.hub.ask(link.workspace_id, link.device_id, name, args, t.user_id if t else None, timeout)
        except AdapterError as e:
            raise ProviderError(tr("Sur « {0} » : {1}", link.name, e)) from None

    def models(self) -> list[str]:
        seen = self._all(self._links(), True)
        found = sorted({m for _, x in seen for m in x.models})
        if not found:
            raise ProviderError(self._none(*seen[0]))
        return found

    @staticmethod
    def _none(link: "Link", x: p.AiModels) -> str:
        if not x.servers:
            return tr("Sur « {0} », aucun serveur de modèles n'est activé (Paramètres › IA de l'application, ou « printos-bridge ai »).", link.name)
        if x.silent:
            return tr("Sur « {0} », « {1} » ne répond pas : est-il démarré ?", link.name, x.silent[0])
        return tr("Sur « {0} », aucun modèle n'est installé.", link.name)

    def _computers(self, model: str) -> list["Link"]:
        links = self._links()
        seen: list[tuple["Link", p.AiModels]] = []
        for refresh in (False, True):                   # installed a moment ago, perhaps
            seen = self._all(links, refresh)
            if found := [link for link, x in seen if model in x.models]:
                return found
        away = next((x for x in seen if x[1].silent or not x[1].models), None)
        raise ProviderError(self._none(*away) if away else tr("Le modèle « {0} » n'est sur aucun ordinateur connecté de l'atelier.", model))

    # ---------------------------------------------------------------- one question
    def complete(self, question: bytes, seconds: float) -> dict[str, Any]:
        """Waits for the answer of a computer of this workshop. ProviderError says why there is none."""
        if len(question) > p.MAX_QUESTION:
            raise ProviderError(tr("Conversation trop longue pour les ordinateurs de l'atelier : commencez-en une nouvelle."))
        *others, last = self._computers(json.loads(question)["model"])
        for link in others:
            try:
                return self._ask(link, question, seconds)
            except _NotTaken as e:                      # busy, or gone meanwhile: the next one has this model too
                log.info("question not taken by %s: %s", link.device_id, e)
        return self._ask(last, question, seconds)

    def _ask(self, link: "Link", question: bytes, seconds: float) -> dict[str, Any]:
        job, x = str(uuid.uuid4()), _Ask(link.device_id, question)
        self._asks[job] = x
        try:
            try:
                self._send(link, "ai.ask", {"job": job, "size": len(question), "sha256": hashlib.sha256(question).hexdigest(), "seconds": seconds}, LIST)
            except ProviderError as e:
                raise _NotTaken(str(e)) from None
            until = here = time.monotonic()
            until += seconds + 30                       # the Bridge gives up first, and says why
            while True:
                try:
                    answer = x.answer.result(0.5)
                    break
                except FutureTimeout:
                    now = time.monotonic()
                    here = now if link.device_id in self.hub.links else here
                    if self.s.assistant.closing:
                        raise ProviderError(tr("Le service redémarre : renvoyez votre message dans un instant.")) from None
                    if now > until or now - here > AWAY:
                        raise ProviderError(tr("« {0} » n'a pas rendu sa réponse : l'ordinateur est peut-être éteint ou en veille.", link.name)) from None
        finally:
            self._asks.pop(job, None)
        if answer.body is None:
            raise ProviderError(tr("Sur « {0} » : {1}", link.name, answer.problem or ""))
        return answer.body

    # ---------------------------------------------------------------- the Bridge
    def _of(self, device: dict[str, Any], job: str) -> _Ask:
        x = self._asks.get(job)
        if x is None or x.device_id != device["id"]:
            raise HTTPException(404, tr("Cette question n'attend plus de réponse."))
        return x

    def question(self, device: dict[str, Any], job: str) -> Response:
        return Response(self._of(device, job).question, media_type="application/json")

    def answer(self, device: dict[str, Any], job: str, a: p.AiAnswer) -> dict[str, Any]:
        x = self._of(device, job)
        with self._lock:
            if not x.answer.done():
                x.answer.set_result(a)
        return {"ok": True}


class Transport(httpx.BaseTransport):
    """What the provider's library takes for the network."""

    def __init__(self, models: WorkshopModels, seconds: float) -> None:
        self.models, self.seconds = models, seconds

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": m, "object": "model", "created": 0, "owned_by": KIND} for m in self.models.models()]})
        return httpx.Response(200, json=self.models.complete(request.read(), self.seconds))


@public.get("/asks/{job}/question")
async def question(job: str, request: Request, s: Service = Depends(service)) -> Response:
    d, _ = await signed_content(request, s, "ask", p.signed_ask, job, "question")
    return await run_in_threadpool(s.hub.models.question, d, job)


@public.post("/asks/{job}/answer")
async def answer(job: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await signed_content(request, s, "ask", p.signed_ask, job, "answer")
    return await run_in_threadpool(s.hub.models.answer, d, job, read_signed(p.AiAnswer, data))
