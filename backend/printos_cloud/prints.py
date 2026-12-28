"""Prints sent to a workshop: what the engine's queue asks (monitor.remote), and what the Bridge fetches and reports.

One row of cloud.print_jobs follows each request, so nothing depends on this process staying up. The start belongs
to the row too: the Bridge asks for it (POST …/start) and the answer is one UPDATE that a cancellation, or the
withdrawal of the Bridge, makes impossible. The rules of the workshop are applied by the Bridge (bridge/prints.py).
"""
from __future__ import annotations

import base64
import hashlib
import logging
import uuid
from typing import TYPE_CHECKING, Any, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from psycopg.errors import UniqueViolation
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from printos.bridge import protocol as p
from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.events import bus
from printos.core.i18n import N_, tr
from printos.core.jobs import jobs
from printos.core.notify import notify
from printos.modules import printqueue, registry, services
from printos.printers.adapters import AdapterError
from printos.printers.files import FileOps

from .access import COMMAND, READ, WRITE, Access
from .accounts import limit
from .context import NOT_ALLOWED, Service, client_ip, require, service

if TYPE_CHECKING:
    from .bridges import Hub, Link

log = logging.getLogger("printos.cloud.prints")
START_WITHIN = p.START_WITHIN
PATIENCE = 600.0                  # seconds after START_WITHIN before a silent Bridge is given up
ASKED_AGAIN = "1 minute"          # the same "yes" for a Bridge that did not receive it
STARTING = "3 minutes"            # how long the start of a machine is left alone: well after the last "yes"

public = APIRouter()              # /api/bridge/prints/…   called by the Bridge itself
workspace = APIRouter()           # /api/w/{id}/jobs       the engine's own paths, for the interface


class NoAnswer(AdapterError):
    """The Bridge did not say whether it received the command."""


