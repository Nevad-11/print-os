"""SlicingJobManager: slicing jobs (draft -> queued -> running -> done / error / cancelled).

A job records what was asked (models, printer, material, preset references, changed values,
options) so it can be run again, and what came out (G-code per plate, 3MF project, statistics,
resolved settings, warnings). It runs in the background job pool (progress pushed to the
interface); one slice at a time, the next ones wait. Cancelling stops the engine process.
The job folder keeps only the outputs: the engine's data folder and the input copies are removed.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from ..core.config import get_settings
from ..core.db import audit, get_setting, now, transaction
from ..core.events import bus
from ..core.i18n import tr
from ..core.jobs import JobContext, jobs
from ..modules import registry
from . import base, profiles
from .base import PRESET_TYPES, ModelInput, SlicerCancelled, SlicerError, SliceRequest

log = logging.getLogger("printos.slicing.jobs")

MAX_MODELS = 20
MAX_COPIES = 50
ACTIVE = ("queued", "running")
# material_temps: nozzle / bed temperatures taken from the material record (off for older jobs)
OPTIONS = {"orient": False, "allow_rotations": False, "export_3mf": True, "material_temps": False}


def job_dir(jid: int) -> Path:
    return get_settings().slicing_dir / "jobs" / str(int(jid))


class SlicingJobManager:
    def __init__(self) -> None:
        self._slot = threading.Semaphore(1)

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
        shutil.rmtree(job_dir(jid), ignore_errors=True)
        registry.slice_jobs.delete(jid)
        audit(actor, "slicing.job.delete", {"id": jid})
        return job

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
        core = jobs.get(job["job_id"]) if job.get("job_id") else None
        if core is not None:
            jobs.cancel(core.id)
        if core is None:       # a waiting job closes its record itself (on_cancelled)
            registry.slice_jobs.update(jid, {"status": "cancelled", "finished_at": now()})
        audit(actor, "slicing.job.cancel", {"id": jid})
        return self.get(jid)

    def _run(self, ctx: JobContext, jid: int) -> dict[str, Any] | None:
        while not self._slot.acquire(timeout=0.5):
            if ctx.cancelled:
                self._finish(jid, "cancelled")
                return None
            ctx.progress(0.0, tr("En attente : un autre tranchage est en cours"))
        try:
            return self._run_slot(ctx, jid)
        finally:
            self._slot.release()

    def _run_slot(self, ctx: JobContext, jid: int) -> dict[str, Any] | None:
        job = self.get(jid)
        if ctx.cancelled or job["status"] == "cancelled":
            self._finish(jid, "cancelled")
            return None
        eng = base.get(job["engine"])
        work = job_dir(jid)
        shutil.rmtree(work, ignore_errors=True)
        (work / "in").mkdir(parents=True)
        registry.slice_jobs.update(jid, {"status": "running", "started_at": now(), "progress": 0.0,
                                         "engine_version": eng.status().version, "message": None})
        last = [0.0]

        def progress(v: float, msg: str) -> None:
            ctx.progress(v, msg)
            if time.time() - last[0] >= 1.0:
                last[0] = time.time()
                registry.slice_jobs.update(jid, {"progress": round(v, 3), "message": msg[:200]})

        try:
            if ctx.cancelled:
                raise SlicerCancelled(tr("Tranchage annulé"))
            progress(0.01, tr("Préparation des modèles…"))
            inputs = [ModelInput(_copy_model(m["model_id"], work / "in", i), m["copies"])
                      for i, m in enumerate(job["models"], 1)]
            extra = {t: dict((job["overrides"] or {}).get(t) or {}) for t in PRESET_TYPES}
            if job.get("material_id"):
                opts = {**OPTIONS, **(job.get("options") or {})}
                mat_values, _ = profiles.material_values(registry.materials.get(job["material_id"]), opts["material_temps"])
                extra["filament"] = {**mat_values, **extra["filament"]}     # values typed in the job win
            presets = {t: profiles.engine_preset(job["engine"], job["presets"][t], t, extra[t]) for t in PRESET_TYPES}
            opts = {**OPTIONS, **(job.get("options") or {})}
            timeout = int(float((get_setting("slicing", {}) or {}).get("timeout_min") or 30) * 60)
            req = SliceRequest(models=inputs, work_dir=work, timeout_s=timeout, orient=opts["orient"],
                               allow_rotations=opts["allow_rotations"], export_3mf=opts["export_3mf"], **presets)
            result = eng.slice(req, progress, lambda: ctx.cancelled)
            warnings = list(result.warnings)
            settings_file = _extract_settings(work / "out", result.project_3mf)
            if settings_file and job.get("printer_id"):
                resolved = json.loads((work / "out" / settings_file).read_text(encoding="utf-8"))
                warnings += profiles.printer_bed_check(registry.printers.get(job["printer_id"]), resolved)
            outputs = {"plates": result.plates, "project_3mf": result.project_3mf, "settings": settings_file}
            (work / "engine-log.txt").write_text(result.log_tail or "", encoding="utf-8")
            self._finish(jid, "done", stats={"summary": result.summary, "plates": [
                {"index": p["index"], **p["summary"]} for p in result.plates]}, outputs=outputs, warnings=warnings)
            bus.emit("slicing.done", {"slice_job_id": jid, "name": job["name"], "summary": result.summary})
            return {"slice_job_id": jid, "summary": result.summary}
        except SlicerCancelled:
            self._finish(jid, "cancelled")
            return None
        except (SlicerError, ValueError) as e:
            code = getattr(e, "code", None)
            details = getattr(e, "details", None)
            self._finish(jid, "error", error=str(e), error_code=code, message=details)
            bus.emit("slicing.failed", {"slice_job_id": jid, "name": job["name"], "error": str(e)})
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("slice job %s failed", jid)
            self._finish(jid, "error", error=tr("Erreur interne pendant le tranchage : {0}", e))
            raise
        finally:
            for d in ("orca-data", "in"):
                shutil.rmtree(work / d, ignore_errors=True)
            for f in ("orca.log", "stdout.txt", "stderr.txt", "cube.stl"):
                (work / f).unlink(missing_ok=True)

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
        job = self.get(jid)
        out = job.get("outputs") or {}
        allowed = {out.get("project_3mf"), out.get("settings")}
        for p in out.get("plates") or []:
            allowed |= {p.get("gcode"), p.get("statistics")}
        allowed.discard(None)
        if name == "engine-log.txt":
            path = job_dir(jid) / name
        elif name in allowed:
            path = job_dir(jid) / "out" / name
        else:
            raise ValueError(tr("Fichier inconnu pour ce tranchage : {0}", name))
        if not path.is_file():
            raise ValueError(tr("Fichier absent : {0}", name))
        return path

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


def download_name(job: dict[str, Any], name: str) -> str:
    """Name given to a downloaded / sent / queued output: the job's name (separators replaced), not the plate's."""
    from ..printers.files import safe_name
    stem = (job.get("name") or "").replace("/", "-").replace("\\", "-").strip(" .-") or f"slice-{job['id']}"
    if name.endswith(".gcode"):
        return safe_name(f"{stem}{'' if name == 'plate_1.gcode' else ' ' + name[:-6]}.gcode")
    if name == "project.3mf":
        return safe_name(f"{stem}.3mf")
    return name


def _copy_model(model_id: int, dest: Path, i: int) -> Path:
    from ..mesh.service import abs_file
    rec = registry.models.get(model_id)
    src = abs_file(rec["file_path"])
    if not src.is_file():
        raise ValueError(tr("Fichier du modèle « {0} » introuvable", rec["name"]))
    fmt = (rec.get("file_format") or src.suffix.lstrip(".")).lower()
    if fmt == "3mf":
        # 3MF projects may carry their own settings and scripts: only the geometry is handed over
        import trimesh
        from ..mesh.analysis import load_mesh
        try:
            md = load_mesh(src)
        except ValueError as e:
            raise ValueError(f"« {rec['name']} » : {e}") from e
        out = dest / f"model_{i}.stl"
        trimesh.Trimesh(md.vertices, md.faces, process=False).export(str(out), file_type="stl")
        return out
    out = dest / f"model_{i}.{fmt}"
    shutil.copy2(src, out)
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
    (out / "settings.json").write_bytes(data)
    return "settings.json"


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
