"""PRINT OS backend entry point (FastAPI on 127.0.0.1, token-authenticated).

Run (dev):   python -m printos.main --port 8765 --token dev --data-dir ./data
Packaged:    the Tauri shell starts the frozen binary as a sidecar with a random
             token and port, and passes them to the UI.
"""
from __future__ import annotations

import argparse
import hmac
import logging
import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .core import db
from .core.config import APP_VERSION, Settings, extend_tool_path, get_settings, set_settings
from .core.events import bus
from .modules.repo import NotFound
from .core.i18n import tr

log = logging.getLogger("printos")

ALLOWED_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                   "http://localhost:5173", "http://127.0.0.1:5173"]


# What a phone may not do, even with its access key: change what this computer runs, where its keys and data
# go, or replace its data. (method "*" = all; the path matches exactly or as a prefix when it ends with "/")
COMPUTER_ONLY = (("*", "/api/remote"), ("*", "/api/remote/"), ("*", "/api/bridge"), ("*", "/api/bridge/"),
                 ("PUT", "/api/settings/ai"), ("PUT", "/api/settings/ai/"), ("DELETE", "/api/settings/ai/"),
                 ("PUT", "/api/settings/simulation"), ("PUT", "/api/slicing/settings"),
                 ("PUT", "/api/settings/backup"), ("*", "/api/backups/"))


