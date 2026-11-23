"""PrusaLink (Prusa MK4 / MK3.9 / XL / MINI / Core One, and MK3 with PrusaLink on a Raspberry Pi).

Follows the PrusaLink REST API v1 published by Prusa (github.com/prusa3d/Prusa-Link-Web, file
spec/openapi.yaml): HTTP digest authentication (user "maker", password shown on the printer),
/api/version, /api/v1/info, /api/v1/status, /api/v1/job, /api/v1/storage, /api/v1/files.
Tested against a simulator that follows that specification, not against a real printer.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from ..core.i18n import N_, tr
from .adapters import AdapterError, BaseAdapter
from .files import Cancelled, FileOps, Progress, _CountingReader

STATES = {"PRINTING": "printing", "PAUSED": "paused", "FINISHED": "finished", "STOPPED": "idle", "ERROR": "error",
          "ATTENTION": "error", "IDLE": "idle", "READY": "idle", "BUSY": "busy"}
LABELS = {"PRINTING": N_("Impression"), "PAUSED": N_("En pause"), "FINISHED": N_("Terminée"), "STOPPED": N_("Arrêtée"),
          "ERROR": N_("Erreur"), "ATTENTION": N_("Intervention requise sur l'imprimante"), "IDLE": N_("Inactive"),
          "READY": N_("Prête"), "BUSY": N_("Occupée")}


class PrusaLinkAdapter(BaseAdapter):
    protocol = "prusalink"
    poll_interval = 3.0

    def __init__(self, printer: dict[str, Any], secret: str | None) -> None:
        super().__init__(printer, secret)
        self._last_state: str | None = None
        self._job_id: int | None = None

    def _client(self) -> httpx.Client:
        base = (self.conn.get("base_url") or "").rstrip("/")
        if not base:
            raise AdapterError(tr("URL de l'imprimante non renseignée"))
        if not base.startswith(("http://", "https://")):
            base = "http://" + base
        if not self.secret:
            raise AdapterError(tr("Mot de passe PrusaLink non configuré (affiché sur l'écran de l'imprimante)"))
        return httpx.Client(base_url=base, auth=httpx.DigestAuth(self.conn.get("username") or "maker", self.secret),
                            timeout=8)

    @staticmethod
    def _check(r: httpx.Response) -> httpx.Response:
        if r.status_code == 401:
            raise AdapterError(tr("PrusaLink refuse l'identifiant ou le mot de passe (401)"))
        if r.status_code == 404 and r.request.url.path.startswith("/api/v1"):
            raise AdapterError(tr("Cette version de PrusaLink ne propose pas l'API v1 : mettez à jour le firmware."))
        r.raise_for_status()
        return r

    def poll(self) -> dict[str, Any]:
        with self._client() as c:
            st = self._check(c.get("/api/v1/status")).json()
            jr = c.get("/api/v1/job")
            job = jr.json() if jr.status_code == 200 and jr.content else {}
        p, j = st.get("printer") or {}, st.get("job") or {}
        raw_state = (p.get("state") or "IDLE").upper()
        self._last_state = raw_state
        self._job_id = j.get("id") or job.get("id")
        temps = {k: v for k, v in (("extruder", p.get("temp_nozzle")), ("extruder_target", p.get("target_nozzle")),
                                   ("heater_bed", p.get("temp_bed")), ("heater_bed_target", p.get("target_bed"))) if v is not None}
        prog = j.get("progress", job.get("progress"))
        f = job.get("file") or {}
        return {
            "online": True, "state": STATES.get(raw_state, "unknown"), "state_label": tr(LABELS.get(raw_state, raw_state)),
            "progress": prog / 100 if prog is not None else None, "layer_current": None, "layer_total": None,
            "elapsed_s": j.get("time_printing", job.get("time_printing")),
            "remaining_s": j.get("time_remaining", job.get("time_remaining")),
            "filename": f.get("display_name") or f.get("name"), "task_id": str(self._job_id) if self._job_id else None,
            "temperatures": temps, "capabilities": ["PRINT_CONTROL", "FILE_TRANSFER"],
            "error": tr(LABELS[raw_state]) if raw_state in ("ERROR", "ATTENTION") else None,
            "camera": None, "detected": self.detected(), "raw": {"status": st, "job": job}, "updated_at": time.time(),
        }

    def _detect(self) -> dict[str, Any] | None:
        with self._client() as c:
            v = c.get("/api/version").json()
            r = c.get("/api/v1/info")
            info = r.json() if r.status_code == 200 else {}
        return {"firmware": v.get("firmware") or v.get("server"), "protocol_version": v.get("api"),
                "server": v.get("text"), "model": info.get("name") or v.get("hostname"), "serial": info.get("serial"),
                "features": ["PRINT_CONTROL", "FILE_TRANSFER", "TEMPERATURES"] + (["VIDEO_STREAM"] if info.get("active_camera") else [])}

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        return {"printing": ["pause", "stop"], "paused": ["resume", "stop"]}.get(status.get("state"), [])

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._job_id:
            raise AdapterError(tr("Aucune impression en cours sur cette imprimante."))
        with self._client() as c:
            if name == "pause":
                r = c.put(f"/api/v1/job/{self._job_id}/pause")
            elif name == "resume":
                r = c.put(f"/api/v1/job/{self._job_id}/resume")
            elif name == "stop":
                r = c.delete(f"/api/v1/job/{self._job_id}")
            else:
                raise AdapterError(tr("Commande non supportée: {0}", name))
            if r.status_code >= 400:
                raise AdapterError(tr("PrusaLink a répondu {0}", r.status_code))
        return {"ok": True}

    def job_result(self, task: str) -> str | None:
        return {"FINISHED": "success", "STOPPED": "cancelled", "ERROR": "failed"}.get(self._last_state or "")


def version_check(d: dict[str, Any]) -> str | None:
    v = str(d.get("protocol_version") or "")
    if v and not v.startswith("2."):
        return tr("API PrusaLink {0} : PRINT OS suit la version 2.x de la spécification ; certaines fonctions peuvent manquer.", v)
    return None


class PrusaLinkFiles(FileOps):
    """Files on the printer's storage (USB stick on MK4 / XL / MINI, SD card or local folder on MK3)."""
    can_upload = can_list = can_delete = can_start = True
    formats = ["bgcode", "gcode"]

    def _storage(self, c: httpx.Client) -> str:
        r = c.get("/api/v1/storage")
        if r.status_code == 200:
            for s in r.json().get("storage_list") or []:
                if s.get("available", True) and not s.get("read_only"):
                    return (s.get("path") or "/" + s.get("name", "usb")).strip("/")
        return "usb"

    def locations(self) -> list[str]:
        return ["local"]

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        a: PrusaLinkAdapter = self.a  # type: ignore[assignment]
        with a._client() as c:
            st = self._storage(c)
            r = a._check(c.get(f"/api/v1/files/{st}"))
            out = []
            for f in (r.json().get("children") or []) if r.content else []:
                if f.get("type") == "FOLDER":
                    continue
                out.append({"path": f"{st}/{f.get('name')}", "name": f.get("display_name") or f.get("name"),
                            "size": f.get("size"), "modified": f.get("m_timestamp"), "kind": "file", "location": "local"})
            return out

    def delete(self, paths: list[str]) -> dict[str, Any]:
        a: PrusaLinkAdapter = self.a  # type: ignore[assignment]
        deleted, failed = [], []
        with a._client() as c:
            for p in paths:
                r = c.delete(f"/api/v1/files/{quote(p.strip('/'))}")
                (deleted if r.status_code < 400 else failed).append(p)
        return {"deleted": deleted, "failed": failed}

    def upload(self, path: Path, name: str, progress: Progress, cancelled: Cancelled) -> dict[str, Any]:
        a: PrusaLinkAdapter = self.a  # type: ignore[assignment]
        size = path.stat().st_size
        with a._client() as c, open(path, "rb") as fh:
            st = self._storage(c)
            c.timeout = httpx.Timeout(30, read=600)
            reader = _CountingReader(fh, size, progress, cancelled)
            r = c.put(f"/api/v1/files/{st}/{quote(name)}", content=iter(lambda: reader.read(1 << 20), b""),
                      headers={"Content-Length": str(size), "Print-After-Upload": "?0", "Overwrite": "?1",
                               "Content-Type": "application/octet-stream"})
        if r.status_code == 409:
            raise AdapterError(tr("Un fichier du même nom est en cours d'utilisation sur l'imprimante"))
        if r.status_code >= 400:
            raise AdapterError(tr("PrusaLink a refusé le fichier ({0}) : {1}", r.status_code, r.text[:200]))
        progress(1.0, tr("Fichier reçu par l'imprimante"))
        return {"path": f"{st}/{name}", "name": name}

    def start(self, path: str) -> dict[str, Any]:
        a: PrusaLinkAdapter = self.a  # type: ignore[assignment]
        with a._client() as c:
            if "/" not in path.strip("/"):
                path = f"{self._storage(c)}/{path}"
            r = c.post(f"/api/v1/files/{quote(path.strip('/'))}")
        if r.status_code >= 400:
            raise AdapterError(tr("PrusaLink a refusé le lancement ({0}) : {1}", r.status_code, r.text[:200]))
        return {"started": path}
