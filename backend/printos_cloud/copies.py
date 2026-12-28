"""The library of a workshop's computer copied to its workspace: models, photos of prints, notes of the assistant.

An administrator asks for it here, the owner of the computer allowed it there (permission "library"), and the Bridge
goes through what it has, one thing after the other. Each record remembers where it comes from (local_rows), as those of
an import or of the journal do: asked again, a copy only brings what is new, and what was deleted here does not come
back. A photo goes with its print, so it is brought only for the prints the workspace knows. The file and the record
that names it are written together, or neither, and the storage limit is checked in the same transaction.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from starlette.concurrency import run_in_threadpool

from printos.bridge import protocol as p
from printos.core import db as engine_db
from printos.core import files, tenancy
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.modules import library, registry
from printos.printers.adapters import AdapterError

from .access import WORKSPACE, Access, plan_of
from .context import Service, User, client_ip, current_user, require, security_log, service
from .deliveries import Deliveries
from .entitlements import MB, LimitReached, hold_local_rows, require_room
from .prints import NoAnswer, read_signed, signed_content

log = logging.getLogger("printos.cloud.copies")
public = APIRouter()              # /api/bridge/copies/…   called by the Bridge itself
workspace = APIRouter()           # /api/w/{id}/cloud/copies
LATE = 7 * 86400.0                # seconds without news of the Bridge before a copy is given up
MODULE = {"model": "library", "photo": "library", "memory": "assistant"}
_NOT_EXPECTED = N_("Cette copie a été arrêtée ou n'est plus attendue.")
_NOT_ALLOWED = N_("« {0} » n'autorise pas la copie de sa bibliothèque : à activer dans l'atelier, sur cet ordinateur")
_ITEM: TypeAdapter[Any] = TypeAdapter(p.CopiedModel | p.CopiedPhoto)


class Copies(Deliveries):
    kind, not_expected = "copy", _NOT_EXPECTED

    # ---------------------------------------------------------------- asked by an administrator
    def last(self) -> dict[str, Any] | None:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            return c.execute("SELECT x.id::text, x.device_id::text AS bridge, d.name, x.what, x.status, x.message, x.total, x.done, x.counts, "
                             "extract(epoch FROM x.created_at)::float8 AS created_at, extract(epoch FROM x.finished_at)::float8 AS finished_at "
                             "FROM cloud.copies x JOIN cloud.devices d ON d.id = x.device_id ORDER BY x.created_at DESC LIMIT 1").fetchone()

    def start(self, device_id: str, what: list[p.CopyKind], user_id: str) -> None:
        ws, job = tenancy.current_id(), str(uuid.uuid4())
        link = self.hub.links.get(device_id)
        if link is None or link.workspace_id != ws:
            raise AdapterError(tr("Bridge hors ligne"))
        if not link.policy.get("library"):
            raise AdapterError(tr(_NOT_ALLOWED, link.name))
        try:
            with self.s.db.tx(workspace=ws, user=user_id) as c:
                c.execute("INSERT INTO cloud.copies(id, device_id, user_id, what) VALUES (%s, %s, %s, %s)", (job, device_id, user_id, what))
                c.execute("DELETE FROM cloud.copies WHERE status <> 'running'")          # only the last one is shown
        except UniqueViolation:
            raise ValueError(tr("Une copie est déjà en cours dans cet espace.")) from None
        try:
            r = self.hub.ask(ws, device_id, "library.copy", {"job": job, "what": what}, user_id)
        except Exception as e:
            # a Bridge that did receive it is now refused
            known = isinstance(e, AdapterError) and not isinstance(e, NoAnswer)
            why = str(e) if known else tr("Le Bridge n'a pas répondu.")
            self._close("id = %s", (job,), why)
            raise AdapterError(why) from e
        with self.s.db.tx(workspace=ws) as c:
            c.execute("UPDATE cloud.copies SET total = %s WHERE id = %s", (r.total or 0, job))
        engine_db.audit("user", "library.copy", {"bridge": link.name, "what": what})
        self._told()

    def cancel(self, job: str, user_id: str) -> None:
        ws = tenancy.current_id()
        for r in self._close("id::text = %s", (job,), None, "cancelled"):
            self.hub.tell(ws, r["device_id"], "library.stop", {"job": job}, user_id)
            engine_db.audit("user", "library.copy.stop", {"id": job})

    # ---------------------------------------------------------------- how it ends
    def _close(self, where: str, params: tuple[Any, ...], message: str | None, status: str = "failed") -> list[dict[str, Any]]:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            rows = c.execute(f"UPDATE cloud.copies SET status = %s, message = %s, offered = NULL, finished_at = now() WHERE status = 'running' AND {where} "
                             "RETURNING device_id::text", (status, message, *params)).fetchall()
        for r in rows:
            self._drop(r["device_id"])
            self._told()
        return rows

    @staticmethod
    def _told() -> None:
        """The open pages read again: once, and not at each of a thousand models."""
        bus.broadcast({"type": "copy"})

    def bridge_gone(self, device_id: str) -> None:
        self._close("device_id = %s", (device_id,), tr("Le Bridge a été retiré de cet espace."))

    def late(self) -> int:
        return len(self._close("seen_at < now() - make_interval(secs => %s)", (LATE,), tr("Le Bridge n'a plus donné de nouvelles.")))

    # ---------------------------------------------------------------- what the Bridge brings
    def _expected(self, d: dict[str, Any], job: str) -> dict[str, Any]:
        with self.s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
            r = c.execute("SELECT id::text, what, done, offered FROM cloud.copies WHERE id::text = %s AND device_id = %s AND status = 'running'", (job, d["id"])).fetchone()
        if r is None:
            self._drop(d["id"])
            raise self.refused()
        return r

    def _became(self, c: Any, job: str, number: int, what: str) -> None:
        """One more is dealt with, in the caller's transaction. Asked again because an answer was lost, it counts once."""
        r = c.raw.execute("UPDATE cloud.copies SET seen_at = now(), offered = NULL, done = greatest(done, %(n)s), counts = CASE WHEN done < %(n)s "
                          "THEN counts || jsonb_build_object(%(what)s::text, coalesce((counts->>%(what)s::text)::int, 0) + 1) ELSE counts END "
                          "WHERE id = %(id)s AND status = 'running'", {"n": number, "what": what, "id": job})
        if not r.rowcount:
            raise self.refused()                                 # stopped this instant: nothing of it is kept

    def offer(self, d: dict[str, Any], job: str, body: p.CopyOffer) -> dict[str, Any]:
        with self._alone(d["id"]):
            r, x = self._expected(d, job), body.item
            if (x.of if isinstance(x, p.LeftHere) else x.kind) not in r["what"]:
                raise HTTPException(422, tr("Résultat non valide"))
            with self._working_for(d), engine_db.transaction() as c:
                if isinstance(x, p.LeftHere):
                    state = x.why
                elif self._here(c, d, x):
                    state = "known"
                elif isinstance(x, p.CopiedNote):
                    self._remember(c, x, registry.memory.create(x.model_dump(include={"category", "content", "source", "pinned", "created_at"}), c)["id"])
                    state = "copied"
                else:
                    state = "send" if isinstance(x, p.CopiedModel) or self._print(c, d, x) else "no_print"
                if state != "send":
                    self._became(c, job, body.number, f"{x.of if isinstance(x, p.LeftHere) else x.kind}.{state}")
                    return {"state": state}
                there = isinstance(x, p.CopiedModel) and files.store().exists(self._key(x))
            part = self._receiving(d["id"], x.sha256)
            self._drop(d["id"], but={part})
            try:
                with self.s.db.tx(workspace=d["workspace_id"]) as c:
                    if not there:                                # before the file leaves the workshop
                        plan, organization = plan_of(c, d["workspace_id"], self.s.plans)
                        require_room(c, plan, "storage_mb", organization, x.size / MB)
                    c.execute("UPDATE cloud.copies SET offered = %s, seen_at = now() WHERE id = %s AND status = 'running'", (Jsonb(body.model_dump(mode="json")), job))
            except LimitReached as e:
                self._no_room(d, job, e)
            return {"state": "send", "received": x.size if there else part.stat().st_size if part.is_file() else 0}

    def _no_room(self, d: dict[str, Any], job: str, e: LimitReached) -> None:
        with self._working_for(d):
            self._close("id = %s", (job,), tr("{0} Faites de la place, puis relancez la copie : elle reprendra où elle s'est arrêtée.", str(e)))
        raise HTTPException(402, str(e))

    def add(self, d: dict[str, Any], job: str, offset: int, data: bytes) -> dict[str, Any]:
        with self._alone(d["id"]):
            x, _ = self._waited_for(d, job)
            return self._add(self._receiving(d["id"], x.sha256), x.size, offset, data)

    def _waited_for(self, d: dict[str, Any], job: str) -> tuple[Any, int]:
        offered = self._expected(d, job)["offered"]
        if offered is None:
            raise HTTPException(422, tr("Résultat non valide"))
        return _ITEM.validate_python(offered["item"]), offered["number"]

    def keep(self, d: dict[str, Any], job: str, thumbnail: bytes) -> dict[str, Any]:
        with self._alone(d["id"]):
            x, number = self._waited_for(d, job)
            part = self._receiving(d["id"], x.sha256)
            whole = self._whole(part, x.size, x.sha256)
            try:
                with self._working_for(d), engine_db.transaction() as c:
                    if self._here(c, d, x):
                        state = "known"
                    elif isinstance(x, p.CopiedModel):
                        if whole:
                            files.store().put(self._key(x), part, same=True)
                        elif not files.store().exists(self._key(x)):
                            raise HTTPException(422, tr("Le fichier reçu n'est pas celui qui était annoncé."))
                        self._model(c, d, x, thumbnail)
                        state = "copied"
                    elif pid := self._print(c, d, x):
                        data = part.read_bytes() if whole else b""
                        if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
                            raise HTTPException(422, tr("Image non valide"))
                        self._remember(c, x, library.add_photo(pid, data, x.caption, at=x.created_at)["id"])
                        state = "copied"
                    else:
                        state = "no_print"
                    self._became(c, job, number, f"{x.kind}.{state}")
            except LimitReached as e:                            # something else took the room meanwhile
                self._no_room(d, job, e)
            finally:
                part.unlink(missing_ok=True)
        return {"state": state}

    def end(self, d: dict[str, Any], job: str, body: p.CopyEnd) -> dict[str, Any]:
        with self._alone(d["id"]):
            self._expected(d, job)
            with self._working_for(d):
                self._close("id = %s", (job,), body.error, "failed" if body.error else "done")
        return {"received": True}

    # ---------------------------------------------------------------- the records
    @staticmethod
    def _key(x: p.CopiedModel) -> str:
        return f"files/{library.content_path(x.sha256, x.format)}"

    @staticmethod
    def _remember(c: Any, x: Any, row_id: int) -> None:
        c.execute("INSERT INTO local_rows(kind, ref, row_id) VALUES (?, ?, ?)", (x.kind, x.ref, row_id))

    def _here(self, c: Any, d: dict[str, Any], x: Any) -> bool:
        """This record of the workshop was brought before. So is a model that someone added here with the same content."""
        hold_local_rows(c.raw)
        r = c.execute("SELECT l.row_id, m.id FROM local_rows l LEFT JOIN models m ON l.kind = 'model' AND m.id = l.row_id "
                      "WHERE l.kind = ? AND l.ref = ? ORDER BY m.id DESC NULLS LAST LIMIT 1", (x.kind, x.ref)).fetchone()
        if not isinstance(x, p.CopiedModel):
            return r is not None
        if r is None:
            r = c.execute("SELECT id FROM models WHERE sha256 = ? AND NOT EXISTS (SELECT 1 FROM local_rows l WHERE l.kind = 'model' AND l.row_id = models.id) "
                          "ORDER BY id LIMIT 1", (x.sha256,)).fetchone()
            if r is None:
                return False
            self._remember(c, x, r["id"])
        if r["id"]:
            self._made_from(c, d, x, r["id"])
        return True

    @staticmethod
    def _made_from(c: Any, d: dict[str, Any], x: p.CopiedModel, model_id: int) -> None:
        """Its prints that came without it, by the journal or an import."""
        c.raw.execute("UPDATE workshop.prints t SET model_id = %s WHERE model_id IS NULL AND id IN (SELECT row_id FROM workshop.local_rows WHERE kind = 'print' AND ref = ANY (%s)) "
                      "AND NOT EXISTS (SELECT 1 FROM workshop.device_printers p WHERE p.printer_id = t.printer_id AND p.device_id <> %s)", (model_id, x.prints, d["id"]))

    def _print(self, c: Any, d: dict[str, Any], x: p.CopiedPhoto) -> int | None:
        return self.hub._known(c, "print", x.print, d["id"])

    def _model(self, c: Any, d: dict[str, Any], x: p.CopiedModel, thumbnail: bytes) -> None:
        about = x.model_dump(include={"name", "category", "source", "source_url", "license", "description", "tags", "created_at"})
        m = library.record_model(c, x.sha256, x.size, x.format, x.file_name, about | ({"stats": x.stats.model_dump(exclude_none=True)} if x.stats else {}))
        if thumbnail:
            try:
                library.keep_thumbnail(c, m["id"], thumbnail)
            except ValueError:
                log.info("thumbnail of a copied model refused")          # the library draws another one
        self._remember(c, x, m["id"])
        self._made_from(c, d, x, m["id"])


