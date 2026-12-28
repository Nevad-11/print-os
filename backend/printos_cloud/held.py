"""Answers that last for hours: the live messages of a page, the pictures of a camera. Each holds a connection and memory for as long,
so they are counted by person: without it, one account could take all those of the service."""
from __future__ import annotations

from collections import Counter
from typing import Any, Callable

from fastapi import HTTPException, Response

from printos.core.i18n import tr

MOST = 60          # several screens in the workshop, each with every camera, still fit


class Opened:
    """Touched from the event loop only."""

    def __init__(self) -> None:
        self.by_person: Counter[str] = Counter()

    def enter(self, user: str) -> Callable[[], None]:
        """Gives what must be called at the end, once."""
        if self.by_person[user] >= MOST:
            raise HTTPException(429, tr("Trop de pages et de caméras ouvertes en même temps avec ce compte. Fermez-en quelques-unes."))
        self.by_person[user] += 1

        def leave() -> None:
            self.by_person[user] -= 1
            if not self.by_person[user]:
                del self.by_person[user]
        return leave


class Held(Response):
    """An answer, and what to do once it is over, even when it is cut before its first byte."""

    def __init__(self, inner: Response, *over: Callable[[], None]) -> None:
        super().__init__()
        self.inner, self.over = inner, over

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await self.inner(scope, receive, send)
        finally:
            for f in self.over:
                f()
