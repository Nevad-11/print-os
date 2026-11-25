"""USB / serial printers speaking G-code (Marlin and compatible firmwares: most Creality Ender / CR,
Anycubic Kobra / Vyper / i3 Mega, Prusa MK3 over USB, Artillery, Sovol, Elegoo Neptune 1–3…).

Uses documented Marlin G-codes (marlinfw.org/meta/gcode): M115 (firmware name and "Cap:" lines),
M105 (temperatures), M27 / M27 C (SD print progress and file), M20 (list), M23 + M24 (start an SD
file), M25 (pause), M524 (abort, Marlin 2.0.6+), M30 (delete).
PRINT OS starts files that are already on the printer's SD card: streaming a whole G-code file
over USB from the PC is not done (a PC going to sleep would ruin the print).
Tested against a simulated Marlin on a virtual serial port, not against a real printer.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable

from ..core.i18n import N_, tr
from .adapters import AdapterError, BaseAdapter, offline_status
from .files import FileOps

log = logging.getLogger("printos.marlin")
TEMP_RX = re.compile(r"\b([TB]\d?|C):\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)")
SD_RX = re.compile(r"SD printing byte (\d+)\s*/\s*(\d+)")
LABELS = {"printing": N_("Impression depuis la carte SD"), "paused": N_("En pause"), "idle": N_("Inactive")}


def parse_m115(lines: list[str]) -> dict[str, Any]:
    info: dict[str, Any] = {"caps": {}}
    for ln in lines:
        if ln.startswith("FIRMWARE_NAME:"):
            for m in re.finditer(r"(\w+):(.*?)(?=\s+[A-Z_]+:|$)", ln):
                info[m.group(1).lower()] = m.group(2).strip()
        elif ln.startswith("Cap:"):
            k, _, v = ln[4:].partition(":")
            info["caps"][k.strip()] = v.strip() == "1"
    return info


def parse_temps(line: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, cur, target in TEMP_RX.findall(line):
        key = {"T": "extruder", "T0": "extruder", "B": "heater_bed", "C": "chamber"}.get(name, name.lower())
        out.setdefault(key, float(cur))
        out.setdefault(f"{key}_target", float(target))
    return out


class MarlinAdapter(BaseAdapter):
    protocol = "serial"
    poll_interval = 3.0

    def __init__(self, printer: dict[str, Any], secret: str | None) -> None:
        super().__init__(printer, secret)
        self.ser: Any = None
        self.lock = threading.Lock()
        self.info: dict[str, Any] = {}
        self.paused = False
        self.file: str | None = None
        self._late_oks = 0       # answers still owed by commands that timed out

    # ----------------------------------------------------------------- serial I/O
    def open(self) -> None:
        import serial
        port = self.conn.get("port_name")
        if not port:
            raise AdapterError(tr("Port série non renseigné (ex. COM3 ou /dev/ttyUSB0)"))
        try:
            self.ser = serial.serial_for_url(port, baudrate=int(self.conn.get("baudrate") or 115200), timeout=0.5)
        except Exception as e:  # noqa: BLE001
            raise AdapterError(tr("Ouverture du port {0} impossible : {1}", port, e)) from e
        time.sleep(float(self.conn.get("reset_wait", 2.0)))   # most boards reboot when the port opens
        self.ser.reset_input_buffer()
        for _ in range(3):        # boot messages or a stray "ok" can come before the real answer
            self.info = parse_m115(self.tx("M115", 5))
            if self.info.get("firmware_name"):
                break

    def close(self) -> None:
        if self.ser:
            try:
                self.ser.close()
            finally:
                self.ser = None

    def tx(self, cmd: str, timeout: float = 4.0) -> list[str]:
        """Sends one G-code line and returns the lines received until "ok".
        While the firmware is blocked (M109 / M190 heat-up, G28 / G29, parking on M25) it sends
        "echo:busy" keep-alives or temperature reports: the wait is extended (15 min at most)."""
        with self.lock:
            if not self.ser:
                raise AdapterError(tr("Imprimante non connectée"))
            end = time.time() + timeout
            while self._late_oks and time.time() < end:   # late answer of an earlier, timed-out command
                if self.ser.readline().decode("ascii", "replace").strip().startswith("ok"):
                    self._late_oks -= 1
            self._late_oks = 0
            self.ser.write((cmd + "\n").encode("ascii"))
            lines: list[str] = []
            end, hard_end = time.time() + timeout, time.time() + 900
            while time.time() < end:
                raw = self.ser.readline()
                if not raw:
                    continue
                ln = raw.decode("ascii", "replace").strip()
                if ln.startswith("ok"):
                    if len(ln) > 2:
                        lines.append(ln[2:].strip())
                    return lines
                if ln.startswith("Error:") or ln.startswith("!!"):
                    raise AdapterError(tr("Le firmware a répondu : {0}", ln))
                if ln.startswith("echo:busy") or TEMP_RX.search(ln):
                    end = min(time.time() + timeout, hard_end)    # alive, still working
                if ln and not ln.startswith("echo:busy"):
                    lines.append(ln)
            self._late_oks += 1
            raise AdapterError(tr("Pas de réponse de l'imprimante (délai dépassé)"))

    # ----------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        temps: dict[str, float] = {}
        for ln in self.tx("M105"):
            temps.update(parse_temps(ln))
        prog, printing = None, False
        if self.info["caps"].get("SDCARD", True):
            for ln in self.tx("M27"):
                m = SD_RX.search(ln)
                if m:
                    done, total = int(m.group(1)), int(m.group(2))
                    prog, printing = (done / total if total else 0.0), True
            if printing:
                for ln in self.tx("M27 C"):
                    if ln.startswith("Current file:"):
                        self.file = ln.split(":", 1)[1].strip().split(" ")[0]
            else:
                self.paused, self.file = False, None
        state = ("paused" if self.paused else "printing") if printing else "idle"
        return {
            "online": True, "state": state, "state_label": tr(LABELS[state]), "progress": prog,
            "layer_current": None, "layer_total": None, "elapsed_s": None, "remaining_s": None,
            "filename": self.file, "task_id": self.file, "temperatures": temps, "capabilities": ["PRINT_CONTROL"],
            "error": None, "camera": None, "detected": self.detected(), "updated_at": time.time(),
        }

    def _detect(self) -> dict[str, Any] | None:
        caps = self.info.get("caps") or {}
        feats = ["PRINT_CONTROL", "TEMPERATURES"] + [k for k, v in sorted(caps.items()) if v]
        return {"firmware": self.info.get("firmware_name"), "protocol_version": self.info.get("protocol_version"),
                "model": self.info.get("machine_type"), "features": feats}

    def run(self, stop: threading.Event, publish: Callable[[dict[str, Any]], None]) -> None:
        backoff = 5.0
        while not stop.is_set():
            try:
                if not self.ser:
                    self.open()
                publish(self.status())
                backoff = self.poll_interval
            except Exception as e:  # noqa: BLE001
                self.close()
                publish(offline_status(str(e)))
                backoff = min(max(backoff, 5.0) * 2, 60)
            stop.wait(backoff)
        self.close()

    def can_abort(self) -> bool:
        fw = str(self.info.get("firmware_name") or "")
        m = re.search(r"Marlin\s*(?:bugfix-)?(\d+)\.(\d+)(?:\.(\d+))?", fw)
        return bool(m) and (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) >= (2, 0, 6)

    def supported_commands(self, status: dict[str, Any]) -> list[str]:
        stop = ["stop"] if self.can_abort() else []
        return {"printing": ["pause"] + stop, "paused": ["resume"] + stop}.get(status.get("state"), [])

    def command(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if name == "pause":
            self.tx("M25")
            self.paused = True
        elif name == "resume":
            self.tx("M24")
            self.paused = False
        elif name == "stop" and self.can_abort():
            self.tx("M524")
            self.paused = False
        else:
            raise AdapterError(tr("Commande non supportée: {0}", name))
        return {"ok": True}


def version_check(d: dict[str, Any]) -> str | None:
    fw = str(d.get("firmware") or "")
    if fw and "marlin" not in fw.lower():
        return tr("Firmware « {0} » : seules les commandes G-code communes à Marlin sont utilisées ; vérifiez chaque action.", fw)
    return None


class MarlinFiles(FileOps):
    """Files on the printer's SD card. Upload over USB (M28) is not offered: too slow and fragile."""
    can_list = can_delete = can_start = True
    formats = ["gcode", "gco", "g"]

    def list(self, location: str = "local") -> list[dict[str, Any]]:
        a: MarlinAdapter = self.a  # type: ignore[assignment]
        out, inside = [], False
        for ln in a.tx("M20", 15):
            if ln.startswith("Begin file list"):
                inside = True
            elif ln.startswith("End file list"):
                inside = False
            elif inside and ln:
                parts = ln.split()
                size = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
                out.append({"path": parts[0], "name": parts[2] if len(parts) > 2 else parts[0], "size": size,
                            "kind": "file", "location": "local"})
        return out

    def delete(self, paths: list[str]) -> dict[str, Any]:
        a: MarlinAdapter = self.a  # type: ignore[assignment]
        deleted, failed = [], []
        for p in paths:
            try:
                a.tx(f"M30 {p}")
                deleted.append(p)
            except AdapterError:
                failed.append(p)
        return {"deleted": deleted, "failed": failed}

    def start(self, path: str) -> dict[str, Any]:
        a: MarlinAdapter = self.a  # type: ignore[assignment]
        lines = a.tx(f"M23 {path}")
        if any("open failed" in ln.lower() for ln in lines):
            raise AdapterError(tr("Fichier introuvable sur l'imprimante"))
        a.tx("M24")
        a.paused, a.file = False, path
        return {"started": path}


def serial_ports(_timeout: float = 0) -> list[dict[str, Any]]:
    """USB / serial ports seen by the computer (a printer appears as a USB-serial adapter)."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        if not p.vid and not str(p.device).lower().startswith(("com", "/dev/ttyusb", "/dev/ttyacm")):
            continue
        out.append({"driver": "serial", "host": None, "port": p.device, "name": p.description or p.device,
                    "model": p.product, "vendor": p.manufacturer,
                    "usb": f"{p.vid:04x}:{p.pid:04x}" if p.vid else None,
                    "connection": {"type": "serial", "port_name": p.device, "baudrate": 115200}})
    return out