class Refused(AdapterError):
    """What the Bridge answered instead of doing it. `code`: of its slicer, if it comes from there."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class RemoteOps(FileOps):
    """What can be done with files on a machine followed by a Bridge: send one and start it."""
    can_upload = can_start = True

    def __init__(self, formats: list[str]) -> None:
        self.formats = formats


class Prints:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._progress: dict[str, tuple[str, float]] = {}       # request -> (step, how far)

    # ---------------------------------------------------------------- for the engine
    def ops(self, printer_id: int) -> RemoteOps:
        e = self.hub.entry(printer_id)
        link = self.hub.links.get(e.device_id) if e else None
        if e is None:
            raise AdapterError(tr("Cette imprimante n'est suivie par aucun Bridge."))
        if link is None:
            raise AdapterError(tr("Bridge hors ligne"))
        if not e.live.get("online"):
            raise AdapterError(tr("Imprimante hors ligne"))
        if e.live.get("accepts") is None:
            raise AdapterError(tr("Cette connexion ne permet pas l'envoi de fichiers"))
        if not link.policy.get("remote_prints"):
            raise AdapterError(tr("L'envoi d'impressions n'est pas autorisé par « {0} » : à activer dans l'atelier, sur cet ordinateur", link.name))
        return RemoteOps(list(e.live["accepts"]))

    def send(self, item: dict[str, Any], print_id: int, printer_id: int) -> dict[str, Any]:
        self.ops(printer_id)
        t, e, printer = tenancy.current(), self.hub.entry(printer_id), registry.printers.get(printer_id)
        assert t and e
        job, key = str(uuid.uuid4()), printqueue.file_key(item)
        try:
            with self.s.db.tx(workspace=t.id, user=t.user_id) as c:
                f = c.execute("SELECT size, sha256 FROM workshop.files WHERE key = %s", (key,)).fetchone()
                if f is None or not f["sha256"] or not f["size"]:
                    raise AdapterError(tr("Aucun fichier tranché n'est joint à cet élément"))
                c.execute("INSERT INTO cloud.print_jobs(id, device_id, user_id, printer_id, item_id, print_id, printer_name, file_key, file_name, size, sha256) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (job, e.device_id, t.user_id, printer_id, item["id"], print_id,
                                                                                printer["name"], key, item["file_name"], f["size"], f["sha256"]))
        except UniqueViolation:
            raise AdapterError(tr("Un envoi est déjà en cours vers « {0} ».", printer["name"])) from None
        try:
            self.hub.ask(t.id, e.device_id, "print.send", {
                "printer": e.local_id, "job": job, "name": registry.prints.get(print_id)["name"][:300], "file": item["file_name"],
                "size": f["size"], "sha256": f["sha256"]}, t.user_id)
        except AdapterError as err:
            if self._close(t.id, job, "failed", str(err)):
                # a Bridge that did receive it is now refused the file and the start
                raise AdapterError(tr("Le Bridge n'a pas répondu : rien ne sera lancé.")) if isinstance(err, NoAnswer) else err
        return self.get(job)

    def cancel(self, print_id: int) -> None:
        t = tenancy.current()
        assert t
        with self.s.db.tx(workspace=t.id) as c:
            r = c.execute("UPDATE cloud.print_jobs SET status = 'cancelled', finished_at = now() WHERE print_id = %s AND status = 'sent' "
                          "RETURNING id, device_id", (print_id,)).fetchone()
            if r is None and c.execute(f"SELECT 1 FROM cloud.print_jobs WHERE print_id = %s AND status = 'starting' "
                                       f"AND start_at > now() - interval '{STARTING}'", (print_id,)).fetchone():
                raise AdapterError(tr("La machine est en train de démarrer : attendez un instant, puis arrêtez l'impression depuis sa fiche."))
        if r:
            self._told(r["id"])
            self.hub.tell(t.id, r["device_id"], "print.cancel", {"job": r["id"]}, t.user_id)

    def sending(self, print_id: int) -> dict[str, Any] | None:
        r = self._rows("print_id = %s AND status IN ('sent','starting')", (print_id,))
        return r[0] if r else None

    # ---- a file already on the machine (machines.py): nothing to fetch, started as soon as the Bridge is asked
    def stored(self, job: str, device_id: str, printer_id: int, print_id: int, printer: str, file: str) -> None:
        t = tenancy.current()
        assert t
        with self.s.db.tx(workspace=t.id, user=t.user_id) as c:
            c.execute("INSERT INTO cloud.print_jobs(id, device_id, user_id, printer_id, print_id, printer_name, file_name, status, start_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s, 'starting', now())", (job, device_id, t.user_id, printer_id, print_id, printer, file))

    def stored_ended(self, job: str, print_id: int, error: AdapterError | None) -> None:
        """The answer of the Bridge. Without one, its journal will say (ended)."""
        status = "started" if error is None else "unknown" if isinstance(error, NoAnswer) else "failed"
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            c.execute("UPDATE cloud.print_jobs SET status = %s, message = %s, finished_at = now() WHERE id = %s AND status = 'starting'",
                      (status, str(error) if error else None, job))
        if status == "failed":
            self._withdraw(print_id)
        self._told(job)

    @staticmethod
    def _withdraw(print_id: int) -> None:
        pr = registry.prints.find(print_id)
        if pr and pr["status"] == "planned":
            registry.prints.delete(print_id)

    # ---------------------------------------------------------------- as the engine's own jobs
    def _rows(self, where: str = "true", params: tuple[Any, ...] = (), n: int = 1) -> list[dict[str, Any]]:
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            rows = c.execute(f"SELECT id, file_name, printer_name, status, message, item_id, print_id, extract(epoch FROM created_at)::float8 AS created, "
                             f"extract(epoch FROM finished_at)::float8 AS finished FROM cloud.print_jobs WHERE {where} "
                             f"ORDER BY created_at DESC LIMIT {n}", params).fetchall()
        return [self._public(r) for r in rows]

    def _public(self, r: dict[str, Any]) -> dict[str, Any]:
        step, far = self._progress.get(r["id"], ("fetch", 0.0))
        under_way = r["status"] in ("sent", "starting")
        message = {"fetch": tr("Réception du fichier dans l'atelier…"), "send": tr("Envoi vers l'imprimante…"),
                   "start": tr("Lancement de l'impression…")}[step] if under_way else r["message"] or ""
        error = {"failed": r["message"], "unknown": tr("Le Bridge s'est arrêté pendant le démarrage : vérifiez la machine.")}.get(r["status"])
        return {"id": r["id"], "kind": "send", "label": tr("File d'attente : envoi de {0} vers {1} et lancement", r["file_name"], r["printer_name"]) if r["item_id"]
                else tr("Lancement de {0} sur {1}", r["file_name"], r["printer_name"]),
                "status": {"started": "done", "cancelled": "cancelled"}.get(r["status"], "running" if under_way else "error"),
                "progress": {"fetch": far / 2, "send": 0.5 + far / 2, "start": 1.0}[step] if under_way else 1.0,
                "message": message, "result": None, "error": error, "created_at": r["created"], "finished_at": r["finished"],
                "queue_item_id": r["item_id"], "print_id": r["print_id"]}

    def get(self, job: str) -> dict[str, Any]:
        r = self._rows("id::text = %s", (job,))
        if not r:
            raise HTTPException(404, tr("Tâche introuvable"))
        return r[0]

    def recent(self) -> list[dict[str, Any]]:
        return self._rows("created_at > now() - interval '1 day'", n=50)

    def _told(self, job: str, over: bool = True) -> None:
        if over:
            self._progress.pop(job, None)
        for r in self._rows("id = %s", (job,)):
            bus.broadcast({"type": "job", "job": r})

    def _close(self, workspace_id: str, job: str, status: str, message: str | None) -> bool:
        """False: too late, the Bridge already got the start."""
        with self.s.db.tx(workspace=workspace_id) as c:
            n = c.execute("UPDATE cloud.print_jobs SET status = %s, message = %s, finished_at = now() WHERE id = %s AND status = 'sent'",
                          (status, message, job)).rowcount
        self._told(job)
        return bool(n)

    # ---------------------------------------------------------------- what the Bridge reports
    def progress(self, link: "Link", m: p.PrintProgress) -> None:
        if m.job not in self._progress:
            with self.s.db.tx(workspace=link.workspace_id) as c:
                if not c.execute("SELECT 1 FROM cloud.print_jobs WHERE id = %s AND device_id = %s AND status IN ('sent','starting')",
                                 (m.job, link.device_id)).fetchone():
                    return
        self._progress[m.job] = (m.step, m.progress)
        self._told(m.job, over=False)

    def ended(self, c: Any, link: "Link", d: p.PrintJob) -> None:
        """In the transaction that marks the event as applied, under the lock of the queue."""
        r = c.execute("UPDATE cloud.print_jobs SET status = ?, message = ?, finished_at = now() WHERE id = ?::uuid AND device_id = ? "
                      "AND (status IN ('sent','starting') OR status = 'unknown' AND item_id IS NULL) RETURNING item_id, print_id, printer_id, printer_name, file_name",
                      (d.status, d.message, d.job, link.device_id)).fetchone()
        if r is None:
            return                              # cancelled or given up here first
        about = {"printer_id": r["printer_id"], "queue_item_id": r["item_id"]}
        if r["item_id"] is None:
            if d.status != "started":
                if d.status == "failed":
                    self._withdraw(r["print_id"])
                notify(tr("Démarrage à vérifier sur {0}", r["printer_name"]) if d.status == "unknown" else tr("Impression non lancée sur {0}", r["printer_name"]),
                       f"{r['file_name']} — {d.message}" if d.message else r["file_name"], "warning", "prints", {"printer_id": r["printer_id"]})
        elif d.status == "started":
            printqueue.on_machine(r["item_id"], r["print_id"], {"status": "printing", "last_result": None})
        elif d.status == "unknown":
            printqueue.on_machine(r["item_id"], r["print_id"], {"last_result": tr("En attente du démarrage sur la machine")})
            notify(tr("Démarrage à vérifier sur {0}", r["printer_name"]), tr("Le Bridge s'est arrêté pendant le démarrage : vérifiez la machine."),
                   "warning", "queue", about)
        else:
            self._back(r, d.message or tr("Lancement annulé"), d.status == "failed")
        engine_db.after_commit(lambda: self._told(d.job))

    def print_of(self, c: Any, link: "Link", d: p.PrintRecord, at: float) -> tuple[int, dict[str, Any]] | None:
        """The print announced here that a new print of the workshop is: (its number, its details from now on)."""
        if d.job:
            r = c.execute("SELECT print_id FROM cloud.print_jobs WHERE id = ?::uuid AND device_id = ?", (d.job, link.device_id)).fetchone()
            pr = registry.prints.find(r["print_id"]) if r else None
            return (pr["id"], pr.get("params") or {}) if pr and pr["status"] == "planned" else None
        printer = c.execute("SELECT printer_id FROM device_printers WHERE device_id = ? AND local_id = ?", (link.device_id, d.printer)).fetchone()
        # started on the machine itself after "I start it from its screen": a file name proves nothing here
        return services.announced_print(printer["printer_id"], None, d.started_at or at)

    # ---------------------------------------------------------------- given up
    @staticmethod
    def _back(r: Any, message: str, tell: bool = True) -> None:
        printqueue.not_sent(r["item_id"], r["print_id"], message)
        if tell:
            notify(tr("Impression non lancée sur {0}", r["printer_name"]), f"{r['file_name']} — {message}", "error", "queue",
                   {"printer_id": r["printer_id"], "queue_item_id": r["item_id"]})

    def give_up(self, where: str, params: tuple[Any, ...], message: str) -> int:
        """Requests that will not be answered. The start is refused from the moment the row says so."""
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            rows = c.execute(f"UPDATE cloud.print_jobs SET status = 'failed', message = %s, finished_at = now() WHERE status = 'sent' AND {where} "
                             "RETURNING id, item_id, print_id, printer_id, printer_name, file_name", (message, *params)).fetchall()
        for r in rows:
            self._back(r, message)
            self._told(r["id"])
        return len(rows)

    def bridge_gone(self, device_id: str) -> None:
        """Its association ended: it will not be heard again."""
        message = tr("Le Bridge a été retiré de cet espace.")
        self.give_up("device_id = %s", (device_id,), message)
        with self.s.db.tx(workspace=tenancy.current_id()) as c:
            c.execute("UPDATE cloud.print_jobs SET status = 'unknown', message = %s, finished_at = now() WHERE status = 'starting' AND device_id = %s",
                      (message, device_id))

    def late(self) -> int:
        return self.give_up("created_at < now() - make_interval(secs => %s)", (START_WITHIN + PATIENCE,),
                            tr("Le Bridge n'a plus donné de nouvelles."))


# ------------------------------------------------------------------ called by the Bridge

_NOBODY = base64.b64encode(bytes(32)).decode()


def proved(device: dict[str, Any] | None, signature: str, text: bytes) -> bool:
    """The signature is checked even when the Bridge is unknown: the time taken says nothing."""
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(device["public_key"] if device else _NOBODY)).verify(base64.b64decode(signature), text)
    except (InvalidSignature, ValueError):
        return False
    return device is not None


def known_bridge(s: Service, device: str, signature: str, text: bytes) -> dict[str, Any] | None:
    """The Bridge that signed this, if it is one and is still approved."""
    try:
        uuid.UUID(device)
    except ValueError:
        return None
    with s.db.tx(device=device) as c:
        d = c.execute("SELECT id, workspace_id, public_key, status FROM cloud.devices WHERE id = %s", (device,)).fetchone()
    return d if proved(d, signature, text) and d and d["status"] == "active" else None


async def signed_content(request: Request, s: Service, kind: str, signed: Callable[..., bytes], ref: str, step: str) -> tuple[dict[str, Any], bytes]:
    """(the Bridge, what it sends) for one request about a film or a work. Nothing is received from someone who has
    not signed for it."""
    sha256 = request.headers.get("x-content-sha256", "")

    def known() -> dict[str, Any] | None:
        limit(s, f"{kind}:{client_ip(request)}", 600, 60)
        device = request.headers.get("x-bridge", "")
        return known_bridge(s, device, request.headers.get("x-bridge-signature", ""), signed(s.settings.public_url, device, ref, step, sha256))
    d = await run_in_threadpool(known)
    if d is None:
        raise HTTPException(401, tr("Bridge inconnu"))
    data = await request.body()
    if (hashlib.sha256(data).hexdigest() if data else "") != sha256:
        raise HTTPException(400, tr("Contenu altéré pendant l'envoi."))
    return d, data


def read_signed(model: Any, data: bytes) -> Any:
    try:
        return model.model_validate_json(p.plain(data))
    except ValidationError as e:
        log.warning("%s refused: %s", model.__name__, e.errors(include_input=False, include_url=False)[:3])
        raise HTTPException(422, tr("Résultat non valide")) from None


def _bridge(request: Request, s: Service, job: str, step: str) -> dict[str, Any]:
    limit(s, f"print:{client_ip(request)}", 300, 60)
    device = request.headers.get("x-bridge", "")
    d = known_bridge(s, device, request.headers.get("x-bridge-signature", ""), p.signed_request(s.settings.public_url, device, job, step))
    try:
        uuid.UUID(job)
    except ValueError:
        d = None
    if d is None:
        raise HTTPException(401, tr("Bridge inconnu"))
    return d


_NOT_EXPECTED = N_("Cette impression a été annulée ou n'est plus attendue.")


@public.get("/prints/{job}/file")
def print_file(job: str, request: Request, s: Service = Depends(service)) -> Response:
    """The sliced file of a print asked to this Bridge, as long as it is waiting for it."""
    d = _bridge(request, s, job, "file")
    with s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
        r = c.execute("SELECT file_key FROM cloud.print_jobs WHERE id = %s AND device_id = %s AND status = 'sent'", (job, d["id"])).fetchone()
    if r is None:
        raise HTTPException(409, tr(_NOT_EXPECTED))
    return s.files.contents.response(f"{d['workspace_id']}/{r['file_key']}", "application/octet-stream", {"Cache-Control": "no-store"})


@public.post("/prints/{job}/start")
def print_start(job: str, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    """The file is on the machine: may it start? Yes at most once, and only for the launch the queue is waiting for.
    Asked again because the answer was lost, the answer is the same."""
    d = _bridge(request, s, job, "start")
    with s.db.tx(workspace=d["workspace_id"], device=d["id"]) as c:
        yes = c.execute("UPDATE cloud.print_jobs j SET status = 'starting', start_at = coalesce(j.start_at, now()) WHERE j.id = %s AND j.device_id = %s "
                        f"AND (j.status = 'sent' OR j.status = 'starting' AND j.start_at > now() - interval '{ASKED_AGAIN}') "
                        "AND j.created_at > now() - make_interval(secs => %s) "
                        "AND EXISTS (SELECT 1 FROM workshop.queue_items q WHERE q.id = j.item_id AND q.status = 'launching' AND q.current_print_id = j.print_id)",
                        (job, d["id"], p.START_WITHIN)).rowcount
    if not yes:
        raise HTTPException(409, tr(_NOT_EXPECTED))
    return {"start": True}


# ------------------------------------------------------------------ called by the interface

@workspace.get("/jobs")
def list_jobs(a: Access = Depends(require(READ)), s: Service = Depends(service)) -> list[dict[str, Any]]:
    return sorted(s.hub.prints.recent() + s.hub.works.recent() + [j.public() | {"result": None} for j in jobs.list()], key=lambda j: j["created_at"], reverse=True)


@workspace.get("/jobs/{job_id}")
def get_job(job_id: str, a: Access = Depends(require(READ)), s: Service = Depends(service)) -> dict[str, Any]:
    computed = jobs.get(job_id)
    if computed:
        return computed.public()
    return (s.hub.machines.job(job_id) if COMMAND in a.permissions else None) or s.hub.works.get(job_id) or s.hub.prints.get(job_id)


@workspace.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, a: Access = Depends(require(WRITE)), s: Service = Depends(service)) -> dict[str, Any]:
    if jobs.get(job_id):
        return {"ok": jobs.cancel(job_id)}
    if s.hub.works.get(job_id):
        return {"ok": s.hub.works.cancel_job(job_id)}
    if COMMAND not in a.permissions:
        raise HTTPException(403, tr(NOT_ALLOWED))
    job = s.hub.prints.get(job_id)
    item = registry.queue_items.find(job["queue_item_id"]) or {}
    mine = job["status"] == "running" and item.get("current_print_id") == job["print_id"]      # not a later launch
    if mine:
        printqueue.reset(item["id"])
    return {"ok": mine}
