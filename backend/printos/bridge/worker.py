"""What the Bridge does beside its link, each in a thread of its own: films, works, the copy of the library."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("printos.bridge")
EVERY = 5.0                     # seconds between two looks, when nobody says that something changed
WAIT, LONGEST_WAIT = 5.0, 600.0  # after a cut, longer and longer


class Worker:
    name = "worker"

    def __init__(self) -> None:
        self._stop, self._wake = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._not_before, self._waited = 0.0, 0.0

    def step(self) -> bool:
        """Does what there is to do now. True: there may be more."""
        raise NotImplementedError

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"bridge-{self.name}", daemon=True)
        self._thread.start()

    def changed(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _wait_longer(self) -> None:
        self._waited = min(max(WAIT, self._waited * 2), LONGEST_WAIT)
        self._not_before = time.monotonic() + self._waited

    def _run(self) -> None:
        while not self._stop.is_set():
            again = False
            try:
                again = self.step()
            except Exception:  # noqa: BLE001 - must never take the rest down
                if not self._stop.is_set():
                    log.exception(self.name)
            if not again:
                self._wake.wait(EVERY)
            self._wake.clear()
