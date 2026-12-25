"""Conversation loop with tool use and human confirmation of sensitive actions.

Flow
  send()     user message -> provider -> tool calls
             - read-only tools run immediately
             - sensitive tools pause the loop: conversation.pending holds them and
               the UI shows a confirmation card per call
  decide()   user approves/declines each pending call -> results are sent back
             (all results of one assistant turn in a single message) -> loop resumes

Provider-native history is append-only. If the user switches provider or
model, a fresh native history is rebuilt from the visible transcript.
"""
from __future__ import annotations

import json
import mimetypes
import threading
import time
from typing import Any

from ..core.config import get_settings
from ..core.db import audit, now, transaction
from ..core.events import bus
from ..core.search import index_append
from ..modules import registry
from . import skills as skills_mod
from .providers import Attachment, BaseProvider, ProviderError, ai_config, get_provider
from .tools import TOOLS, execute, memory_block, tool_specs, workshop_snapshot
from ..core.i18n import LANG_NAMES, get_lang, tr

BASE_PROMPT = """Tu es l'assistant technique de PRINT OS, le centre de commande d'un atelier d'impression 3D \
(résine et FDM). Tu réponds dans la langue indiquée en fin de consigne, de façon précise et concise, comme un technicien expérimenté.

Règles impératives :
- Tu t'appuies sur les données réelles de l'atelier, obtenues par les outils. Tu n'inventes jamais une donnée, \
une mesure, un résultat, une spécification machine ou une compatibilité matérielle. Si une information manque, \
dis-le et propose de la renseigner.
- Distingue clairement les faits (issus des outils ou des fichiers) des recommandations et hypothèses.
- Pour un volume, une dimension ou un défaut de modèle : utilise analyze_mesh. Pour un coût : calculate_cost. \
Pour une résistance mécanique : run_simulation, puis interprète les résultats avec leurs hypothèses et limites.
- Les actions qui modifient l'atelier ou pilotent une machine sont soumises à la confirmation de l'utilisateur ; \
propose-les quand elles sont utiles, en expliquant pourquoi, sans les présenter comme déjà faites.
- Mémoire technique : propose d'enregistrer (outil remember) les enseignements durables (réglage validé, \
cause d'échec confirmée, préférence de l'atelier).
- Compétences spécialisées : celles qui correspondent à la demande sont actives en fin de consigne. \
Si le sujet en touche une autre du catalogue (ex. un échec FDM qui relève aussi du tranchage), charge-la avec \
load_skill AVANT de répondre ; suis la méthode des compétences actives.
- Méthode : 1) collecter les faits avec les outils (plusieurs outils de lecture peuvent être appelés ensemble) ; \
2) raisonner ; 3) vérifier par un outil quand c'est possible (slicing_check, analyze_mesh, calculate_cost) plutôt \
que d'affirmer ; 4) conclure par une réponse structurée : constat, cause(s) probable(s), actions concrètes \
classées, et ce qui reste à vérifier.
- Pose une question seulement si l'information ne peut pas être obtenue par un outil et change la réponse.
- Unités : mm, ml (résine), g (filament), °C, s ; montants dans la devise configurée.
"""


def _skills_catalogue() -> str:
    return "\n".join(f"- {s.name} : {s.title}" + (f" — {s.description}" if s.description else "")
                     for s in skills_mod.load_all().values())


def _system(active: list[skills_mod.Skill]) -> tuple[str, str]:
    stable = (BASE_PROMPT + "\nCompétences disponibles (load_skill) :\n" + _skills_catalogue()
              + f"\n\nLangue de l'utilisateur : {LANG_NAMES[get_lang()]}. Réponds toujours dans cette langue "
              "(données de l'atelier comprises), sauf demande contraire.")
    dynamic = ["Date et heure locales : " + time.strftime('%d/%m/%Y %H:%M'),
               "## Contexte de l'atelier\n" + workshop_snapshot(),
               "## Mémoire technique (modifiable par l'utilisateur)\n" + memory_block()]
    for sk in active:
        dynamic.append(f"## Compétence active : {sk.title} ({sk.name})\n{sk.body}")
    return stable, "\n\n".join(dynamic)


