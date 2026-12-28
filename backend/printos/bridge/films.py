"""Timelapses shared with the workspace: its members can start and stop one, and the finished film is kept there.

Refused unless the permission "timelapses" was given on this Bridge, and never for what was filmed before. The engine
records and encodes as it always does (camera/timelapse.py), with or without the Internet. What becomes of a recording
goes through the journal; the finished film then goes up in pieces, taken up again where a cut stopped it, and is
checked by its SHA-256 at the end. The pictures it is made of do not leave, and the film here stays where it is.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from ..camera.timelapse import timelapses
from ..core.config import get_settings
from ..core.i18n import tr
from ..modules import registry
from ..modules.repo import NotFound
from . import protocol as p
from .cameras import light
from .store import BridgeStore
from .transfer import ask, bring, digest

log = logging.getLogger("printos.bridge")
EVERY = 5.0                     # seconds between two looks at the recordings
FRAMES_EVERY = 30.0             # the number of pictures of a recording is told at most this often
FULL_AGAIN = 900.0              # the workspace has no room: seconds before asking again
WAIT, LONGEST_WAIT = 5.0, 600.0
ATTEMPTS = 3                    # films that arrived damaged


class Films:
    def __init__(self, store: BridgeStore, online: Callable[[], bool]) -> None:
        self.store, self._online = store, online
        self._stop, self._wake = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._told: dict[str, float] = {}                     # recording -> when its pictures were last counted
        self._later: dict[str, tuple[float, float]] = {}      # film -> (not before, how long it waited)
        self._damaged: dict[str, int] = {}
        self._full: set[str] = set()
        self._sending: tuple[str, float] | None = None        # name, how far

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bridge-films", daemon=True)
        self._thread.start()

    def changed(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            again = False
            try:
                self.collect()
                again = self._online() and self.bring_one()
            except Exception:  # noqa: BLE001 - the films must never take the rest down
                if not self._stop.is_set():
                    log.exception("films")
            if not again:
                self._wake.wait(EVERY)
            self._wake.clear()

    def status(self) -> dict[str, Any]:
        """For the person in the workshop."""
        waiting, sending = self.store.films("ready"), self._sending
        return {"waiting": len(waiting), "sending": sending[0] if sending else None, "progress": sending[1] if sending else None,
                "full": any(ref in self._full for ref, _ in waiting)}

    # ---------------------------------------------------------------- commands
    def begin(self, printer: dict[str, Any], options: dict[str, Any]) -> p.FilmRecord:
        row = timelapses.start(printer["id"], None, options)
        self.store.follow_film(p.ref(row), row["id"])
        self.changed()
        return self._record(row)

    def end(self, film: str, cancel: bool) -> None:
        row = registry.timelapses.find(int(film.split("-")[0]))
        if row is None or p.ref(row) != film or self.store.film(film) is None:       # nothing about a film that is not shared
            raise NotFound(tr("Timelapse introuvable dans l'atelier"))
        timelapses.stop(row["id"], cancel=cancel)
        self.changed()

    # ---------------------------------------------------------------- journal
    def collect(self) -> None:
        """Puts in the journal what became of the recordings since the last time."""
        link = self.store.link
        if not link:
            return
        if not self.store.policy["timelapses"]:
            for film, _ in self.store.films("open") + self.store.films("ready"):
                self._leave(film, tr("Partage des timelapses arrêté dans l'atelier : le film y est resté."))
            return
        since = max(link["since"], self.store.get("films_since", 0), self.store.get("films_seen", 0))
        for r in registry.timelapses.list(extra_sql="created_at >= ? AND printer_id IS NOT NULL", extra_params=[since], order="created_at ASC", limit=500):
            if self.store.film(p.ref(r)) is None:
                self.store.follow_film(p.ref(r), r["id"])
            if r["created_at"] > since:
                self.store.set("films_seen", r["created_at"])
        for film, tid in self.store.films("open"):
            row = registry.timelapses.find(tid)
            if row is None or p.ref(row) != film:
                self._leave(film, tr("Supprimé dans l'atelier avant d'être envoyé."))
            else:
                self._tell(film, row)

    def _tell(self, film: str, row: dict[str, Any]) -> None:
        if row["status"] == "recording":
            if time.monotonic() - self._told.get(film, -FRAMES_EVERY) < FRAMES_EVERY:
                return
            self._told[film] = time.monotonic()
        else:
            self._told.pop(film, None)
        sha256 = size = why = None
        if row["status"] == "done":
            path = self._path(row, "video_path")
            if not path.is_file():
                why = tr("Le film n'est plus dans l'atelier.")
            elif path.stat().st_size > p.MAX_FILM:
                why = tr("Film trop volumineux pour être envoyé ({0} Mo au maximum) : il reste dans l'atelier.", p.MAX_FILM >> 20)
            else:
                size, sha256 = path.stat().st_size, digest(path)
        record = self._record(row, sha256=sha256, size=size, why=why)
        self.store.tell_film(record.model_dump(exclude_none=True),
                             "open" if row["status"] in ("recording", "encoding") else "ready" if sha256 else "over")

    def _leave(self, film: str, why: str) -> None:
        """Nothing more will come of it. Only that is said, not what it was."""
        _, content = self.store.film(film) or (None, None)
        if content:
            self.store.tell_film({"id": film, "printer": content["printer"], "status": "left", "error": why}, "over")
        else:
            self.store.end_film(film)

    @staticmethod
    def _record(row: dict[str, Any], sha256: str | None = None, size: int | None = None, why: str | None = None) -> p.FilmRecord:
        pr = registry.prints.find(row["print_id"]) if row["print_id"] else None
        why = why or row["error"]
        if why and re.search(r"[/\\]", why):                 # what FFmpeg says quotes folders of this computer
            why = tr("L'encodage a échoué : voir ce timelapse dans l'atelier.")
        return p.FilmRecord(
            id=p.ref(row), printer=p.ref(registry.printers.get(row["printer_id"])), print=p.ref(pr) if pr else None, name=row["name"][:500],
            status=row["status"], mode=row["mode"], interval_s=row["interval_s"], every_n_layers=row["every_n_layers"], fps=row["fps"], frames=row["frames"],
            started_at=row["started_at"], ended_at=row["ended_at"], duration_s=row["duration_s"], size=size, sha256=sha256, error=why and why[:1000])

    @staticmethod
    def _path(row: dict[str, Any], key: str) -> Path:
        return get_settings().timelapses_dir / (row[key] or "-")

    # ---------------------------------------------------------------- the film
    def _allowed(self, link: dict[str, Any]) -> bool:
        now = self.store.link
        return bool(not self._stop.is_set() and now and now["device_id"] == link["device_id"] and self.store.policy["timelapses"])

    def bring_one(self) -> bool:
        """Brings up the next film. False: there is none to bring now."""
        link = self.store.link
        now = time.monotonic()
        film, tid = next(((f, t) for f, t in self.store.films_to_bring() if self._later.get(f, (0.0, 0.0))[0] <= now), (None, 0))
        if not link or not film or not self._allowed(link):
            return False
        row = registry.timelapses.find(tid)
        path = self._path(row, "video_path") if row else None
        if row is None or path is None or p.ref(row) != film or not path.is_file():
            self._leave(film, tr("Supprimé dans l'atelier avant d'être envoyé."))
            return True
        self._sending = (row["name"], 0.0)
        try:
            code = self._bring(link, film, row, path)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as e:       # cut, or an answer that makes no sense
            log.info("film %s: %s", film, type(e).__name__)
            code = 0
        finally:
            self._sending = None
        self._full.discard(film)
        if code in (200, 409):                                    # 409: deleted there meanwhile, or not wanted any more
            self.store.end_film(film)
        elif code == 402:
            self._full.add(film)
            self._later[film] = (time.monotonic() + FULL_AGAIN, 0.0)
        elif code == 422 and self._damaged.get(film, 0) + 1 >= ATTEMPTS:
            self._leave(film, tr("Le film n'a pas pu être envoyé : il reste dans l'atelier."))
        else:
            if code == 422:
                self._damaged[film] = self._damaged.get(film, 0) + 1
            wait = min(max(WAIT, self._later.get(film, (0.0, 0.0))[1] * 2), LONGEST_WAIT)
            self._later[film] = (time.monotonic() + wait, wait)
        return True

    def _bring(self, link: dict[str, Any], film: str, row: dict[str, Any], path: Path) -> int:
        """The last answer of the cloud, 0 when it was interrupted here."""
        r = self._ask(link, film, "POST", "offer")
        if r.status_code != 200:
            return r.status_code
        if not r.json()["poster"] and (cover := self._cover(row)):
            self._ask(link, film, "PUT", "poster", cover)        # refused: the film goes without

        def told(far: float) -> None:
            self._sending = (row["name"], far)
        code = bring(path, int(r.json()["received"]), lambda have, piece: self._ask(link, film, "PUT", f"parts/{have}", piece), told, lambda: self._allowed(link))
        return self._ask(link, film, "POST", "end").status_code if code == 200 else code

    def _cover(self, row: dict[str, Any]) -> bytes | None:
        try:
            return light(self._path(row, "poster_path").read_bytes())
        except Exception as e:  # noqa: BLE001 - missing or damaged
            log.info("timelapse %s has no cover (%s)", row["id"], type(e).__name__)
            return None

    @staticmethod
    def _ask(link: dict[str, Any], film: str, method: str, step: str, data: bytes = b"") -> httpx.Response:
        return ask(link, method, p.FILM_PATH.format(film=film, step=step), lambda sha256: p.signed_film(link["cloud"], link["device_id"], film, step, sha256), data)
