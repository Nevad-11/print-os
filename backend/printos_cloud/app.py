"""The web service: one process, one application (a modular monolith)."""
from __future__ import annotations

import html
import logging
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from printos.assistant import rules as assistant_rules
from printos.bridge import protocol
from printos.camera.hub import hub as camera_hub
from printos.camera.timelapse import timelapses
from printos.camera.watch import watch
from printos.core import db as engine_db
from printos.core import files as engine_files
from printos.core import i18n, tenancy
from printos.core.config import APP_VERSION
from printos.core.events import bus
from printos.core.i18n import LANGS, tr
from printos.core.jobs import jobs
from printos.core.secrets import secrets_store
from printos.mesh import service as mesh
from printos.modules import automation, maintenance, printqueue
from printos.modules.repo import NotFound
from printos.modules.services import PrintWriteError
from printos.printers.adapters import AdapterError
from printos.printers.monitor import monitor
from printos.slicing import base as slicing
from printos.simulation import runs as simulation_runs
from printos.slicing.jobs import slicing_jobs
from printos.slicing.orca import orca

from . import account_security, accounts, assistant, automations, billing, bridges, cameras, contracts, copies, films, importer, organizations, prints, push, works, workshop, workshop_models, workspaces
from .access import WRITE, access_to
from .buckets import StorageDown
from .compute import Compute
from .computing import Computers, RemoteOrca
from .config import CloudSettings
from .context import NOT_ALLOWED, Service
from .database import Database, EngineDatabase
from .entitlements import LimitReached, Plans
from .mailer import Mailer
from .modules import BODY, upload_size
from .scheduler import Scheduler
from .security import TooMany
from .storage import AtOnce, WorkspaceFiles
from .vault import Vault, read_keys
from .workshop_plans import WorkshopPlans

log = logging.getLogger("printos.cloud")
_WORKSPACE = re.compile(r"/api/w/([^/]+)(/|$)")
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_IMPORT = re.compile(r"/api/w/[^/]+/cloud/import/[^/]+")
_PIECE = re.compile(r"/api/bridge/(films/[^/]+/(poster|parts/\d+)|works/[^/]+/(announce|outputs/[^/]+/\d+|end)|copies/[^/]+/(offer|parts/\d+|keep)|asks/[^/]+/answer)")
API_CSP = "default-src 'none'; frame-ancestors 'none'; sandbox"      # a file sent by someone is never a page of ours
REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; sandbox"      # a page the engine writes, with its style
_REPORT = re.compile(r"/api/w/[^/]+/reports/file/[^/]+")
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


def _error(status: int, message: str, **headers: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status, headers=headers)


def _too_large(most: int) -> str:
    return tr("Fichier trop volumineux ({0} Mo au maximum).", most >> 20)


def _limited(receive: Any, most: int) -> Any:
    """A request may announce less than it sends, or nothing at all."""
    seen = 0

    async def inner() -> Any:
        nonlocal seen
        m = await receive()
        seen += len(m.get("body", b""))
        if seen > most:
            raise HTTPException(413, _too_large(most))
        return m
    return inner


