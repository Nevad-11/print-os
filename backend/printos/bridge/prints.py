"""Prints asked from the cloud (command print.send), under the rules of this workshop.

Refused unless the permission "remote_prints" was given on this Bridge and the machine is on and free. The file is
fetched from the cloud this Bridge is associated with, checked against the size and SHA-256 of the command, and sent
by the engine's own transfer. Right before the start, everything is checked again: the permission, the association,
a machine still free on which nothing was printed since the request (a part may be on its plate). Then the cloud is
asked for the start: it says no if the print was cancelled or is too old, and no answer means no start.

What happened is written down before and after the start (store.py), then reported through the journal.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..api.printfiles import _planned, submit_transfer
from ..core.config import get_settings
from ..core.i18n import tr
from ..core.jobs import Job, jobs
from ..modules import autostart, registry
from ..printers.files import safe_name
from ..printers.monitor import monitor
from . import protocol as p
from .pairing import tls
from .store import BridgeStore
from .transfer import digest, fetch, headers, said

log = logging.getLogger("printos.bridge")
KEEP_FILES, KEEP_FOR = 3, 7 * 86400       # the next copy of a part does not need the Internet connection again
SPARE = 500 << 20                         # room left on the disk
_JOB = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class Refused(Exception):
    """The person who asked is told why."""


def without_address(text: str, printer: dict[str, Any] | None) -> str:
    """An error may quote the address or the serial number of the machine: they stay here."""
    conn = (printer or {}).get("connection") or {}
    private = {str(conn[k]) for k in ("host", "serial") if conn.get(k)}
    if conn.get("base_url"):
        private.add(urlsplit(str(conn["base_url"])).hostname or "")
    for x in sorted(filter(None, private), key=len, reverse=True):
        text = re.sub(re.escape(x), "…", text, flags=re.I)
    return text


def job_of(print_: dict[str, Any]) -> str | None:
    """The request of the cloud this print comes from."""
    job = (print_.get("params") or {}).get("cloud_job")
    return job if isinstance(job, str) and _JOB.fullmatch(job) else None


@dataclass
class _Active:
    args: p.SendArgs
    printer: dict[str, Any]
    link: dict[str, Any]
    since: float = field(default_factory=time.time)
    until: float = field(default_factory=lambda: time.monotonic() + p.START_WITHIN)
    print_id: int = 0
    job: Job | None = None
    step: str = "fetch"
    told: tuple[str, float] | None = None
    closing: bool = False


class PrintJobs:
    def __init__(self, store: BridgeStore) -> None:
        self.store = store
        self._lock = threading.RLock()
        self._active: dict[str, _Active] = {}

    # ---------------------------------------------------------------- lifecycle
    def recover(self) -> None:
        """What was under way when PRINT OS stopped."""
        for job, print_id, state in self.store.print_jobs():
            if job in self._active:
                continue
            if state == "starting":        # the machine may have started: the monitor recognises the print if so
                self.store.end_print_job(job, {"job": job, "status": "unknown"})
                continue
            self._forget_print(print_id)
            self.store.end_print_job(job, {"job": job, "status": "failed",
                                           "message": tr("PRINT OS a été fermé pendant l'envoi : rien n'a été lancé.")})
        self._prune()

    def stop(self, timeout: float = 3.0) -> None:
        with self._lock:
            active = list(self._active.values())
            for x in active:
                x.closing = True
                if x.job:
                    jobs.cancel(x.job.id)
        until = time.monotonic() + timeout
        while active and self._active and time.monotonic() < until:
            time.sleep(0.05)

    @staticmethod
    def _forget_print(print_id: int) -> None:
        pr = registry.prints.find(print_id)
        if pr and pr["status"] == "planned":
            registry.prints.delete(print_id)

    # ---------------------------------------------------------------- commands
    def accept(self, a: p.SendArgs, printer: dict[str, Any]) -> None:
        """Checks what can be checked now and starts working. The outcome comes later, through the journal."""
        pid = printer["id"]
        with self._lock:
            link = self.store.link
            if not link:
                raise Refused(tr("Non associé"))
            with autostart.locked():
                free, why = autostart.printer_free(pid)
            if not free:
                raise Refused(tr("« {0} » n'est pas libre ({1})", printer["name"], why))
            ops = monitor.file_ops(pid)
            if not (ops.can_upload and ops.can_start):
                raise Refused(tr("L'imprimante n'accepte pas le lancement à distance"))
            name = safe_name(a.file)
            ext = Path(name).suffix.lower().lstrip(".")
            if ops.formats and ext not in ops.formats:
                raise Refused(tr("Format .{0} non accepté par « {1} »", ext, printer["name"]))
            if not self._path(a).is_file() and shutil.disk_usage(self._folder()).free < a.size + SPARE:
                raise Refused(tr("Espace disque insuffisant sur l'ordinateur de l'atelier."))
            planned = _planned(pid, name, a.name, None, None, None, {"cloud_job": a.job}, source="cloud")
            self.store.add_print_job(a.job, planned["id"])
            x = self._active[a.job] = _Active(a, printer, link, print_id=planned["id"])
            x.job = submit_transfer(pid, lambda ctx: self._fetch(x, ctx), name, start=True, planned=planned,
                                    label=tr("PRINT OS Cloud : envoi de {0} vers {1} et lancement", name, printer["name"]),
                                    before_start=lambda ctx: self._may_start(x, ctx),
                                    on_success=lambda _: self._end(x, "started"),
                                    on_error=lambda e: self._failed(x, e), kind="cloud-print")

    def cancel(self, job: str) -> None:
        with self._lock:
            x = self._active.get(job)
            if x and x.job:
                jobs.cancel(x.job.id)

    # ---------------------------------------------------------------- outcome
    def _failed(self, x: _Active, e: Exception) -> None:
        with self._lock:
            asked = bool(x.job and x.job.cancel_requested)
        if x.closing:
            self._end(x, "failed", tr("PRINT OS a été fermé pendant l'envoi : rien n'a été lancé."))
        else:
            self._end(x, "cancelled" if asked else "failed", without_address(str(e), x.printer)[:1000])

    def _end(self, x: _Active, status: str, message: str | None = None) -> None:
        try:
            self.store.end_print_job(x.args.job, {"job": x.args.job, "status": status} | ({"message": message} if message else {}))
        except sqlite3.Error:                 # stopping: told at the next start (recover)
            log.exception("outcome of a print not recorded")
        with self._lock:
            self._active.pop(x.args.job, None)
        self._prune()

    def progress(self, again: bool = False) -> list[p.PrintProgress]:
        """What changed since the last call."""
        out = []
        with self._lock:
            for job, x in self._active.items():
                now = (x.step, round(x.job.progress if x.job else 0.0, 2))
                if again or now != x.told:
                    x.told = now
                    out.append(p.PrintProgress(job=job, step=now[0], progress=now[1]))  # type: ignore[arg-type]
        return out

    # ---------------------------------------------------------------- the file
    @staticmethod
    def _folder() -> Path:
        return get_settings().sub("bridge-files")

    def _path(self, a: p.SendArgs) -> Path:
        return self._folder() / a.sha256

    def _prune(self) -> None:
        with self._lock:
            used = {x.args.sha256 for x in self._active.values()}
            idle = [f for f in self._folder().iterdir() if f.name.split(".")[0] not in used]
            whole = sorted((f for f in idle if not f.suffix), key=lambda f: f.stat().st_mtime, reverse=True)
            recent = [f for f in whole if f.stat().st_mtime > time.time() - KEEP_FOR] if self.store.link else []
            for f in set(idle) - set(recent[:KEEP_FILES]):
                try:
                    f.unlink()
                except OSError as e:           # Windows: still open
                    log.warning("file left behind, %s: %s", f.name, e)

    @staticmethod
    def _request(x: _Active, step: str) -> tuple[str, dict[str, str]]:
        cloud, device, job = x.link["cloud"], x.link["device_id"], x.args.job
        return cloud + p.PRINT_PATH.format(job=job, step=step), headers(x.link, p.signed_request(cloud, device, job, step))

    def _again(self, x: _Active, ctx: Any, e: Exception, wait: float, late: str) -> float:
        """The connection failed: wait a little, or give up when it is too late to start."""
        if time.monotonic() + wait > x.until:
            raise ValueError(late) from e
        until = time.monotonic() + wait
        while time.monotonic() < until and not ctx.cancelled:
            time.sleep(0.1)
        if ctx.cancelled:
            raise ValueError(tr("Lancement annulé"))
        return min(wait * 2, 30.0)

    def _fetch(self, x: _Active, ctx: Any) -> Path:
        a, dest = x.args, self._path(x.args)
        if dest.is_file():
            if digest(dest) == a.sha256:
                os.utime(dest)
                return self._ready(x, ctx, dest)
            dest.unlink()
        part, wait = dest.with_name(f"{a.sha256}.part"), 1.0
        while not part.is_file() or part.stat().st_size < a.size:
            try:
                self._download(x, part, ctx)
                break
            except httpx.HTTPError as e:
                wait = self._again(x, ctx, e, wait, tr("Fichier non reçu : la connexion au cloud a échoué."))
        if part.stat().st_size != a.size or digest(part) != a.sha256:
            part.unlink()
            raise ValueError(tr("Le fichier reçu n'est pas celui qui était attendu : rien n'a été envoyé à la machine."))
        os.replace(part, dest)
        return self._ready(x, ctx, dest)

    @staticmethod
    def _ready(x: _Active, ctx: Any, path: Path) -> Path:
        x.step = "send"
        ctx.progress(0.0, tr("Envoi vers l'imprimante…"))
        return path

    def _download(self, x: _Active, part: Path, ctx: Any) -> None:
        def go_on() -> None:
            if ctx.cancelled:
                raise ValueError(tr("Lancement annulé"))
        url, signed = self._request(x, "file")
        fetch(url, signed, part, x.args.size, lambda far: ctx.progress(far, tr("Réception du fichier…")), go_on)

    # ---------------------------------------------------------------- the start
    def _check(self, x: _Active) -> None:
        now = self.store.link
        if not now or now["device_id"] != x.link["device_id"] or not self.store.policy["remote_prints"]:
            raise ValueError(tr("Non autorisé sur ce Bridge : à activer sur le Bridge lui-même."))
        if time.monotonic() > x.until:
            raise ValueError(tr("Trop de temps a passé depuis la demande : relancez l'impression."))
        with autostart.locked():
            free, why = autostart.printer_free(x.printer["id"], x.print_id)
            if not free:
                raise ValueError(tr("« {0} » n'est pas libre ({1})", x.printer["name"], why))
            if autostart.printed_since(x.printer["id"], x.since):
                raise ValueError(tr("Une impression a eu lieu sur « {0} » depuis la demande : une pièce est peut-être encore sur le plateau.",
                                    x.printer["name"]))

    def _may_start(self, x: _Active, ctx: Any) -> None:
        x.step, wait = "start", 1.0
        if ctx.cancelled:
            raise ValueError(tr("Lancement annulé"))
        self._check(x)
        url, signed = self._request(x, "start")
        while True:
            try:
                r = httpx.post(url, headers=signed, timeout=20, verify=tls())
                if r.status_code >= 500 or r.status_code == 429:
                    raise httpx.HTTPStatusError(str(r.status_code), request=r.request, response=r)
                break
            except httpx.HTTPError as e:
                wait = self._again(x, ctx, e, wait, tr("Sans réponse du cloud, l'impression n'a pas été lancée."))
        if r.status_code != 200:
            raise ValueError(said(r))
        self._check(x)
        if not self.store.print_starts(x.args.job):       # written before the machine is told
            raise ValueError(tr("Lancement annulé"))
