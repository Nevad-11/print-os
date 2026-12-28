"""SlicingJobManager: slicing jobs (draft -> queued -> running -> done / error / cancelled).

A job records what was asked (models, printer, material, preset references, changed values,
options) so it can be run again, and what came out (G-code per plate, 3MF project, statistics,
resolved settings, warnings). It runs in the background job pool (progress pushed to the
interface); one slice at a time, the next ones wait. Cancelling stops the engine process.
The job folder keeps only the outputs: the engine's data folder and the input copies are removed.

PRINT OS Cloud has no engine: there the job is carried out by a Bridge (`elsewhere`), with the same code
(`carry_out`), and its outputs come back into the file store.
"""
from __future__ import annotations

import json
import logging
import shutil
import struct
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..core import files
from ..core.config import get_settings
from ..core.db import audit, get_setting, now, transaction
from ..core.events import bus
from ..core.i18n import tr
from ..core.jobs import JobContext, jobs
from ..modules import registry
from . import base, profiles
from .base import PRESET_TYPES, EnginePreset, ModelInput, Progress, SlicerCancelled, SlicerError, SliceRequest, SliceResult

log = logging.getLogger("printos.slicing.jobs")

MAX_MODELS = 20
MAX_COPIES = 50
ACTIVE = ("queued", "running")
LOG, SETTINGS = "engine-log.txt", "settings.json"
# material_temps: nozzle / bed temperatures taken from the material record (off for older jobs)
OPTIONS = {"orient": False, "allow_rotations": False, "export_3mf": True, "material_temps": False}


def job_dir(jid: int) -> Path:
    return get_settings().data_dir / folder(jid)


def folder(jid: int) -> str:
    """In the file store."""
    return f"slicing/jobs/{int(jid)}"


@dataclass
class Source:
    """A model to slice."""
    path: Path
    format: str
    copies: int
    name: str


@dataclass
class Order:
    """What the engine is asked for a job, wherever it runs."""
    presets: dict[str, EnginePreset]
    options: dict[str, bool]


