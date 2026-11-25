"""Bambu Lab printers on the local network (X1, P1, A1 series) — MQTT over TLS.

Bambu Lab does not publish this protocol. This driver follows the community documentation
(github.com/Doridian/OpenBambuAPI, the ha-bambulab integration): broker on the printer, port
8883, TLS with the printer's own certificate, user "bblp", password = the LAN access code shown
on the printer, topics device/<serial>/report and device/<serial>/request.
Since early 2025 firmware, third-party control may require "LAN only" and "Developer mode" on the
printer; status reading usually works without. Tested against a simulator, not a real printer.
File upload (FTPS) and the camera are not handled.
"""
from __future__ import annotations

import json
import logging
import socket
import ssl
import threading
import time
from typing import Any, Callable

from ..core.i18n import N_, tr
from .adapters import AdapterError, BaseAdapter, offline_status

log = logging.getLogger("printos.bambu")

STATES = {"RUNNING": "printing", "PAUSE": "paused", "FINISH": "finished", "FAILED": "error", "IDLE": "idle",
          "PREPARE": "busy", "SLICING": "busy", "INIT": "busy", "OFFLINE": "offline"}
LABELS = {"RUNNING": N_("Impression"), "PAUSE": N_("En pause"), "FINISH": N_("Terminée"), "FAILED": N_("Échouée"),
          "IDLE": N_("Inactive"), "PREPARE": N_("Préparation"), "SLICING": N_("Tranchage"), "INIT": N_("Démarrage")}


def merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
    """P1 / A1 printers send only the fields that changed: keep a full picture."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def normalise(p: dict[str, Any], version: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = str(p.get("gcode_state") or "IDLE").upper()
    temps = {k: v for k, v in (("extruder", p.get("nozzle_temper")), ("extruder_target", p.get("nozzle_target_temper")),
                               ("heater_bed", p.get("bed_temper")), ("heater_bed_target", p.get("bed_target_temper")),
                               ("chamber", p.get("chamber_temper"))) if v is not None}
    err = p.get("print_error") or 0
    rem = p.get("mc_remaining_time")
    return {
        "online": True, "state": STATES.get(raw, "unknown"), "state_label": tr(LABELS.get(raw, raw)),
        "progress": p["mc_percent"] / 100 if p.get("mc_percent") is not None else None,
        "layer_current": p.get("layer_num"), "layer_total": p.get("total_layer_num"),
        "elapsed_s": None, "remaining_s": rem * 60 if isinstance(rem, (int, float)) else None,
        "filename": p.get("subtask_name") or p.get("gcode_file") or None, "task_id": p.get("task_id") or p.get("subtask_id") or None,
        "temperatures": temps, "capabilities": ["PRINT_CONTROL"],
        "error": tr("Erreur imprimante {0}", f"{err:08X}" if isinstance(err, int) else err) if err else None,
        "camera": None, "detected": version, "gcode_state": raw, "updated_at": time.time(),
    }


class BambuAdapter(BaseAdapter):
    protocol = "bambu"

    def __init__(self, printer: dict[str, Any], secret: str | None) -> None:
        super().__init__(printer, secret)
        self.report: dict[str, Any] = {}
        self.version: dict[str, Any] | None = None
        self._client: Any = None
        self._seq = 0
        self._lock = threading.Lock()

    @property
    def serial(self) -> str:
        s = (self.conn.get("serial") or "").strip()
        if not s:
            raise AdapterError(tr("Numéro de série de l'imprimante non renseigné"))
        return s

    def _mqtt(self) -> Any:
        import paho.mqtt.client as mqtt
        host = self.conn.get("host")
        if not host:
            raise AdapterError(tr("Adresse IP de l'imprimante non renseignée"))
        if not self.secret:
            raise AdapterError(tr("Code d'accès LAN non configuré (affiché sur l'imprimante)"))
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"printos-{int(time.time())}")
        c.username_pw_set("bblp", self.secret)
        ctx = ssl.create_default_context()
        # the printer presents a certificate signed by Bambu Lab's own authority, not a public one
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        c.tls_set_context(ctx)
        return c

    def _request(self, payload: dict[str, Any]) -> None:
        with self._lock:
            if not self._client:
                raise AdapterError(tr("Imprimante non connectée"))
            self._seq += 1
            for v in payload.values():
                if isinstance(v, dict):
                    v.setdefault("sequence_id", str(self._seq))
            self._client.publish(f"device/{self.serial}/request", json.dumps(payload))

    def handle(self, msg: dict[str, Any]) -> bool:
        """Applies one report message. Returns True when the status changed."""
        changed = False
        if isinstance(msg.get("print"), dict):
            merge(self.report, msg["print"])
            changed = True
        info = msg.get("info")
        if isinstance(info, dict) and info.get("command") == "get_version":
            mods = {m.get("name"): m for m in info.get("module") or []}
            ota = mods.get("ota") or {}
            self.version = {"firmware": ota.get("sw_ver"), "protocol_version": "mqtt",
                            "model": ota.get("product_name") or (mods.get("mc") or {}).get("hw_ver"),
                            "serial": ota.get("sn"), "features": ["PRINT_CONTROL", "TEMPERATURES", "LAYERS"]}
            changed = True
        return changed

    def run(self, stop: threading.Event, publish: Callable[[dict[str, Any]], None]) -> None:
        backoff = 5.0
        while not stop.is_set():
            c = None
            try:
                c = self._mqtt()
                topic = f"device/{self.serial}/report"
                got = threading.Event()

                def on_connect(client, _u, _f, rc, _p=None):  # noqa: ANN001
                    if getattr(rc, "is_failure", False) or (isinstance(rc, int) and rc):
                        return
                    client.subscribe(topic)
                    self._client = client
                    self._request({"pushing": {"command": "pushall"}})
                    self._request({"info": {"command": "get_version"}})

                def on_message(_c, _u, m):  # noqa: ANN001
                    try:
                        if self.handle(json.loads(m.payload)):
                            got.set()
                            publish(normalise(self.report, self.version))
                    except (ValueError, TypeError):
                        log.debug("bad message on %s", m.topic)

                c.on_connect, c.on_message = on_connect, on_message
                c.connect(self.conn["host"], int(self.conn.get("port") or 8883), keepalive=30)
                c.loop_start()
                if not got.wait(15):
                    raise AdapterError(tr("Pas de réponse de l'imprimante (délai dépassé)"))
                backoff = 5.0
                last_push = time.time()
                while not stop.wait(2) and c.is_connected():
                    if time.time() - last_push > 300:     # P1/A1: refresh the full state now and then
                        self._request({"pushing": {"command": "pushall"}})
                        last_push = time.time()
            except Exception as e:  # noqa: BLE001
                publish(offline_status(str(e)))
                backoff = min(backoff * 2, 60)
            finally:
                self._client = None
                if c is not None:       # always stop paho's network thread (it reconnects on its own)
                    try:
                        c.disconnect()
                        c.loop_stop()
                    except Exception:  # noqa: BLE001
                        pass
            stop.wait(backoff)

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        return {"printing": ["pause", "stop"], "paused": ["resume", "stop"]}.get(status.get("state"), [])

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if name not in ("pause", "resume", "stop"):
            raise AdapterError(tr("Commande non supportée: {0}", name))
        self._request({"print": {"command": name}})
        return {"ok": True}

    def job_result(self, task: str) -> str | None:
        return {"FINISH": "success", "FAILED": "failed"}.get(str(self.report.get("gcode_state") or "").upper())


def discover(timeout: float = 3.0) -> list[dict[str, Any]]:
    """Bambu printers announce themselves with SSDP NOTIFY messages on UDP 2021 (every few seconds)."""
    found: dict[str, dict[str, Any]] = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("", 2021))
    except OSError as e:
        log.info("SSDP port 2021 unavailable: %s", e)
        return []
    s.settimeout(0.5)
    end = time.time() + timeout
    try:
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            d = parse_ssdp(data.decode("utf-8", "replace"), addr[0])
            if d:
                found[d["serial"] or d["host"]] = d
    finally:
        s.close()
    return list(found.values())


def parse_ssdp(text: str, ip: str) -> dict[str, Any] | None:
    h = {}
    for line in text.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    if "bambulab" not in h.get("nt", "") + h.get("st", "") and not any(k.endswith(".bambu.com") for k in h):
        return None
    return {"driver": "bambu", "host": h.get("location") or ip, "serial": h.get("usn"),
            "name": h.get("devname.bambu.com") or h.get("usn"), "model": h.get("devmodel.bambu.com"),
            "firmware": h.get("devversion.bambu.com"), "connection": {"type": "bambu", "host": h.get("location") or ip,
                                                                       "serial": h.get("usn")}}
