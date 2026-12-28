"""The commands a cloud may send to this Bridge: the closed list of protocol.COMMANDS, each checked here again
(arguments, local permission, state of the machine), recorded, and carried out at most once."""
from __future__ import annotations

import logging
import secrets
import time
from typing import Any
from urllib.parse import urlsplit

from ..api.schemas import PrinterIn
from ..core.db import audit
from ..core.i18n import tr
from ..modules import registry
from ..modules.repo import NotFound
from ..printers import drivers
from ..printers.adapters import AdapterError
from ..printers.discovery import discover_all
from ..printers.monitor import monitor
from ..slicing.base import SlicerError
from . import computing
from .ai import Models
from .cameras import Cameras
from .computing import without_paths
from .films import Films
from .library import LibraryCopy
from .machines import Machines
from .watch import FailureWatch, set_films
from .prints import PrintJobs, Refused, without_address
from .protocol import (COMMANDS, READS, AddArgs, AskArgs, CameraArgs, CancelArgs, Command, ControlArgs, CopyArgs, DeleteFilesArgs, DismissArgs, FilmSetupArgs, Found, ListFilesArgs, MachineArgs,
                       PresetsArgs, PrinterArgs, Result, SendArgs, StartFileArgs, TaskArgs,
                       StartFilmArgs, StopFilmArgs, WatchSetupArgs, WatchTestArgs, WorkArgs, logged, ref)
from .store import BridgeStore
from .works import Works

log = logging.getLogger("printos.bridge")
_FOUND_FOR = 15 * 60


def _public_name(found: dict[str, Any], conn: dict[str, Any], fallback: str) -> str:
    """What the machine calls itself, unless that is its address or its serial number: those stay here."""
    private = {str(conn[k]) for k in ("host", "serial") if conn.get(k)}
    if conn.get("base_url"):
        private.add(urlsplit(conn["base_url"]).hostname or "")
    for name in (found.get("name"), found.get("model")):
        if name and not any(x and x.lower() in str(name).lower() for x in private):
            return str(name)[:200]
    return fallback[:200]


