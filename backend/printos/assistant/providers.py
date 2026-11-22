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
from pathlib import Path
from typing import Any

from ..core.db import get_setting
from ..core.secrets import secrets_store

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
    providers = cfg.get("providers") or DEFAULT_PROVIDERS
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
    path: Path

    @property
    def is_image(self) -> bool:
        return self.mime in ("image/png", "image/jpeg", "image/webp", "image/gif")

    @property
    def is_pdf(self) -> bool:
        return self.mime == "application/pdf"

    @property
    def is_3d(self) -> bool:
        return self.path.suffix.lower() in (".stl", ".obj", ".3mf")

    @property
    def is_text(self) -> bool:
        return self.mime.startswith("text/") or self.path.suffix.lower() in (
            ".txt", ".csv", ".json", ".md", ".cfg", ".ini", ".log", ".yaml", ".yml", ".gcode", ".xml")


TEXT_LIMIT = 200_000


def _attachment_text(a: Attachment) -> str:
    data = a.path.read_bytes()
    if len(data) > TEXT_LIMIT:
        raise ValueError(f"« {a.name} » dépasse {TEXT_LIMIT // 1000} ko : trop volumineux pour être lu en entier. "
                         "Joignez un extrait (par ex. l'en-tête du G-code).")
    return data.decode("utf-8", "replace")


class ProviderError(Exception):
    pass


class BaseProvider:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.id = cfg["id"]
        self.model = cfg.get("model") or ""
        if not self.model:
            raise ProviderError(f"Aucun modèle configuré pour le fournisseur « {cfg.get('name')} » (Paramètres › IA).")

    @property
    def key(self) -> str:
        return f"{self.cfg['type']}:{self.id}:{self.model}"

    def api_key(self, required: bool = True) -> str | None:
        k = secrets_store.get(secret_name(self.id))
        if required and not k:
            raise ProviderError(f"Clé API manquante pour « {self.cfg.get('name')} » (Paramètres › IA).")
        return k


# ------------------------------------------------------------------ Anthropic

