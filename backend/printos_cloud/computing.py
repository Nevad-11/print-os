"""The computers of the workshops, seen as the engines they have: OrcaSlicer, gmsh and CalculiX, through a Bridge whose
owner allowed it.

The engine of PRINT OS asks its slicer as always (`slicing.base.get("orca")`); here the answers come from the first
connected computer, by name, that has one that works. What it says of itself is shared for a moment. The list of its
system presets is kept while it is connected; the same list, given by many workshops, is kept once.
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal

from pydantic import ValidationError

from printos.bridge import protocol as p
from printos.core import tenancy
from printos.core.i18n import tr
from printos.printers.adapters import AdapterError
from printos.slicing.base import EnginePreset, EngineStatus, Progress, SlicerError, SliceRequest, SliceResult
from printos.slicing.orca import INSTALL_URL, LOCAL_KEYS, OrcaSlicerAdapter
from printos.slicing.profiles import SlicingProfileManager

from .context import Service
from .prints import Refused
from .storage import AtOnce

if TYPE_CHECKING:
    from .bridges import Hub, Link

FRESH = 30.0                          # seconds a description is shared
DESCRIBE, READ, LIST = 20.0, 60.0, 110.0      # seconds to answer: what it has; one configuration; the presets, the first time
CATALOG_ROOM, VALUES_ROOM = 16 << 20, 4 << 20
LISTS_KEPT = 8


class Computers:
    def __init__(self, s: Service, hub: "Hub") -> None:
        self.s, self.hub = s, hub
        self._lock = threading.Lock()
        self._asking: dict[str, threading.RLock] = {}                 # one question at a time for each Bridge
        self._said: dict[str, tuple["Link", float, p.Computer]] = {}
        self._listed: dict[str, tuple["Link", str | None, str]] = {}   # Bridge -> (its link, version, which list)
        self._lists: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._checked: dict[str, str] = {}                             # workspace -> the list its presets were checked against
        self.waiting = AtOnce(4, 24)

    # ---------------------------------------------------------------- which computer
    def _links(self) -> list["Link"]:
        t = tenancy.current()
        return sorted((x for x in list(self.hub.links.values()) if t and x.workspace_id == t.id and x.policy.get("computing")), key=lambda x: (x.name.lower(), x.device_id))

    def choose(self, engine: Literal["slicer", "simulator"] = "slicer", refresh: bool = False) -> tuple["Link", p.Computer] | None:
        """A computer that has this engine, else the first one there is."""
        first = None
        for link in self._links():
            seen = self.describe(link, refresh)
            if seen.slicer.compatible if engine == "slicer" else seen.simulator.ready:
                return link, seen
            first = first or (link, seen)
        return first

    def slicer(self) -> tuple["Link", p.Slicer]:
        found = self.choose()
        if not found or not found[1].slicer.compatible:
            raise SlicerError(RemoteOrca.explain(found)[0])
        return found[0], found[1].slicer

    @staticmethod
    def missing(found: tuple["Link", p.Computer] | None, why: str) -> str:
        if found is None:
            return tr("Aucun ordinateur de l'atelier ne calcule pour cet espace : ouvrez PRINT OS dans l'atelier, puis autorisez les calculs dans Paramètres › PRINT OS Cloud.")
        return tr("Sur « {0} » : {1}", found[0].name, why)

    def describe(self, link: "Link", refresh: bool = False) -> p.Computer:
        asked = time.monotonic()

        def known() -> p.Computer | None:
            said = self._said.get(link.device_id)
            return said[2] if said and said[0] is link and (said[1] > asked if refresh else asked - said[1] < FRESH) else None

        def ask() -> p.Computer:
            try:
                r = self._ask(link, "compute.describe", {"refresh": refresh}, DESCRIBE)
                seen = r.computer or p.Computer(slicer=p.Slicer(problems=[tr("Réponse inattendue du Bridge.")]))
            except SlicerError as e:
                seen = p.Computer(slicer=p.Slicer(problems=[str(e)[:500]]))
            self._said[link.device_id] = (link, time.monotonic(), seen)
            return seen
        return self._shared(link, known, ask)

    # ---------------------------------------------------------------- what is asked
    def _shared(self, link: "Link", known: Callable[[], Any], ask: Callable[[], Any]) -> Any:
        """The answer someone else is already waiting for serves everyone."""
        if (have := known()) is not None:
            return have
        if not self.waiting.start(link.workspace_id):          # each one waiting holds a thread of the service
            raise SlicerError(tr("Trop de demandes en même temps vers l'ordinateur de l'atelier. Réessayez dans un instant."))
        try:
            with self._lock:
                mine = self._asking.setdefault(link.device_id, threading.RLock())
            with mine:
                have = known()
                return ask() if have is None else have
        finally:
            self.waiting.end(link.workspace_id)

    def _ask(self, link: "Link", name: str, args: dict[str, Any], timeout: float) -> p.Result:
        t = tenancy.current()
        try:
            return self.hub.ask(link.workspace_id, link.device_id, name, args, t.user_id if t else None, timeout)
        except Refused as e:
            raise SlicerError(str(e), e.code) from None
        except AdapterError as e:
            raise SlicerError(str(e)) from None

    def catalog(self, refresh: bool = False) -> dict[str, Any]:
        link, seen = self.slicer()

        def known() -> dict[str, Any] | None:
            have = self._listed.get(link.device_id)
            return self._lists.get(have[2]) if not refresh and have and have[0] is link and have[1] == seen.version else None

        def ask() -> dict[str, Any]:
            packed = self._ask(link, "slicer.catalog", {"refresh": refresh}, LIST).packed or ""
            which = hashlib.sha256(packed.encode()).hexdigest()
            content = self._lists.get(which)
            if content is None:
                try:
                    content = p.Catalog.model_validate(p.unpack(packed, CATALOG_ROOM)).model_dump(exclude_none=True)
                except (ValueError, ValidationError):
                    raise SlicerError(tr("Réponse inattendue du Bridge.")) from None
                content = {"engine": "orca", "version": None} | content
            with self._lock:
                self._lists[which] = content
                self._lists.move_to_end(which)
                while len(self._lists) > LISTS_KEPT:
                    self._lists.popitem(last=False)
                self._listed[link.device_id] = (link, seen.version, which)
            return content
        out = self._shared(link, known, ask)
        which = self._listed[link.device_id][2]
        if self._checked.get(link.workspace_id) != which:            # presets saved here, against the list they now start from
            self._checked[link.workspace_id] = which
            SlicingProfileManager("orca").check_all()
        return out

    def presets_changed(self, workspace_id: str) -> None:
        """Some came from elsewhere: checked when the list is next read."""
        self._checked.pop(workspace_id, None)

    def resolve(self, presets: dict[str, EnginePreset]) -> dict[str, Any]:
        link, _ = self.slicer()
        try:
            args = p.PresetsArgs.model_validate({t: {"name": x.name, "inherits": x.inherits, "values": x.values} for t, x in presets.items()}).model_dump()
        except ValidationError:
            raise SlicerError(tr("Ces réglages ne peuvent pas être envoyés à l'atelier.")) from None

        def ask() -> dict[str, Any]:
            try:
                values = p.unpack(self._ask(link, "slicer.resolve", args, READ).packed or "", VALUES_ROOM)
            except ValueError:
                values = None
            if not isinstance(values, dict) or len(values) > 5000 or not all(len(k) <= 80 and _plain(v) for k, v in values.items()):
                raise SlicerError(tr("Réponse inattendue du Bridge."))
            return values
        return self._shared(link, lambda: None, ask)

    def bridge_gone(self, device_id: str) -> None:
        with self._lock:
            for kept in (self._said, self._listed, self._asking):
                kept.pop(device_id, None)


def _plain(v: Any) -> bool:
    return v is None or isinstance(v, (str, int, float, bool)) or isinstance(v, list) and all(x is None or isinstance(x, (str, int, float, bool)) for x in v)


class RemoteOrca(OrcaSlicerAdapter):
    """The same settings, rules and formats as the workshop's OrcaSlicer, which is the one that answers and slices."""

    def __init__(self, computers: Computers) -> None:
        super().__init__()
        self._computers = computers

    @staticmethod
    def explain(found: tuple["Link", p.Computer] | None) -> list[str]:
        return [Computers.missing(found, x) for x in (found and found[1].slicer.problems) or [tr("OrcaSlicer n'est pas utilisable")]]

    def status(self, refresh: bool = False) -> EngineStatus:
        found = self._computers.choose(refresh=refresh)
        seen = found[1].slicer if found else p.Slicer()
        good = bool(found and seen.compatible)
        return EngineStatus(id=self.id, name=self.name, technology=self.technology, available=seen.available, compatible=good, version=seen.version,
                            tested_versions=list(seen.tested_versions), min_version=seen.min_version, install_url=INSTALL_URL,
                            license=tr("AGPL-3.0 — programme séparé, non inclus dans PRINT OS"), problems=[] if good else self.explain(found),
                            warnings=[tr("Sur « {0} » : {1}", found[0].name, x) for x in seen.warnings] if found else [], source=found[0].name if found else None)

    def catalog(self, refresh: bool = False) -> dict[str, Any]:
        return self._computers.catalog(refresh)

    def resolve(self, machine: EnginePreset, process: EnginePreset, filament: EnginePreset, work_dir: Path) -> dict[str, Any]:
        return self._computers.resolve({"machine": machine, "process": process, "filament": filament})

    def reserved_keys(self) -> set[str]:
        return super().reserved_keys() | LOCAL_KEYS

    def slice(self, req: SliceRequest, progress: Progress, cancelled: Callable[[], bool]) -> SliceResult:
        raise NotImplementedError("slicing is a work given to a Bridge (works.py)")
