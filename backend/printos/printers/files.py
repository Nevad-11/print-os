"""Sending files to printers and starting prints.

SDCP v3 (Elegoo resin printers, e.g. Saturn 4 Ultra) — per the published spec:
  upload   HTTP POST multipart/form-data to http://<ip>:3030/uploadFile/upload, 1 MB
           packets, fields S-File-MD5 / Check / Offset / Uuid / TotalSize / File;
           success = {"code": "000000", "success": true}
  list     Cmd 258 {"Url": "/local/" | "/usb/"}
  delete   Cmd 259 {"FileList": [...], "FolderList": [...]}
  start    Cmd 128 {"Filename": ..., "StartLayer": 0}
  cancel   Cmd 255 {"Uuid": ..., "FileName": ...}
  The spec leaves some points open; the choices made here are: Offset is the byte
  offset of the packet, TotalSize is in bytes, a packet is 1 MiB, the same 32-hex
  Uuid is sent for every packet of a file, and success is confirmed by finding the
  file in the printer's file list once its own verification is over.

OctoPrint  REST /api/files (upload, list, delete, select+print)
Moonraker  /server/files/upload, /server/files/list, /printer/print/start
"""
from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Callable
from urllib.parse import quote

import httpx

from .adapters import AdapterError, BaseAdapter, MoonrakerAdapter, OctoPrintAdapter, SdcpAdapter
from ..core.i18n import N_, tr

Progress = Callable[[float, str], None]
Cancelled = Callable[[], bool]

SDCP_CHUNK = 1024 * 1024
SDCP_DEFAULT_FORMATS = ["goo", "ctb", "cbddlp"]
FDM_FORMATS = ["gcode", "gco", "g", "bgcode"]

SDCP_UPLOAD_ERRORS = {-1: N_("décalage de fichier invalide"), -2: N_("décalage ne correspondant pas au fichier en cours"),
                      -3: N_("le fichier ne peut pas être ouvert sur l'imprimante"), -4: N_("erreur inconnue de l'imprimante")}
SDCP_START_ACKS = {1: N_("Imprimante occupée"), 2: N_("Fichier introuvable sur l'imprimante"),
                   3: N_("Échec de la vérification MD5"), 4: N_("Lecture du fichier impossible"),
                   5: N_("Résolution du fichier incompatible avec l'écran de l'imprimante"),
                   6: N_("Format de fichier non reconnu"), 7: N_("Fichier tranché pour un autre modèle d'imprimante")}


def safe_name(name: str) -> str:
    """Bare file name, no path components or control characters."""
    n = PurePosixPath(name.replace("\\", "/")).name
    n = "".join(c for c in n if c.isprintable() and c not in '<>:"|?*')
    if not n or n in (".", ".."):
        raise AdapterError(tr("Nom de fichier invalide"))
    return n[:200]


