"""The AI assistant of a workspace: the engine's own (printos/assistant), under the rules of the service.

- Each workspace uses its own account at the provider it chose; its key is in the vault and never shown again. Or the
  models of a computer of its workshop, through a Bridge (workshop_models.py).
- A conversation is private to the person who has it (migration 0010): the database hides it from everyone else.
- A tool does here what this person could do with a click, no more: `TOOLS` gives each one the module and the
  permission of the page that does the same. The role is read again each time, a conversation can last for days.
- What changes something is still asked for first, with the same cards as on the desktop. The assistant has no other
  way to a machine than the service: the Bridge decides last.
- Answers are written in the background: a model can take minutes, more than a request may last.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Literal

import httpx
from fastapi import APIRouter, Depends
from pydantic import Field

from printos.api import schemas as sc
from printos.api import system
from printos.assistant import agent
from printos.assistant.providers import DEFAULT_PROVIDERS, ProviderError, ai_config, secret_name
from printos.assistant.rules import Place, Rules
from printos.core import tenancy
from printos.core.db import connect, get_setting, transaction
from printos.core.i18n import tr
from printos.core.secrets import secrets_store
from printos.modules.repo import NotFound
from printos.modules.services import PrintWriteError
from printos.printers.adapters import AdapterError

from . import outside, workshop_models
from .access import ASSISTANT, COMMAND, READ, WORKSPACE, WRITE, Access, access_to
from .context import Service, User, current_user, security_log, service
from .entitlements import LimitReached, require_room, used
from .modules import MAX_ATTACHMENT
from .storage import AtOnce
from .workshop import needs

log = logging.getLogger("printos.cloud.assistant")
R, W = READ, WRITE

# What the assistant may use here: (module, permission) of the page that shows or does the same thing.
TOOLS: dict[str, tuple[str, str]] = {
    "search_workshop": ("search", R), "get_statistics": ("dashboard", R), "calculate_cost": ("costs", R),
    "list_printers": ("printers", R), "get_printer": ("printers", R), "printer_command": ("printers", COMMAND),
    "list_materials": ("inventory", R), "list_consumables": ("inventory", R), "update_material_stock": ("inventory", W),
    "create_material": ("inventory", W), "update_material": ("inventory", W), "create_profile": ("inventory", W),
    "get_print_history": ("prints", R), "get_print": ("prints", R), "create_print_record": ("prints", W), "update_print_record": ("prints", W),
    "list_models": ("library", R), "view_print_photos": ("library", R), "add_model_to_library": ("library", W),
    "analyze_mesh": ("analysis", W), "repair_model": ("analysis", W),
    "list_queue": ("queue", R), "add_to_queue": ("queue", W), "update_queue_item": ("queue", W), "reorder_queue": ("queue", W), "remove_from_queue": ("queue", W),
    "workshop_plan": ("planner", R), "update_planning": ("planner", W), "place_print": ("planner", W), "apply_plan": ("planner", W),
    "maintenance_status": ("maintenance", R), "record_maintenance_done": ("maintenance", W),
    "postprocess_status": ("postprocess", R), "start_postprocess_timer": ("postprocess", W),
    "slicing_status": ("slicing", R), "slicing_find_presets": ("slicing", R), "slicing_check": ("slicing", W), "slicing_job": ("slicing", R),
    "simulation_status": ("simulation", R), "run_simulation": ("simulation", W), "slice_models": ("slicing", W), "save_slicer_preset": ("slicing", W), "add_slice_to_queue": ("queue", W),
    "load_skill": ("assistant", ASSISTANT), "list_memory": ("assistant", ASSISTANT), "remember": ("assistant", W), "forget_memory": ("assistant", W),
}
# A tool of the engine that has no place here is named instead of being forgotten (tests/cloud/test_assistant.py).
NOT_HERE: set[str] = set()

OFFICIAL = {"anthropic": "https://api.anthropic.com", "openai": "https://api.openai.com/v1"}
WHOLE, QUICK = 300.0, 60.0           # seconds for one answer of a model; for a test in the settings
_MONTH = "date_trunc('month', now() AT TIME ZONE 'UTC')::date"


class WorkspaceRules(Rules):
    LOCAL = False
    MAX_ATTACHMENT = MAX_ATTACHMENT
    MAX_HISTORY = 15_000_000

    def __init__(self, s: Service) -> None:
        self.s = s
        self.answers, self.tests = AtOnce(3, 32), AtOnce(2, 8)       # (of one workspace, of all of them)
        self.closing = False
        self._threads: set[threading.Thread] = set()
        self.place = lambda conv_id: _Background(conv_id, self)

    # -------------------------------------------------------------- who, and how much
    def _access(self) -> Access | None:
        t = tenancy.current()
        assert t and t.user_id
        with self.s.db.tx(user=t.user_id) as c:
            a = access_to(c, t.user_id, t.id, self.s.plans)
        return a if a and ASSISTANT in a.permissions and a.plan.includes("assistant") else None

    def tools(self) -> set[str]:
        a = self._access()
        return {name for name, (module, permission) in TOOLS.items() if a and permission in a.permissions and a.plan.includes(module)}

    def note(self) -> str:
        return ("- Cet atelier est servi par PRINT OS Cloud : ses machines sont jointes par un PRINT OS Bridge installé sur place, qui a le dernier "
                "mot sur ce qu'on leur envoie. Le tranchage (OrcaSlicer) et la simulation (gmsh, CalculiX) sont faits par un ordinateur de l'atelier, s'il est allumé "
                "et si son propriétaire l'a autorisé.\n")

    def before_request(self) -> None:
        if self.closing:
            raise ProviderError(tr("Le service redémarre : renvoyez votre message dans un instant."))
        if self._access() is None:
            raise ProviderError(tr("Vous n'avez plus accès à l'assistant de cet espace."))
        most = (get_setting("ai", None) or {}).get("monthly_tokens")
        if most:
            with connect() as c:
                n = c.raw.execute("SELECT coalesce(sum(tokens_in + tokens_out), 0)::bigint AS n FROM cloud.assistant_usage "  # type: ignore[attr-defined]
                                  f"WHERE month = {_MONTH}").fetchone()["n"]
            if n >= most:
                raise ProviderError(tr("Le plafond de jetons de cet espace est atteint pour ce mois-ci. Une personne qui l'administre peut le relever (Paramètres › IA)."))

    def admit(self) -> None:
        self.before_request()
        a = self._access()
        if a is None:
            raise ProviderError(tr("Vous n'avez plus accès à l'assistant de cet espace."))
        with transaction() as c:
            require_room(c.raw, a.plan, "storage_mb", a.organization_id, 0)  # type: ignore[attr-defined]
            require_room(c.raw, a.plan, "assistant_messages", a.organization_id)  # type: ignore[attr-defined]
            self._count(c, messages=1)

    def spent(self, usage: dict[str, Any]) -> None:
        n = {k: int(v or 0) for k, v in usage.items()}
        with transaction() as c:
            self._count(c, tokens_in=n.get("input_tokens", 0) + n.get("cache_read_input_tokens", 0) + n.get("cache_creation_input_tokens", 0),
                        tokens_out=n.get("output_tokens", 0))

    @staticmethod
    def _count(c: Any, messages: int = 0, tokens_in: int = 0, tokens_out: int = 0) -> None:
        c.raw.execute("INSERT INTO cloud.assistant_usage AS u (messages, tokens_in, tokens_out) VALUES (%s, %s, %s) "
                      "ON CONFLICT (workspace_id, month, user_id) DO UPDATE SET messages = u.messages + excluded.messages, "
                      "tokens_in = u.tokens_in + excluded.tokens_in, tokens_out = u.tokens_out + excluded.tokens_out", (messages, tokens_in, tokens_out))

    # -------------------------------------------------------------- where
    def connection(self, cfg: dict[str, Any], quick: bool = False) -> dict[str, Any]:
        if cfg["type"] == workshop_models.KIND:
            whole = workshop_models.QUICK if quick else workshop_models.WHOLE
            return {"base_url": workshop_models.URL, "timeout": whole + 60, "max_retries": 0, "http_client": httpx.Client(transport=workshop_models.Transport(self.s.hub.models, whole))}
        whole = QUICK if quick else WHOLE
        out: dict[str, Any] = {"timeout": whole, "max_retries": 0 if quick else 1}
        if cfg["type"] in OFFICIAL:                  # said each time: the libraries would also read the environment
            return out | {"base_url": OFFICIAL[cfg["type"]]}
        private = self.s.settings.private_webhooks
        return out | {"base_url": outside.check(cfg.get("base_url") or "", private), "http_client": outside.client(whole, private)}

    def providers(self) -> list[dict[str, Any]]:
        return [p for p in DEFAULT_PROVIDERS if p["type"] in OFFICIAL]

    def workshop_plan(self) -> dict[str, Any]:
        return self.s.workshop_plans.get()

    def explain(self, e: Exception) -> str:
        if isinstance(e, sqlite3.IntegrityError):
            return tr("Valeur refusée : élément lié introuvable ou champ obligatoire vide.")
        if isinstance(e, (ValueError, AdapterError, NotFound, LimitReached, ProviderError, PrintWriteError)):
            return str(e)
        return tr("Erreur interne : l'action n'a pas abouti.")

    # -------------------------------------------------------------- in the background
    def start(self, work: Callable[[], Any]) -> None:
        def run() -> None:
            try:
                work()
            finally:
                self._threads.discard(threading.current_thread())
        t = threading.Thread(target=tenancy.bind(run), name="assistant", daemon=True)
        self._threads.add(t)
        try:
            t.start()
        except RuntimeError:                         # no thread left on this machine
            self._threads.discard(t)
            raise

    def stop(self, seconds: float = 10.0) -> None:
        """Answers under way finish their step; the page then says that they were interrupted."""
        self.closing = True
        until = time.monotonic() + seconds
        for t in list(self._threads):
            t.join(max(0.0, until - time.monotonic()))

    @contextmanager
    def test(self, workspace_id: str) -> Iterator[None]:
        if not self.tests.start(workspace_id):
            raise ValueError(tr("Un autre essai est en cours : attendez qu'il se termine."))
        try:
            yield
        finally:
            self.tests.end(workspace_id)


class _Background(Place):
    def __init__(self, conv_id: int, rules: WorkspaceRules) -> None:
        super().__init__(conv_id)
        t = tenancy.current()
        assert t
        self.rules, self.workspace_id = rules, t.id
        if not rules.answers.start(t.id):
            super().leave()
            raise ValueError(tr("Trop de réponses sont en cours en même temps. Réessayez dans un instant."))

    def leave(self) -> None:
        super().leave()
        self.rules.answers.end(self.workspace_id)

    def run(self, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        def safe() -> dict[str, Any]:
            try:
                return work()
            except Exception as e:  # noqa: BLE001 - nobody waits for this thread: the conversation says what happened
                log.exception("conversation %s", self.conv_id)
                try:
                    agent.failed(self.conv_id, self.rules.explain(e))
                except Exception:  # noqa: BLE001 - deleted meanwhile, or no database any more
                    log.warning("conversation %s: the error could not be written", self.conv_id)
                return {"status": "error"}
        done = super().run
        try:
            self.rules.start(lambda: done(safe))
        except RuntimeError:
            self.leave()
            raise
        return {"status": "working"}


# ------------------------------------------------------------------ settings of a workspace

workspace = APIRouter()


class Provider(sc.ProviderCfg):
    type: Literal["anthropic", "openai", "openai_compatible", "workshop"]  # type: ignore[assignment]
    name: str = Field(min_length=1, max_length=80)
    model: str = Field(default="", max_length=200)
    base_url: str | None = Field(default=None, max_length=500)


class AiIn(sc.AiSettings):
    providers: list[Provider] = Field(min_length=1, max_length=10)  # type: ignore[assignment]
    monthly_tokens: int | None = Field(default=None, ge=1000, le=10**12)


class KeyIn(sc.SecretIn):
    value: str = Field(min_length=8, max_length=500, pattern=r"^\s*[\x21-\x7e]+\s*$")


def shown(a: Access) -> dict[str, Any]:
    """Settings of the assistant, for GET /settings. Only an administrator sees which key it is, and where it goes."""
    cfg, manage = ai_config(), WORKSPACE in a.permissions
    providers = []
    for p in cfg["providers"]:
        key = secrets_store.masked(secret_name(p["id"]))
        providers.append(p | {"api_key": key} if manage else {k: p.get(k) for k in ("id", "type", "name", "model", "enabled")} | {
            "api_key": {"configured": key["configured"]}})
    return {"default_provider": cfg["default_provider"], "providers": providers, "max_steps": cfg["max_steps"],
            "monthly_tokens": (get_setting("ai", None) or {}).get("monthly_tokens")}


def _note(s: Service, a: Access, u: User, action: str, **details: Any) -> None:
    with s.db.tx(user=u.id) as c:
        security_log(c, action, user=u.id, workspace=a.workspace_id, **details)


@workspace.put("/settings/ai")
def put_ai(body: AiIn, a: Access = Depends(needs("assistant", WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    for p in body.providers:
        if p.type in OFFICIAL or p.type == workshop_models.KIND:
            p.base_url = None
        elif p.base_url or p.enabled:
            outside.check(p.base_url or "", s.settings.private_webhooks)
    with transaction():
        before = {p["id"]: (p["type"], p.get("base_url") or None) for p in ai_config()["providers"]}
        after = {p.id: (p.type, p.base_url or None) for p in body.providers}
        out = system.put_ai(body)
        # a key is given for one server: sent to another, it would be given away
        forgotten = [i for i, where in before.items() if after.get(i) != where and secrets_store.masked(secret_name(i))["configured"]]
        for i in forgotten:
            secrets_store.delete(secret_name(i))
    _note(s, a, u, "ai.settings", providers=sorted(after))
    return out | {"forgotten": forgotten}


@workspace.put("/settings/ai/{provider_id}/api-key")
def put_key(provider_id: str, body: KeyIn, a: Access = Depends(needs("assistant", WORKSPACE)), u: User = Depends(current_user),
            s: Service = Depends(service)) -> dict[str, Any]:
    out = system.put_ai_key(provider_id, body)
    _note(s, a, u, "ai.key", provider=provider_id)
    return out


@workspace.delete("/settings/ai/{provider_id}/api-key")
def delete_key(provider_id: str, a: Access = Depends(needs("assistant", WORKSPACE)), u: User = Depends(current_user),
               s: Service = Depends(service)) -> dict[str, Any]:
    out = system.delete_ai_key(provider_id)
    _note(s, a, u, "ai.key.delete", provider=provider_id)
    return out


@workspace.get("/settings/ai/{provider_id}/models")
def models(provider_id: str, a: Access = Depends(needs("assistant", WORKSPACE)), s: Service = Depends(service)) -> list[str]:
    with s.assistant.test(a.workspace_id):
        return [m[:200] for m in system.provider_models(provider_id)[:2000]]


@workspace.post("/settings/ai/{provider_id}/test")
def test(provider_id: str, a: Access = Depends(needs("assistant", WORKSPACE)), s: Service = Depends(service)) -> dict[str, Any]:
    with s.assistant.test(a.workspace_id):
        return system.test_provider(provider_id)


@workspace.get("/cloud/assistant/usage")
def usage(a: Access = Depends(needs("assistant", WORKSPACE)), s: Service = Depends(service)) -> dict[str, Any]:
    """This month (UTC): what was asked and by whom. Never what about."""
    with s.db.tx(workspace=a.workspace_id) as c:
        people = c.execute("SELECT x.user_id AS id, p.name, x.messages, x.tokens_in, x.tokens_out FROM cloud.assistant_usage x "
                           f"LEFT JOIN cloud.users p ON p.id = x.user_id WHERE x.month = {_MONTH} "
                           "ORDER BY x.tokens_in + x.tokens_out DESC, x.messages DESC").fetchall()
        messages = used(c, "assistant_messages", a.organization_id)
    return {"messages": messages, "limit": a.plan.limits["assistant_messages"], "people": people,
            "tokens_in": sum(p["tokens_in"] for p in people), "tokens_out": sum(p["tokens_out"] for p in people)}
