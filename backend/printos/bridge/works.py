"""Works given by the cloud (command work.start), carried out one after the other by this computer.

Refused unless the permission "computing" was given on this Bridge. A work is written down as soon as it is accepted
(store.py) and stays until the cloud has its outcome: nothing moves in the workshop, so after a cut or a restart it is
simply taken up again. The models are fetched and what comes out is brought up by signed requests (transfer.py). A
slicing waits its turn with those asked in the workshop itself.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from ..core.config import get_settings
from ..core.i18n import tr
from ..slicing.base import SlicerCancelled, SlicerError
from ..slicing.jobs import slicing_jobs
from . import computing
from . import protocol as p
from .prints import SPARE, Refused
from .store import BridgeStore
from .transfer import Refusal, ask, bring, digest, fetch, headers

log = logging.getLogger("printos.bridge")
EVERY = 5.0
WAIT, LONGEST_WAIT = 5.0, 600.0
ATTEMPTS = 3                    # results that arrived damaged
MOST = 20                       # works waiting here


class _Over(Exception):
    """This work is not wanted any more: cancelled, or the association ended."""


class _Closing(Exception):
    """PRINT OS stops: the work goes on at its next start."""


class _Forbidden(ValueError):
    """The permission was withdrawn here meanwhile."""


@dataclass
class _Now:
    job: str
    label: str
    step: str = "fetch"
    progress: float = 0.0
    message: str | None = None
    told: Any = None


class Works:
    def __init__(self, store: BridgeStore, online: Callable[[], bool]) -> None:
        self.store, self._online = store, online
        self._stop, self._wake = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._now: _Now | None = None
        self._cancelled: set[str] = set()
        self._damaged: dict[str, int] = {}
        self._not_before, self._waited = 0.0, 0.0
        self._warm = False

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bridge-works", daemon=True)
        self._thread.start()

    def changed(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            again = False
            try:
                again = self.step()
            except Exception:  # noqa: BLE001 - must never take the rest down
                if not self._stop.is_set():
                    log.exception("works")
            if not again:
                self._wake.wait(EVERY)
            self._wake.clear()

    def status(self) -> dict[str, Any]:
        """For the person in the workshop."""
        now = self._now
        return {"running": now.label if now else None, "progress": now.progress if now else None,
                "waiting": sum(w["job"] != (now.job if now else None) for w in self.store.works())}

    def progress(self, again: bool = False) -> list[p.WorkProgress]:
        """What changed since the last call."""
        now = self._now
        if now is None:
            return []
        about = (now.step, round(now.progress, 2), now.message)
        if not again and about == now.told:
            return []
        now.told = about
        return [p.WorkProgress(job=now.job, step=now.step, progress=about[1], message=now.message)]  # type: ignore[arg-type]

    # ---------------------------------------------------------------- commands
    def accept(self, a: p.WorkArgs) -> None:
        """Checks what can be checked now and writes it down. The outcome is brought to the cloud later."""
        if len(self.store.works()) >= MOST:
            raise Refused(tr("Trop de calculs attendent déjà sur cet ordinateur."))
        computing.check(a.spec)
        if shutil.disk_usage(self._folder()).free < 2 * sum(m.size for m in a.spec.models) + SPARE:
            raise Refused(tr("Espace disque insuffisant sur l'ordinateur de l'atelier."))
        self.store.add_work(a.job, a.label, a.spec.model_dump())
        self.changed()

    def cancel(self, job: str) -> None:
        self._cancelled.add(job)
        self.store.end_work(job)
        self.changed()

    # ---------------------------------------------------------------- one work
    @staticmethod
    def _folder() -> Path:
        return get_settings().sub("bridge-works")

    def _go_on(self, link: dict[str, Any], job: str) -> None:
        now = self.store.link
        if self._stop.is_set():
            raise _Closing
        if job in self._cancelled or not now or now["device_id"] != link["device_id"]:
            raise _Over
        if not self.store.policy["computing"]:
            raise _Forbidden(tr("Les calculs pour l'espace ont été arrêtés dans l'atelier."))

    def step(self) -> bool:
        """Takes the oldest work as far as it can go now. False: nothing more to do for the moment."""
        link = self.store.link
        if link and not self._warm and self.store.policy["computing"]:
            self._warm = True
            computing.warm()
        works = self.store.works() if link else []
        kept = {w["job"] for w in works}
        self._cancelled &= kept
        for d in self._folder().iterdir():
            if d.name not in kept:
                shutil.rmtree(d, ignore_errors=True)
        if not link or not works or not self._online() or time.monotonic() < self._not_before:
            return False
        w = works[0]
        job, spec = w["job"], p.WorkArgs.model_validate({"job": w["job"], "label": "", "spec": json.loads(w["spec"])}).spec
        self._now = _Now(job, w["label"])
        try:
            if w["outcome"] is None:
                end = self._carry_out(link, job, spec)
                self.store.work_ended(job, end.model_dump(exclude_none=True))
            else:
                end = p.WorkEnd.model_validate_json(w["outcome"])
            self._now.step, self._now.progress, self._now.message = "send", 0.0, None
            code = self._deliver(link, job, spec.kind, end)
        except _Closing:
            return False
        except _Over:
            code = 409
        except _Forbidden as e:                 # while its results were leaving: only this is said
            self.store.work_ended(job, {"error": str(e)})
            return True
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:       # cut, or an answer that makes no sense
            log.info("work %s: %s", job, type(e).__name__)
            code = 0
        finally:
            self._now = None
        if code in (200, 402, 404, 409):        # it has it, or does not want it any more (402: no room there, already said)
            self.store.end_work(job)
            self._damaged.pop(job, None)
        elif code == 422 and self._damaged.get(job, 0) + 1 >= ATTEMPTS:
            self.store.work_ended(job, {"error": tr("Le résultat n'a pas pu être envoyé.")})
        elif code == 422:
            self._damaged[job] = self._damaged.get(job, 0) + 1
        else:
            self._waited = min(max(WAIT, self._waited * 2), LONGEST_WAIT)
            self._not_before = time.monotonic() + self._waited
            return False
        self._waited = 0.0
        return True

    def _carry_out(self, link: dict[str, Any], job: str, spec: p.SliceSpec | p.SimulateSpec) -> p.WorkEnd:
        now, folder = self._now, self._folder() / job
        assert now
        folder.mkdir(exist_ok=True)

        def told(progress: float, message: str) -> None:
            now.step, now.progress, now.message = "run", min(1.0, max(0.0, progress)), computing.without_paths(message)[:200] or None

        def stopped() -> bool:
            try:
                self._go_on(link, job)
            except (_Closing, _Over, _Forbidden):
                return True
            return False
        try:
            self._go_on(link, job)
            models = [self._model(link, job, folder, i, m) for i, m in enumerate(spec.models)]
            with self._turn(link, job) if spec.kind == "slice" else nullcontext():
                shutil.rmtree(folder / "work", ignore_errors=True)
                return p.WorkEnd(outcome=computing.run(spec, models, folder / "work", told, stopped))
        except (httpx.HTTPError, _Closing, _Over):
            raise
        except SlicerCancelled as e:
            try:
                self._go_on(link, job)
            except _Forbidden as why:
                return p.WorkEnd(error=str(why))
            return p.WorkEnd(error=str(e))
        except (SlicerError, ValueError) as e:
            details = getattr(e, "details", None)
            return p.WorkEnd(error=computing.without_paths(str(e))[:1000], code=getattr(e, "code", None), details=details and computing.without_paths(details)[:4000])
        except Exception:  # noqa: BLE001 - the details stay in the local log
            log.exception("work %s failed", job)
            return p.WorkEnd(error=tr("Erreur interne du Bridge : voir son journal."))

    @contextmanager
    def _turn(self, link: dict[str, Any], job: str) -> Iterator[None]:
        """One slicing at a time on this computer, those of the workshop included."""
        while not slicing_jobs.slot.acquire(timeout=0.5):
            if self._now:
                self._now.step = "wait"
            self._go_on(link, job)
        try:
            yield
        finally:
            slicing_jobs.slot.release()

    # ---------------------------------------------------------------- its files
    @staticmethod
    def _request(link: dict[str, Any], job: str, step: str) -> tuple[str, Callable[[str], bytes]]:
        return p.WORK_PATH.format(job=job, step=step), lambda sha256: p.signed_work(link["cloud"], link["device_id"], job, step, sha256)

    def _model(self, link: dict[str, Any], job: str, folder: Path, n: int, m: p.WorkFile) -> Path:
        dest = folder / f"input_{n}.{m.format}"
        if dest.is_file() and digest(dest) == m.sha256:
            return dest
        part, now = dest.with_name(dest.name + ".part"), self._now
        assert now
        path, signed = self._request(link, job, f"inputs/{n}")

        def told(far: float) -> None:
            now.progress = far
        try:
            if not part.is_file() or part.stat().st_size < m.size:
                fetch(link["cloud"] + path, headers(link, signed("")), part, m.size, told, lambda: self._go_on(link, job))
        except Refusal as e:
            if e.status == 409:
                raise _Over from e
            raise
        if part.stat().st_size != m.size or digest(part) != m.sha256:
            part.unlink()
            raise ValueError(tr("Le modèle « {0} » reçu n'est pas celui qui était attendu.", m.name))
        part.replace(dest)
        return dest

    def _deliver(self, link: dict[str, Any], job: str, kind: str, end: p.WorkEnd) -> int:
        """The last answer of the cloud."""
        def post(step: str, body: Any) -> httpx.Response:
            path, signed = self._request(link, job, step)
            return ask(link, "POST", path, signed, p.dump(body).encode(), timeout=120)
        if end.outcome is not None:
            self._go_on(link, job)
            out = self._folder() / job / "work" / "out"
            files = [f for f in sorted(out.iterdir()) if f.is_file() and p.output_room(kind, f.name)] if out.is_dir() else []
            if not files:                        # emptied behind our back: computed again
                self.store.work_ended(job, None)
                return 422
            whole, before = sum(f.stat().st_size for f in files), 0
            r = post("announce", p.Outputs(files=[p.OutputFile(name=f.name, size=f.stat().st_size, sha256=digest(f)) for f in files]))
            if r.status_code != 200:
                return r.status_code
            received = r.json()["received"]
            for f in files:
                size = f.stat().st_size

                def put(have: int, piece: bytes, name: str = f.name) -> httpx.Response:
                    path, signed = self._request(link, job, f"outputs/{name}/{have}")
                    return ask(link, "PUT", path, signed, piece)

                def told(far: float, start: int = before, size: int = size) -> None:
                    if self._now:
                        self._now.progress = (start + far * size) / whole

                def go_on() -> bool:
                    self._go_on(link, job)
                    return True
                code = bring(f, int(received[f.name]), put, told, go_on)
                if code != 200:
                    return code
                before += size
        return post("end", end).status_code
