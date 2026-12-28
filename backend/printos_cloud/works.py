"""Works carried out by a computer of the workshop: slicing with its OrcaSlicer, simulation with its CalculiX.

The engine asks (`slicing_jobs.elsewhere`, `simulation.runs`), a Bridge computes, and what comes out is kept here with the other files of
the workspace. One row of cloud.works follows each request, so nothing depends on this process staying up: the Bridge
fetches the models, brings up the results and says how it ended, each time with a signed request. The outcome counts
once, and only while the row says "running": a work cancelled meanwhile leaves nothing. What each kind of work changes
in the workspace is said by its own object (`Slicings` below, simulations.py).
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from printos.bridge import protocol as p
from printos.core import db as engine_db
from printos.core import files, tenancy
from printos.core.db import now
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.modules import registry
from printos.printers.adapters import AdapterError
from printos.slicing.base import PRESET_TYPES, SlicerError
from printos.slicing.jobs import folder, slicing_jobs

from .access import plan_of
from .context import Service, service
from .entitlements import MB, LimitReached, require_room
from .prints import NoAnswer, signed_content
from .simulations import Simulations

if TYPE_CHECKING:
    from .bridges import Hub, Link

log = logging.getLogger("printos.cloud.works")
public = APIRouter()              # /api/bridge/works/…   called by the Bridge itself
AT_ONCE = 20                      # of a workspace, waiting included
LATE = 24 * 3600.0                # seconds before a work without an outcome is given up
WRITTEN_EVERY = 2.0
_NOT_EXPECTED = N_("Ce calcul a été annulé ou n'est plus attendu.")
_PARTS = {"wait": (0.0, 0.0), "fetch": (0.0, 0.05), "run": (0.05, 0.85), "send": (0.9, 0.1)}      # step -> (from, how much) of the whole


@dataclass
class _Now:
    kind: str
    row_id: int | None
    step: str = "wait"
    far: float = 0.0
    message: str | None = None
    started: bool = False
    written: float = 0.0


Parts = dict[str, tuple[Path, str, int]]          # name -> (where it was received, SHA-256, size)


class Slicings:
    """A slicing: its record is the engine's own (slice_jobs), which the page reads."""

    def __init__(self, s: Service) -> None:
        self.s = s

    def asked(self, c: Any, work: str, row_id: int) -> None:
        c.execute("UPDATE workshop.slice_jobs SET job_id = %s WHERE id = %s", (work, row_id))

    def moved(self, c: Any, work: str, row_id: int, far: float, said: str, running: bool) -> None:
        """Only while it is under way: a cancelled one stays as it is."""
        c.execute("UPDATE slice_jobs SET progress = ?, message = ? WHERE id = ? AND job_id = ? AND status IN ('queued','running')", (far, said[:200], row_id, work))
        if running:
            c.execute("UPDATE slice_jobs SET status = 'running', started_at = ? WHERE id = ? AND job_id = ? AND status = 'queued'", (now(), row_id, work))

    def failed(self, r: dict[str, Any], error: str, code: int | None = None, details: str | None = None) -> None:
        if registry.slice_jobs.find(r["row_id"]):
            slicing_jobs.failed(r["row_id"], error, code, details)

    def cancel(self, r: dict[str, Any]) -> None:
        slicing_jobs.cancel(r["row_id"])                 # comes back to Works.cancel

    @staticmethod
    def fits(parts: Parts, outcome: p.SliceOutcome) -> bool:
        plates = [x.index for x in outcome.plates]
        return len(set(plates)) == len(plates) and all(f"plate_{i}.gcode" in parts for i in plates)

    def keep(self, c: Any, work: str, r: dict[str, Any], parts: Parts, outcome: p.SliceOutcome) -> dict[str, Any]:
        jid = r["row_id"]
        if not registry.slice_jobs.find(jid):
            raise LookupError
        for name, (part, sha256, _) in parts.items():
            self.s.files.put(f"{folder(jid)}/out/{name}", part, sha256=sha256)
        registry.slice_jobs.update(jid, {"engine_version": outcome.engine_version}, c)
        has = parts.keys()
        return slicing_jobs.conclude(jid, [{
            "index": x.index, "gcode": f"plate_{x.index}.gcode", "statistics": s if (s := f"plate_{x.index}.statistics.json") in has else None,
            "size": parts[f"plate_{x.index}.gcode"][2], "summary": x.summary.model_dump()} for x in sorted(outcome.plates, key=lambda x: x.index)],
            "project.3mf" if "project.3mf" in has else None, "settings.json" if "settings.json" in has else None, list(outcome.warnings))