def md5_file(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 — required by the protocol for integrity, not security
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _CountingReader:
    """File wrapper reporting upload progress as httpx reads it."""

    def __init__(self, fh: BinaryIO, total: int, progress: Progress, cancelled: Cancelled) -> None:
        self.fh, self.total, self.sent = fh, max(total, 1), 0
        self.progress, self.cancelled = progress, cancelled

    def fileno(self) -> int:  # lets httpx compute Content-Length (no chunked upload)
        return self.fh.fileno()

    def read(self, n: int = -1) -> bytes:
        if self.cancelled():
            raise AdapterError(tr("Envoi annulé"))
        b = self.fh.read(n)
        self.sent += len(b)
        self.progress(min(self.sent / self.total, 1.0), tr("Envoi vers l'imprimante…"))
        return b


class FileOps:
    can_upload = can_list = can_delete = can_start = False
    formats: list[str] = []

    def __init__(self, adapter: BaseAdapter, status: dict[str, Any]) -> None:
        self.a = adapter
        self.status = status

    def capabilities(self) -> dict[str, Any]:
        return {"upload": self.can_upload, "list": self.can_list, "delete": self.can_delete,
                "start": self.can_start, "formats": self.formats, "locations": self.locations()}

    def locations(self) -> list[str]:
        return ["local"]

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        raise AdapterError(tr("Liste des fichiers non disponible"))

    def delete(self, paths: list[str]) -> dict[str, Any]:
        raise AdapterError(tr("Suppression non disponible"))

    def upload(self, path: Path, name: str, progress: Progress, cancelled: Cancelled) -> dict[str, Any]:
        raise AdapterError(tr("Envoi de fichiers non disponible"))

    def start(self, path: str) -> dict[str, Any]:
        raise AdapterError(tr("Lancement à distance non disponible"))


# ------------------------------------------------------------------ SDCP

class SdcpFiles(FileOps):
    def __init__(self, adapter: BaseAdapter, status: dict[str, Any]) -> None:
        super().__init__(adapter, status)
        assert isinstance(adapter, SdcpAdapter)
        self.sa: SdcpAdapter = adapter
        caps = status.get("capabilities") or []
        online = bool(status.get("online"))
        self.can_upload = self.can_list = self.can_delete = online and "FILE_TRANSFER" in caps
        self.can_start = online and "PRINT_CONTROL" in caps
        sft = (self.sa.attributes or {}).get("SupportFileType")
        advertised = [str(x).lower().lstrip(".") for x in (sft if isinstance(sft, list) else [sft] if sft else [])]
        self.formats = sorted(set(advertised or SDCP_DEFAULT_FORMATS))

    def locations(self) -> list[str]:
        usb = (self.sa.attributes or {}).get("UsbDiskStatus")
        return ["local", "usb"] if usb == 1 else ["local"]

    def _ack(self, resp: dict[str, Any] | None, what: str) -> dict[str, Any]:
        resp = resp or {}
        if resp.get("Ack") not in (0, None):
            raise AdapterError(tr("{0} : l'imprimante a répondu Ack {1}", what, resp.get('Ack')))
        return resp

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        url = "/usb/" if location == "usb" else "/local/"
        resp = self._ack(self.sa._send(258, {"Url": url}, wait=10.0), tr("Liste des fichiers"))
        out = []
        for f in resp.get("FileList") or []:
            name = str(f.get("name", ""))
            out.append({"path": name, "name": PurePosixPath(name).name or name,
                        "kind": "folder" if f.get("type") == 0 else "file",
                        "size": None, "modified": None, "location": location,
                        "storage_used": f.get("usedSize"), "storage_total": f.get("totalSize")})
        return out

    def delete(self, paths: list[str]) -> dict[str, Any]:
        resp = self._ack(self.sa._send(259, {"FileList": paths, "FolderList": []}, wait=10.0), tr("Suppression"))
        failed = resp.get("ErrData") or []
        return {"deleted": [p for p in paths if p not in failed], "failed": failed}

    def upload(self, path: Path, name: str, progress: Progress, cancelled: Cancelled) -> dict[str, Any]:
        host = self.sa.conn.get("host")
        if not host:
            raise AdapterError(tr("Adresse IP de l'imprimante non renseignée"))
        port = int(self.sa.conn.get("http_port") or self.sa.conn.get("port") or 3030)
        url = f"http://{host}:{port}/uploadFile/upload"
        size = path.stat().st_size
        progress(0.0, tr("Calcul de l'empreinte MD5…"))
        md5 = md5_file(path)
        file_uuid = uuid.uuid4().hex
        offset = 0
        with httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)) as c, open(path, "rb") as fh:
            while True:
                if cancelled():
                    try:
                        self.sa._send(255, {"Uuid": file_uuid, "FileName": name}, wait=5.0)
                    except AdapterError:
                        pass
                    raise AdapterError(tr("Envoi annulé"))
                chunk = fh.read(SDCP_CHUNK)
                form = {"S-File-MD5": md5, "Check": "1", "Offset": str(offset), "Uuid": file_uuid,
                        "TotalSize": str(size)}
                last_err: Exception | None = None
                for attempt in range(3):
                    try:
                        r = c.post(url, data=form, files={"File": (name, chunk, "application/octet-stream")})
                        break
                    except httpx.HTTPError as e:
                        last_err = e
                        time.sleep(1.5 * (attempt + 1))
                else:
                    raise AdapterError(tr("Imprimante injoignable pendant l'envoi : {0}", last_err))
                self._check_upload_response(r)
                offset += len(chunk)
                progress(offset / max(size, 1) * 0.9, tr("Envoi vers l'imprimante… {0} / {1} Mo", offset // 1048576, max(1, size // 1048576)))
                if offset >= size:
                    break
        progress(0.92, tr("Vérification du fichier par l'imprimante…"))
        self._wait_verified(name)
        progress(1.0, tr("Fichier reçu par l'imprimante"))
        return {"path": f"/local/{name}", "name": name, "size": size, "md5": md5}

    @staticmethod
    def _check_upload_response(r: httpx.Response) -> None:
        try:
            body = r.json()
        except ValueError as e:
            raise AdapterError(tr("Réponse inattendue de l'imprimante (HTTP {0})", r.status_code)) from e
        if r.status_code < 400 and body.get("success") and str(body.get("code")) == "000000":
            return
        msgs = body.get("messages") or []
        parts = []
        for m in msgs if isinstance(msgs, list) else []:
            code = m.get("message")
            if m.get("field") == "common_field" and isinstance(code, int):
                parts.append(tr(SDCP_UPLOAD_ERRORS[code]) if code in SDCP_UPLOAD_ERRORS else f"code {code}")
            else:
                parts.append(f"{m.get('field')} : {code}")
        raise AdapterError(tr("L'imprimante a refusé le fichier") + (f" ({'; '.join(parts)})" if parts else ""))

    def _wait_verified(self, name: str, timeout: float = 180.0) -> None:
        """After the last packet the printer checks the MD5 (CurrentStatus 2), then lists the file."""
        end = time.time() + timeout
        while time.time() < end:
            err = (self.sa.status_raw or {}).get("_error") or {}
            if err.get("ErrorCode") == 1:
                raise AdapterError(tr("L'imprimante signale un échec de vérification MD5 du fichier reçu"))
            if err.get("ErrorCode") == 2:
                raise AdapterError(tr("L'imprimante signale un format de fichier incorrect"))
            codes = (self.sa.status_raw or {}).get("CurrentStatus")
            busy = 2 in (codes if isinstance(codes, list) else [codes])
            if not busy:
                try:
                    if any(f["name"] == name for f in self.list("local")):
                        return
                except AdapterError:
                    pass
            time.sleep(2.0)
        raise AdapterError(tr("Le fichier n'apparaît pas dans la mémoire de l'imprimante après l'envoi "
                           "(rejeté par l'imprimante ou format non imprimable)"))

    def start(self, path: str) -> dict[str, Any]:
        st = self.sa.normalise() if self.sa.status_raw else self.status
        if st.get("state") in ("printing", "paused", "busy"):
            raise AdapterError(tr("L'imprimante est occupée"))
        # Spec example uses the bare name ("hitwork.ctb") and says "File Name or File Path":
        # bare name for internal storage, full path for USB; retry with the other form if not found.
        bare = PurePosixPath(path).name
        first, second = (bare, f"/local/{bare}") if not path.startswith("/usb/") else (path, bare)
        for candidate in (first, second):
            resp = self.sa._send(128, {"Filename": candidate, "StartLayer": 0}, wait=10.0) or {}
            ack = resp.get("Ack")
            if ack in (0, None):
                try:
                    self.sa._send(0)   # immediate status refresh so the UI shows the print right away
                except AdapterError:
                    pass
                return {"ok": True, "filename": candidate}
            if ack != 2:
                raise AdapterError(tr(SDCP_START_ACKS[ack]) if ack in SDCP_START_ACKS else tr("Refus de l'imprimante (Ack {0})", ack))
        raise AdapterError(tr(SDCP_START_ACKS[2]))


# ------------------------------------------------------------------ OctoPrint

class OctoPrintFiles(FileOps):
    formats = FDM_FORMATS

    def __init__(self, adapter: BaseAdapter, status: dict[str, Any]) -> None:
        super().__init__(adapter, status)
        assert isinstance(adapter, OctoPrintAdapter)
        self.oa: OctoPrintAdapter = adapter
        self.can_upload = self.can_list = self.can_delete = bool(status.get("online"))
        self.can_start = bool(status.get("online"))

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        with self.oa._client() as c:
            r = c.get("/api/files/local", params={"recursive": "true"})
            if r.status_code >= 400:
                raise AdapterError(tr("OctoPrint a répondu {0}", r.status_code))
            out: list[dict[str, Any]] = []

            def walk(items: list[dict[str, Any]]) -> None:
                for f in items:
                    if f.get("type") == "folder":
                        walk(f.get("children") or [])
                    elif f.get("type") == "machinecode":
                        out.append({"path": f["path"], "name": f.get("display") or f["name"], "kind": "file",
                                    "size": f.get("size"), "modified": f.get("date"), "location": "local"})
            walk(r.json().get("files") or [])
            return out

    def delete(self, paths: list[str]) -> dict[str, Any]:
        failed = []
        with self.oa._client() as c:
            for p in paths:
                if c.delete(f"/api/files/local/{quote(p)}").status_code >= 400:
                    failed.append(p)
        return {"deleted": [p for p in paths if p not in failed], "failed": failed}

    def upload(self, path: Path, name: str, progress: Progress, cancelled: Cancelled) -> dict[str, Any]:
        size = path.stat().st_size
        with self.oa._client() as c, open(path, "rb") as fh:
            c.timeout = httpx.Timeout(600.0, connect=10.0)
            reader = _CountingReader(fh, size, progress, cancelled)
            r = c.post("/api/files/local", files={"file": (name, reader, "application/octet-stream")})
            if r.status_code >= 400:
                raise AdapterError(tr("OctoPrint a refusé le fichier ({0}) : {1}", r.status_code, r.text[:200]))
        return {"path": name, "name": name, "size": size}

    def start(self, path: str) -> dict[str, Any]:
        with self.oa._client() as c:
            r = c.post(f"/api/files/local/{quote(path)}", json={"command": "select", "print": True})
            if r.status_code >= 400:
                raise AdapterError(tr("OctoPrint a refusé le lancement ({0}) : {1}", r.status_code, r.text[:200]))
        return {"ok": True, "filename": path}


# ------------------------------------------------------------------ Moonraker

SLOW_START = 100.0          # seconds. Nineteen went by on a real Neptune 4, for a file of 150 kB that it had just received


class MoonrakerFiles(FileOps):
    formats = FDM_FORMATS

    def __init__(self, adapter: BaseAdapter, status: dict[str, Any]) -> None:
        super().__init__(adapter, status)
        assert isinstance(adapter, MoonrakerAdapter)
        self.ma: MoonrakerAdapter = adapter
        self.can_upload = self.can_list = self.can_delete = self.can_start = bool(status.get("online"))

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        with self.ma._client() as c:
            r = c.get("/server/files/list", params={"root": "gcodes"})
            if r.status_code >= 400:
                raise AdapterError(tr("Moonraker a répondu {0}", r.status_code))
            return [{"path": f["path"], "name": PurePosixPath(f["path"]).name, "kind": "file", "size": f.get("size"),
                     "modified": f.get("modified"), "location": "local"} for f in r.json().get("result") or []]

    def delete(self, paths: list[str]) -> dict[str, Any]:
        failed = []
        with self.ma._client() as c:
            for p in paths:
                if c.delete(f"/server/files/gcodes/{quote(p)}").status_code >= 400:
                    failed.append(p)
        return {"deleted": [p for p in paths if p not in failed], "failed": failed}

    def upload(self, path: Path, name: str, progress: Progress, cancelled: Cancelled) -> dict[str, Any]:
        size = path.stat().st_size
        with self.ma._client() as c, open(path, "rb") as fh:
            c.timeout = httpx.Timeout(600.0, connect=10.0)
            r = c.post("/server/files/upload", data={"root": "gcodes"},
                       files={"file": (name, _CountingReader(fh, size, progress, cancelled), "application/octet-stream")})
            if r.status_code >= 400:
                raise AdapterError(tr("Moonraker a refusé le fichier ({0}) : {1}", r.status_code, r.text[:200]))
        return {"path": name, "name": name, "size": size}

    def start(self, path: str) -> dict[str, Any]:
        r = self.ma.order("/printer/print/start", lambda ps: ps.get("state") in ("printing", "paused") and ps.get("filename") == path,
                          20, SLOW_START, filename=path)
        if r is not None and r.status_code >= 400:
            raise AdapterError(tr("Moonraker a refusé le lancement ({0}) : {1}", r.status_code, r.text[:200]))
        return {"ok": True, "filename": path}


OPS: dict[type[BaseAdapter], type[FileOps]] = {SdcpAdapter: SdcpFiles, OctoPrintAdapter: OctoPrintFiles,
                                               MoonrakerAdapter: MoonrakerFiles}


def ops_for(adapter: BaseAdapter, status: dict[str, Any]) -> FileOps:
    from .drivers import files_for
    cls = files_for(adapter) or OPS.get(type(adapter))
    if not cls:
        raise AdapterError(tr("Cette connexion ne permet pas l'envoi de fichiers"))
    return cls(adapter, status)