class AnthropicProvider(BaseProvider):
    def _client(self):
        import anthropic
        kwargs: dict[str, Any] = {"api_key": self.api_key(), "timeout": 600.0, "max_retries": 2}
        if self.cfg.get("base_url"):
            kwargs["base_url"] = self.cfg["base_url"]
        return anthropic.Anthropic(**kwargs)

    def user_message(self, text: str, attachments: list[Attachment]) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        notes = []
        for a in attachments:
            if a.is_image:
                content.append({"type": "image", "source": {"type": "base64", "media_type": a.mime,
                                                            "data": base64.standard_b64encode(a.path.read_bytes()).decode()}})
            elif a.is_pdf:
                content.append({"type": "document", "title": a.name,
                                "source": {"type": "base64", "media_type": "application/pdf",
                                           "data": base64.standard_b64encode(a.path.read_bytes()).decode()}})
            elif a.is_3d:
                notes.append(f"[Fichier 3D joint : « {a.name} », attachment_id={a.id}. Utilisez analyze_mesh "
                             f"avec attachment_id pour l'analyser.]")
            elif a.is_text:
                content.append({"type": "text", "text": f"<fichier nom=\"{a.name}\">\n{_attachment_text(a)}\n</fichier>"})
            else:
                notes.append(f"[Fichier joint non lisible par le modèle : « {a.name} » ({a.mime}).]")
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
                        content.append({"type": "text", "text": f"Légende : {img['caption']}"})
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
            raise ProviderError("Clé API Anthropic refusée (401). Vérifiez-la dans Paramètres › IA.") from e
        except anthropic.PermissionDeniedError as e:
            raise ProviderError(f"Accès refusé par l'API Anthropic : {e.message}") from e
        except anthropic.NotFoundError as e:
            raise ProviderError(f"Modèle introuvable : {self.model}") from e
        except anthropic.RateLimitError as e:
            raise ProviderError("Limite de débit atteinte (429). Réessayez dans un instant.") from e
        except anthropic.BadRequestError as e:
            raise ProviderError(f"Requête refusée par l'API : {e.message}") from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"Erreur de l'API Anthropic ({e.status_code}) : {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("Impossible de joindre l'API Anthropic (réseau).") from e
        blocks = [b.model_dump(mode="json", exclude_none=True) for b in resp.content]
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in blocks if b.get("type") == "tool_use"]
        notice = None
        if resp.stop_reason == "refusal":
            notice = "Le modèle a décliné cette demande."
            calls = []
        elif resp.stop_reason == "max_tokens":
            notice = "Réponse tronquée (limite de longueur atteinte)."
        if any(b.get("type") == "fallback" for b in blocks):
            notice = (notice + " " if notice else "") + f"Réponse fournie par le modèle de repli {resp.model}."
        usage = resp.usage.model_dump(mode="json", exclude_none=True) if resp.usage else {}
        return Turn({"role": "assistant", "content": blocks}, text, calls, resp.stop_reason, resp.model,
                    {k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens")}, notice)

    def list_models(self) -> list[str]:
        return [m.id for m in self._client().models.list()]


# ------------------------------------------------------------------ OpenAI / compatible

class OpenAIProvider(BaseProvider):
    def _client(self):
        import openai
        local = self.cfg["type"] == "openai_compatible"
        key = self.api_key(required=not local) or "not-needed"
        return openai.OpenAI(api_key=key, base_url=self.cfg.get("base_url") or None, timeout=600.0, max_retries=2)

    def user_message(self, text: str, attachments: list[Attachment]) -> dict[str, Any]:
        parts: list[dict[str, Any]] = []
        notes = []
        for a in attachments:
            if a.is_image:
                data = base64.standard_b64encode(a.path.read_bytes()).decode()
                parts.append({"type": "image_url", "image_url": {"url": f"data:{a.mime};base64,{data}"}})
            elif a.is_3d:
                notes.append(f"[Fichier 3D joint : « {a.name} », attachment_id={a.id}. Utilisez analyze_mesh.]")
            elif a.is_text:
                parts.append({"type": "text", "text": f"<fichier nom=\"{a.name}\">\n{_attachment_text(a)}\n</fichier>"})
            elif a.is_pdf:
                raise ValueError("Les PDF ne sont pris en charge qu'avec le fournisseur Anthropic dans cette version.")
            else:
                notes.append(f"[Fichier joint non lisible : « {a.name} ».]")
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
                result = {"text": result.get("text"), "note": "Ce fournisseur ne reçoit pas d'images via les outils ; "
                                                             "demandez à l'utilisateur de joindre la photo."}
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
            raise ProviderError("Clé API refusée (401).") from e
        except openai.NotFoundError as e:
            raise ProviderError(f"Modèle introuvable : {self.model}") from e
        except openai.RateLimitError as e:
            raise ProviderError("Limite de débit atteinte (429).") from e
        except openai.BadRequestError as e:
            raise ProviderError(f"Requête refusée : {e.message}") from e
        except openai.APIStatusError as e:
            raise ProviderError(f"Erreur du fournisseur ({e.status_code}) : {e.message}") from e
        except openai.APIConnectionError as e:
            where = self.cfg.get("base_url") or "api.openai.com"
            raise ProviderError(f"Impossible de joindre {where}. Le serveur local est-il démarré ?") from e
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
        notice = "Réponse tronquée (limite de longueur atteinte)." if choice.finish_reason == "length" else None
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
            raise ProviderError(f"Fournisseur IA : {e}") from e
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    import openai
    parts: list[dict[str, Any]] = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{d}"}}
                                   for d in b64]
    parts.append({"type": "text", "text": prompt})
    try:
        resp = provider._client().chat.completions.create(model=provider.model, max_tokens=max_tokens,
                                                          messages=[{"role": "user", "content": parts}])
    except openai.APIError as e:
        raise ProviderError(f"Fournisseur IA : {e}") from e
    return (resp.choices[0].message.content or "").strip()


def get_provider(provider_id: str | None = None) -> BaseProvider:
    cfg = ai_config()
    pid = provider_id or cfg["default_provider"]
    pc = next((p for p in cfg["providers"] if p["id"] == pid), None)
    if not pc:
        raise ProviderError(f"Fournisseur IA inconnu : {pid}")
    if not pc.get("enabled", True):
        raise ProviderError(f"Le fournisseur « {pc.get('name')} » est désactivé (Paramètres › IA).")
    if pc["type"] == "anthropic":
        return AnthropicProvider(pc)
    if pc["type"] in ("openai", "openai_compatible"):
        return OpenAIProvider(pc)
    raise ProviderError(f"Type de fournisseur non supporté : {pc['type']}")
