"""Timelapses of the workshops: asked from here, recorded and encoded there, and their film kept here.

What the engine asks of its timelapse manager (`timelapses.remote`), what a Bridge reports in its journal, and the
film it then brings up in pieces. A film is counted in the storage limit when it is whole; until then a Bridge may
have one, the one it is bringing, in the folder of the uploads. A film deleted here is not brought again
(its line in local_rows stays), and deleting it here leaves the one of the workshop alone.
"""
from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from printos.bridge import protocol as p
from printos.camera.timelapse import film_key, ready
from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.modules import registry
from printos.printers.adapters import AdapterError

from .access import plan_of
from .accounts import limit
from .context import Service, client_ip, service
from .entitlements import MB, LimitReached, hold_local_rows, require_room
from .prints import known_bridge

if TYPE_CHECKING:
    from .bridges import Entry, Hub, Link

public = APIRouter()              # /api/bridge/films/…   called by the Bridge itself
_NOT_EXPECTED = N_("Ce film n'est pas attendu.")
_NOT_FOLLOWED = N_("Cette imprimante n'est plus suivie par ce Bridge : le film est resté dans l'atelier.")


class Films:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._busy: set[str] = set()                 # Bridges a request is being answered for
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- for the engine
    def active(self, printer_id: int) -> dict[str, Any] | None:
        r = registry.timelapses.list(where={"printer_id": printer_id, "status": "recording"}, limit=1)
        return {k: r[0][k] for k in ("id", "frames", "mode", "print_id")} if r else None

    def current(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """`film`: where the film is, when it is finished but not here (films_to_come)."""
        with engine_db.connect() as c:
            films = {r["timelapse_id"]: r["state"] for r in c.execute("SELECT timelapse_id, state FROM films_to_come").fetchall()}
        return [r | {"film": films.get(r["id"])} for r in rows]

    def _link(self, printer_id: int) -> tuple["Entry", "Link"]:
        e = self.hub.entry(printer_id)
        if e is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        link = self.hub.links.get(e.device_id)
        if link is None:
            raise AdapterError(tr("Bridge hors ligne"))
        if not link.policy.get("timelapses"):
            raise AdapterError(tr("Les timelapses ne sont pas partagés par « {0} » : à activer dans l'atelier, sur cet ordinateur", link.name))
        return e, link

    def start(self, printer_id: int, options: dict[str, Any]) -> dict[str, Any]:
        """The workshop finds by itself which print is under way."""
        registry.printers.get(printer_id)
        e, link = self._link(printer_id)
        options = {k: v for k, v in options.items() if k in p.StartFilmArgs.model_fields and k != "printer"}
        r = self.hub.ask(link.workspace_id, link.device_id, "timelapse.start", {"printer": e.local_id} | options, self._person())
        if r.film is None:
            raise AdapterError(tr("Commande refusée par le Bridge"))
        with engine_db.transaction() as c:                 # the journal says the same, a moment later
            row = self.record(c, link, r.film, first=True)
        if row is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        return row

    def stop(self, row: dict[str, Any], cancel: bool) -> dict[str, Any]:
        if row["status"] != "recording":
            raise ValueError(tr("Ce timelapse n'est pas en cours d'enregistrement."))
        _, link = self._link(row["printer_id"])
        with engine_db.connect() as c:
            r = c.execute("SELECT ref FROM local_rows WHERE kind = 'timelapse' AND row_id = ?", (row["id"],)).fetchone()
        self.hub.ask(link.workspace_id, link.device_id, "timelapse.stop", {"film": r["ref"], "cancel": cancel}, self._person())
        return registry.timelapses.get(row["id"])

    @staticmethod
    def _person() -> str | None:
        t = tenancy.current()
        return t.user_id if t else None

    # ---------------------------------------------------------------- what the Bridge reports
    def record(self, c: Any, link: "Link", d: p.FilmRecord, first: bool = False) -> dict[str, Any] | None:
        """In the caller's transaction. `first`: only if nothing newer is known of it."""
        r = c.execute("SELECT printer_id FROM device_printers WHERE device_id = ? AND local_id = ?", (link.device_id, d.printer)).fetchone()
        if r is None:
            return None
        pid = r["printer_id"]
        hold_local_rows(c.raw)
        seen = c.execute("SELECT t.id, t.status, t.video_path FROM local_rows l LEFT JOIN timelapses t ON t.id = l.row_id WHERE l.kind = 'timelapse' AND l.ref = ? "
                         "AND (t.id IS NULL OR t.printer_id = ?) ORDER BY t.id DESC NULLS LAST LIMIT 1", (d.id, pid)).fetchone()
        if seen and seen["id"] is None:
            return None                                    # deleted here
        if seen and (first or seen["video_path"]):
            return registry.timelapses.get(seen["id"], c)      # a whole film does not change any more
        film = "awaited" if d.sha256 else "kept" if d.status == "done" else None
        if d.status == "left":
            if seen is None:
                return None
            data: dict[str, Any] = {"error": d.error} | ({} if seen["status"] in ("done", "failed") else {"status": "cancelled"})
            film = "kept" if seen["status"] == "done" else None
        else:
            data = d.model_dump(exclude={"id", "printer", "print", "sha256"})
            if d.print and (known := self.hub._known(c, "print", d.print, link.device_id)):
                data["print_id"] = known
        if seen:
            row = registry.timelapses.update(seen["id"], data, c)
        else:
            row = registry.timelapses.create(data | {"printer_id": pid}, c)
            self.hub._remember(c, "timelapse", d.id, row["id"])
        c.execute("DELETE FROM films_to_come WHERE timelapse_id = ?", (row["id"],))
        if film:
            c.execute("INSERT INTO films_to_come(timelapse_id, state, sha256) VALUES (?, ?, ?)", (row["id"], film, d.sha256))
        self._told(row["id"])
        return row

    @staticmethod
    def _told(tid: int) -> None:
        engine_db.after_commit(lambda: bus.broadcast({"type": "timelapse", "timelapse": {"id": tid}}))

    @staticmethod
    def given_up(c: Any, printers: list[int]) -> None:
        """Their Bridge will not say anything of them any more. `c`: a psycopg connection in the workspace's transaction."""
        why = tr(_NOT_FOLLOWED)
        c.execute("UPDATE workshop.timelapses SET status = 'cancelled', error = %s WHERE status IN ('recording','encoding') AND printer_id = ANY (%s)", (why, printers))
        c.execute("WITH gone AS (UPDATE workshop.films_to_come f SET state = 'kept' FROM workshop.timelapses t WHERE t.id = f.timelapse_id "
                  "AND f.state <> 'kept' AND t.printer_id = ANY (%s) RETURNING t.id) UPDATE workshop.timelapses SET error = %s WHERE id IN (SELECT id FROM gone)", (printers, why))

    # ---------------------------------------------------------------- the film, brought up by the Bridge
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

    def _expected(self, d: dict[str, Any], film: str) -> dict[str, Any]:
        """The film this Bridge announced, on a printer it still follows."""
        with self.s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
            r = c.execute("SELECT t.id, t.size, t.poster_path, f.sha256, f.state FROM workshop.local_rows l JOIN workshop.timelapses t ON t.id = l.row_id "
                          "JOIN workshop.films_to_come f ON f.timelapse_id = t.id JOIN workshop.device_printers x ON x.printer_id = t.printer_id "
                          "WHERE l.kind = 'timelapse' AND l.ref = %s AND x.device_id = %s AND f.state <> 'kept'", (film, d["id"])).fetchone()
        if r is None:
            self._drop(d)
            raise HTTPException(409, tr(_NOT_EXPECTED))
        return r

    def _part(self, d: dict[str, Any], r: dict[str, Any]) -> Path:
        return self.s.files.incoming() / f".upload-film-{d['id']}-{r['id']}"

    def _drop(self, d: dict[str, Any], but: Path | None = None) -> None:
        for f in self.s.files.incoming().glob(f".upload-film-{d['id']}-*"):
            if f != but:
                f.unlink(missing_ok=True)

    def offer(self, d: dict[str, Any], film: str) -> dict[str, Any]:
        with self._alone(d["id"]):
            r = self._expected(d, film)
            part = self._part(d, r)
            self._drop(d, but=part)
            self._require_room(d, r)
            return {"received": part.stat().st_size if part.is_file() else 0, "poster": bool(r["poster_path"])}

    def _require_room(self, d: dict[str, Any], r: dict[str, Any]) -> None:
        full = None
        with self.s.db.tx(workspace=d["workspace_id"]) as c:
            plan, organization = plan_of(c, d["workspace_id"], self.s.plans)
            try:
                require_room(c, plan, "storage_mb", organization, r["size"] / MB)
            except LimitReached as e:
                full = str(e)
        self._note(d, r, "full" if full else "awaited")
        if full:
            raise HTTPException(402, full)

    def _note(self, d: dict[str, Any], r: dict[str, Any], state: str) -> None:
        if state != r["state"]:
            with self._working_for(d), engine_db.transaction() as c:
                c.execute("UPDATE films_to_come SET state = ? WHERE timelapse_id = ? AND state <> 'kept'", (state, r["id"]))
                self._told(r["id"])

    @contextmanager
    def _working_for(self, d: dict[str, Any]) -> Iterator[None]:
        t = self.s.background_tenant(d["workspace_id"])
        if t is None:
            raise HTTPException(409, tr(_NOT_EXPECTED))
        with tenancy.use(t):
            yield

    def poster(self, d: dict[str, Any], film: str, data: bytes) -> dict[str, Any]:
        if len(data) > p.MAX_PICTURE or not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
            raise HTTPException(422, tr("Image non valide"))
        with self._alone(d["id"]):
            rel = f"{self._expected(d, film)['id']}/poster.jpg"
            self._keep(d, rel, data, None, poster_path=rel)
        return {"kept": True}

    def add(self, d: dict[str, Any], film: str, offset: int, data: bytes) -> dict[str, Any]:
        """Takes the piece if it is the next one; tells in any case where the film goes on."""
        with self._alone(d["id"]):
            r = self._expected(d, film)
            part = self._part(d, r)
            have = part.stat().st_size if part.is_file() else 0
            if offset == have and have + len(data) <= r["size"]:
                with open(part, "ab") as f:
                    f.write(data)
                have += len(data)
            return {"received": have}

    def end(self, d: dict[str, Any], film: str) -> dict[str, Any]:
        with self._alone(d["id"]):
            r = self._expected(d, film)
            part, rel = self._part(d, r), f"{r['id']}/timelapse.mp4"
            if not part.is_file() or part.stat().st_size < r["size"]:
                raise HTTPException(400, tr("Le film n'est pas complet."))
            with open(part, "rb") as f:
                good = f.read(8)[4:] == b"ftyp"                  # an MP4 says so there
                f.seek(0)
                good = good and hashlib.file_digest(f, "sha256").hexdigest() == r["sha256"]
            if not good:
                part.unlink()
                raise HTTPException(422, tr("Le film reçu n'est pas celui qui était annoncé."))
            try:
                self._keep(d, rel, part, r["sha256"], video_path=rel)
            except LimitReached as e:                            # something else took the room meanwhile
                self._note(d, r, "full")
                raise HTTPException(402, str(e)) from None
        return {"kept": True}

    def _keep(self, d: dict[str, Any], rel: str, data: Path | bytes, sha256: str | None, **where: str) -> None:
        """The content and the record that names it, or neither. The storage limit is checked in the same transaction."""
        with self._working_for(d), engine_db.transaction() as c:
            tid = int(rel.split("/")[0])
            if c.execute("SELECT 1 FROM films_to_come WHERE timelapse_id = ? AND state <> 'kept'", (tid,)).fetchone() is None:
                raise HTTPException(409, tr(_NOT_EXPECTED))      # deleted this instant
            self.s.files.put(film_key(rel), data, sha256=sha256)
            row = registry.timelapses.update(tid, where, c)
            if "video_path" in where:
                c.execute("DELETE FROM films_to_come WHERE timelapse_id = ?", (tid,))
                ready(row)
            self._told(tid)


# ------------------------------------------------------------------ called by the Bridge

async def _asked(request: Request, s: Service, film: str, step: str) -> tuple[dict[str, Any], bytes]:
    """(the Bridge, what it sends). Nothing is received from someone who has not signed for it."""
    sha256 = request.headers.get("x-content-sha256", "")

    def known() -> dict[str, Any] | None:
        limit(s, f"film:{client_ip(request)}", 600, 60)
        device = request.headers.get("x-bridge", "")
        return known_bridge(s, device, request.headers.get("x-bridge-signature", ""), p.signed_film(s.settings.public_url, device, film, step, sha256))
    d = await run_in_threadpool(known)
    if d is None:
        raise HTTPException(401, tr("Bridge inconnu"))
    data = await request.body()
    if (hashlib.sha256(data).hexdigest() if data else "") != sha256:
        raise HTTPException(400, tr("Contenu altéré pendant l'envoi."))
    return d, data


@public.post("/films/{film}/offer")
async def film_offer(film: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, _ = await _asked(request, s, film, "offer")
    return await run_in_threadpool(s.hub.films.offer, d, film)


@public.put("/films/{film}/poster")
async def film_poster(film: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, film, "poster")
    return await run_in_threadpool(s.hub.films.poster, d, film, data)


@public.put("/films/{film}/parts/{offset}")
async def film_part(film: str, offset: int, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, data = await _asked(request, s, film, f"parts/{offset}")
    return await run_in_threadpool(s.hub.films.add, d, film, offset, data)


@public.post("/films/{film}/end")
async def film_end(film: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    d, _ = await _asked(request, s, film, "end")
    return await run_in_threadpool(s.hub.films.end, d, film)