class SlicingJobManager:
    def __init__(self) -> None:
        self.slot = threading.Semaphore(1)
        self.elsewhere: Any = None               # PRINT OS Cloud (printos_cloud/works.py): slice(job), cancel(job)

    # ------------------------------------------------------------------ records
    def get(self, jid: int) -> dict[str, Any]:
        return registry.slice_jobs.get(jid)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return registry.slice_jobs.list(limit=limit, order="id DESC")

    def _validate(self, data: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        cur = current or {}
        engine_id = data.get("engine") or cur.get("engine") or "orca"
        eng = base.get(engine_id)
        out: dict[str, Any] = {"engine": engine_id}
        models = data.get("models", cur.get("models"))
        if not isinstance(models, list) or not 1 <= len(models) <= MAX_MODELS:
            raise ValueError(tr("Choisissez de 1 à {0} modèles", MAX_MODELS))
        clean_models = []
        for m in models:
            mid = int(m.get("model_id") or 0) if isinstance(m, dict) else 0
            rec = registry.models.get(mid)
            fmt = (rec.get("file_format") or "").lower()
            if not rec.get("file_path") or fmt not in eng.model_formats:
                raise ValueError(tr("« {0} » : format .{1} non lu par {2}", rec["name"], fmt or "?", eng.name))
            copies = int(m.get("copies") or 1)
            if not 1 <= copies <= MAX_COPIES:
                raise ValueError(tr("Nombre d'exemplaires entre 1 et {0}", MAX_COPIES))
            clean_models.append({"model_id": mid, "copies": copies, "name": rec["name"]})
        out["models"] = clean_models
        printer_id = data.get("printer_id", cur.get("printer_id"))
        material_id = data.get("material_id", cur.get("material_id"))
        if printer_id:
            p = registry.printers.get(int(printer_id))
            if p["kind"] != eng.technology:
                raise ValueError(tr("« {0} » n'est pas une imprimante {1}", p["name"], eng.technology.upper()))
        if material_id:
            profiles.material_values(registry.materials.get(int(material_id)))   # refuses resins
        out["printer_id"], out["material_id"] = printer_id or None, material_id or None
        # presets: chosen ones, else the ones linked to the printer / material
        presets = dict(cur.get("presets") or {})
        old_printer, old_material = cur.get("printer_id"), cur.get("material_id")
        # presets that only came from the previous printer / material links follow the new choice
        if old_printer and old_printer != printer_id:
            for t, r in links(engine_id, "printer", int(old_printer)).items():
                if presets.get(t) == r:
                    presets.pop(t)
        if old_material and old_material != material_id:
            for t, r in links(engine_id, "material", int(old_material)).items():
                if presets.get(t) == r:
                    presets.pop(t)
        for k, v in (data.get("presets") or {}).items():
            if v:
                presets[k] = v
            else:
                presets.pop(k, None)   # cleared: the linked preset is used again
        linked = {}
        if printer_id:
            linked.update({t: r for t, r in links(engine_id, "printer", int(printer_id)).items() if t in ("machine", "process")})
        if material_id:
            linked.update({t: r for t, r in links(engine_id, "material", int(material_id)).items() if t == "filament"})
        for t in PRESET_TYPES:
            presets.setdefault(t, linked.get(t))
            if not presets.get(t):
                raise ValueError(tr("Choisissez un profil {0} (ou liez-en un à l'imprimante / au matériau)",
                                    profiles._type_label(t)))
            profiles.check_ref(engine_id, presets[t], t)
        out["presets"] = presets
        overrides = data.get("overrides", cur.get("overrides")) or {}
        if not isinstance(overrides, dict) or any(k not in PRESET_TYPES for k in overrides):
            raise ValueError(tr("Réglages modifiés : machine, process ou filament attendus"))
        out["overrides"] = {t: profiles.validate_values(engine_id, t, overrides.get(t) or {})[0]
                            for t in PRESET_TYPES if overrides.get(t)}
        opts = dict(OPTIONS)
        opts.update({k: bool(v) for k, v in (data.get("options", cur.get("options")) or {}).items() if k in OPTIONS})
        out["options"] = opts
        name = (data.get("name") or cur.get("name") or " + ".join(m["name"] for m in clean_models))[:120]
        out["name"] = name
        return out

    def create(self, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
        rec = self._validate(data)
        job = registry.slice_jobs.create({**rec, "status": "draft", "actor": actor})
        audit(actor, "slicing.job.create", {"id": job["id"], "name": job["name"]})
        return job

    def update(self, jid: int, data: dict[str, Any], actor: str = "user") -> dict[str, Any]:
        job = self.get(jid)
        if job["status"] in ACTIVE:
            raise ValueError(tr("Tranchage en cours : attendez la fin ou annulez-le"))
        rec = self._validate(data, job)
        return registry.slice_jobs.update(jid, {**rec, "status": "draft", "error": None, "error_code": None})

    def delete(self, jid: int, actor: str = "user") -> dict[str, Any]:
        job = self.get(jid)
        if job["status"] in ACTIVE:
            raise ValueError(tr("Tranchage en cours : annulez-le d'abord"))
        self.clear(jid)
        registry.slice_jobs.delete(jid)
        audit(actor, "slicing.job.delete", {"id": jid})
        return job

    def clear(self, jid: int) -> None:
        """Removes what an earlier run left."""
        if not self.elsewhere:
            shutil.rmtree(job_dir(jid), ignore_errors=True)
            return
        store = files.store()
        for f in store.list(f"{folder(jid)}/out"):
            store.delete(f["key"])

    # ------------------------------------------------------------------ running
    def start(self, jid: int, actor: str = "user") -> dict[str, Any]:
        job = self.get(jid)
        if job["status"] in ACTIVE:
            raise ValueError(tr("Ce tranchage est déjà lancé"))
        eng = base.get(job["engine"])
        st = eng.status()
        if not st.compatible:
            raise ValueError(st.problems[0] if st.problems else tr("{0} n'est pas utilisable", eng.name))
        self._validate({}, job)   # presets or models may have disappeared since the draft
        # the record is queued before the runner starts, so the runner's own updates are never overwritten
        registry.slice_jobs.update(jid, {"status": "queued", "job_id": None, "progress": 0.0, "message": None,
                                         "error": None, "error_code": None, "warnings": [], "stats": None,
                                         "outputs": None, "started_at": None, "finished_at": None, "actor": actor})
        if self.elsewhere:
            audit(actor, "slicing.job.start", {"id": jid, "name": job["name"], "presets": job["presets"]})
            self.elsewhere.slice(self.get(jid))
            return self.get(jid)
        core = jobs.submit("slice", tr("Tranchage : {0}", job["name"]), lambda ctx: self._run(ctx, jid),
                           on_cancelled=lambda: self._finish(jid, "cancelled"))
        audit(actor, "slicing.job.start", {"id": jid, "name": job["name"], "presets": job["presets"]})
        with transaction() as c:   # only the core job id: status and progress belong to the runner now
            c.execute("UPDATE slice_jobs SET job_id = ? WHERE id = ?", (core.id, jid))
        return self.get(jid)

    def cancel(self, jid: int, actor: str = "user") -> dict[str, Any]:
        job = self.get(jid)
        if job["status"] not in ACTIVE:
            raise ValueError(tr("Ce tranchage n'est pas en cours"))
        if self.elsewhere:
            self.elsewhere.cancel(job)
            audit(actor, "slicing.job.cancel", {"id": jid})
            return self.get(jid)
        core = jobs.get(job["job_id"]) if job.get("job_id") else None
        if core is not None:
            jobs.cancel(core.id)
        if core is None:       # a waiting job closes its record itself (on_cancelled)
            registry.slice_jobs.update(jid, {"status": "cancelled", "finished_at": now()})
        audit(actor, "slicing.job.cancel", {"id": jid})
        return self.get(jid)

    def _run(self, ctx: JobContext, jid: int) -> dict[str, Any] | None:
        while not self.slot.acquire(timeout=0.5):
            if ctx.cancelled:
                self._finish(jid, "cancelled")
                return None
            ctx.progress(0.0, tr("En attente : un autre tranchage est en cours"))
        try:
            return self._run_slot(ctx, jid)
        finally:
            self.slot.release()

    def order(self, job: dict[str, Any]) -> Order:
        """The presets of a job with every value it changes, in the engine's terms."""
        opts = {**OPTIONS, **(job.get("options") or {})}
        extra = {t: dict((job["overrides"] or {}).get(t) or {}) for t in PRESET_TYPES}
        if job.get("material_id"):
            mat_values, _ = profiles.material_values(registry.materials.get(job["material_id"]), opts["material_temps"])
            extra["filament"] = {**mat_values, **extra["filament"]}     # values typed in the job win
        return Order({t: profiles.engine_preset(job["engine"], job["presets"][t], t, extra[t]) for t in PRESET_TYPES}, opts)

    def _run_slot(self, ctx: JobContext, jid: int) -> dict[str, Any] | None:
        job = self.get(jid)
        if ctx.cancelled or job["status"] == "cancelled":
            self._finish(jid, "cancelled")
            return None
        eng = base.get(job["engine"])
        work = job_dir(jid)
        self.clear(jid)
        registry.slice_jobs.update(jid, {"status": "running", "started_at": now(), "progress": 0.0,
                                         "engine_version": eng.status().version, "message": None})
        last = [0.0]

        def progress(v: float, msg: str) -> None:
            ctx.progress(v, msg)
            if time.time() - last[0] >= 1.0:
                last[0] = time.time()
                self.under_way(jid, v, msg)

        try:
            if ctx.cancelled:
                raise SlicerCancelled(tr("Tranchage annulé"))
            progress(0.01, tr("Préparation des modèles…"))
            order = self.order(job)
            result, settings = carry_out(eng, order, [_source(m) for m in job["models"]], work, progress, lambda: ctx.cancelled)
            (work / LOG).write_text(result.log_tail or "", encoding="utf-8")
            return self.conclude(jid, result.plates, result.project_3mf, settings, list(result.warnings))
        except SlicerCancelled:
            self._finish(jid, "cancelled")
            return None
        except (SlicerError, ValueError) as e:
            self.failed(jid, str(e), getattr(e, "code", None), getattr(e, "details", None))
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("slice job %s failed", jid)
            self._finish(jid, "error", error=tr("Erreur interne pendant le tranchage : {0}", e))
            raise

    # ---- where a job stands, whoever carries it out
    def under_way(self, jid: int, progress: float, message: str) -> None:
        registry.slice_jobs.update(jid, {"progress": round(progress, 3), "message": message[:200]})

    def conclude(self, jid: int, plates: list[dict[str, Any]], project: str | None, settings: str | None, warnings: list[str]) -> dict[str, Any]:
        """The outputs are in place."""
        job, summary = self.get(jid), base.totals(plates)
        if settings and job.get("printer_id") and (printer := registry.printers.find(job["printer_id"])):
            with files.store().open(f"{folder(jid)}/out/{settings}") as f:
                warnings = warnings + profiles.printer_bed_check(printer, json.load(f))
        self._finish(jid, "done", stats={"summary": summary, "plates": [{"index": p["index"], **p["summary"]} for p in plates]},
                     outputs={"plates": plates, "project_3mf": project, "settings": settings}, warnings=warnings)
        bus.emit("slicing.done", {"slice_job_id": jid, "name": job["name"], "summary": summary})
        return {"slice_job_id": jid, "summary": summary}

    def failed(self, jid: int, error: str, code: int | None = None, details: str | None = None) -> None:
        self._finish(jid, "error", error=error, error_code=code, message=details)
        bus.emit("slicing.failed", {"slice_job_id": jid, "name": self.get(jid)["name"], "error": error})

    def cancelled(self, jid: int) -> None:
        self._finish(jid, "cancelled")

    def _finish(self, jid: int, status: str, **data: Any) -> None:
        patch: dict[str, Any] = {"status": status, "finished_at": now(), **data}
        if status == "done":
            patch["progress"] = 1.0
            patch.setdefault("message", None)
        registry.slice_jobs.update(jid, patch)

    def recover(self) -> None:
        """At start-up: jobs left running by a crash are marked as interrupted; temporary folders removed."""
        for j in registry.slice_jobs.list(extra_sql="status IN ('queued','running')", limit=1000):
            registry.slice_jobs.update(j["id"], {"status": "error", "finished_at": now(),
                                                 "error": tr("Interrompu : PRINT OS a été fermé pendant le tranchage")})
        shutil.rmtree(get_settings().slicing_dir / "tmp", ignore_errors=True)

    # ------------------------------------------------------------------ outputs
    def output_path(self, jid: int, name: str) -> Path:
        """The desktop's own file, for a transfer to a machine."""
        return get_settings().data_dir / self.output_key(jid, name)

    def read(self, jid: int, name: str) -> Any:
        """The content of a JSON output."""
        with files.store().open(self.output_key(jid, name)) as f:
            return json.load(f)

    def output_key(self, jid: int, name: str) -> str:
        job = self.get(jid)
        out = job.get("outputs") or {}
        allowed = {out.get("project_3mf"), out.get("settings")}
        for p in out.get("plates") or []:
            allowed |= {p.get("gcode"), p.get("statistics")}
        allowed.discard(None)
        if name == LOG:
            key = f"{folder(jid)}/{name}"
        elif name in allowed:
            key = f"{folder(jid)}/out/{name}"
        else:
            raise ValueError(tr("Fichier inconnu pour ce tranchage : {0}", name))
        if not files.store().exists(key):
            raise ValueError(tr("Fichier absent : {0}", name))
        return key

    def preview(self, jid: int, plate: dict[str, Any]) -> str:
        """The layers of a plate, ready to be drawn (preview.py): built once, then kept beside the G-code."""
        from . import preview                    # numpy: not needed before a plate is looked at
        store, name = files.store(), preview_name(plate["index"])
        key, gcode = f"{folder(jid)}/out/{name}", self.output_key(jid, plate["gcode"])
        fresh = False
        if store.exists(key):
            with store.local(key) as out, store.local(gcode) as g:
                try:      # built by an older version of the reader: built again
                    fresh = preview.read_header(out).get("version") == preview.FORMAT_VERSION and (
                        self.elsewhere is not None or out.stat().st_mtime >= g.stat().st_mtime)
                except (OSError, ValueError, struct.error):
                    pass
        if not fresh:
            if self.elsewhere:           # reading a G-code is work for the workshop's computer
                raise SlicerError(tr("L'aperçu de ce tranchage n'est pas disponible : relancez le tranchage pour l'obtenir."))
            settings = (self.get(jid).get("outputs") or {}).get("settings")
            build_preview(job_dir(jid) / "out", plate, settings)
        return key

    def plate(self, jid: int, index: int | None = None) -> dict[str, Any]:
        job = self.get(jid)
        if job["status"] != "done":
            raise ValueError(tr("Ce tranchage n'est pas terminé"))
        plates = (job.get("outputs") or {}).get("plates") or []
        if index is None and len(plates) == 1:
            return plates[0]
        p = next((p for p in plates if p["index"] == index), None)
        if p is None:
            raise ValueError(tr("Plateau {0} introuvable (ce tranchage en a {1})", index, len(plates)))
        return p


def preview_name(index: int) -> str:
    return f"preview_plate_{index}.bin"


def build_preview(out: Path, plate: dict[str, Any], settings: str | None) -> Path:
    from . import preview
    resolved = None
    if settings:
        try:
            resolved = json.loads((out / settings).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    dest = out / preview_name(plate["index"])
    preview.build(out / plate["gcode"], dest, preview.bed_from_settings(resolved))
    return dest


def carry_out(eng: base.SlicerAdapter, order: Order, sources: list[Source], work: Path, progress: Progress,
              cancelled: Callable[[], bool]) -> tuple[SliceResult, str | None]:
    """Slices in the folder `work`, whose "out" then holds the files produced. Returns the engine's result and the
    file of the resolved settings. The caller holds `slot`."""
    try:
        (work / "in").mkdir(parents=True, exist_ok=True)
        inputs = [ModelInput(_copy_model(s, work / "in", i), s.copies) for i, s in enumerate(sources, 1)]
        timeout = int(float((get_setting("slicing", {}) or {}).get("timeout_min") or 30) * 60)
        opts = order.options
        result = eng.slice(SliceRequest(models=inputs, work_dir=work, timeout_s=timeout, orient=opts["orient"],
                                        allow_rotations=opts["allow_rotations"], export_3mf=opts["export_3mf"], **order.presets), progress, cancelled)
        return result, _extract_settings(work / "out", result.project_3mf)
    finally:
        for d in ("orca-data", "in"):
            shutil.rmtree(work / d, ignore_errors=True)
        for f in ("orca.log", "stdout.txt", "stderr.txt", "cube.stl"):
            (work / f).unlink(missing_ok=True)


def download_name(job: dict[str, Any], name: str) -> str:
    """Name given to a downloaded / sent / queued output: the job's name (separators replaced), not the plate's."""
    from ..printers.files import safe_name
    stem = (job.get("name") or "").replace("/", "-").replace("\\", "-").strip(" .-") or f"slice-{job['id']}"
    if name.endswith(".gcode"):
        return safe_name(f"{stem}{'' if name == 'plate_1.gcode' else ' ' + name[:-6]}.gcode")
    if name == "project.3mf":
        return safe_name(f"{stem}.3mf")
    return name


def _source(m: dict[str, Any]) -> Source:
    from ..mesh.service import abs_file
    rec = registry.models.get(m["model_id"])
    path = abs_file(rec["file_path"])
    return Source(path, (rec.get("file_format") or path.suffix.lstrip(".")).lower(), m["copies"], rec["name"])


def _copy_model(s: Source, dest: Path, i: int) -> Path:
    if not s.path.is_file():
        raise ValueError(tr("Fichier du modèle « {0} » introuvable", s.name))
    if s.format == "3mf":
        # 3MF projects may carry their own settings and scripts: only the geometry is handed over
        import trimesh
        from ..mesh.analysis import load_mesh
        try:
            md = load_mesh(s.path)
        except ValueError as e:
            raise ValueError(f"« {s.name} » : {e}") from e
        out = dest / f"model_{i}.stl"
        trimesh.Trimesh(md.vertices, md.faces, process=False).export(str(out), file_type="stl")
        return out
    out = dest / f"model_{i}.{s.format}"
    shutil.copy2(s.path, out)
    return out


def _extract_settings(out: Path, project: str | None) -> str | None:
    """Resolved settings written by the engine inside the 3MF project (Metadata/project_settings.config)."""
    if not project:
        return None
    try:
        with zipfile.ZipFile(out / project) as z:
            data = z.read("Metadata/project_settings.config")
        json.loads(data)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    (out / SETTINGS).write_bytes(data)
    return SETTINGS


# ------------------------------------------------------------------ links (printer / material -> presets)
def links(engine_id: str, entity: str, entity_id: int) -> dict[str, str]:
    return {r["preset_type"]: r["preset"] for r in
            registry.slicer_links.list(where={"engine": engine_id, "entity": entity, "entity_id": entity_id}, limit=10)}


def set_links(engine_id: str, entity: str, entity_id: int, values: dict[str, str | None], actor: str = "user") -> dict[str, str]:
    if entity not in ("printer", "material", "profile"):
        raise ValueError(tr("Lien impossible avec « {0} »", entity))
    repo = {"printer": registry.printers, "material": registry.materials, "profile": registry.profiles}[entity]
    rec = repo.get(entity_id)
    if entity == "material":
        profiles.material_values(rec)
    current = {r["preset_type"]: r for r in
               registry.slicer_links.list(where={"engine": engine_id, "entity": entity, "entity_id": entity_id}, limit=10)}
    for t, ref in values.items():
        if t not in PRESET_TYPES:
            raise ValueError(tr("Type de profil inconnu : {0}", t))
        if ref:
            profiles.check_ref(engine_id, ref, t)
            if t in current:
                registry.slicer_links.update(current[t]["id"], {"preset": ref})
            else:
                registry.slicer_links.create({"engine": engine_id, "entity": entity, "entity_id": entity_id,
                                              "preset_type": t, "preset": ref})
        elif t in current:
            registry.slicer_links.delete(current[t]["id"])
    audit(actor, "slicing.links", {"entity": entity, "id": entity_id, "presets": values})
    return links(engine_id, entity, entity_id)


slicing_jobs = SlicingJobManager()
