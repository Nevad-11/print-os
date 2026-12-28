"""Geometry computed by the service: each file in a process of its own, a few at a time, each workspace in its turn.

The process (printos/mesh/worker.py) receives a path and options, no secret: its environment is empty. It has a limit
of memory and of time, so the worst file costs one failed analysis.
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from printos.core import tenancy
from printos.core.i18n import get_lang, tr
from printos.core.jobs import Cancelled

log = logging.getLogger("printos.cloud.compute")
BACKEND = Path(__file__).resolve().parents[1]
SECONDS = 300
LONGEST_LINE = 64 << 20


class Turns:
    """So many at once in all, one per workspace, each workspace in turn: a long list delays its own workspace only."""

    def __init__(self, at_once: int, waiting: int) -> None:
        self.at_once, self.waiting = at_once, waiting
        self._change = threading.Condition()
        self._queues: OrderedDict[str, deque[object]] = OrderedDict()
        self._running: set[str] = set()

    def _next(self) -> str | None:
        return next((w for w in self._queues if w not in self._running), None) if len(self._running) < self.at_once else None

    def count(self) -> tuple[int, int]:
        """(running, waiting)"""
        with self._change:
            return len(self._running), sum(map(len, self._queues.values()))

    @contextmanager
    def turn(self, who: str, cancelled: Callable[[], bool]) -> Iterator[None]:
        me = object()
        with self._change:
            queue = self._queues.get(who, deque())
            if len(queue) >= self.waiting:
                raise RuntimeError(tr("Trop de calculs attendent déjà dans cet espace. Réessayez quand ils seront finis."))
            queue.append(me)
            self._queues[who] = queue
            try:
                while not (queue[0] is me and self._next() == who):
                    if cancelled():
                        raise Cancelled
                    self._change.wait(0.5)
                self._running.add(who)
            finally:
                queue.remove(me)
                if queue:
                    self._queues.move_to_end(who)
                else:
                    del self._queues[who]
                self._change.notify_all()
        try:
            yield
        finally:
            with self._change:
                self._running.discard(who)
                self._change.notify_all()


class Compute:
    """Installed in place of the engine's `mesh.service.InProcess`."""

    def __init__(self, at_once: int, memory_mb: int) -> None:
        self.memory_mb = memory_mb
        self.turns = Turns(at_once, waiting=5)
        self.closing = False
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen[bytes]] = set()

    def analyze(self, path: Path, min_wall_mm: float, progress: Any, cancelled: Callable[[], bool]) -> dict[str, Any]:
        return self._run({"do": "analyze", "path": str(path), "min_wall_mm": min_wall_mm}, progress, cancelled)

    def repair(self, path: Path, out: Path, options: Any, progress: Any, cancelled: Callable[[], bool]) -> dict[str, Any]:
        return self._run({"do": "repair", "path": str(path), "out": str(out), "options": options.model_dump()}, progress, cancelled)

    def stop(self) -> None:
        with self._lock:
            self.closing = True
            for p in self._processes:
                p.kill()

    def _run(self, request: dict[str, Any], progress: Any, cancelled: Callable[[], bool]) -> dict[str, Any]:
        def ended() -> bool:
            return self.closing or cancelled()
        with self.turns.turn(tenancy.current_id() or "", ended):
            return self._process(request | {"memory_mb": self.memory_mb, "seconds": SECONDS, "lang": get_lang()}, progress, ended)

    def _process(self, request: dict[str, Any], progress: Any, ended: Callable[[], bool]) -> dict[str, Any]:
        with self._lock:
            if self.closing:
                raise Cancelled
            p = subprocess.Popen([sys.executable, "-m", "printos.mesh.worker"], cwd=BACKEND, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MALLOC_ARENA_MAX": "2", "PYTHONDONTWRITEBYTECODE": "1"})
            self._processes.add(p)
        assert p.stdin and p.stdout
        over, until = threading.Event(), time.monotonic() + SECONDS

        def watch() -> None:
            while not over.wait(0.3):
                if ended() or time.monotonic() > until:
                    p.kill()
                    return
        watcher = threading.Thread(target=watch, daemon=True, name="compute-watch")
        watcher.start()
        answer: dict[str, Any] = {}
        try:
            try:
                p.stdin.write(json.dumps(request).encode())
                p.stdin.close()
            except BrokenPipeError:
                pass                       # it ended at once: said below
            while line := p.stdout.readline(LONGEST_LINE):
                try:
                    m = json.loads(line)
                except ValueError:         # cut by the end of the process, or longer than anything it should say
                    break
                if "p" in m:
                    progress(m["p"], m["m"])
                else:
                    answer = m
        finally:
            over.set()
            p.kill()
            p.wait()
            p.stdout.close()
            with self._lock:
                self._processes.discard(p)
        if "result" in answer:
            return answer["result"]
        if ended():
            raise Cancelled
        if answer.get("trace"):
            log.error("mesh worker failed: %s", answer["trace"])
        if answer:
            raise RuntimeError(answer["error"])
        log.warning("mesh worker ended without an answer (code %s)", p.returncode)
        raise RuntimeError(tr("Ce modèle est trop lourd ou trop endommagé pour être traité ici."))
