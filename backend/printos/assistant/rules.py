"""What the assistant may do here, at whose expense, and where it works.

On the desktop it works for the person who owns the workshop: every tool is there, nothing is counted, and a request
waits for its answer. PRINT OS Cloud installs rules of its own (printos_cloud/assistant.py): the tools this person's
role allows, what the workspace may spend, which servers may be called, and answers written in the background.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from ..core.events import bus
from ..core.i18n import tr


class Place:
    """The right to answer in one conversation: one answer at a time there. Two of them, or a double click on a
    confirmation, would run the same actions twice and mix their steps."""
    _busy: set[int] = set()
    _lock = threading.Lock()

    def __init__(self, conv_id: int) -> None:
        with Place._lock:
            if conv_id in Place._busy:
                raise ValueError(tr("Une réponse est déjà en cours dans cette conversation."))
            Place._busy.add(conv_id)
        self.conv_id = conv_id

    def leave(self) -> None:
        with Place._lock:
            Place._busy.discard(self.conv_id)

    def run(self, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Does it, gives the place back, and says so to the pages that show this conversation."""
        try:
            return work()
        finally:
            self.leave()
            changed(self.conv_id)


def working(conv_id: int) -> bool:
    return conv_id in Place._busy


def changed(conv_id: int) -> None:
    """Which conversation has something new. Not what: every page of the workshop hears it."""
    bus.broadcast({"type": "assistant", "conversation_id": conv_id})


class Rules:
    LOCAL = True                       # a server of this computer may be called
    MAX_ATTACHMENT = 30 << 20
    MAX_HISTORY = 30_000_000           # characters of one conversation, all sent again at each step; providers refuse more
    place: Callable[[int], Place] = Place

    def tools(self) -> set[str] | None:
        """Names of the tools offered to this person, now. None: all of them."""
        return None

    def note(self) -> str:
        """What the model must know about where it works."""
        return ""

    def admit(self) -> None:
        """A new message of this person, about to be recorded. Raises when they may not send one."""

    def before_request(self) -> None:
        """Before each call of the provider. Raises ProviderError when this person may not ask any more."""

    def spent(self, usage: dict[str, Any]) -> None:
        """What the provider says a call used."""

    def connection(self, cfg: dict[str, Any], quick: bool = False) -> dict[str, Any]:
        """How the provider's library connects. `quick`: someone waits for this answer in the settings."""
        return {"base_url": cfg.get("base_url") or None, "timeout": 600.0, "max_retries": 2}

    def providers(self) -> list[dict[str, Any]]:
        """Those shown before anyone set anything."""
        from .providers import DEFAULT_PROVIDERS
        return DEFAULT_PROVIDERS

    def workshop_plan(self) -> dict[str, Any]:
        from ..modules import planner
        return planner.compute(budget=3000)

    def explain(self, e: Exception) -> str:
        """An error of a tool, as the model and the person read it."""
        return f"{type(e).__name__}: {e}"


_rules = Rules()


def rules() -> Rules:
    return _rules


def set_rules(r: Rules | None) -> None:
    global _rules
    _rules = r or Rules()
