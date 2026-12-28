"""Simulations of a workspace: computed by a computer of the workshop (works.py), kept here.

Installed as the engine's own (`printos.simulation.runs`). What the viewer draws comes as numbers, checked, then is
written the way the page reads it. A run follows the model, or the file sent to the assistant, it was made for: it is
deleted with it, and as private as it is.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from pydantic import ValidationError

from printos.bridge import protocol as p
from printos.core import db as engine_db
from printos.core import files, tenancy
from printos.core.i18n import tr
from printos.printers.adapters import AdapterError
from printos.simulation import fea, field
from printos.simulation.runs import NotReady, Part

if TYPE_CHECKING:
    from .context import Service
    from .works import Parts, Works

ANSWER_WITHIN = 120.0             # seconds the assistant waits before it says that the result will come later


class Simulations:
    def __init__(self, s: "Service", works: "Works") -> None:
        self.s, self.works = s, works

    # ---------------------------------------------------------------- for the engine (simulation/runs.py)
    def status(self) -> dict[str, Any]:
        found = self.s.computers.choose("simulator")
        seen = found[1].simulator if found else p.Simulator()
        ready = bool(found and seen.ready)
        return {"gmsh": {"available": seen.gmsh is not None, "version": seen.gmsh}, "ccx": {"available": seen.ccx, "path": None}, "ready": ready, "threads": seen.threads,
                "quality_levels": list(fea.QUALITY), "help": "" if ready else self.s.computers.missing(found, tr("gmsh ou CalculiX n'y est pas installé.")),
                "computer": found[0].name if found else None}

    def start(self, part: Part, params: fea.SimParams) -> dict[str, Any]:
        found = self.s.computers.choose("simulator")
        if not found or not found[1].simulator.ready:
            raise NotReady(self.status()["help"])
        try:
            wanted = p.SimulateParams(**params.model_dump(exclude={"material_label"}))
        except ValidationError:
            raise ValueError(tr("Valeurs hors de ce qu'une pièce peut supporter : vérifiez les propriétés et la force.")) from None
        if wanted.fixed_side == wanted.load_side:
            raise ValueError(tr("La zone fixée et la zone chargée doivent être différentes"))
        # everyone sees the list of works, not what was sent to the assistant
        name = part.name if part.model_id is not None else tr("Fichier de l'assistant")
        inputs, given = self.works.inputs([(part.key, name, 1)])
        about = {"params": params.model_dump(), "model_id": part.model_id, "attachment_id": part.attachment_id}
        work = self.works.start(found[0], "simulate", part.model_id, tr("Simulation de {0}", name), name, inputs, p.SimulateSpec(models=given, params=wanted), about)
        r = self.works.get(work)
        assert r
        return r

    def ask(self, part: Part, params: fea.SimParams) -> dict[str, Any]:
        work = self.start(part, params)["id"]
        until = time.monotonic() + ANSWER_WITHIN
        while time.monotonic() < until:
            r = self.works.get(work)
            if r is None or r["status"] != "running":
                break
            time.sleep(0.5)
        if r and r["status"] == "running":
            return {"status": "running", "note": tr("Simulation toujours en cours dans l'atelier : consultez le résultat plus tard avec simulation_status.")}
        done = self.get(r["result"]["run_id"]) if r and r["status"] == "done" else None
        if done is None:
            raise AdapterError((r and r["error"]) or tr("Simulation annulée"))
        return done

    # ---------------------------------------------------------------- those kept
    @staticmethod
    def _whole(r: Any) -> dict[str, Any]:
        s = json.loads(r[1]) if isinstance(r[1], str) else dict(r[1])
        return {"run_id": r[0], **s, "created_at": r[2], "assumptions": fea.assumptions(s["mesh"]["algorithm"])}

    def list(self, limit: int = 100, model_id: int | None = None) -> list[dict[str, Any]]:
        with engine_db.connect() as c:
            rows = c.execute(f"SELECT run_id, summary, extract(epoch FROM created_at)::float8 FROM simulations {'' if model_id is None else 'WHERE model_id = ?'} ORDER BY created_at DESC, run_id DESC LIMIT ?",
                             (limit,) if model_id is None else (model_id, limit)).fetchall()
        return [self._whole(r) for r in rows]

    def get(self, run_id: str) -> dict[str, Any] | None:
        with engine_db.connect() as c:
            r = c.execute("SELECT run_id, summary, extract(epoch FROM created_at)::float8 FROM simulations WHERE run_id = ?", (run_id,)).fetchone()
        return self._whole(r) if r else None

    def raw(self, run_id: str) -> bytes | None:
        r = self.get(run_id)
        if r is None:
            return None
        with files.store().open(self._key(run_id)) as f:
            return json.dumps(r).encode()[:-1] + b', "field": ' + f.read() + b"}"

    def delete(self, run_id: str) -> bool:
        with engine_db.transaction() as c:            # its file goes with the row (0014), then its content
            n = c.execute("DELETE FROM simulations WHERE run_id = ?", (run_id,)).rowcount
            ws = tenancy.current_id()
            engine_db.after_commit(lambda: self.s.files.clean(ws))
        return n > 0

    @staticmethod
    def _key(run_id: str) -> str:
        return f"simulation/{run_id}.json"

    # ---------------------------------------------------------------- as a kind of work (works.py)
    def asked(self, c: Any, work: str, row_id: int | None) -> None:
        """Nothing else to write."""

    def moved(self, c: Any, work: str, row_id: int | None, far: float, said: str, running: bool) -> None:
        """Only the list of works tells how far it is."""

    def failed(self, r: dict[str, Any], error: str, code: int | None = None, details: str | None = None) -> None:
        """The same."""

    def cancel(self, r: dict[str, Any]) -> None:
        self.works.cancel_work(r["id"])

    @staticmethod
    def fits(parts: "Parts", outcome: Any) -> bool:
        return set(parts) == {"field.bin"}

    def keep(self, c: Any, work: str, r: dict[str, Any], parts: "Parts", outcome: p.SimulateOutcome) -> dict[str, Any]:
        about = r["about"]
        table, n = ("models", about["model_id"]) if about["model_id"] is not None else ("attachments", about["attachment_id"])
        m = c.execute(f"SELECT {'name' if table == 'models' else 'file_name'} FROM {table} WHERE id = ? FOR SHARE", (n,)).fetchone()
        if m is None:
            raise LookupError                          # deleted meanwhile
        try:
            drawn = field.unpack(Path(parts["field.bin"][0]).read_bytes())
        except ValueError:
            raise HTTPException(422, tr("Résultat non valide")) from None
        run_id = fea.new_run_id()
        summary = {"params": about["params"], **outcome.model_dump(exclude={"kind"}), "model_name": m[0]} | ({"model_id": n} if table == "models" else {})
        c.execute("INSERT INTO simulations(run_id, model_id, attachment_id, summary) VALUES (?, ?, ?, ?::jsonb) RETURNING run_id", (run_id, about["model_id"], about["attachment_id"], json.dumps(summary)))
        files.store().put(self._key(run_id), json.dumps(drawn, separators=(",", ":")).encode())
        return {"run_id": run_id}
