"""Whose data the current code works on.

The desktop engine and the Bridge serve one workshop: there is no tenant, and everything below is a no-op.
PRINT OS Cloud serves many workspaces with the same business code: each request (or background task) runs
inside `use(tenant)`, and the few process-wide services (settings, database, events, jobs, language, secrets)
look here to know which workspace they work for. Business modules never have to pass a workspace around.

The tenant is a context variable: it follows a request into its worker thread, and code that hands work to
another thread (event bus, background jobs) carries it along with `bind()`.
"""
from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterator
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from .config import Settings


@dataclass(frozen=True)
class Tenant:
    id: str                       # workspace id
    settings: "Settings"          # its own data folder
    lang: str = "en"              # language of the person served, or of the workspace
    user_id: str | None = None    # who is acting (audit)
    timezone: str = "UTC"         # hours of the plan, days of the statistics


_current: contextvars.ContextVar[Tenant | None] = contextvars.ContextVar("printos_tenant", default=None)
_language: contextvars.ContextVar[str | None] = contextvars.ContextVar("printos_language", default=None)


def current() -> Tenant | None:
    return _current.get()


def current_id() -> str | None:
    t = _current.get()
    return t.id if t else None


def language() -> str | None:
    """Language of the person or workspace served, when this process serves several."""
    t = _current.get()
    return t.lang if t else _language.get()


def zone() -> ZoneInfo | None:
    """Time zone of the workshop. None, which `datetime` understands as such: the one of this computer."""
    t = _current.get()
    return ZoneInfo(t.timezone) if t else None


class Lock:
    """`with lock:` one at a time in each workshop, never one workspace waiting for another. Re-entrant."""

    def __init__(self) -> None:
        self._locks: dict[str | None, threading.RLock] = {}

    def __enter__(self) -> None:
        self._locks.setdefault(current_id(), threading.RLock()).acquire()

    def __exit__(self, *_: Any) -> None:
        self._locks[current_id()].release()


@contextmanager
def use_language(lang: str) -> Iterator[None]:
    token = _language.set(lang)
    try:
        yield
    finally:
        _language.reset(token)


@contextmanager
def use(tenant: Tenant | None) -> Iterator[Tenant | None]:
    token = _current.set(tenant)
    try:
        yield tenant
    finally:
        _current.reset(token)


def bind(fn: Callable[..., Any]) -> Callable[..., Any]:
    """`fn` to be called later from another thread, for the workspace served now."""
    tenant = _current.get()
    if tenant is None:
        return fn

    def run(*args: Any, **kwargs: Any) -> Any:
        with use(tenant):
            return fn(*args, **kwargs)
    return run