class CommandRunner:
    def __init__(self, store: BridgeStore, prints: PrintJobs, cameras: Cameras, films: Films, works: Works, library: LibraryCopy, models: Models) -> None:
        self.store, self.prints, self.cameras, self.films, self.works, self.library, self.models = store, prints, cameras, films, works, library, models
        self.watch = FailureWatch(store)
        self.machines = Machines(store)
        self._found: dict[str, tuple[float, dict[str, Any]]] = {}      # reference -> what the last scans saw

    def run(self, cmd: Command, received: float) -> Result:
        kept = cmd.name not in READS
        fresh, before = self.store.begin_command(cmd.id, cmd.name) if kept else (True, None)
        if not fresh:
            if before is None:
                return Result(id=cmd.id, status="error", message=tr("Commande interrompue : vérifiez l'état de la machine."))
            return Result.model_validate(before)
        try:
            r = self._run(cmd, received)
        except Refused as e:
            r = Result(id=cmd.id, status="refused", message=str(e))
        except SlicerError as e:
            r = Result(id=cmd.id, status="error", message=without_paths(f"{e} — {e.details}" if e.details else str(e))[:1000], code=e.code)
        except (AdapterError, NotFound, ValueError) as e:
            r = Result(id=cmd.id, status="error", message=without_address(str(e), self._named(cmd))[:1000])
        except Exception:  # noqa: BLE001 - always answer; the details stay in the local log
            log.exception("command %s failed", cmd.name)
            r = Result(id=cmd.id, status="error", message=tr("Erreur interne du Bridge : voir son journal."))
        if not kept:
            return r
        audit(f"cloud:{cmd.by}"[:200], f"bridge.{cmd.name}", {"id": cmd.id, "args": logged(cmd.name, cmd.args), "status": r.status})
        self.store.end_command(cmd.id, r.model_dump(mode="json"))
        return r

    def _run(self, cmd: Command, received: float) -> Result:
        model, permission = COMMANDS[cmd.name]
        args = model.model_validate(cmd.args)
        if permission and not self.store.policy[permission]:
            raise Refused(tr("Non autorisé sur ce Bridge : à activer sur le Bridge lui-même."))
        if time.monotonic() - received > cmd.expires_in:
            raise Refused(tr("Commande expirée"))
        if isinstance(args, SendArgs):
            self.prints.accept(args, registry.printers.get(self._printer(args.printer)))
            return Result(id=cmd.id, status="ok")
        if isinstance(args, WorkArgs):
            self.works.accept(args)
            return Result(id=cmd.id, status="ok")
        if cmd.name == "work.cancel":
            self.works.cancel(args.job)  # type: ignore[attr-defined]
            return Result(id=cmd.id, status="ok")
        if isinstance(args, CopyArgs):
            return Result(id=cmd.id, status="ok", total=self.library.accept(args))
        if cmd.name == "library.stop":
            self.library.cancel(args.job)  # type: ignore[attr-defined]
            return Result(id=cmd.id, status="ok")
        if cmd.name == "ai.models":
            return Result(id=cmd.id, status="ok", ai=self.models.describe(args.refresh))  # type: ignore[attr-defined]
        if isinstance(args, AskArgs):
            self.models.accept(args)
            return Result(id=cmd.id, status="ok")
        if cmd.name == "compute.describe":
            return Result(id=cmd.id, status="ok", computer=computing.describe(args.refresh))  # type: ignore[attr-defined]
        if cmd.name == "slicer.catalog":
            return Result(id=cmd.id, status="ok", packed=computing.catalog(args.refresh))  # type: ignore[attr-defined]
        if isinstance(args, PresetsArgs):
            return Result(id=cmd.id, status="ok", packed=computing.resolve(args))
        if isinstance(args, CancelArgs):
            self.prints.cancel(args.job)
            return Result(id=cmd.id, status="ok")
        if isinstance(args, CameraArgs):
            self.cameras.watch(args.stream, registry.printers.get(self._printer(args.printer)))
            return Result(id=cmd.id, status="ok")
        if isinstance(args, StartFilmArgs):
            film = self.films.begin(registry.printers.get(self._printer(args.printer)), args.model_dump(exclude={"printer"}, exclude_none=True))
            return Result(id=cmd.id, status="ok", film=film)
        if isinstance(args, StopFilmArgs):
            self.films.end(args.film, args.cancel)
            return Result(id=cmd.id, status="ok")
        if isinstance(args, FilmSetupArgs):
            set_films(registry.printers.get(self._printer(args.printer)), args.settings)
            return Result(id=cmd.id, status="ok")
        if isinstance(args, WatchSetupArgs):
            self.watch.set(registry.printers.get(self._printer(args.printer)), args.settings)
            return Result(id=cmd.id, status="ok")
        if isinstance(args, WatchTestArgs):
            self.watch.test(registry.printers.get(self._printer(args.printer)))
            return Result(id=cmd.id, status="ok")
        if isinstance(args, DismissArgs):
            self.watch.dismiss(args.check)
            return Result(id=cmd.id, status="ok")
        if isinstance(args, ControlArgs):
            return Result(id=cmd.id, status="ok", started=self.machines.run(registry.printers.get(self._printer(args.printer)), args))
        if isinstance(args, TaskArgs):
            return Result(id=cmd.id, status="ok", task=self.machines.task(registry.printers.get(self._printer(args.printer)), args.task))
        if isinstance(args, ListFilesArgs):
            return Result(id=cmd.id, status="ok", files=self.machines.files(registry.printers.get(self._printer(args.printer)), args.location))
        if isinstance(args, DeleteFilesArgs):
            return Result(id=cmd.id, status="ok", failed=self.machines.delete(registry.printers.get(self._printer(args.printer)), args.paths))
        if isinstance(args, StartFileArgs):
            self.machines.print(registry.printers.get(self._printer(args.printer)), args)
            return Result(id=cmd.id, status="ok")
        if cmd.name == "machine.describe":
            return Result(id=cmd.id, status="ok", machine=self.machines.describe(registry.printers.get(self._printer(args.printer))))  # type: ignore[attr-defined]
        if isinstance(args, MachineArgs):
            monitor.command(self._printer(args.printer), args.action)      # refuses what the machine does not offer right now
            return Result(id=cmd.id, status="ok")
        if isinstance(args, PrinterArgs):
            monitor.sync(self._printer(args.printer))
            return Result(id=cmd.id, status="ok")
        if isinstance(args, AddArgs):
            return Result(id=cmd.id, status="ok", printer=self._add(args))
        return Result(id=cmd.id, status="ok", found=self._scan())

    @staticmethod
    def _named(cmd: Command) -> dict[str, Any] | None:
        n = str(cmd.args.get("printer") or "").split("-")[0]
        return registry.printers.find(int(n)) if n.isdigit() else None

    @staticmethod
    def _printer(wanted: str) -> int:
        """Never another machine that would have been given the same number since."""
        p = registry.printers.get(int(wanted.split("-")[0]))
        if ref(p) != wanted:
            raise NotFound(tr("Imprimante introuvable"))
        return p["id"]

    def _scan(self) -> list[Found]:
        now = time.monotonic()
        self._found = {k: v for k, v in self._found.items() if now - v[0] < _FOUND_FOR}
        out = []
        for f in discover_all(3.0, True)["found"][:200]:
            conn = f.get("connection") or {}
            d = drivers.get(conn.get("type") or "")
            if not d:
                continue
            ref = secrets.token_urlsafe(12)
            self._found[ref] = (now, conn)
            out.append(Found(ref=ref, name=_public_name(f, conn, tr(d.name)), driver=d.id,
                             driver_name=tr(d.name)[:200], kinds=list(d.kinds), known=bool(f.get("known")),
                             model=str(f["model"])[:200] if f.get("model") else None,
                             needs_code=any(x.secret and x.required for x in d.fields)))
        return out

    def _add(self, a: AddArgs) -> str:
        """Adds a printer this Bridge found itself: the cloud names it by reference, it never gives an address."""
        seen = self._found.get(a.found)
        if not seen or time.monotonic() - seen[0] > _FOUND_FOR:
            raise ValueError(tr("Cette recherche a expiré : relancez-la."))
        d = drivers.get(seen[1]["type"])
        if d and any(x.secret and x.required for x in d.fields):
            raise Refused(tr("Cette machine demande un code d'accès : ajoutez-la depuis le Bridge, où le code reste."))
        if d and a.kind not in d.kinds:
            raise ValueError(tr("Technologie incompatible avec cette connexion"))
        p = registry.printers.create(PrinterIn(name=a.name, kind=a.kind, connection=seen[1]).model_dump())
        audit("cloud", "printer.create", {"id": p["id"]})
        monitor.sync(p["id"])
        return ref(p)