class Door:
    """Runs before any route, and before the body is read: language, session, protection against forged requests,
    and for /api/w/{workspace}/… membership. The engine then works for that workspace only."""

    def __init__(self, app: Any, service: Service) -> None:
        self.app, self.s = app, service
        self.uploads = AtOnce(4, 32)                 # files being received take room on the disk before they are counted

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        path = scope["path"]

        began = time.monotonic()

        async def send_safe(m: Any) -> None:
            if m["type"] == "http.response.start":
                self.s.metrics.request(path, m["status"], time.monotonic() - began)
                extra = {"x-content-type-options": "nosniff", "referrer-policy": "no-referrer", "x-frame-options": "DENY",
                         "content-security-policy": (REPORT_CSP if _REPORT.fullmatch(path) else API_CSP) if path.startswith("/api/") else CSP, "permissions-policy": "camera=(), microphone=(), geolocation=()"}
                if self.s.settings.secure:
                    extra["strict-transport-security"] = "max-age=31536000"
                have = {k.lower() for k, _ in m["headers"]}
                if path.startswith("/api/") and b"cache-control" not in have:
                    extra["cache-control"] = "no-store"
                m["headers"] = [*m["headers"], *((k.encode(), v.encode()) for k, v in extra.items())]
            await send(m)

        with tenancy.use_language(self._lang(request)):
            if not path.startswith("/api/"):
                return await self.app(scope, receive, send_safe)
            refused = await self._check(request, path)
            if refused:
                return await refused(scope, receive, send_safe)
            a, u = getattr(request.state, "access", None), getattr(request.state, "user", None)
            tenant = self.s.tenant(a.workspace_id, self._lang(request), a.timezone, u.id) if a and u else None
            upload = upload_size(request.method, path[len("/api/w/") + 36:]) if a else None
            most = upload or (importer.MAX_FILE if _IMPORT.fullmatch(path) else protocol.FILM_PART if _PIECE.fullmatch(path) else BODY)
            if int(request.headers.get("content-length") or 0) > most:
                return await _error(413, _too_large(most))(scope, receive, send_safe)
            if upload and WRITE not in a.permissions:       # known already: do not receive the file for nothing
                return await _error(403, tr(NOT_ALLOWED))(scope, receive, send_safe)
            if upload and not self.uploads.start(a.workspace_id):
                return await _error(503, tr("Trop de fichiers envoyés en même temps. Réessayez dans un instant."))(scope, receive, send_safe)
            try:
                with tenancy.use(tenant):
                    await self.app(scope, _limited(receive, most), send_safe)
            except ClientDisconnect:                 # gone while sending: nobody to answer, and no error of the service
                log.info("%s %s: the sender left in the middle", request.method, path.split("/")[2])
            finally:
                if upload:
                    self.uploads.end(a.workspace_id)

    @staticmethod
    def _lang(request: Request) -> str:
        wanted = request.headers.get("x-printos-lang") or request.headers.get("accept-language", "")
        return wanted[:2].lower() if wanted[:2].lower() in LANGS else "en"

    async def _check(self, request: Request, path: str) -> JSONResponse | None:
        if path in (billing.WEBHOOK, "/api/health", "/api/metrics") or path.startswith("/api/emails/refuse/"):
            return None                              # Stripe signs what it sends, an e-mail holds its own key; none of them has a session nor a page
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # a page of another site can neither add this header nor pretend to come from here
            origin = request.headers.get("origin")
            if not request.headers.get("x-printos-request") or (origin and origin != self.s.settings.public_url):
                return _error(403, tr("Requête refusée : origine inattendue."))
        if path.startswith("/api/bridge/"):
            return None
        m = _WORKSPACE.match(path)

        def who() -> Any:
            user = accounts.user_of(self.s, request.cookies.get(self.s.settings.cookie_name))
            if user is None or not m or not _UUID.fullmatch(m[1]):
                return user, None
            with self.s.db.tx(user=user.id) as c:
                return user, access_to(c, user.id, m[1], self.s.plans)
        user, access = await run_in_threadpool(who)
        request.state.user = user
        if not m:
            return None
        if user is None:
            return _error(401, tr("Connectez-vous pour continuer."))
        if access is None:
            return _error(404, tr("Espace de travail introuvable"))
        if access.locked:                            # signed in, not strongly enough (RFC 9470 answers 401 too): the page starts again and says why
            return _error(401, tr("« {0} » demande la double authentification : activez-la pour ouvrir cet espace.", access.organization))
        request.state.access = access
        return None


