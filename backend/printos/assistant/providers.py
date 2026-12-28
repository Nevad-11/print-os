"""AI providers.

  anthropic          Claude via the official `anthropic` SDK (default model claude-opus-5-5,
                     adaptive thinking, configurable effort, server-side refusal fallback).
  openai             OpenAI via the official `openai` SDK.
  openai_compatible  Local or self-hosted servers that speak the OpenAI Chat Completions API
                     (Ollama: http://localhost:11434/v1, LM Studio: http://localhost:1234/v1, vLLM…).

Each provider keeps its own native message format; the agent appends
provider responses unchanged (required for Claude's thinking blocks).
API keys come from the secret store, never from the database.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from ..core import files
from ..core.db import get_setting
from ..core.secrets import secrets_store
from ..core.i18n import tr
from .rules import rules

DEFAULT_PROVIDERS: list[dict[str, Any]] = [
    {"id": "anthropic", "type": "anthropic", "name": "Anthropic Claude", "model": "claude-opus-5-5",
     "effort": "medium", "base_url": None, "enabled": True},
    {"id": "openai", "type": "openai", "name": "OpenAI", "model": "", "base_url": None, "enabled": False},
    {"id": "ollama", "type": "openai_compatible", "name": "Ollama (local)", "model": "",
     "base_url": "http://localhost:11434/v1", "enabled": False},
]

FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
ADAPTIVE_PREFIXES = ("claude-fable", "claude-mythos", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5",
                     "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8", "claude-sonnet-4-6")


def ai_config() -> dict[str, Any]:
    cfg = get_setting("ai", None) or {}
    providers = cfg.get("providers") or rules().providers()
    return {"default_provider": cfg.get("default_provider", "anthropic"), "providers": providers,
            "max_steps": int(cfg.get("max_steps", 10))}


def secret_name(provider_id: str) -> str:
    return f"ai:{provider_id}:api_key"


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Turn:
    assistant_message: dict[str, Any]
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    model: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    notice: str | None = None


@dataclass
class Attachment:
    id: int
    name: str
    mime: str
    key: str                      # in the store (core/files.py)

    @property
    def suffix(self) -> str:
        return PurePosixPath(self.key).suffix.lower()

    def read(self) -> bytes:
        with files.store().open(self.key) as f:
            return f.read()

    @property
    def is_image(self) -> bool:
        return self.mime in ("image/png", "image/jpeg", "image/webp", "image/gif")

    @property
    def is_pdf(self) -> bool:
        return self.mime == "application/pdf"

    @property
    def is_3d(self) -> bool:
        return self.suffix in (".stl", ".obj", ".3mf")

    @property
    def is_text(self) -> bool:
        return self.mime.startswith("text/") or self.suffix in (
            ".txt", ".csv", ".json", ".md", ".cfg", ".ini", ".log", ".yaml", ".yml", ".gcode", ".xml")


TEXT_LIMIT = 200_000


def _attachment_text(a: Attachment) -> str:
    data = a.read()
    if len(data) > TEXT_LIMIT:
        raise ValueError(tr("« {0} » dépasse {1} ko : trop volumineux pour être lu en entier. Joignez un extrait (par ex. l'en-tête du G-code).", a.name, TEXT_LIMIT // 1000))
    return data.decode("utf-8", "replace")


def _about_3d(a: Attachment) -> str:
    offered = rules().tools()
    if offered is None or "analyze_mesh" in offered:
        return tr("[Fichier 3D joint : « {0} », attachment_id={1}. Utilisez analyze_mesh avec attachment_id pour l'analyser.]", a.name, a.id)
    return tr("[Fichier 3D joint : « {0} », attachment_id={1}. Son analyse n'est pas possible ici.]", a.name, a.id)


class ProviderError(Exception):
    pass


class BaseProvider:
    def __init__(self, cfg: dict[str, Any], quick: bool = False) -> None:
        self.cfg, self.quick = cfg, quick
        self.id = cfg["id"]
        self.model = cfg.get("model") or ""
        if not self.model:
            raise ProviderError(tr("Aucun modèle configuré pour le fournisseur « {0} » (Paramètres › IA).", cfg.get('name')))

    @property
    def key(self) -> str:
        return f"{self.cfg['type']}:{self.id}:{self.model}"

    def api_key(self, required: bool = True) -> str | None:
        k = secrets_store.get(secret_name(self.id))
        if required and not k:
            raise ProviderError(tr("Clé API manquante pour « {0} » (Paramètres › IA).", self.cfg.get('name')))
        return k


# ------------------------------------------------------------------ Anthropic

class AnthropicProvider(BaseProvider):
    def _client(self):
        import anthropic
        return anthropic.Anthropic(api_key=self.api_key(), **rules().connection(self.cfg, self.quick))

    def user_message(self, text: str, attachments: list[Attachment]) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        notes = []
        for a in attachments:
            if a.is_image:
                content.append({"type": "image", "source": {"type": "base64", "media_type": a.mime,
                                                            "data": base64.standard_b64encode(a.read()).decode()}})
            elif a.is_pdf:
                content.append({"type": "document", "title": a.name,
                                "source": {"type": "base64", "media_type": "application/pdf",
                                           "data": base64.standard_b64encode(a.read()).decode()}})
            elif a.is_3d:
                notes.append(_about_3d(a))
            elif a.is_text:
                content.append({"type": "text", "text": tr("<fichier nom=\"{0}\">\n{1}\n</fichier>", a.name, _attachment_text(a))})
            else:
                notes.append(tr("[Fichier joint non lisible par le modèle : « {0} » ({1}).]", a.name, a.mime))
        content.append({"type": "text", "text": "\n".join(notes + [text]) if notes else text})
        return {"role": "user", "content": content}

    def text_message(self, role: str, text: str) -> dict[str, Any]:
        return {"role": role, "content": [{"type": "text", "text": text or "…"}]}

    def tool_results(self, results: list[tuple[str, Any, bool]]) -> list[dict[str, Any]]:
        from .tools import to_text
        blocks = []
        for call_id, result, is_error in results:
            if isinstance(result, dict) and "__images__" in result:
                content: list[dict[str, Any]] = [{"type": "text", "text": result.get("text", "")}]
                for img in result["__images__"]:
                    content.append({"type": "image", "source": {"type": "base64", "media_type": img["media_type"],
                                                                "data": img["data"]}})
                    if img.get("caption"):
                        content.append({"type": "text", "text": tr("Légende : {0}", img['caption'])})
                blocks.append({"type": "tool_result", "tool_use_id": call_id, "content": content})
            else:
                blocks.append({"type": "tool_result", "tool_use_id": call_id, "content": to_text(result),
                               **({"is_error": True} if is_error else {})})
        return [{"role": "user", "content": blocks}]

    def complete(self, system_stable: str, system_dynamic: str, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> Turn:
        import anthropic
        client = self._client()
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 16000,
            "system": [{"type": "text", "text": system_stable, "cache_control": {"type": "ephemeral"}},
                       {"type": "text", "text": system_dynamic}],
            "messages": messages,
            "tools": tools,
        }
        if self.model.startswith(ADAPTIVE_PREFIXES):
            params["thinking"] = {"type": "adaptive"}
            if self.cfg.get("effort"):
                params["output_config"] = {"effort": self.cfg["effort"]}
        betas: list[str] = []
        if self.model in FALLBACK_MODELS:
            betas.append("server-side-fallback-2026-07-01")
            params["fallbacks"] = "default"
        try:
            if betas:
                resp = client.beta.messages.create(betas=betas, **params)
            else:
                resp = client.beta.messages.create(**params)
        except anthropic.AuthenticationError as e:
            raise ProviderError(tr("Clé API Anthropic refusée (401). Vérifiez-la dans Paramètres › IA.")) from e
        except anthropic.PermissionDeniedError as e:
            raise ProviderError(tr("Accès refusé par l'API Anthropic : {0}", e.message)) from e
        except anthropic.NotFoundError as e:
            raise ProviderError(tr("Modèle introuvable : {0}", self.model)) from e
        except anthropic.RateLimitError as e:
            raise ProviderError(tr("Limite de débit atteinte (429). Réessayez dans un instant.")) from e
        except anthropic.BadRequestError as e:
            raise ProviderError(tr("Requête refusée par l'API : {0}", e.message)) from e
        except anthropic.APIStatusError as e:
            raise ProviderError(tr("Erreur de l'API Anthropic ({0}) : {1}", e.status_code, e.message)) from e
        except anthropic.APIConnectionError as e:
            raise ProviderError(tr("Impossible de joindre l'API Anthropic (réseau).")) from e
        blocks = [b.model_dump(mode="json", exclude_none=True) for b in resp.content]
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in blocks if b.get("type") == "tool_use"]
        notice = None
        if resp.stop_reason == "refusal":
            notice = tr("Le modèle a décliné cette demande.")
            calls = []
        elif resp.stop_reason == "max_tokens":
            notice = tr("Réponse tronquée (limite de longueur atteinte).")
        if any(b.get("type") == "fallback" for b in blocks):
            notice = (notice + " " if notice else "") + tr("Réponse fournie par le modèle de repli {0}.", resp.model)
        usage = resp.usage.model_dump(mode="json", exclude_none=True) if resp.usage else {}
        return Turn({"role": "assistant", "content": blocks}, text, calls, resp.stop_reason, resp.model,
                    {k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}, notice)

    def list_models(self) -> list[str]:
        return [m.id for m in self._client().models.list()]


# ------------------------------------------------------------------ OpenAI / compatible

class OpenAIProvider(BaseProvider):
    def _client(self):
        import openai
        local = self.cfg["type"] != "openai"
        key = self.api_key(required=not local) or "not-needed"
        return openai.OpenAI(api_key=key, **rules().connection(self.cfg, self.quick))

    def user_message(self, text: str, attachments: list[Attachment]) -> dict[str, Any]:
        parts: list[dict[str, Any]] = []
        notes = []
        for a in attachments:
            if a.is_image:
                data = base64.standard_b64encode(a.read()).decode()
                parts.append({"type": "image_url", "image_url": {"url": f"data:{a.mime};base64,{data}"}})
            elif a.is_3d:
                notes.append(_about_3d(a))
            elif a.is_text:
                parts.append({"type": "text", "text": tr("<fichier nom=\"{0}\">\n{1}\n</fichier>", a.name, _attachment_text(a))})
            elif a.is_pdf:
                raise ValueError(tr("Les PDF ne sont pris en charge qu'avec le fournisseur Anthropic dans cette version."))
            else:
                notes.append(tr("[Fichier joint non lisible : « {0} ».]", a.name))
        parts.append({"type": "text", "text": "\n".join(notes + [text]) if notes else text})
        if len(parts) == 1:
            return {"role": "user", "content": parts[0]["text"]}
        return {"role": "user", "content": parts}

    def text_message(self, role: str, text: str) -> dict[str, Any]:
        return {"role": role, "content": text or "…"}

    def tool_results(self, results: list[tuple[str, Any, bool]]) -> list[dict[str, Any]]:
        from .tools import to_text
        out = []
        for call_id, result, is_error in results:
            if isinstance(result, dict) and "__images__" in result:
                result = {"text": result.get("text"), "note": tr("Ce fournisseur ne reçoit pas d'images via les outils ; "
                                                             "demandez à l'utilisateur de joindre la photo.")}
            out.append({"role": "tool", "tool_call_id": call_id,
                        "content": ("ERREUR : " if is_error else "") + to_text(result)})
        return out

    def complete(self, system_stable: str, system_dynamic: str, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> Turn:
        import openai
        client = self._client()
        oa_tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                      "parameters": t["input_schema"]}} for t in tools]
        try:
            resp = client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system_stable + "\n\n" + system_dynamic}, *messages],
                tools=oa_tools or openai.NOT_GIVEN,
            )
        except openai.AuthenticationError as e:
            raise ProviderError(tr("Clé API refusée (401).")) from e
        except openai.NotFoundError as e:
            raise ProviderError(tr("Modèle introuvable : {0}", self.model)) from e
        except openai.RateLimitError as e:
            raise ProviderError(tr("Limite de débit atteinte (429).")) from e
        except openai.BadRequestError as e:
            raise ProviderError(tr("Requête refusée : {0}", e.message)) from e
        except openai.APIStatusError as e:
            raise ProviderError(tr("Erreur du fournisseur ({0}) : {1}", e.status_code, e.message)) from e
        except openai.APIConnectionError as e:
            where = self.cfg.get("base_url") or "api.openai.com"
            raise ProviderError(tr("Impossible de joindre {0}. Le serveur local est-il démarré ?", where) if rules().LOCAL
                                else tr("{0} n'a pas répondu, ou n'est pas joignable depuis Internet.", where)) from e
        choice = resp.choices[0]
        msg = choice.message
        native: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        calls = []
        if msg.tool_calls:
            native["tool_calls"] = [tc.model_dump(mode="json", exclude_none=True) for tc in msg.tool_calls]
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {"__invalid_json__": tc.function.arguments}
                calls.append(ToolCall(tc.id, tc.function.name, args))
        usage = resp.usage.model_dump(mode="json") if resp.usage else {}
        notice = tr("Réponse tronquée (limite de longueur atteinte).") if choice.finish_reason == "length" else None
        return Turn(native, (msg.content or "").strip(), calls, choice.finish_reason, resp.model,
                    {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")},
                    notice)

    def list_models(self) -> list[str]:
        return sorted(m.id for m in self._client().models.list())


def ask_images(provider: BaseProvider, prompt: str, images: list[bytes], max_tokens: int = 800) -> str:
    """One-shot question about JPEG images (no tools, no history). Returns the text answer."""
    b64 = [base64.standard_b64encode(i).decode() for i in images]
    if isinstance(provider, AnthropicProvider):
        import anthropic
        content: list[dict[str, Any]] = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                                     "data": d}} for d in b64]
        content.append({"type": "text", "text": prompt})
        try:
            resp = provider._client().messages.create(model=provider.model, max_tokens=max_tokens,
                                                      messages=[{"role": "user", "content": content}])
        except anthropic.APIError as e:
            raise ProviderError(tr("Fournisseur IA : {0}", e)) from e
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    import openai
    parts: list[dict[str, Any]] = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{d}"}}
                                   for d in b64]
    parts.append({"type": "text", "text": prompt})
    try:
        resp = provider._client().chat.completions.create(model=provider.model, max_tokens=max_tokens,
                                                          messages=[{"role": "user", "content": parts}])
    except openai.APIError as e:
        raise ProviderError(tr("Fournisseur IA : {0}", e)) from e
    return (resp.choices[0].message.content or "").strip()


def get_provider(provider_id: str | None = None, quick: bool = False) -> BaseProvider:
    cfg = ai_config()
    pid = provider_id or cfg["default_provider"]
    pc = next((p for p in cfg["providers"] if p["id"] == pid), None)
    if not pc:
        raise ProviderError(tr("Fournisseur IA inconnu : {0}", pid))
    if not pc.get("enabled", True):
        raise ProviderError(tr("Le fournisseur « {0} » est désactivé (Paramètres › IA).", pc.get('name')))
    if pc["type"] == "anthropic":
        return AnthropicProvider(pc, quick)
    if pc["type"] in ("openai", "openai_compatible", "workshop"):       # the last one: PRINT OS Cloud, through a Bridge
        return OpenAIProvider(pc, quick)
    raise ProviderError(tr("Type de fournisseur non supporté : {0}", pc['type']))