def computer_only(method: str, path: str) -> bool:
    return any(m in ("*", method) and (path.startswith(p) if p.endswith("/") else path == p)
               for m, p in COMPUTER_ONLY)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    db.init_db()
    from .api.printfiles import cleanup_uploads
    from .modules import automation
    from .modules import maintenance, postprocess, printqueue
    automation.seed_defaults()
    cleanup_uploads()
    printqueue.recover()
    printqueue.start_listening()
    from .slicing.manager import manager as slicing
    slicing.jobs.recover()
    maintenance.start_listening()
    if s.start_background:
        from .printers.monitor import monitor
        from .camera.timelapse import timelapses
        bus.start()
        automation.engine.start()
        monitor.start_all()
        timelapses.start_listening()
        from .camera.watch import watch
        watch.start_listening()
        postprocess.service.start()
        from .bridge.service import bridge
        try:   # only when this computer was associated with PRINT OS Cloud
            bridge.start()
        except Exception:  # noqa: BLE001 - never block the desktop app
            log.exception("the link to PRINT OS Cloud could not start")
    log.info("PRINT OS %s — données : %s", APP_VERSION, s.data_dir)
    from .core.remote import remote
    remote.app = app
    try:   # phone access, when the user turned it on
        remote.apply()
    except Exception:  # noqa: BLE001 - never block the desktop app
        log.exception("phone access could not start")
    yield
    remote.stop()
    if s.start_background:
        from .camera.hub import hub
        from .camera.timelapse import timelapses
        from .printers.monitor import monitor
        postprocess.service.stop()
        from .bridge.service import bridge
        bridge.stop()
        from .camera.watch import watch
        watch.shutdown()
        timelapses.shutdown()
        hub.stop_all()
        monitor.stop_all()
        automation.engine.stop()
        bus.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="PRINT OS", version=APP_VERSION, lifespan=lifespan, docs_url="/api/docs",
                  openapi_url="/api/openapi.json")
    app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def auth(request: Request, call_next):
        from .core.remote import SCOPE_FLAG, remote
        path = request.url.path
        via_phone = bool(request.scope.get(SCOPE_FLAG))   # came through the local-network listener
        if via_phone and path in ("/api/docs", "/api/openapi.json"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if request.method == "OPTIONS" or not path.startswith("/api/") or path in ("/api/health",):
            return await call_next(request)
        if path in ("/api/docs", "/api/openapi.json"):
            return await call_next(request)
        header = request.headers.get("authorization", "")
        supplied = header[7:] if header.lower().startswith("bearer ") else request.query_params.get("token", "")
        if via_phone:
            # only the phone access key; phone access itself is managed from the computer only
            if not remote.check(supplied):
                return JSONResponse({"detail": tr("Non autorisé")}, status_code=401)
            if computer_only(request.method, path):
                return JSONResponse({"detail": tr("À régler depuis l'ordinateur")}, status_code=403)
            return await call_next(request)
        token = get_settings().token
        if not supplied or not hmac.compare_digest(supplied.encode(), token.encode()):
            return JSONResponse({"detail": tr("Non autorisé")}, status_code=401)
        return await call_next(request)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, exc: NotFound):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValidationError)
    async def validation(_: Request, exc: ValidationError):
        return JSONResponse({"detail": exc.errors(include_url=False)}, status_code=422)

    from .modules.autostart import ArmedItemError
    from .modules.services import PrintWriteError

    @app.exception_handler(ArmedItemError)
    async def armed_item(_: Request, exc: ArmedItemError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(PrintWriteError)
    async def print_write_error(_: Request, exc: PrintWriteError):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(sqlite3.IntegrityError)
    async def integrity(_: Request, exc: sqlite3.IntegrityError):
        # e.g. a printer or material deleted meanwhile
        log.warning("refused by the database: %s", exc)
        return JSONResponse({"detail": tr("Valeur refusée : élément lié introuvable ou champ obligatoire vide.")}, status_code=400)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    from .api import camera, library, planning, printfiles, slicing, studio, system, workshop
    for r in (system.router, workshop.router, library.router, studio.router, camera.router, printfiles.router, planning.router,
              slicing.router):
        app.include_router(r, prefix="/api")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest(k: str = ""):
        """Home-screen install (phone access): starts the installed app with the access key, which a
        home-screen app (separate storage on iOS) needs to stay paired. Only a valid key is echoed."""
        from .core.remote import remote
        start = f"/?k={k}" if k and remote.check(k) else "/"
        return JSONResponse({
            "name": "PRINT OS", "short_name": "PRINT OS", "id": "/", "start_url": start, "scope": "/",
            "display": "standalone", "background_color": "#0f1117", "theme_color": "#3f4ff2",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
        }, media_type="application/manifest+json", headers={"Cache-Control": "no-store"})

    # Serve the built UI when present (browser mode / packaged without Tauri asset protocol).
    dist = Path(os.environ.get("PRINTOS_UI_DIST", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
    if dist.exists():
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


def _parent_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        SYNCHRONIZE, WAIT_OBJECT_0 = 0x00100000, 0
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(SYNCHRONIZE, False, pid)
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(h, 0) != WAIT_OBJECT_0
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch_parent(pid: int, interval: float = 2.0) -> None:
    """Exit when the desktop shell is gone (closed, killed or crashed): no orphan engine."""
    import threading
    import time

    def loop() -> None:
        while True:
            time.sleep(interval)
            if not _parent_alive(pid):
                log.info("Application parente (%s) arrêtée : arrêt du moteur.", pid)
                try:   # close camera sessions cleanly (printers have few stream slots)
                    from .camera.hub import hub
                    hub.stop_all()
                except Exception:  # noqa: BLE001
                    pass
                os._exit(0)  # SQLite commits are atomic; nothing to flush

    threading.Thread(target=loop, name="parent-watchdog", daemon=True).start()


_data_lock: Any = None      # kept open for the life of the process


def lock_data_dir(folder: Path, wait: float = 10.0) -> bool:
    """One engine per data folder: two would both follow the printers and start the programmed prints.
    Waits a little, for a previous PRINT OS that is still closing. False: another one is running."""
    global _data_lock
    import time
    folder.mkdir(parents=True, exist_ok=True)
    fh = open(folder / "engine.lock", "a+b")
    end = time.monotonic() + wait
    while True:
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _data_lock = fh
            return True
        except (BlockingIOError, PermissionError):
            if time.monotonic() >= end:
                fh.close()
                return False
            time.sleep(0.25)
        except OSError as e:     # file system without locks: run as before
            log.warning("data folder lock unavailable: %s", e)
            _data_lock = fh
            return True


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="printos-backend")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PRINTOS_PORT", 8765)))
    ap.add_argument("--token", default=os.environ.get("PRINTOS_TOKEN"))
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--log-level", default="info")
    a = ap.parse_args(argv)
    logging.basicConfig(level=a.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        print(tr("Refus : l'API ne doit écouter que sur la boucle locale."), file=sys.stderr)
        sys.exit(2)
    if not a.token:
        print(tr("Un jeton est requis (--token ou PRINTOS_TOKEN)."), file=sys.stderr)
        sys.exit(2)
    s = Settings(host=a.host, port=a.port, token=a.token)
    if a.data_dir:
        s.data_dir = Path(a.data_dir)
    set_settings(s)
    extend_tool_path()
    if os.environ.get("PRINTOS_PARENT_PID", "").isdigit():
        watch_parent(int(os.environ["PRINTOS_PARENT_PID"]))
    if not lock_data_dir(s.data_dir):
        print(tr("PRINT OS est déjà ouvert sur ces données."), file=sys.stderr)
        sys.exit(3)
    import uvicorn
    uvicorn.run(create_app(), host=a.host, port=a.port, log_level=a.log_level, access_log=False)


if __name__ == "__main__":
    main()