class Works:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self.simulations = Simulations(s, self)
        self.kinds: dict[str, Any] = {"slice": Slicings(s), "simulate": self.simulations}
        self._now: dict[str, _Now] = {}
        self._busy: set[str] = set()                 # Bridges a request is being answered for
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- for the engine (slicing_jobs.elsewhere)
    def slice(self, job: dict[str, Any]) -> None:
        jid = job["id"]
        try:
            order = slicing_jobs.order(job)
            link, _ = self.s.computers.slicer()
            models = [(registry.models.get(m["model_id"]), m["copies"]) for m in job["models"]]
            inputs, given = self.inputs([(f"files/{m['file_path']}", m["name"], copies) for m, copies in models], {f"files/{m['file_path']}": m.get("sha256") for m, _ in models})
            spec = p.SliceSpec(models=given, orient=order.options["orient"], allow_rotations=order.options["allow_rotations"], export_3mf=order.options["export_3mf"],
                               **{t: p.WorkPreset(name=x.name, inherits=x.inherits, values=x.values) for t, x in order.presets.items() if t in PRESET_TYPES})  # type: ignore[arg-type]
        except ValidationError as e:
            slicing_jobs.failed(jid, tr("Ce tranchage ne peut pas être envoyé à l'atelier."))
            raise ValueError(tr("Ce tranchage ne peut pas être envoyé à l'atelier.")) from e
        except (AdapterError, SlicerError, ValueError) as e:
            slicing_jobs.failed(jid, str(e))
            raise
        slicing_jobs.clear(jid)
        self.start(link, "slice", jid, tr("Tranchage : {0}", job["name"]), job["name"], inputs, spec)

    def cancel(self, job: dict[str, Any]) -> None:
        with engine_db.transaction() as c:
            r = c.execute("UPDATE cloud.works SET status = 'cancelled', finished_at = now() WHERE kind = 'slice' AND row_id = ? AND status = 'running' "
                          "RETURNING id, device_id", (job["id"],)).fetchone()
            if r or slicing_jobs.get(job["id"])["status"] in ("queued", "running"):       # not one that ended this instant
                slicing_jobs.cancelled(job["id"])
        if r:
            self._stop(r["id"], r["device_id"])

    def cancel_work(self, work: str) -> None:
        """One that has no record of its own."""
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            r = c.execute("UPDATE cloud.works SET status = 'cancelled', finished_at = now() WHERE id = %s AND status = 'running' RETURNING device_id", (work,)).fetchone()
        if r:
            self._stop(work, r["device_id"])

    def _stop(self, work: str, device: str) -> None:
        t = tenancy.current()
        assert t
        self._drop(device, work)
        self._told(work)
        self.hub.tell(t.id, device, "work.cancel", {"job": work}, t.user_id)

    @staticmethod
    def inputs(models: list[tuple[str, str, int]], known: dict[str, str | None] | None = None) -> tuple[list[dict[str, Any]], list[p.WorkFile]]:
        """(file, name, copies) of each model -> what is kept of them here, and what the Bridge is told. `known`: SHA-256."""
        inputs, given = [], []
        with engine_db.connect() as c:
            sizes = {key: c.execute("SELECT size FROM files WHERE key = ?", (key,)).fetchone() for key, _, _ in models}
        for key, name, copies in models:
            if sizes[key] is None:
                raise ValueError(tr("Fichier du modèle « {0} » introuvable", name))
            digest = (known or {}).get(key)
            if not digest:
                with files.store().open(key) as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
            try:
                given.append(p.WorkFile(name=name[:200], format=key.rpartition(".")[2].lower(), size=sizes[key][0], sha256=digest, copies=copies))  # type: ignore[arg-type]
            except ValidationError:
                raise ValueError(tr("« {0} » n'est pas un modèle 3D que l'atelier peut lire.", name)) from None
            inputs.append({"key": key, "size": sizes[key][0]})
        return inputs, given

    def start(self, link: "Link", kind: str, row_id: int | None, label: str, name: str, inputs: list[dict[str, Any]], spec: Any, about: dict[str, Any] | None = None) -> str:
        """Written down, then asked. When the Bridge refuses, the reason is raised once everything says so."""
        t, work = tenancy.current(), str(uuid.uuid4())
        assert t
        try:
            if len(spec.model_dump_json()) > p.MAX_SPEC:
                raise ValueError(tr("Trop de réglages modifiés pour ce tranchage."))
            with self.s.db.tx(workspace=t.id, user=t.user_id) as c:
                if c.execute("SELECT count(*) AS n FROM cloud.works WHERE status = 'running'").fetchone()["n"] >= AT_ONCE:
                    raise ValueError(tr("Trop de calculs attendent déjà dans cet espace. Réessayez quand ils seront finis."))
                c.execute("INSERT INTO cloud.works(id, device_id, user_id, kind, row_id, label, inputs, about) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                          (work, link.device_id, t.user_id, kind, row_id, label[:300], Jsonb(inputs), Jsonb(about) if about else None))
                self.kinds[kind].asked(c, work, row_id)
        except UniqueViolation:                       # asked twice at the same time: the other one goes on
            raise ValueError(tr("Ce tranchage est déjà lancé")) from None
        except ValueError as e:
            self.kinds[kind].failed({"row_id": row_id}, str(e))
            raise
        self._told(work, over=False)
        try:
            self.hub.ask(t.id, link.device_id, "work.start", {"job": work, "label": name[:200], "spec": spec.model_dump()}, t.user_id)
        except AdapterError as e:
            # a Bridge that did receive it is now refused the models
            why = tr("Le Bridge n'a pas répondu.") if isinstance(e, NoAnswer) else str(e)
            self._close(work, why)
            raise AdapterError(why) from None
        return work

    # ---------------------------------------------------------------- as the engine's own jobs
    def _rows(self, where: str, params: tuple[Any, ...] = (), n: int = 1) -> list[dict[str, Any]]:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            rows = c.execute(f"SELECT id, kind, label, status, message, result, extract(epoch FROM created_at)::float8 AS created_at, "
                             f"extract(epoch FROM finished_at)::float8 AS finished_at FROM cloud.works WHERE {where} ORDER BY created_at DESC LIMIT {n}", params).fetchall()
        return [self._public(r) for r in rows]

    def _public(self, r: dict[str, Any]) -> dict[str, Any]:
        far, message = 1.0, r["message"]
        if r["status"] == "running":
            now = self._now.get(r["id"]) or _Now(r["kind"], None)
            far, message = self._where(now)
        return {"id": r["id"], "kind": r["kind"], "label": r["label"], "status": "error" if r["status"] == "failed" else r["status"], "progress": far,
                "message": message or "", "result": r["result"], "error": r["message"] if r["status"] == "failed" else None,
                "created_at": r["created_at"], "finished_at": r["finished_at"]}

    @staticmethod
    def _where(now: _Now) -> tuple[float, str]:
        start, size = _PARTS[now.step]
        said = {"wait": tr("En attente : un autre calcul est en cours dans l'atelier"), "fetch": tr("Réception des modèles dans l'atelier…"),
                "run": now.message or "", "send": tr("Envoi des résultats vers l'espace…")}[now.step]
        return round(start + size * now.far, 3), said

    def get(self, work: str) -> dict[str, Any] | None:
        return next(iter(self._rows("id::text = %s", (work,))), None)

    def recent(self) -> list[dict[str, Any]]:
        return self._rows("created_at > now() - interval '1 day'", n=50)

    def cancel_job(self, work: str) -> bool:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            r = c.execute("SELECT id, kind, row_id FROM cloud.works WHERE id::text = %s AND status = 'running'", (work,)).fetchone()
        if r is None:
            return False
        self.kinds[r["kind"]].cancel(r)
        return True

    def _told(self, work: str, over: bool = True) -> None:
        if over:
            self._now.pop(work, None)
        for r in self._rows("id = %s", (work,)):
            bus.broadcast({"type": "job", "job": r})

    # ---------------------------------------------------------------- how it ends
    def _close(self, work: str, error: str, code: int | None = None, details: str | None = None) -> bool:
        """Without an outcome. False: it ended before."""
        with engine_db.transaction() as c:
            r = c.execute("UPDATE cloud.works SET status = 'failed', message = ?, finished_at = now() WHERE id = ? AND status = 'running' RETURNING kind, row_id, device_id",
                          (error, work)).fetchone()
            if r:
                self.kinds[r["kind"]].failed(dict(r), error, code, details)
        if r:
            self._drop(r["device_id"], work)
            self._told(work)
        return r is not None

    def _give_up(self, where: str, params: tuple[Any, ...], message: str) -> int:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            rows = c.execute(f"SELECT id FROM cloud.works WHERE status = 'running' AND {where}", params).fetchall()
        return sum(self._close(r["id"], message) for r in rows)

    def bridge_gone(self, device_id: str) -> None:
        """Its association ended: it will not be heard again."""
        self._give_up("device_id = %s", (device_id,), tr("Le Bridge a été retiré de cet espace."))

    def late(self) -> int:
        return self._give_up("created_at < now() - make_interval(secs => %s)", (LATE,), tr("Le Bridge n'a plus donné de nouvelles."))

    # ---------------------------------------------------------------- what the Bridge reports
    def progress(self, link: "Link", m: p.WorkProgress) -> None:
        here = self._now.get(m.job)
        if here is None:
            with self.s.db.tx(workspace=link.workspace_id) as c:
                r = c.execute("SELECT kind, row_id FROM cloud.works WHERE id = %s AND device_id = %s AND status = 'running'", (m.job, link.device_id)).fetchone()
            if r is None:
                return
            here = self._now[m.job] = _Now(r["kind"], r["row_id"])
        here.step, here.far, here.message = m.step, m.progress, m.message
        self._told(m.job, over=False)
        if (m.step == "run" and not here.started) or time.monotonic() - here.written > WRITTEN_EVERY:
            here.written, here.started = time.monotonic(), here.started or m.step == "run"
            far, said = self._where(here)
            with engine_db.transaction() as c:
                self.kinds[here.kind].moved(c, m.job, here.row_id, far, said, here.started)

    # ---------------------------------------------------------------- its files, fetched and brought up
    @contextmanager
    def _alone(self, device_id: str) -> Iterator[None]:
        with self._lock:
            if device_id in self._busy:              # its earlier request was cut, but goes on here
                raise HTTPException(503, tr("Une demande de ce Bridge est déjà en cours."))
            self._busy.add(device_id)
        try:
            yield
        finally:
            with self._lock:
                self._busy.discard(device_id)

    @contextmanager
    def _working_for(self, d: dict[str, Any], user_id: str | None = None) -> Iterator[None]:
        """`user_id`: who asked, when what comes out is theirs only."""
        t = self.s.background_tenant(d["workspace_id"])
        if t is None:
            raise HTTPException(409, tr(_NOT_EXPECTED))
        with tenancy.use(replace(t, user_id=user_id)):
            yield

    def _expected(self, d: dict[str, Any], work: str) -> dict[str, Any]:
        with self.s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
            r = c.execute("SELECT id, kind, row_id, user_id::text, inputs, outputs, about FROM cloud.works WHERE id::text = %s AND device_id = %s AND status = 'running'", (work, d["id"])).fetchone()
        if r is None:
            raise HTTPException(409, tr(_NOT_EXPECTED))
        return r

    def _part(self, d: dict[str, Any], work: str, name: str, sha256: str) -> Path:
        return self.s.files.incoming() / f".upload-work-{d['id']}-{work}-{sha256[:16]}-{name}"

    def _drop(self, device_id: str, work: str = "", but: set[Path] = frozenset()) -> None:  # type: ignore[assignment]
        for f in self.s.files.incoming().glob(f".upload-work-{device_id}-{work}*"):
            if f not in but:
                f.unlink(missing_ok=True)

    def input(self, d: dict[str, Any], work: str, n: int) -> Response:
        inputs = self._expected(d, work)["inputs"]
        if n >= len(inputs) or not self.s.files.contents.exists(f"{d['workspace_id']}/{inputs[n]['key']}"):
            self._deleted(d, work)
        return self.s.files.contents.response(f"{d['workspace_id']}/{inputs[n]['key']}", "application/octet-stream", {"Cache-Control": "no-store"})

    def _deleted(self, d: dict[str, Any], work: str) -> None:
        with self._working_for(d):
            self._close(work, tr("Le modèle n'existe plus."))
        raise HTTPException(409, tr(_NOT_EXPECTED))

    def announce(self, d: dict[str, Any], work: str, body: p.Outputs) -> dict[str, Any]:
        with self._alone(d["id"]):
            r = self._expected(d, work)
            if len({f.name for f in body.files}) < len(body.files) or any(f.size > p.output_room(r["kind"], f.name) for f in body.files):
                raise HTTPException(422, tr("Résultat non valide"))
            parts = {f.name: self._part(d, work, f.name, f.sha256) for f in body.files}
            self._drop(d["id"], but=set(parts.values()))
            full = None
            with self.s.db.tx(workspace=d["workspace_id"]) as c:
                plan, organization = plan_of(c, d["workspace_id"], self.s.plans)
                try:
                    require_room(c, plan, "storage_mb", organization, sum(f.size for f in body.files) / MB)
                    c.execute("UPDATE cloud.works SET outputs = %s WHERE id = %s AND status = 'running'",
                              (Jsonb({f.name: {"size": f.size, "sha256": f.sha256} for f in body.files}), work))
                except LimitReached as e:
                    full = str(e)
            if full:
                self._no_room(d, work, full)
            return {"received": {n: part.stat().st_size if part.is_file() else 0 for n, part in parts.items()}}

    def _no_room(self, d: dict[str, Any], work: str, why: str) -> None:
        with self._working_for(d):
            self._close(work, why)
        raise HTTPException(402, why)

    def add(self, d: dict[str, Any], work: str, name: str, offset: int, data: bytes) -> dict[str, Any]:
        """Takes the piece if it is the next one; tells in any case where the file goes on."""
        with self._alone(d["id"]):
            f = (self._expected(d, work)["outputs"] or {}).get(name)
            if f is None:
                raise HTTPException(422, tr("Résultat non valide"))
            part = self._part(d, work, name, f["sha256"])
            have = part.stat().st_size if part.is_file() else 0
            if offset == have and have + len(data) <= f["size"]:
                with open(part, "ab") as out:
                    out.write(data)
                have += len(data)
            return {"received": have}

    def end(self, d: dict[str, Any], work: str, body: p.WorkEnd) -> dict[str, Any]:
        with self._alone(d["id"]):
            r = self._expected(d, work)
            if body.outcome is None:
                with self._working_for(d):
                    self._close(work, body.error or "", body.code, body.details)
                return {"received": True}
            parts = self._whole(d, work, r["outputs"] or {})
            if body.outcome.kind != r["kind"] or not self.kinds[r["kind"]].fits(parts, body.outcome):
                raise HTTPException(422, tr("Résultat non valide"))
            try:
                with self._working_for(d, r["user_id"]), engine_db.transaction() as c:
                    self._keep(c, work, r, parts, body.outcome)
                    engine_db.after_commit(lambda: self._told(work))
            except LimitReached as e:                # something else took the room meanwhile
                self._no_room(d, work, str(e))
            except LookupError:
                self._deleted(d, work)
            self._drop(d["id"], work)
        return {"received": True}

    def _whole(self, d: dict[str, Any], work: str, outputs: dict[str, Any]) -> Parts:
        out = {}
        for name, f in outputs.items():
            part = self._part(d, work, name, f["sha256"])
            good = part.is_file() and part.stat().st_size == f["size"]
            if good:
                with open(part, "rb") as fh:
                    good = hashlib.file_digest(fh, "sha256").hexdigest() == f["sha256"]
            if not good:
                part.unlink(missing_ok=True)
                raise HTTPException(422, tr("Le résultat reçu n'est pas celui qui était annoncé."))
            out[name] = (part, f["sha256"], f["size"])
        return out

    def _keep(self, c: Any, work: str, r: dict[str, Any], parts: Parts, outcome: Any) -> None:
        """The files, the record that names them and the end of the work, or nothing of it. LookupError: nothing needs it any more."""
        if c.execute("SELECT 1 FROM cloud.works WHERE id = ? AND status = 'running' FOR UPDATE", (work,)).fetchone() is None:
            raise HTTPException(409, tr(_NOT_EXPECTED))          # cancelled this instant
        result = self.kinds[r["kind"]].keep(c, work, r, parts, outcome)
        c.execute("UPDATE cloud.works SET status = 'done', result = ?::jsonb, finished_at = now() WHERE id = ?", (json.dumps(result), work))


# ------------------------------------------------------------------ called by the Bridge

async def _asked(request: Request, s: Service, work: str, step: str) -> tuple[dict[str, Any], bytes]:
    return await signed_content(request, s, "work", p.signed_work, work, step)


def _read(model: Any, data: bytes) -> Any:
    try:
        return model.model_validate_json(data)
    except ValidationError as e:
        log.warning("result refused: %s", e.errors(include_input=False, include_url=False)[:3])
        raise HTTPException(422, tr("Résultat non valide")) from None


@public.get("/works/{work}/inputs/{n}")
async def work_input(work: str, n: int, request: Request, s: Service = Depends(service)) -> Response:
    d, _ = await _asked(request, s, work, f"inputs/{n}")
    return await run_in_threadpool(s.hub.works.input, d, work, n)


@public.post("/works/{work}/announce")
async def work_announce(work: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, work, "announce")
    return await run_in_threadpool(s.hub.works.announce, d, work, _read(p.Outputs, data))


@public.put("/works/{work}/outputs/{name}/{offset}")
async def work_output(work: str, name: str, offset: int, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, work, f"outputs/{name}/{offset}")
    return await run_in_threadpool(s.hub.works.add, d, work, name, offset, data)


@public.post("/works/{work}/end")
async def work_end(work: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, work, "end")
    return await run_in_threadpool(s.hub.works.end, d, work, _read(p.WorkEnd, data))
