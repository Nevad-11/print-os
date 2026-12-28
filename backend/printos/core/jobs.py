"""Background job runner for long tasks (3D analysis, simulation, backups).

Jobs run in a bounded thread pool; progress is pushed to the UI over SSE and
can be polled at /api/jobs/{id}.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from . import tenancy
from .events import bus
from .i18n import tr

log = logging.getLogger("printos.jobs")


class Cancelled(Exception):
    """Raised by a job that stops because it was asked to."""


@dataclass
class Job:
    id: str
    kind: str
    label: str
    status: str = "queued"  # queued | running | done | error | cancelled
    progress: float = 0.0
    message: str = ""
    result: Any = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_requested: bool = False
    future: Future | None = None                       # not public
    workspace: str | None = None                       # whose job it is (cloud); not public
    on_cancelled: Callable[[], None] | None = None     # cancelled before it ran: clean up

    def public(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("id", "kind", "label", "status", "progress", "message",
                                              "result", "error", "created_at", "finished_at")}


class JobContext:
    def __init__(self, job: Job, mgr: "JobManager") -> None:
        self.job, self._mgr = job, mgr

    def progress(self, value: float, message: str = "") -> None:
        self.job.progress = max(0.0, min(1.0, value))
        if message:
            self.job.message = message
        self._mgr._push(self.job)

    @property
    def cancelled(self) -> bool:
        return self.job.cancel_requested


class JobManager:
    # kinds with their own queue: slices run one at a time and can last long; waiting for one must not
    # hold a worker of the shared pool (3D analysis, backups, transfers would wait behind it)
    OWN_POOLS = {"slice": 1, "cloud-print": 2}       # the second one waits for the Internet connection

    def __init__(self, workers: int = 2) -> None:
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._workers = workers
        self._own = {k: ThreadPoolExecutor(max_workers=n, thread_name_prefix=f"job-{k}") for k, n in self.OWN_POOLS.items()}
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(self, kind: str, label: str, fn: Callable[[JobContext], Any],
               on_cancelled: Callable[[], None] | None = None) -> Job:
        """on_cancelled runs when the job is cancelled while still waiting (fn is then never called)."""
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, label=label, workspace=tenancy.current_id(),
                  on_cancelled=on_cancelled)
        own = kind in self._own
        with self._lock:
            busy = [j for j in self._jobs.values() if j.status in ("queued", "running")
                    and (j.kind == kind if own else j.kind not in self._own)]
            if len(busy) >= (self.OWN_POOLS[kind] if own else self._workers):
                mine = [j.label for j in busy if j.workspace == job.workspace]   # never another workspace's names
                job.message = tr("En attente : {0} tâche(s) déjà en cours ({1})", len(busy), ', '.join(mine[:3]))
            self._jobs[job.id] = job
            self._gc()
        job.future = (self._own[kind] if own else self._pool).submit(tenancy.bind(self._run), job, fn)
        self._push(job)
        return job

    def widen(self, workers: int) -> None:
        """For a server, whose jobs mostly wait for their turn elsewhere (printos_cloud/compute.py)."""
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._workers = workers

    def run_sync(self, kind: str, label: str, fn: Callable[[JobContext], Any]) -> Any:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, label=label)
        self._run(job, fn)
        if job.status == "error":
            raise RuntimeError(job.error)
        return job.result

    def get(self, job_id: str) -> Job | None:
        j = self._jobs.get(job_id)
        return j if j and j.workspace == tenancy.current_id() else None

    def list(self) -> list[Job]:
        mine = tenancy.current_id()
        return sorted((j for j in self._jobs.values() if j.workspace == mine), key=lambda j: j.created_at, reverse=True)

    def cancel(self, job_id: str) -> bool:
        j = self.get(job_id)
        if not j or j.status not in ("queued", "running"):
            return False
        j.cancel_requested = True
        if j.future is not None and j.future.cancel():   # still waiting: ends now, not when a worker is free
            self._cancelled(j)
        return True

    def _cancelled(self, job: Job) -> None:
        job.status, job.finished_at = "cancelled", time.time()
        if job.on_cancelled:
            try:
                job.on_cancelled()
            except Exception:  # noqa: BLE001
                log.exception("job %s: clean-up after cancellation failed", job.id)
        self._push(job)

    def _run(self, job: Job, fn: Callable[[JobContext], Any]) -> None:
        if job.cancel_requested:          # cancelled while waiting in the queue
            self._cancelled(job)
            return
        job.status = "running"
        job.message = ""
        self._push(job)
        try:
            job.result = fn(JobContext(job, self))
            job.status = "cancelled" if job.cancel_requested else "done"
            job.progress = 1.0
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:  # noqa: BLE001
            # expected failures carry a message written for the user; others keep their type for diagnosis
            plain = (isinstance(e, (ValueError, RuntimeError)) or getattr(e, "for_user", False)) and str(e)
            if job.cancel_requested and plain:
                log.info("job %s cancelled: %s", job.id, e)
            else:
                log.error("job %s failed: %s", job.id, traceback.format_exc())
            job.status, job.error = "error", str(e) if plain else f"{type(e).__name__}: {e}"
        finally:
            job.finished_at = time.time()
            self._push(job)

    def _push(self, job: Job) -> None:
        data = job.public()
        # Results can be large (analysis report); the UI fetches them on demand.
        data["result"] = None
        bus.broadcast({"type": "job", "job": data})

    def _gc(self) -> None:
        cutoff = time.time() - 6 * 3600
        for jid in [j.id for j in self._jobs.values() if j.finished_at and j.finished_at < cutoff]:
            self._jobs.pop(jid, None)


jobs = JobManager()
