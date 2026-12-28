"""A simulated Klipper printer: speaks the part of the Moonraker HTTP API that PRINT OS uses, and really follows
the orders it receives (pause, resume, cancel, a file, start). For tests and for development without a machine:

    python -m tests.cloud.fake_moonraker --port 7125 --minutes 20
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit


class FakeMoonraker:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, seconds: float = 600, layers: int = 240) -> None:
        self.state, self.file, self.seconds, self.layers = "standby", "", seconds, layers
        self.done, self._since = 0.0, 0.0           # seconds printed, moment since when it has been printing
        self.history: list[dict] = []
        self.orders: list[str] = []
        self.files: dict[str, bytes] = {}
        self.webcam: str | None = None              # address of its camera's stream
        # the machine page: what was asked, the axes homed, the heaters, and how long a macro takes
        self.late = 0.0                             # seconds that Klipper's own macros take before the answer to an order
        self.scripts: list[str] = []
        self.homed, self.targets, self.slow = "", {"extruder": 0.0, "heater_bed": 0.0}, 0.0
        self.macros = {"PARK": "Range la tête", "PREHEAT": "Chauffe pour le PETG"}
        self._lock = threading.RLock()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self._answer(me.get(urlsplit(self.path).path))

            def do_POST(self) -> None:  # noqa: N802
                body, url = self.rfile.read(int(self.headers.get("Content-Length") or 0)), urlsplit(self.path)
                if url.path == "/server/files/upload":
                    self._answer(me.receive(self.headers["Content-Type"], body))
                elif url.path == "/printer/gcode/script":
                    said = me.script(json.loads(body)["script"])
                    self._answer("ok" if said is None else None, said)
                elif url.path == "/printer/print/start":
                    said = me.start(parse_qs(url.query)["filename"][0])
                    time.sleep(me.late)
                    self._answer(said)
                else:
                    said = me.post(url.path)
                    time.sleep(me.late)
                    self._answer(said)

            def do_DELETE(self) -> None:  # noqa: N802
                self._answer(me.delete(unquote(urlsplit(self.path).path).removeprefix("/server/files/gcodes/")))

            def _answer(self, result: object, error: str | None = None) -> None:
                body = json.dumps({"result": result} if result is not None else {"error": {"message": error or "Not Found"}}).encode()
                self.send_response(200 if result is not None else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:                     # whoever asked did not wait for the answer
                    pass

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://{host}:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def print(self, file: str) -> None:
        with self._lock:
            self.state, self.file, self.done, self._since = "printing", file, 0.0, time.time()

    def receive(self, kind: str, body: bytes) -> object:
        mark = b"--" + re.search(r"boundary=(\S+)", kind)[1].encode()
        part = next(x for x in body.split(mark) if b'name="file"' in x.split(b"\r\n\r\n")[0])
        head, content = part.split(b"\r\n\r\n", 1)
        name = re.search(rb'filename="([^"]*)"', head)[1].decode()
        with self._lock:
            self.files[name] = content.removesuffix(b"\r\n")
        return {"item": {"path": name}}

    def delete(self, file: str) -> object:
        with self._lock:
            if self.files.pop(file, None) is None:
                return None
            self.orders.append(f"delete {file}")
        return {"item": {"path": file}}

    def script(self, text: str) -> str | None:
        """What Klipper would refuse, or nothing."""
        with self._lock:
            self.scripts.append(text)
            if "G1 " in text and not self.homed:
                return "Must home axis first"
            for heater, target in re.findall(r"SET_HEATER_TEMPERATURE HEATER=(\w+) TARGET=([\d.]+)", text):
                self.targets[heater] = float(target)
        if text.startswith("G28") or text in self.macros:
            time.sleep(self.slow)
        with self._lock:
            if text.startswith("G28"):
                self.homed = "xyz"
            if text == "PREHEAT":
                self.targets |= {"extruder": 230.0, "heater_bed": 75.0}
        return None

    def start(self, file: str) -> object:
        with self._lock:
            if self.state in ("printing", "paused") or file not in self.files:
                return None
            self.orders.append(f"start {file}")
            self.print(file)
        return "ok"

    def finish(self, state: str = "complete") -> None:
        with self._lock:
            self._advance()
            self.state = state
            self.history.insert(0, {"filename": self.file, "status": {"complete": "completed"}.get(state, state),
                                    "print_duration": self.done, "end_time": time.time()})

    def _advance(self) -> None:
        if self.state == "printing":
            t = time.time()
            self.done, self._since = self.done + t - self._since, t

    def get(self, path: str) -> object:
        with self._lock:
            self._advance()
            if self.state == "printing" and self.done >= self.seconds:
                self.done = self.seconds
                self.finish()
            part = min(1.0, self.done / self.seconds) if self.file else 0.0
            hot = self.state in ("printing", "paused")
            if path == "/test/orders":                      # not Moonraker's: for a test in another process
                return list(self.orders)
            if path == "/printer/objects/query":
                return {"status": {
                    "print_stats": {"state": self.state, "filename": self.file, "print_duration": self.done, "filament_used": part * 5200,
                                    "message": "", "info": {"current_layer": round(part * self.layers), "total_layer": self.layers} if self.file else {}},
                    "display_status": {"progress": part}, "virtual_sdcard": {"progress": part},
                    "extruder": {"temperature": 214.8 if hot else 24.1, "target": 215 if hot else self.targets["extruder"]},
                    "heater_bed": {"temperature": 60.1 if hot else 23.9, "target": 60 if hot else self.targets["heater_bed"]},
                    "toolhead": {"homed_axes": self.homed, "position": [10.0, 20.0, 5.0, 0.0], "axis_minimum": [0, 0, -2, 0], "axis_maximum": [225, 225, 265, 0]},
                    "configfile": {"settings": {"extruder": {"max_temp": 300, "control": "pid"}, "heater_bed": {"max_temp": 110, "control": "pid"}}
                                   | {f"gcode_macro {k.lower()}": {"description": v} for k, v in self.macros.items()}},
                    "fan": {"speed": 0.0}}}
            if path == "/printer/objects/list":
                return {"objects": ["webhooks", "configfile", "print_stats", "toolhead", "extruder", "heater_bed", "fan", "bed_mesh",
                                    *(f"gcode_macro {k}" for k in self.macros)]}
            if path == "/server/gcode_store":
                return {"gcode_store": [{"message": "// probe at 10,10 is z=0.012", "time": time.time(), "type": "response"}]}
            if path == "/server/files/list":
                return [{"path": k, "size": len(v), "modified": 1700000000.0 + i} for i, (k, v) in enumerate(self.files.items())]
            if path == "/server/webcams/list":
                return {"webcams": [{"name": "bed", "enabled": True, "stream_url": self.webcam, "snapshot_url": ""}] if self.webcam else []}
            if path == "/server/info":
                return {"klippy_state": "ready", "moonraker_version": "v0.9.3-simulated", "components": ["history"]}
            if path == "/printer/info":
                return {"state": "ready", "software_version": "v0.12.0-simulated", "hostname": "simulated"}
            if path == "/server/history/list":
                return {"count": len(self.history), "jobs": self.history[:5]}
        return None

    def post(self, path: str) -> object:
        order = {"/printer/print/pause": "pause", "/printer/print/resume": "resume", "/printer/print/cancel": "cancel",
                 "/printer/emergency_stop": "emergency stop"}.get(path)
        if order is None:
            return None
        with self._lock:
            self._advance()
            self.orders.append(order)
            if order == "pause" and self.state == "printing":
                self.state = "paused"
            elif order == "resume" and self.state == "paused":
                self.state, self._since = "printing", time.time()
            elif order == "cancel":
                self.finish("cancelled")
            elif order == "emergency stop":
                self.targets, self.homed = dict.fromkeys(self.targets, 0.0), ""
        return "ok"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7125)
    ap.add_argument("--file", default="support_etagere.gcode")
    ap.add_argument("--minutes", type=float, default=20)
    ap.add_argument("--webcam", help="address of the MJPEG stream of its camera (see tests/fake_webcam.py)")
    a = ap.parse_args()
    printer = FakeMoonraker(a.host, a.port, a.minutes * 60)
    printer.webcam = a.webcam
    printer.print(a.file)
    print(f"simulated printer on {printer.url}, printing {a.file}", flush=True)
    threading.Event().wait()
