"""Printer connection adapters.

Each adapter normalises its protocol into a LiveStatus dict:

    online, state, state_label, progress, layer_current, layer_total,
    elapsed_s, remaining_s, filename, task_id, temperatures, capabilities,
    camera, error, raw, updated_at

Supported (documented) protocols only:
  * SDCP v3 (CBD-Tech) — Elegoo resin printers incl. Saturn 4 Ultra
  * OctoPrint REST API
  * Moonraker (Klipper) REST API
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
import uuid
from typing import Any, Callable

import httpx
from ..core.i18n import N_, tr

log = logging.getLogger("printos.printers")

Publish = Callable[[dict[str, Any]], None]


def offline_status(error: str | None = None) -> dict[str, Any]:
    return {"online": False, "state": "offline", "state_label": tr("Hors ligne"), "progress": None,
            "layer_current": None, "layer_total": None, "elapsed_s": None, "remaining_s": None,
            "filename": None, "task_id": None, "temperatures": {}, "capabilities": [], "camera": None,
            "error": error, "raw": {}, "updated_at": time.time()}


class AdapterError(Exception):
    pass


def web_address(text: str) -> str:
    """The address of a printer as it is pasted from the browser (http://192.168.1.45/#/, 192.168.1.45), without its page."""
    text = str(text).strip()
    return (text if not text or "://" in text else f"http://{text}").split("#")[0].split("?")[0].rstrip("/")


class BaseAdapter:
    protocol = "none"
    poll_interval = 5.0

    def __init__(self, printer: dict[str, Any], secret: str | None) -> None:
        self.printer = printer
        self.conn = printer.get("connection") or {}
        if self.conn.get("base_url"):                 # those saved before it was cleaned
            self.conn = self.conn | {"base_url": web_address(self.conn["base_url"])}
        self.secret = secret

    # Polling adapters override poll(); streaming adapters override run().
    def poll(self) -> dict[str, Any]:
        raise NotImplementedError

    def run(self, stop: threading.Event, publish: Publish) -> None:
        backoff = self.poll_interval
        while not stop.is_set():
            try:
                publish(self.poll())
                backoff = self.poll_interval
            except Exception as e:  # noqa: BLE001
                publish(offline_status(str(e)))
                backoff = min(backoff * 2, 60)
            stop.wait(backoff)

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        raise AdapterError(tr("Aucune commande disponible pour ce type de connexion"))

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        return []

    def job_result(self, task: str) -> str | None:
        """Outcome of a job that just left the printing state, when the printer keeps a history:
        'success', 'cancelled', 'failed', or None (unknown)."""
        return None

    def job_record(self, task: str) -> dict[str, Any] | None:
        """The same with what the history knows: {"result", "duration_s"?, "ended_at"?}, or None."""
        r = self.job_result(task)
        return {"result": r} if r else None

    # what the machine itself reports: firmware, protocol version, model, features
    _detected: dict[str, Any] | None = None

    def detected(self, refresh: bool = False) -> dict[str, Any] | None:
        """Read once per connection (refresh=True to ask again). Adapters override _detect()."""
        if self._detected is None or refresh:
            try:
                self._detected = self._detect()
            except Exception as e:  # noqa: BLE001 - detection never breaks monitoring
                log.debug("detection failed: %s", e)
                return self._detected
        return self._detected

    def _detect(self) -> dict[str, Any] | None:
        return None


# --------------------------------------------------------------------- SDCP

# labels are translated with tr() where the status is built
SDCP_MACHINE_STATUS = {0: N_("Inactive"), 1: N_("Impression"), 2: N_("Transfert de fichier"),
                       3: N_("Test d'exposition"), 4: N_("Auto-diagnostic")}
SDCP_PRINT_STATUS = {0: N_("Inactive"), 1: N_("Mise à zéro"), 2: N_("Descente"), 3: N_("Exposition"), 4: N_("Levée"),
                     5: N_("Mise en pause…"), 6: N_("En pause"), 7: N_("Arrêt…"), 8: N_("Arrêtée"), 9: N_("Terminée"),
                     10: N_("Vérification du fichier")}
SDCP_PRINT_ERRORS = {1: N_("Échec de vérification MD5"), 2: N_("Lecture du fichier impossible"),
                     3: N_("Résolution incompatible"), 4: N_("Format incompatible"), 5: N_("Modèle de machine incompatible")}


def sdcp_discover(timeout: float = 2.0, broadcast: str = "255.255.255.255") -> list[dict[str, Any]]:
    """UDP discovery: send 'M99999' to port 3000, collect JSON replies."""
    found: dict[str, dict[str, Any]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.3)
        sock.sendto(b"M99999", (broadcast, 3000))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            try:
                msg = json.loads(data.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            d = msg.get("Data") or {}
            ip = d.get("MainboardIP") or addr[0]
            found[ip] = {"ip": ip, "name": d.get("Name"), "machine_name": d.get("MachineName"),
                         "brand": d.get("BrandName"), "mainboard_id": d.get("MainboardID"),
                         "protocol_version": d.get("ProtocolVersion"),
                         "firmware_version": d.get("FirmwareVersion")}
    finally:
        sock.close()
    return list(found.values())


class SdcpAdapter(BaseAdapter):
    protocol = "sdcp"
    refresh_interval = 10.0

    def __init__(self, printer: dict[str, Any], secret: str | None) -> None:
        super().__init__(printer, secret)
        self._ws = None
        self._ws_lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self.mainboard_id: str = self.conn.get("mainboard_id") or ""
        self.attributes: dict[str, Any] = {}
        self.status_raw: dict[str, Any] = {}
        self.video_url: str | None = None

    @property
    def url(self) -> str:
        host = self.conn.get("host")
        if not host:
            raise AdapterError(tr("Adresse IP de l'imprimante non renseignée"))
        port = int(self.conn.get("port") or 3030)
        return f"ws://{host}:{port}/websocket"

    def _envelope(self, cmd: int, data: dict[str, Any] | None = None) -> tuple[str, str]:
        rid = uuid.uuid4().hex
        msg = {
            "Id": uuid.uuid4().hex,
            "Data": {"Cmd": cmd, "Data": data or {}, "RequestID": rid, "MainboardID": self.mainboard_id,
                     "TimeStamp": int(time.time() * 1000), "From": 0},
            "Topic": f"sdcp/request/{self.mainboard_id}",
        }
        return rid, json.dumps(msg)

    def _send(self, cmd: int, data: dict[str, Any] | None = None, wait: float = 0.0) -> dict[str, Any] | None:
        rid, payload = self._envelope(cmd, data)
        ev, box = threading.Event(), {}
        if wait:
            self._pending[rid] = (ev, box)
        try:
            with self._ws_lock:
                if self._ws is None:
                    raise AdapterError(tr("Imprimante non connectée"))
                self._ws.send(payload)
            if not wait:
                return None
            ok = ev.wait(wait)
        finally:
            self._pending.pop(rid, None)
        if not ok:
            raise AdapterError(tr("Pas de réponse de l'imprimante (délai dépassé)"))
        return box.get("data")

    def _handle(self, raw: str) -> bool:
        """Returns True if the live status changed."""
        if raw == "pong":
            return False
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return False
        topic = str(msg.get("Topic", ""))
        if not self.mainboard_id and msg.get("MainboardID"):
            self.mainboard_id = msg["MainboardID"]
        if topic.startswith("sdcp/status/") or "Status" in msg:
            self.status_raw = msg.get("Status") or {}
            return True
        if topic.startswith("sdcp/attributes/") or "Attributes" in msg:
            self.attributes = msg.get("Attributes") or {}
            if self.attributes.get("MainboardID"):
                self.mainboard_id = self.attributes["MainboardID"]
            return True
        if topic.startswith("sdcp/response/"):
            d = msg.get("Data") or {}
            rid = d.get("RequestID")
            inner = d.get("Data") or {}
            if d.get("Cmd") == 386 and inner.get("VideoUrl"):
                self.video_url = inner.get("VideoUrl")
            if rid in self._pending:
                ev, box = self._pending[rid]
                box["data"] = inner
                ev.set()
            return d.get("Cmd") == 386
        if topic.startswith("sdcp/error/"):
            inner = ((msg.get("Data") or {}).get("Data") or {})
            self.status_raw = dict(self.status_raw, _error=inner)
            return True
        return False

    def normalise(self) -> dict[str, Any]:
        s = self.status_raw
        cur = s.get("CurrentStatus")
        codes = cur if isinstance(cur, list) else ([cur] if isinstance(cur, int) else [])
        pi = s.get("PrintInfo") or {}
        pstat = pi.get("Status")
        state, label = "idle", tr("Inactive")
        if 1 in codes:
            state = "printing"
            label = tr(SDCP_PRINT_STATUS.get(pstat, "Impression"))
            if pstat in (5, 6):
                state = "paused"
        elif any(c in codes for c in (2, 3, 4)):
            state, label = "busy", ", ".join(tr(SDCP_MACHINE_STATUS.get(c, str(c))) for c in codes if c)
        elif pstat == 9:
            state, label = "finished", tr("Terminée")
        err_no = pi.get("ErrorNumber") or 0
        error = tr(SDCP_PRINT_ERRORS[err_no]) if err_no in SDCP_PRINT_ERRORS else None
        if s.get("_error"):
            error = tr("Erreur SDCP {0}", s['_error'].get('ErrorCode'))
        if error:
            state = "error" if state not in ("printing", "paused") else state   # a paused job is still running
        cur_t, tot_t = pi.get("CurrentTicks"), pi.get("TotalTicks")
        progress = None
        if pi.get("TotalLayer"):
            progress = (pi.get("CurrentLayer") or 0) / pi["TotalLayer"]
        elif tot_t:
            progress = (cur_t or 0) / tot_t
        attrs = self.attributes
        caps = list(attrs.get("Capabilities") or [])
        temps = {}
        if s.get("TempOfUVLED") is not None:
            temps["uv_led"] = s.get("TempOfUVLED")
        if s.get("TempOfBox") is not None:
            temps["box"] = s.get("TempOfBox")
            temps["box_target"] = s.get("TempTargetBox")
        return {
            "online": True, "state": state, "state_label": label, "progress": progress,
            "layer_current": pi.get("CurrentLayer"), "layer_total": pi.get("TotalLayer"),
            "elapsed_s": (cur_t / 1000) if isinstance(cur_t, (int, float)) else None,
            "remaining_s": ((tot_t - (cur_t or 0)) / 1000) if isinstance(tot_t, (int, float)) and tot_t else None,
            "filename": pi.get("Filename"), "task_id": pi.get("TaskId"), "print_status_code": pstat,
            "temperatures": temps, "capabilities": caps,
            "camera": {"type": "rtsp", "available": attrs.get("CameraStatus") == 1, "url": self.video_url,
                       "note": tr("Flux RTSP : à ouvrir dans un lecteur externe (VLC).")},
            "error": error,
            "device": {k: attrs.get(k) for k in ("Name", "MachineName", "BrandName", "FirmwareVersion",
                                                 "ProtocolVersion", "Resolution", "XYZsize", "NetworkStatus",
                                                 "RemainingMemory", "UsbDiskStatus")},
            "detected": {"firmware": attrs.get("FirmwareVersion"), "protocol_version": attrs.get("ProtocolVersion"),
                         "model": attrs.get("MachineName"), "vendor": attrs.get("BrandName"),
                         "features": sorted(caps)} if attrs else None,
            "raw": {"status": s, "attributes": attrs}, "updated_at": time.time(),
        }

    def run(self, stop: threading.Event, publish: Publish) -> None:
        from websockets.sync.client import connect as ws_connect
        backoff = 3.0
        while not stop.is_set():
            try:
                with ws_connect(self.url, open_timeout=8, close_timeout=2, max_size=4 * 1024 * 1024) as ws:
                    with self._ws_lock:
                        self._ws = ws
                    backoff = 3.0
                    self._send(1)
                    self._send(0)
                    last_refresh = time.time()
                    while not stop.is_set():
                        try:
                            raw = ws.recv(timeout=1.0)
                        except TimeoutError:
                            raw = None
                        if raw is not None:
                            if isinstance(raw, bytes):
                                raw = raw.decode("utf-8", "replace")
                            if self._handle(raw):
                                publish(self.normalise())
                        if time.time() - last_refresh > self.refresh_interval:
                            ws.send("ping")
                            self._send(0)
                            last_refresh = time.time()
            except Exception as e:  # noqa: BLE001
                log.info("SDCP %s: %s", self.conn.get("host"), e)
                publish(offline_status(str(e)))
            finally:
                with self._ws_lock:
                    self._ws = None
            stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        cmds = []
        caps = status.get("capabilities") or []
        if "PRINT_CONTROL" in caps:
            if status.get("state") == "printing":
                cmds += ["pause", "stop"]
            elif status.get("state") == "paused":
                cmds += ["resume", "stop"]
        if "VIDEO_STREAM" in caps or (status.get("camera") or {}).get("available"):
            cmds.append("camera_off" if self.video_url else "camera_on")
        return cmds

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        mapping = {"pause": (129, {}), "stop": (130, {}), "resume": (131, {}),
                   "camera_on": (386, {"Enable": 1}), "camera_off": (386, {"Enable": 0})}
        if name not in mapping:
            raise AdapterError(tr("Commande non supportée: {0}", name))
        cmd, data = mapping[name]
        resp = self._send(cmd, data, wait=8.0) or {}
        ack = resp.get("Ack")
        if cmd == 386:
            msgs = {0: "OK", 1: tr("L'imprimante refuse : nombre maximal de flux vidéo atteint. Des connexions "
                    "précédentes ne se sont pas fermées ; éteignez puis rallumez l'imprimante pour les libérer."),
                    2: tr("Caméra absente"), 3: tr("Erreur inconnue")}
            if ack not in (0, None):
                raise AdapterError(msgs.get(ack, f"Ack {ack}"))
            if name == "camera_off":
                self.video_url = None
            return {"ok": True, "video_url": resp.get("VideoUrl")}
        if ack not in (0, None):
            raise AdapterError(tr("L'imprimante a refusé la commande (Ack {0})", ack))
        return {"ok": True}


# --------------------------------------------------------------------- OctoPrint

class OctoPrintAdapter(BaseAdapter):
    protocol = "octoprint"

    def _client(self) -> httpx.Client:
        base = (self.conn.get("base_url") or "").rstrip("/")
        if not base:
            raise AdapterError(tr("URL OctoPrint non renseignée"))
        if not self.secret:
            raise AdapterError(tr("Clé API OctoPrint non configurée"))
        return httpx.Client(base_url=base, headers={"X-Api-Key": self.secret}, timeout=8)

    def poll(self) -> dict[str, Any]:
        with self._client() as c:
            job = c.get("/api/job")
            job.raise_for_status()
            j = job.json()
            pr = c.get("/api/printer")
            p = pr.json() if pr.status_code == 200 else {}
        st = (j.get("state") or "").lower()
        if "printing" in st or st in ("resuming", "finishing"):
            state = "printing"      # transitional states of a running job (OctoPrint comm states)
        elif "paus" in st:
            state = "paused"
        elif "error" in st:
            state = "error"
        elif "offline" in st or "closed" in st:
            state = "offline"
        elif "cancel" in st:
            state = "busy"
        else:
            state = "idle"
        prog = j.get("progress") or {}
        temps = {}
        for k, v in (p.get("temperature") or {}).items():
            if isinstance(v, dict):
                temps[k] = v.get("actual")
                temps[f"{k}_target"] = v.get("target")
        file = ((j.get("job") or {}).get("file") or {})
        cam = self.conn.get("camera_url")
        return {
            "online": state != "offline", "state": state, "state_label": j.get("state"),
            "progress": (prog.get("completion") / 100) if prog.get("completion") is not None else None,
            "layer_current": None, "layer_total": None,
            "elapsed_s": prog.get("printTime"), "remaining_s": prog.get("printTimeLeft"),
            "filename": file.get("name"), "task_id": file.get("path"),
            "temperatures": temps, "capabilities": ["PRINT_CONTROL"],
            "camera": {"type": "mjpeg", "available": bool(cam), "url": cam} if cam else None,
            "error": j.get("error"), "detected": self.detected(), "raw": {"job": j}, "updated_at": time.time(),
        }

    def _detect(self) -> dict[str, Any] | None:
        with self._client() as c:
            v = c.get("/api/version").json()
            prof = {}
            r = c.get("/api/printerprofiles")
            if r.status_code == 200:
                prof = next((p for p in (r.json().get("profiles") or {}).values() if p.get("current")), {})
        feats = ["PRINT_CONTROL", "FILE_TRANSFER", "TEMPERATURES"]
        if self.conn.get("camera_url"):
            feats.append("VIDEO_STREAM")
        return {"firmware": None, "protocol_version": v.get("api"), "server": v.get("text") or v.get("server"),
                "model": prof.get("model") or prof.get("name"), "features": feats}

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        return {"printing": ["pause", "stop"], "paused": ["resume", "stop"]}.get(status.get("state"), [])

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        body = {"pause": {"command": "pause", "action": "pause"},
                "resume": {"command": "pause", "action": "resume"},
                "stop": {"command": "cancel"}}.get(name)
        if not body:
            raise AdapterError(tr("Commande non supportée: {0}", name))
        with self._client() as c:
            r = c.post("/api/job", json=body)
            if r.status_code >= 400:
                raise AdapterError(tr("OctoPrint a répondu {0}: {1}", r.status_code, r.text[:200]))
        return {"ok": True}


# --------------------------------------------------------------------- Moonraker

class MoonrakerAdapter(BaseAdapter):
    protocol = "moonraker"

    def _client(self) -> httpx.Client:
        base = (self.conn.get("base_url") or "").rstrip("/")
        if not base:
            raise AdapterError(tr("URL Moonraker non renseignée"))
        headers = {"X-Api-Key": self.secret} if self.secret else {}
        return httpx.Client(base_url=base, headers=headers, timeout=8)

    def poll(self) -> dict[str, Any]:
        with self._client() as c:
            r = c.get("/printer/objects/query",
                      params={"print_stats": "", "display_status": "", "extruder": "", "heater_bed": "",
                              "virtual_sdcard": ""})
            r.raise_for_status()
            st = (r.json().get("result") or {}).get("status") or {}
            cams = []
            try:
                w = c.get("/server/webcams/list")
                if w.status_code == 200:
                    cams = (w.json().get("result") or {}).get("webcams") or []
            except httpx.HTTPError:
                pass
        ps = st.get("print_stats") or {}
        pstate = ps.get("state") or "standby"
        state = {"printing": "printing", "paused": "paused", "complete": "finished", "error": "error",
                 "cancelled": "idle", "standby": "idle"}.get(pstate, "unknown")
        prog = (st.get("display_status") or {}).get("progress")
        if prog is None:
            prog = (st.get("virtual_sdcard") or {}).get("progress")
        temps = {}
        for k in ("extruder", "heater_bed"):
            if st.get(k):
                temps[k] = st[k].get("temperature")
                temps[f"{k}_target"] = st[k].get("target")
        info = ps.get("info") or {}
        camera = None
        if cams:
            base = (self.conn.get("base_url") or "").rstrip("/")
            cam = cams[0]
            url = cam.get("stream_url") or ""
            if url.startswith("/"):
                url = base + url
            snap = cam.get("snapshot_url") or ""
            if snap.startswith("/"):
                snap = base + snap
            camera = {"type": "mjpeg", "available": True, "url": url, "snapshot_url": snap,
                      "name": cam.get("name")}
        elif self.conn.get("camera_url"):
            camera = {"type": "mjpeg", "available": True, "url": self.conn["camera_url"]}
        duration = ps.get("print_duration")
        remaining = None
        if prog and prog > 0 and duration:
            remaining = duration / prog - duration  # linear estimate, flagged in UI
        return {
            "online": True, "state": state, "state_label": pstate, "progress": prog,
            "layer_current": info.get("current_layer"), "layer_total": info.get("total_layer"),
            "elapsed_s": duration, "remaining_s": remaining, "remaining_is_estimate": True,
            "filename": ps.get("filename") or None, "task_id": ps.get("filename") or None,
            "filament_used_mm": ps.get("filament_used"),
            "temperatures": temps, "capabilities": ["PRINT_CONTROL"], "camera": camera,
            "error": ps.get("message") if pstate == "error" else None, "detected": self.detected(),
            "raw": {"status": st}, "updated_at": time.time(),
        }

    def _detect(self) -> dict[str, Any] | None:
        with self._client() as c:
            pi = (c.get("/printer/info").json().get("result") or {})
            si = (c.get("/server/info").json().get("result") or {})
        feats = ["PRINT_CONTROL", "FILE_TRANSFER", "TEMPERATURES", "LAYERS"]
        comps = si.get("components") or []
        if "webcam" in comps:
            feats.append("VIDEO_STREAM")
        if "history" in comps:
            feats.append("JOB_HISTORY")
        return {"firmware": pi.get("software_version"), "protocol_version": si.get("api_version_string") or si.get("moonraker_version"),
                "server": f"Moonraker {si.get('moonraker_version', '')}".strip(), "model": pi.get("hostname"), "features": feats}

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        return {"printing": ["pause", "stop"], "paused": ["resume", "stop"]}.get(status.get("state"), [])

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        path, done = {"pause": ("/printer/print/pause", ("paused",)), "resume": ("/printer/print/resume", ("printing",)),
                      "stop": ("/printer/print/cancel", ("cancelled", "standby", "complete", "error"))}.get(name, ("", ()))
        if not path:
            raise AdapterError(tr("Commande non supportée: {0}", name))
        r = self.order(path, lambda ps: ps.get("state") in done, 8, 12)      # within what the Bridge is given to answer (15 s)
        if r is not None and r.status_code >= 400:
            raise AdapterError(tr("Moonraker a répondu {0}: {1}", r.status_code, r.text[:200]))
        return {"ok": True}

    def order(self, path: str, taken: Callable[[dict[str, Any]], bool], answer: float, within: float, **params: str) -> httpx.Response | None:
        """One order. Klipper only answers once its own macro is over: a Neptune 4 needs about ten seconds to start a print.
        Without an answer after `answer` seconds the order is on its way all the same, and must not be taken for a failure: the
        state of the machine says whether it was followed (None), until `within` seconds have passed."""
        end = time.monotonic() + within
        with self._client() as c:
            try:
                return c.post(path, params=params, timeout=httpx.Timeout(8, read=answer))
            except (httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError):
                log.info("%s: no answer yet, looking at the machine", path)
            while True:
                try:
                    q = c.get("/printer/objects/query", params={"print_stats": ""}, timeout=3)
                    if q.status_code == 200 and taken(((q.json().get("result") or {}).get("status") or {}).get("print_stats") or {}):
                        return None
                except (httpx.HTTPError, ValueError):
                    pass
                if time.monotonic() >= end:
                    raise AdapterError(tr("L'imprimante a reçu l'ordre mais ne l'a pas encore confirmé : regardez-la avant de recommencer."))
                time.sleep(0.5)

    # Moonraker job history statuses (server/history). 'in_progress' = not ended yet.
    HISTORY_RESULT = {"completed": "success", "cancelled": "cancelled", "error": "failed",
                      "klippy_shutdown": "failed", "klippy_disconnect": "failed", "interrupted": "failed",
                      "server_exit": "failed"}

    def job_result(self, task: str) -> str | None:
        """print_stats often goes printing -> standby without a visible 'complete' (end macro calling
        SDCARD_RESET_FILE, or the state lasting less than one poll). The job history says how it ended.
        Needs Moonraker's [history] component; returns None if it is missing."""
        return (self.job_record(task) or {}).get("result")

    def job_record(self, task: str) -> dict[str, Any] | None:
        from pathlib import PurePosixPath
        name = PurePosixPath(task or "").name
        with self._client() as c:
            r = c.get("/server/history/list", params={"limit": 5, "order": "desc"})
            if r.status_code != 200:
                return None
            jobs = (r.json().get("result") or {}).get("jobs") or []
        for j in jobs:
            if name and PurePosixPath(str(j.get("filename") or "")).name == name:
                r = self.HISTORY_RESULT.get(j.get("status"))
                return {"result": r, "duration_s": j.get("print_duration"), "ended_at": j.get("end_time")} if r else None
        return None


ADAPTERS: dict[str, type[BaseAdapter]] = {
    "sdcp": SdcpAdapter, "octoprint": OctoPrintAdapter, "moonraker": MoonrakerAdapter,
}


def secret_name(printer_id: int) -> str:
    return f"printer:{printer_id}:api_key"
