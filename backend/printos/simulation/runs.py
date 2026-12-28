"""Simulations of a model or of a file sent to the assistant: asked for, kept, found again.

Where they are computed and kept depends on the program: on this computer for the desktop (`Here`), on a computer of the
workshop for the web service, which installs its own (`set_engine`, printos_cloud/simulations.py).
"""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core import files
from ..core.config import get_settings
from ..core.i18n import tr
from ..core.jobs import JobContext, jobs
from ..modules import registry
from . import fea


class NotReady(RuntimeError):
    """The programs it needs are not there."""


@dataclass
class Part:
    """What is simulated. `key`: its file, for core.files."""
    key: str
    name: str
    model_id: int | None = None
    attachment_id: int | None = None


def of_model(mid: int) -> Part:
    m = registry.models.get(mid)
    return Part(f"files/{m['file_path']}", m["name"], model_id=mid)


def of_attachment(aid: int) -> Part:
    a = registry.attachments.get(aid)
    return Part(f"attachments/{a['path']}", a["file_name"], attachment_id=aid)


class Here:
    """On this computer, with its own gmsh and CalculiX. One folder per run, with the whole result and its summary."""

    def status(self) -> dict[str, Any]:
        return fea.tools_status()

    def start(self, part: Part, params: fea.SimParams) -> dict[str, Any]:
        """A job; its result is the run without what the viewer draws."""
        if not fea.tools_status()["ready"]:
            raise NotReady(tr("gmsh et/ou CalculiX indisponibles (voir Paramètres › Simulation)"))
        return jobs.submit("simulation", tr("Simulation de {0}", part.name), lambda ctx: self._run(part, params, ctx)).public()

    def ask(self, part: Part, params: fea.SimParams) -> dict[str, Any]:
        """The same for the assistant, which waits for the result."""
        return jobs.run_sync("simulation", tr("Simulation (assistant)"), lambda ctx: self._run(part, params, ctx))

    def _run(self, part: Part, params: fea.SimParams, ctx: JobContext) -> dict[str, Any] | None:
        try:
            with files.store().local(part.key) as path:
                r = fea.run_static(path, params, ctx.progress, cancelled=lambda: ctx.cancelled)
        except fea.SimCancelled:
            return None
        if part.model_id is not None:
            r |= {"model_id": part.model_id, "model_name": part.name}
        r["created_at"] = time.time()
        folder = get_settings().simulation_dir / r["run_id"]
        (folder / "result.json").write_text(json.dumps(r), encoding="utf-8")
        r.pop("field", None)
        (folder / "summary.json").write_text(json.dumps(r), encoding="utf-8")
        return r

    # ---------------------------------------------------------------- those already made
    @staticmethod
    def _summary(folder: Path) -> dict[str, Any] | None:
        """Read apart from the drawing, which weighs megabytes. Runs made before that get theirs on the first reading."""
        s = folder / "summary.json"
        if s.exists():
            return json.loads(s.read_text(encoding="utf-8"))
        f = folder / "result.json"
        if not f.exists():
            return None
        r = json.loads(f.read_text(encoding="utf-8"))
        r.pop("field", None)
        r.setdefault("created_at", f.stat().st_mtime)
        s.write_text(json.dumps(r), encoding="utf-8")
        return r

    def list(self, limit: int = 100, model_id: int | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for d in sorted(get_settings().simulation_dir.iterdir(), reverse=True):
            if d.name.startswith("_") or not d.is_dir():
                continue
            r = self._summary(d)
            if r and (model_id is None or r.get("model_id") == model_id):
                out.append(r)
                if len(out) >= limit:
                    break
        return out

    @staticmethod
    def _folder(run_id: str) -> Path | None:
        if not re.fullmatch(r"[\w\-]+", run_id) or run_id.startswith("_"):
            return None
        d = get_settings().simulation_dir / run_id
        return d if (d / "result.json").is_file() else None

    def get(self, run_id: str) -> dict[str, Any] | None:
        """Without what the viewer draws."""
        d = self._folder(run_id)
        return self._summary(d) if d else None

    def raw(self, run_id: str) -> bytes | None:
        """The whole run, as JSON."""
        d = self._folder(run_id)
        return (d / "result.json").read_bytes() if d else None

    def delete(self, run_id: str) -> bool:
        d = self._folder(run_id)
        if d:
            shutil.rmtree(d)
        return d is not None


_engine: Any = Here()


def engine() -> Any:
    return _engine


def set_engine(e: Any) -> None:
    global _engine
    _engine = e or Here()