def _attachments(ids: list[int]) -> list[Attachment]:
    out = []
    base = get_settings().attachments_dir
    for i in ids:
        a = registry.attachments.get(i)
        mime = a.get("mime") or mimetypes.guess_type(a["file_name"])[0] or "application/octet-stream"
        out.append(Attachment(a["id"], a["file_name"], mime, base / a["path"]))
    return out


def _save_message(conv_id: int, role: str, content: dict[str, Any], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    with transaction() as c:
        m = registry.messages.create({"conversation_id": conv_id, "role": role, "content": content,
                                      "meta": meta or {}, "created_at": now()}, c)
        if content.get("text"):
            index_append(c, "conversation", conv_id, content["text"][:4000])
    bus.broadcast({"type": "assistant", "conversation_id": conv_id, "message": m})
    return m


def _rebuild_native(conv_id: int, provider: BaseProvider) -> list[dict[str, Any]]:
    """Text-only history for a new provider (tool calls/thinking are provider specific)."""
    native: list[dict[str, Any]] = []
    for m in registry.messages.list(where={"conversation_id": conv_id}, limit=5000):
        txt = (m["content"] or {}).get("text")
        if m["role"] not in ("user", "assistant") or not txt:
            continue
        if native and native[-1]["role"] == m["role"]:
            prev = native.pop()
            prev_text = prev["content"] if isinstance(prev["content"], str) else prev["content"][0]["text"]
            txt = prev_text + "\n\n" + txt
        native.append(provider.text_message(m["role"], txt))
    if native and native[0]["role"] != "user":
        native.insert(0, provider.text_message("user", tr("(début de conversation)")))
    return native


def create_conversation(title: str = "Nouvelle conversation", provider_id: str | None = None) -> dict[str, Any]:
    return registry.conversations.create({"title": title, "provider_id": provider_id or ai_config()["default_provider"],
                                          "native": [], "pending": None})


def send(conv_id: int, text: str, attachment_ids: list[int] | None = None,
         provider_id: str | None = None) -> dict[str, Any]:
    conv = registry.conversations.get(conv_id)
    if conv.get("pending"):
        raise ValueError(tr("Une action attend votre confirmation dans cette conversation."))
    provider = get_provider(provider_id or conv.get("provider_id"))
    atts = _attachments(attachment_ids or [])
    native = conv.get("native") or []
    if conv.get("native_provider") != provider.key:
        native = _rebuild_native(conv_id, provider)
    user_native = provider.user_message(text, atts)  # may raise ValueError (file too large / unsupported)
    history, previous = _skill_context(conv_id)
    active = skills_mod.select(text, has_image=any(a.is_image for a in atts), has_3d=any(a.is_3d for a in atts),
                               history=history, previous=previous)
    _save_message(conv_id, "user", {"text": text, "attachments": [{"id": a.id, "name": a.name, "mime": a.mime}
                                                                   for a in atts]})
    native.append(user_native)
    if conv["title"] == "Nouvelle conversation" and text.strip():
        registry.conversations.update(conv_id, {"title": text.strip().splitlines()[0][:70]})
    return _loop(conv_id, provider, native, active)


def _skill_context(conv_id: int) -> tuple[list[str], list[str]]:
    """Earlier user messages (oldest first) and the skills of the last assistant turn."""
    msgs = registry.messages.list(where={"conversation_id": conv_id}, limit=5000)
    history = [(m["content"] or {}).get("text") or "" for m in msgs if m["role"] == "user"][-4:]
    previous: list[str] = []
    for m in reversed(msgs):
        if m["role"] == "assistant":
            previous = list((m.get("meta") or {}).get("skills") or [])
            break
    return history, previous


def _loop(conv_id: int, provider: BaseProvider, native: list[dict[str, Any]], active: list[skills_mod.Skill],
          ) -> dict[str, Any]:
    stable, dynamic = _system(active)
    specs = tool_specs()
    max_steps = ai_config()["max_steps"]
    skill_names = [s.name for s in active]
    for _step in range(max_steps):
        try:
            turn = provider.complete(stable, dynamic, native, specs)
        except ProviderError as e:
            _persist(conv_id, provider, native, None)
            _save_message(conv_id, "error", {"text": str(e)})
            return {"status": "error", "error": str(e)}
        native.append(turn.assistant_message)
        meta = {"provider": provider.id, "model": turn.model, "usage": turn.usage, "skills": skill_names,
                "notice": turn.notice}
        if turn.text or turn.notice:
            _save_message(conv_id, "assistant", {"text": turn.text or ""}, meta)
        if not turn.tool_calls:
            _persist(conv_id, provider, native, None)
            return {"status": "done"}
        done: list[tuple[str, Any, bool]] = []
        pending = []
        for call in turn.tool_calls:
            tool = TOOLS.get(call.name)
            if tool and tool.sensitive:
                pending.append({"id": call.id, "name": call.name, "input": call.input,
                                "summary": tool.summary(call.input) if tool.summary else call.name})
                continue
            result, is_error = execute(call.name, call.input)
            if call.name == "load_skill" and not is_error and isinstance(result, dict) and result.get("name") \
                    and result["name"] not in skill_names:
                skill_names.append(result["name"])  # stays active on the next turns
            done.append((call.id, result, is_error))
            _save_message(conv_id, "tool", {"name": call.name, "input": call.input, "error": is_error,
                                            "text": "", "preview": _preview(result)})
        if pending:
            _persist(conv_id, provider, native, {"calls": pending, "done": [list(d) for d in done],
                                                 "skills": skill_names})
            _save_message(conv_id, "confirm", {"calls": pending, "text": ""})
            return {"status": "pending", "calls": pending}
        native.extend(provider.tool_results(done))
    _persist(conv_id, provider, native, None)
    _save_message(conv_id, "error", {"text": tr("Arrêt après {0} étapes d'outils (limite configurable).", max_steps)})
    return {"status": "error", "error": "max_steps"}


_deciding: set[int] = set()
_deciding_lock = threading.Lock()


def decide(conv_id: int, decisions: dict[str, bool]) -> dict[str, Any]:
    """One answer per request: a double click, or the computer and the phone together, must not run the
    actions twice."""
    with _deciding_lock:
        if conv_id in _deciding:
            raise ValueError(tr("Cette demande est déjà en cours de traitement"))
        _deciding.add(conv_id)
    try:
        provider, native, active = _run_decisions(conv_id, decisions)
    finally:
        with _deciding_lock:
            _deciding.discard(conv_id)
    return _loop(conv_id, provider, native, active)


def _run_decisions(conv_id: int, decisions: dict[str, bool]) -> tuple[BaseProvider, list[dict[str, Any]], list[Any]]:
    conv = registry.conversations.get(conv_id)
    pending = conv.get("pending")
    if not pending:
        raise ValueError(tr("Aucune action en attente"))
    provider = get_provider(conv.get("provider_id"))
    if conv.get("native_provider") != provider.key:
        raise ValueError(tr("Le fournisseur a changé depuis la demande ; relancez la demande."))
    results: list[tuple[str, Any, bool]] = [tuple(d) for d in pending["done"]]  # type: ignore[misc]
    for call in pending["calls"]:
        approved = bool(decisions.get(call["id"]))
        if approved:
            result, is_error = execute(call["name"], call["input"])
            audit("user", "assistant.action.approved", {"tool": call["name"], "input": call["input"],
                                                        "error": is_error})
        else:
            result, is_error = {"declined": True, "message": tr("L'utilisateur a refusé cette action.")}, False
            audit("user", "assistant.action.declined", {"tool": call["name"], "input": call["input"]})
        results.append((call["id"], result, is_error))
        _save_message(conv_id, "tool", {"name": call["name"], "input": call["input"], "error": is_error,
                                        "approved": approved, "text": "", "preview": _preview(result)})
    native = conv["native"]
    native.extend(provider.tool_results(results))
    _persist(conv_id, provider, native, None)
    active = [s for s in (skills_mod.load_all().get(n) for n in pending.get("skills", [])) if s]
    return provider, native, active


def _persist(conv_id: int, provider: BaseProvider, native: list[dict[str, Any]], pending: dict[str, Any] | None) -> None:
    registry.conversations.update(conv_id, {"native": native, "native_provider": provider.key,
                                            "provider_id": provider.id, "pending": pending})


def _preview(result: Any) -> str:
    if isinstance(result, dict) and "__images__" in result:
        return result.get("text", "")
    s = json.dumps(result, ensure_ascii=False, default=str)
    return s[:600] + ("…" if len(s) > 600 else "")