# ------------------------------------------------------------------ the page of the workspace

class CopyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bridge: str = Field(max_length=36)
    what: list[p.CopyKind] = Field(min_length=1, max_length=3)


@workspace.get("/copies")
def copies(a: Access = Depends(require(WORKSPACE)), s: Service = Depends(service)) -> dict[str, Any]:
    links = sorted((x for x in list(s.hub.links.values()) if x.workspace_id == a.workspace_id), key=lambda x: x.name.lower())
    copy = s.hub.copies.last()
    return {"bridges": [{"id": x.device_id, "name": x.name, "allowed": bool(x.policy.get("library"))} for x in links],
            "copy": copy and copy | {"online": copy["bridge"] in s.hub.links}}


@workspace.post("/copies", status_code=201)
def copy(body: CopyIn, request: Request, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    what = [k for k in MODULE if k in body.what]
    for module in {MODULE[k] for k in what}:
        if not a.plan.includes(module) or not s.offers(module):
            raise HTTPException(402, tr("Ce module n'est pas compris dans la formule « {0} ».", a.plan.name))
    s.hub.copies.start(body.bridge, what, u.id)  # type: ignore[arg-type]
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        security_log(c, "library.copy", user=u.id, workspace=a.workspace_id, device=body.bridge, ip=client_ip(request))
    return {"copy": s.hub.copies.last()}


@workspace.delete("/copies/{job}")
def stop(job: str, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    s.hub.copies.cancel(job, u.id)
    return {"ok": True}


# ------------------------------------------------------------------ called by the Bridge

async def _asked(request: Request, s: Service, job: str, step: str) -> tuple[dict[str, Any], bytes]:
    return await signed_content(request, s, "copy", p.signed_copy, job, step)


@public.post("/copies/{job}/offer")
async def copy_offer(job: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, job, "offer")
    return await run_in_threadpool(s.hub.copies.offer, d, job, read_signed(p.CopyOffer, data))


@public.put("/copies/{job}/parts/{offset}")
async def copy_part(job: str, offset: int, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, job, f"parts/{offset}")
    return await run_in_threadpool(s.hub.copies.add, d, job, offset, data)


@public.put("/copies/{job}/keep")
async def copy_keep(job: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, job, "keep")
    return await run_in_threadpool(s.hub.copies.keep, d, job, data)


@public.post("/copies/{job}/end")
async def copy_end(job: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, job, "end")
    return await run_in_threadpool(s.hub.copies.end, d, job, read_signed(p.CopyEnd, data))