def create_app(settings: CloudSettings | None = None) -> FastAPI:
    settings = settings or CloudSettings.from_env()
    i18n.brand = settings.brand
    s = Service(settings, Database(settings.database_url, settings.pool_size), Plans(settings.plans_file, settings.default_plan), Mailer(settings))
    s.hub, s.files, s.workshop_plans = bridges.Hub(s), WorkspaceFiles(s), WorkshopPlans()
    s.automations, s.cameras = automations.Automations(s), cameras.Cameras(s, s.hub)
    keys = read_keys(settings.secret_key)
    s.vault, s.assistant = Vault(keys) if keys else None, assistant.WorkspaceRules(s)
    s.compute, s.computers = Compute(settings.compute_at_once, settings.compute_memory_mb), Computers(s, s.hub)
    s.billing = billing.Billing(s) if settings.stripe_secret_key else None
    s.push = push.Push(s) if settings.push_key else None
    scheduler = Scheduler(s)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import asyncio
        await run_in_threadpool(s.files.contents.check)
        await run_in_threadpool(s.db.open)
        # from here on, this process's engine works on PostgreSQL and reaches printers through Bridges only
        engine_db.set_backend(EngineDatabase(s.db))
        engine_files.set_store(s.files)
        mesh.set_engine(s.compute)
        jobs.widen(64)
        monitor.remote, monitor.enabled = s.hub, False
        camera_hub.remote, timelapses.remote, watch.remote = s.cameras, s.hub.films, s.hub.watch
        slicing.register(RemoteOrca(s.computers))
        slicing_jobs.elsewhere = s.hub.works
        simulation_runs.set_engine(s.hub.works.simulations)
        secrets_store.vault = s.vault
        assistant_rules.set_rules(s.assistant)
        s.hub.loop = asyncio.get_running_loop()
        maintenance.start_listening()
        printqueue.start_listening()
        automation.engine.service = s.automations
        automation.engine.start_listening()
        bus.start()
        scheduler.start()
        s.automations.start()
        if s.push:
            s.push.start()
        logging.getLogger("printos").addHandler(s.metrics.errors)
        log.info("PRINT OS Cloud %s (%s) — %s", APP_VERSION, settings.env, settings.public_url)
        try:
            yield
        finally:
            logging.getLogger("printos").removeHandler(s.metrics.errors)
            await run_in_threadpool(scheduler.stop)
            await run_in_threadpool(s.automations.stop)
            if s.push:
                await run_in_threadpool(s.push.stop)
            s.compute.stop()
            await run_in_threadpool(s.assistant.stop)
            bus.stop()
            automation.engine.service = None
            monitor.remote = camera_hub.remote = timelapses.remote = watch.remote = None
            slicing.register(orca)
            slicing_jobs.elsewhere = None
            simulation_runs.set_engine(None)
            assistant_rules.set_rules(None)
            secrets_store.vault = None
            engine_files.set_store(None)
            mesh.set_engine(None)
            engine_db.set_backend(None)
            await run_in_threadpool(s.db.close)

    dev = settings.env == "development"
    app = FastAPI(title="PRINT OS Cloud", version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json" if dev else None)
    app.state.service = s
    app.state.scheduler = scheduler
    app.add_middleware(Door, service=s)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, e: NotFound) -> JSONResponse:
        return _error(404, str(e))

    @app.exception_handler(AdapterError)
    async def machine(_: Request, e: AdapterError) -> JSONResponse:
        return _error(409, str(e))

    @app.exception_handler(LimitReached)
    async def limit_reached(_: Request, e: LimitReached) -> JSONResponse:
        return _error(402, str(e))

    @app.exception_handler(TooMany)
    async def too_many(_: Request, e: TooMany) -> JSONResponse:
        return _error(429, tr("Trop d'essais. Réessayez dans {0} min.", max(1, round(e.retry_after / 60))), **{"Retry-After": str(e.retry_after)})

    @app.exception_handler(PrintWriteError)
    async def write_error(_: Request, e: PrintWriteError) -> JSONResponse:
        return _error(503, str(e))

    @app.exception_handler(StorageDown)
    async def storage_down(_: Request, e: StorageDown) -> JSONResponse:
        return _error(503, str(e))

    @app.exception_handler(sqlite3.IntegrityError)
    async def integrity(_: Request, e: sqlite3.IntegrityError) -> JSONResponse:
        log.warning("refused by the database: %s", e)
        return _error(400, tr("Valeur refusée : élément lié introuvable ou champ obligatoire vide."))

    @app.exception_handler(psycopg.DataError)
    async def unwritable(_: Request, e: psycopg.DataError) -> JSONResponse:
        """A value that a column cannot hold: a null character in a text, a number too large."""
        log.warning("refused by the database: %s", e)
        return _error(400, tr("Valeur refusée."))

    @app.exception_handler(ValueError)
    async def value_error(_: Request, e: ValueError) -> JSONResponse:
        return _error(400, str(e))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        """The submitted values are not repeated (a password may be among them)."""
        first = e.errors()[0]
        text = str((first.get("ctx") or {}).get("error") or f"{'.'.join(map(str, first['loc'][1:]))} : {first['msg']}")
        return _error(422, text)

    @app.get("/api/health")
    def health() -> JSONResponse:
        """For whoever watches the service, or restarts it: 503 when it cannot do its work."""
        try:
            with s.db.tx(wait=3) as c:
                c.execute("SELECT 1")
            ok = not scheduler.stuck()
        except (psycopg.Error, PoolTimeout):
            ok = False
        return JSONResponse({"ok": ok, "version": APP_VERSION}, 200 if ok else 503)

    if settings.metrics_token:
        @app.get("/api/metrics")
        def metrics(request: Request) -> Response:
            if not s.metrics.allowed(s, request.headers.get("authorization", "")):
                return _error(401, tr("Connectez-vous pour continuer."))
            return Response(s.metrics.text(s, scheduler), media_type="text/plain; version=0.0.4; charset=utf-8")

    app.include_router(accounts.router, prefix="/api")
    app.include_router(account_security.router, prefix="/api")
    app.include_router(workspaces.account, prefix="/api")
    app.include_router(organizations.router, prefix="/api")
    app.include_router(billing.router, prefix="/api")
    app.include_router(contracts.router, prefix="/api")
    app.include_router(automations.public, prefix="/api")
    app.include_router(workspaces.workspace, prefix=workshop.PREFIX + "/cloud")
    app.include_router(bridges.workspace, prefix=workshop.PREFIX + "/cloud")
    app.include_router(importer.workspace, prefix=workshop.PREFIX + "/cloud")
    app.include_router(copies.workspace, prefix=workshop.PREFIX + "/cloud")
    app.include_router(push.workspace, prefix=workshop.PREFIX + "/cloud")
    app.include_router(automations.workspace, prefix=workshop.PREFIX)
    app.include_router(assistant.workspace, prefix=workshop.PREFIX)
    app.include_router(bridges.public, prefix="/api/bridge")
    app.include_router(prints.public, prefix="/api/bridge")
    app.include_router(cameras.public, prefix="/api/bridge")
    app.include_router(films.public, prefix="/api/bridge")
    app.include_router(works.public, prefix="/api/bridge")
    app.include_router(copies.public, prefix="/api/bridge")
    app.include_router(workshop_models.public, prefix="/api/bridge")
    workshop.mount(app)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def unknown(rest: str) -> JSONResponse:
        return _error(404, tr("Introuvable"))

    web = settings.web_dir or Path(__file__).resolve().parents[2] / "frontend" / "dist-cloud"
    if (web / "cloud.html").is_file():
        app.mount("/", _Web(web, settings.brand))
    else:
        log.warning("web interface not built (%s): `npm run build:cloud` in frontend/", web)
    return app


class _Web(StaticFiles):
    def __init__(self, folder: Path, brand: str) -> None:
        super().__init__(directory=folder)
        # the files that say the name of the product by themselves; in the others it goes through tr() (frontend/src/lib/i18n.ts)
        self.named: dict[str, str] = {}
        if brand != "PRINT OS":
            for p in [folder / "cloud.html", folder / "sw.js", *folder.glob("assets/manifest-*.webmanifest")]:
                text = p.read_text(encoding="utf-8").replace("PRINT OS", html.escape(brand) if p.suffix == ".html" else brand)
                self.named[p.relative_to(folder).as_posix()] = text.replace("<html ", f'<html data-brand="{html.escape(brand)}" ', 1)

    async def get_response(self, path: str, scope: Any) -> Any:
        path = "cloud.html" if path in (".", "", "index.html") else path
        r = await super().get_response(path, scope)
        if path in self.named and r.status_code in (200, 304):
            r = Response(self.named[path], media_type=r.media_type or r.headers.get("content-type"))
        # file names under assets/ change with their content
        r.headers["cache-control"] = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return r
