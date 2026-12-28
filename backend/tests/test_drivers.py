"""Driver registry, plugins, PrusaLink / Bambu Lab / serial Marlin drivers, discovery, firmware tracking.
Every protocol is exercised against a simulator written from its documentation."""
import http.server
import json
import os
import threading
import sys
import time
from pathlib import Path

import httpx
import pytest


# ------------------------------------------------------------------ registry and plugins

def test_drivers_api_and_connection_validation(client):
    d = client.get("/api/printers/drivers").json()
    ids = [x["id"] for x in d["drivers"]]
    assert ids[:1] == ["none"] and {"sdcp", "moonraker", "octoprint", "prusalink", "bambu", "serial"} <= set(ids)
    pl = next(x for x in d["drivers"] if x["id"] == "prusalink")
    assert [f["key"] for f in pl["fields"]] == ["base_url", "username", "password"]
    assert next(f for f in pl["fields"] if f["key"] == "password")["secret"] and pl["support"] == "spec"
    # unknown driver, missing required field
    assert client.post("/api/printers", json={"name": "X", "kind": "fdm", "connection": {"type": "nope"}}).status_code == 422
    r = client.post("/api/printers", json={"name": "X", "kind": "fdm", "connection": {"type": "prusalink"}})
    assert r.status_code == 422 and "Adresse" in r.text
    # unknown keys dropped, numbers converted, secret never stored in the record
    p = client.post("/api/printers", json={"name": "MK4", "kind": "fdm", "connection": {
        "type": "prusalink", "base_url": "http://10.0.0.5", "password": "secret", "foo": "bar"}}).json()
    assert p["connection"] == {"type": "prusalink", "base_url": "http://10.0.0.5"}
    s = client.post("/api/printers", json={"name": "Ender", "kind": "fdm", "connection": {
        "type": "serial", "port_name": "COM3", "baudrate": "250000"}}).json()
    assert s["connection"]["baudrate"] == 250000
    full = client.get(f"/api/printers/{p['id']}").json()
    assert full["driver"]["id"] == "prusalink" and full["compat_warning"] is None


PLUGIN = '''
from printos.printers.adapters import BaseAdapter
from printos.printers.drivers import ConnField, Driver

class Fake(BaseAdapter):
    protocol = "acme"
    def poll(self):
        return {"online": True, "state": "idle", "temperatures": {}}

DRIVER = Driver("acme", "Acme Printers", Fake, fields=[ConnField("host", "Adresse IP", required=True)],
                vendors=["Acme"], support="spec")
'''


def test_plugin_loading(client, data_dir):
    from printos.printers import drivers
    folder = data_dir / "plugins"
    folder.mkdir()
    (folder / "acme.py").write_text(PLUGIN, encoding="utf-8")
    (folder / "broken.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    try:
        assert drivers.load_plugins(folder) == ["acme"]
        d = client.get("/api/printers/drivers").json()
        acme = next(x for x in d["drivers"] if x["id"] == "acme")
        assert acme["support"] == "plugin" and acme["source"] == "acme.py"   # never claims to be verified
        assert any(e["file"] == "broken.py" and "boom" in e["error"] for e in d["plugin_errors"])
        p = client.post("/api/printers", json={"name": "A", "kind": "fdm", "connection": {"type": "acme", "host": "1.2.3.4"}})
        assert p.status_code == 201
        with pytest.raises(ValueError):
            drivers.register(drivers.Driver("sdcp", "x", drivers.BaseAdapter, source="evil.py"))   # cannot replace a built-in
    finally:
        drivers._DRIVERS.pop("acme", None)
        drivers._PLUGIN_ERRORS.clear()


# ------------------------------------------------------------------ PrusaLink

class FakePrusaLink:
    """PrusaLink v1 per the published OpenAPI spec, with HTTP digest authentication."""

    def __init__(self):
        self.state, self.job_id, self.files, self.calls = "PRINTING", 42, {"usb/BENCHY.BGC": 1234}, []

    def handler(self, req: httpx.Request) -> httpx.Response:
        if not req.headers.get("authorization", "").startswith("Digest"):
            return httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="Printer API", nonce="abc", qop="auth"'})
        assert 'username="maker"' in req.headers["authorization"]
        p, m = req.url.path, req.method
        self.calls.append((m, p))
        if p == "/api/version":
            return httpx.Response(200, json={"api": "2.0.0", "server": "2.1.2", "text": "PrusaLink", "hostname": "prusa-mk4"})
        if p == "/api/v1/info":
            return httpx.Response(200, json={"name": "Prusa MK4", "serial": "10589-3742441632143", "active_camera": False})
        if p == "/api/v1/status":
            return httpx.Response(200, json={"printer": {"state": self.state, "temp_nozzle": 214.8, "target_nozzle": 215,
                                                         "temp_bed": 60.1, "target_bed": 60},
                                             "job": {"id": self.job_id, "progress": 37, "time_remaining": 1800, "time_printing": 600}})
        if p == "/api/v1/job":
            return httpx.Response(200, json={"id": self.job_id, "state": self.state, "progress": 37,
                                             "file": {"name": "BENCHY~1.BGC", "display_name": "benchy.bgcode"}})
        if p == f"/api/v1/job/{self.job_id}/pause" and m == "PUT":
            self.state = "PAUSED"
            return httpx.Response(204)
        if p == f"/api/v1/job/{self.job_id}/resume" and m == "PUT":
            self.state = "PRINTING"
            return httpx.Response(204)
        if p == f"/api/v1/job/{self.job_id}" and m == "DELETE":
            self.state = "STOPPED"
            return httpx.Response(204)
        if p == "/api/v1/storage":
            return httpx.Response(200, json={"storage_list": [{"name": "usb", "path": "/usb", "available": True, "read_only": False}]})
        if p == "/api/v1/files/usb" and m == "GET":
            return httpx.Response(200, json={"children": [{"name": n.split("/")[1], "display_name": n.split("/")[1].lower(),
                                                           "type": "PRINT_FILE", "size": s} for n, s in self.files.items()]})
        if p.startswith("/api/v1/files/usb/"):
            name = "usb/" + p.rsplit("/", 1)[1]
            if m == "PUT":
                assert req.headers["print-after-upload"] == "?0"
                self.files[name] = len(req.read())
                return httpx.Response(201)
            if m == "POST":
                if name not in self.files:
                    return httpx.Response(404)
                self.state, self.job_id = "PRINTING", self.job_id + 1
                return httpx.Response(204)
            if m == "DELETE":
                self.files.pop(name, None)
                return httpx.Response(204)
        return httpx.Response(404)


def _prusa():
    from printos.printers.prusalink import PrusaLinkAdapter
    fake = FakePrusaLink()
    a = PrusaLinkAdapter({"connection": {"type": "prusalink", "base_url": "http://mk4"}}, "pw")
    a._client = lambda: httpx.Client(base_url="http://mk4", auth=httpx.DigestAuth("maker", "pw"),  # type: ignore[method-assign]
                                     transport=httpx.MockTransport(fake.handler))
    return a, fake


def test_prusalink_status_commands_files(tmp_path):
    from printos.printers.prusalink import PrusaLinkFiles, version_check
    a, fake = _prusa()
    s = a.poll()
    assert s["state"] == "printing" and s["progress"] == pytest.approx(0.37) and s["remaining_s"] == 1800
    assert s["filename"] == "benchy.bgcode" and s["temperatures"]["extruder"] == 214.8
    assert s["detected"]["protocol_version"] == "2.0.0" and s["detected"]["model"] == "Prusa MK4"
    assert a.supported_commands(s) == ["pause", "stop"]
    a.command("pause")
    assert a.poll()["state"] == "paused" and a.supported_commands({"state": "paused"}) == ["resume", "stop"]
    a.command("resume")
    a.command("stop")
    s = a.poll()
    assert s["state"] == "idle" and a.job_result("x") == "cancelled"
    ops = PrusaLinkFiles(a, s)
    assert ops.capabilities()["upload"] and [f["name"] for f in ops.list()] == ["benchy.bgc"]
    f = tmp_path / "part.bgcode"
    f.write_bytes(b"\x00" * 5000)
    prog = []
    ops.upload(f, "PART.BGC", lambda p, m: prog.append(p), lambda: False)
    assert fake.files["usb/PART.BGC"] == 5000 and prog[-1] == 1.0
    ops.start("PART.BGC")
    assert a.poll()["state"] == "printing" and ("POST", "/api/v1/files/usb/PART.BGC") in fake.calls
    assert ops.delete(["usb/PART.BGC"])["deleted"] == ["usb/PART.BGC"] and "usb/PART.BGC" not in fake.files
    assert version_check({"protocol_version": "2.0.0"}) is None and version_check({"protocol_version": "0.7.0"})


def test_prusalink_wrong_password():
    from printos.printers.adapters import AdapterError
    from printos.printers.prusalink import PrusaLinkAdapter
    a = PrusaLinkAdapter({"connection": {"base_url": "http://mk4"}}, "bad")
    a._client = lambda: httpx.Client(base_url="http://mk4", auth=httpx.DigestAuth("maker", "bad"),  # type: ignore[method-assign]
                                     transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(AdapterError, match="401"):
        a.poll()


# ------------------------------------------------------------------ Bambu Lab

REPORT_FULL = {"print": {"gcode_state": "RUNNING", "mc_percent": 42, "mc_remaining_time": 73, "layer_num": 120,
                         "total_layer_num": 300, "nozzle_temper": 219.9, "nozzle_target_temper": 220, "bed_temper": 55.0,
                         "bed_target_temper": 55, "subtask_name": "Benchy", "print_error": 0, "command": "push_status"}}


def test_bambu_reports_commands_and_ssdp():
    from printos.printers.bambu import BambuAdapter, normalise, parse_ssdp
    a = BambuAdapter({"connection": {"type": "bambu", "host": "10.0.0.9", "serial": "01S00C123456789"}}, "12345678")
    assert a.handle(REPORT_FULL)
    a.handle({"print": {"mc_percent": 43, "nozzle_temper": 220.1}})       # partial update (P1 / A1)
    a.handle({"info": {"command": "get_version", "module": [{"name": "ota", "sw_ver": "01.08.02.00", "sn": "01S00C123456789"},
                                                            {"name": "mc", "hw_ver": "AP05"}]}})
    s = normalise(a.report, a.version)
    assert s["state"] == "printing" and s["progress"] == pytest.approx(0.43) and s["remaining_s"] == 73 * 60
    assert s["layer_current"] == 120 and s["temperatures"]["extruder"] == 220.1 and s["filename"] == "Benchy"
    assert s["detected"]["firmware"] == "01.08.02.00"
    sent = []

    class FakeMqtt:
        def publish(self, topic, payload):
            sent.append((topic, json.loads(payload)))

    a._client = FakeMqtt()
    a.command("pause")
    assert sent[-1][0] == "device/01S00C123456789/request" and sent[-1][1]["print"]["command"] == "pause"
    assert sent[-1][1]["print"]["sequence_id"]
    a.handle({"print": {"gcode_state": "FAILED", "print_error": 0x0300400C}})
    s = normalise(a.report)
    assert s["state"] == "error" and "0300400C" in s["error"] and a.job_result("x") == "failed"
    msg = ("NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nLocation: 192.168.1.80\r\nNT: urn:bambulab-com:device:3dprinter:1\r\n"
           "USN: 01S00C123456789\r\nDevModel.bambu.com: C11\r\nDevName.bambu.com: P1S atelier\r\nDevVersion.bambu.com: 01.08.02.00\r\n\r\n")
    d = parse_ssdp(msg, "192.168.1.80")
    assert d["connection"] == {"type": "bambu", "host": "192.168.1.80", "serial": "01S00C123456789"} and d["model"] == "C11"
    assert parse_ssdp("NOTIFY * HTTP/1.1\r\nNT: upnp:rootdevice\r\n\r\n", "1.2.3.4") is None


# ------------------------------------------------------------------ serial Marlin

class FakeMarlin(threading.Thread):
    """A Marlin 2.1 board on a virtual serial port (pty)."""

    def __init__(self, firmware="Marlin 2.1.2.1 (Aug  6 2023 12:00:00)"):
        super().__init__(daemon=True)
        import tty               # Unix only: these tests are skipped on Windows
        self.master, slave = os.openpty()
        tty.setraw(slave)        # no echo: the board must not read back its own replies
        self.port = os.ttyname(slave)
        self.firmware, self.printing, self.byte, self.paused, self.file = firmware, False, 0, False, None
        self.sd = {"BENCHY~1.GCO": 120000, "CLIP~1.GCO": 40000}
        self.received = []
        self.stop = threading.Event()

    def reply(self, s):
        os.write(self.master, (s + "\n").encode())

    def run(self):
        buf = b""
        self.reply("start")
        self.reply("echo:Marlin 2.1.2.1")
        while not self.stop.is_set():
            try:
                chunk = os.read(self.master, 1024)
            except OSError:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode().strip()
                self.received.append(cmd)
                self.handle(cmd)

    def handle(self, cmd):
        if cmd == "M115":
            self.reply(f"FIRMWARE_NAME:{self.firmware} SOURCE_CODE_URL:github.com/MarlinFirmware/Marlin "
                       "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 V2 EXTRUDER_COUNT:1 UUID:cede2a2f")
            self.reply("Cap:SERIAL_XON_XOFF:0")
            self.reply("Cap:SDCARD:1")
            self.reply("Cap:AUTOREPORT_TEMP:1")
        elif cmd == "M105":
            self.reply("ok T:205.3 /210.0 B:59.8 /60.0 @:127 B@:0")
            return
        elif cmd == "M27":
            if self.printing:
                if not self.paused:
                    self.byte += 6000
                self.reply(f"SD printing byte {self.byte}/{self.sd[self.file]}")
            else:
                self.reply("Not SD printing")
        elif cmd == "M27 C":
            self.reply(f"Current file: {self.file} {self.file.lower()}" if self.printing else "Current file: (no file)")
        elif cmd == "M20":
            self.reply("Begin file list")
            for n, s in self.sd.items():
                self.reply(f"{n} {s} {n.split('~')[0].lower()}.gcode")
            self.reply("End file list")
        elif cmd.startswith("M23 "):
            name = cmd[4:]
            if name in self.sd:
                self.file = name
                self.reply(f"File opened: {name} Size: {self.sd[name]}")
                self.reply("File selected")
            else:
                self.reply(f"open failed, File: {name}.")
        elif cmd == "M24":
            self.printing, self.paused = True, False
        elif cmd == "M25":
            self.paused = True
        elif cmd == "M524":
            self.printing, self.byte, self.file = False, 0, None
        elif cmd.startswith("M30 "):
            self.sd.pop(cmd[4:], None)
            self.reply(f"File deleted:{cmd[4:]}")
        self.reply("ok")


def _marlin(fw=None):
    from printos.printers.marlin import MarlinAdapter
    board = FakeMarlin(fw) if fw else FakeMarlin()
    board.start()
    a = MarlinAdapter({"connection": {"type": "serial", "port_name": board.port, "baudrate": 115200, "reset_wait": 0.2}}, None)
    a.open()
    return a, board


@pytest.mark.skipif(sys.platform == "win32", reason="virtual serial port (pty) is Unix only")
def test_marlin_serial_status_commands_and_sd_files():
    from printos.printers.marlin import MarlinFiles, parse_temps, version_check
    a, board = _marlin()
    try:
        assert a.info["firmware_name"].startswith("Marlin 2.1.2.1") and a.info["machine_type"] == "Ender-3 V2"
        assert a.info["caps"] == {"SERIAL_XON_XOFF": False, "SDCARD": True, "AUTOREPORT_TEMP": True}
        s = a.status()
        assert s["state"] == "idle" and s["temperatures"] == {"extruder": 205.3, "extruder_target": 210.0,
                                                              "heater_bed": 59.8, "heater_bed_target": 60.0}
        assert "SDCARD" in s["detected"]["features"] and s["detected"]["model"] == "Ender-3 V2"
        ops = MarlinFiles(a, s)
        assert not ops.capabilities()["upload"] and ops.capabilities()["start"]
        assert [f["path"] for f in ops.list()] == ["BENCHY~1.GCO", "CLIP~1.GCO"]
        ops.start("BENCHY~1.GCO")
        s = a.status()
        assert s["state"] == "printing" and s["filename"] == "BENCHY~1.GCO" and 0 < s["progress"] < 1
        assert a.supported_commands(s) == ["pause", "stop"]          # Marlin >= 2.0.6 has M524
        a.command("pause")
        assert a.status()["state"] == "paused"
        a.command("resume")
        a.command("stop")
        assert a.status()["state"] == "idle"
        assert ops.delete(["CLIP~1.GCO"])["deleted"] == ["CLIP~1.GCO"] and "CLIP~1.GCO" not in board.sd
        with pytest.raises(Exception, match="introuvable"):
            ops.start("NOPE.GCO")
        assert {"M115", "M105", "M27", "M20", "M23 BENCHY~1.GCO", "M24", "M25", "M524"} <= set(board.received)
        assert parse_temps("ok T0:200.0 /200.0 T1:25.0 /0.0 B:60 /60")["extruder"] == 200.0
        assert version_check({"firmware": "Marlin 2.1"}) is None and version_check({"firmware": "Klipper"})
    finally:
        a.close()
        board.stop.set()


@pytest.mark.skipif(sys.platform == "win32", reason="virtual serial port (pty) is Unix only")
def test_marlin_old_firmware_has_no_abort():
    a, board = _marlin("Marlin 1.1.9 (Nov  1 2018)")
    try:
        assert not a.can_abort() and a.supported_commands({"state": "printing"}) == ["pause"]
    finally:
        a.close()
        board.stop.set()


# ------------------------------------------------------------------ discovery and firmware tracking

class _MoonrakerInfo(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = json.dumps({"result": {"klippy_state": "ready", "moonraker_version": "v0.9.3"}}).encode()
        self.send_response(200 if self.path == "/server/info" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_address_pasted_from_the_browser(client, monkeypatch):
    from printos.printers import discovery, drivers
    from printos.printers.adapters import MoonrakerAdapter
    for typed, kept in (("http://192.168.1.45/#/", "http://192.168.1.45"), (" 192.168.1.45 ", "http://192.168.1.45"),
                        ("http://192.168.1.45:7125/", "http://192.168.1.45:7125"), ("https://farm.example/neptune/?theme=dark#/console", "https://farm.example/neptune")):
        assert drivers.validate_connection({"type": "moonraker", "base_url": typed})["base_url"] == kept
        assert MoonrakerAdapter({"connection": {"type": "moonraker", "base_url": typed}}, None).conn["base_url"] == kept    # saved before
    client.post("/api/printers", json={"name": "Neptune", "kind": "fdm", "connection": {"type": "moonraker", "base_url": "http://192.168.1.45/#/"}})
    monkeypatch.setattr(discovery.drivers, "all_drivers", lambda: [])
    monkeypatch.setattr(discovery, "http_scan", lambda: [{"driver": "moonraker", "connection": {"type": "moonraker", "base_url": "http://192.168.1.45"}}])
    assert [r["known"] for r in discovery.discover_all(0.1, True)["found"]] == [True]


def test_discovery(client, monkeypatch):
    from printos.printers import builtin_drivers, discovery
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MoonrakerInfo)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(discovery, "PROBES", [("moonraker", port, "/server/info"), ("octoprint", port, "/api/version")])
        found = discovery.probe_host("127.0.0.1")
        assert found == [{"driver": "moonraker", "host": "127.0.0.1", "name": "127.0.0.1", "firmware": "v0.9.3",
                          "connection": {"type": "moonraker", "base_url": f"http://127.0.0.1:{port}"}}]
    finally:
        srv.shutdown()
    # identification rules
    assert discovery.identify("prusalink", httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="x"'}))
    assert discovery.identify("octoprint", httpx.Response(200, json={"text": "OctoPrint 1.10.2", "server": "1.10.2"}))
    # what the Moonraker of a real Neptune 4 answers there: found once, as Moonraker
    assert discovery.identify("octoprint", httpx.Response(200, json={"server": "1.5.0", "api": "0.1", "text": "OctoPrint (Moonraker v0.3.1)"})) is None
    assert discovery.identify("moonraker", httpx.Response(200, json={"result": {}})) is None
    # all drivers together, existing printers flagged
    from printos.printers import drivers
    monkeypatch.setattr(drivers.get("sdcp"), "discover", lambda t: [{"driver": "sdcp", "host": "10.0.0.2", "connection": {"type": "sdcp", "host": "10.0.0.2"}}])
    monkeypatch.setattr(drivers.get("bambu"), "discover", lambda t: [])
    monkeypatch.setattr(drivers.get("serial"), "discover", lambda t: [{"driver": "serial", "port": "COM3", "connection": {"type": "serial", "port_name": "COM3"}}])
    client.post("/api/printers", json={"name": "Saturn", "kind": "resin", "connection": {"type": "sdcp", "host": "10.0.0.2"}})
    out = client.get("/api/printers/discover?timeout=1").json()
    by = {r["driver"]: r for r in out["found"]}
    assert by["sdcp"]["known"] and not by["serial"]["known"] and out["errors"] == {}
    assert builtin_drivers   # imported


def test_firmware_change_is_logged(client):
    from printos.modules import registry
    from printos.printers.monitor import _Worker, monitor
    from printos.printers.prusalink import PrusaLinkAdapter
    p = client.post("/api/printers", json={"name": "MK4", "kind": "fdm", "connection": {"type": "prusalink", "base_url": "http://mk4"}}).json()
    w = _Worker(registry.printers.get(p["id"]), PrusaLinkAdapter(registry.printers.get(p["id"]), "pw"))
    monitor._remember_detected(w, {"firmware": "6.1.3", "protocol_version": "2.0.0", "model": "Prusa MK4"})
    monitor._remember_detected(w, {"firmware": "6.1.3", "protocol_version": "2.0.0", "model": "Prusa MK4"})   # unchanged: nothing
    monitor._remember_detected(w, {"firmware": "6.2.0", "protocol_version": "2.0.0", "model": "Prusa MK4"})
    det = registry.printers.get(p["id"])["detected"]
    assert det["firmware"] == "6.2.0" and det["history"][-1]["from"] == "6.1.3"
    ev = [e for e in registry.printer_events.list(where={"printer_id": p["id"]}, limit=10) if e["kind"] == "firmware"]
    assert len(ev) == 1 and "6.1.3 → 6.2.0" in ev[0]["message"]
    monitor._remember_detected(w, {"firmware": "6.2.0", "protocol_version": "0.7.0", "model": "Prusa MK4"})
    full = client.get(f"/api/printers/{p['id']}").json()
    assert full["detected"]["protocol_version"] == "0.7.0" and "0.7.0" in full["compat_warning"]


# ------------------------------------------------------------------ regressions found by the debugging pass
def _worker(client, adapter_cls, handler, name="Octo"):
    from printos.modules import registry
    from printos.printers.monitor import _Worker
    p = client.post("/api/printers", json={"name": name, "kind": "fdm"}).json()
    printer = registry.printers.get(p["id"])
    ad = adapter_cls({**printer, "connection": {"base_url": "http://o"}}, "key")
    ad._client = lambda: httpx.Client(base_url="http://o", transport=httpx.MockTransport(handler))
    return p["id"], _Worker(printer, ad), ad


def test_octoprint_resuming_and_finishing_keep_the_job(client):
    from printos.modules import registry
    from printos.printers.adapters import OctoPrintAdapter
    from printos.printers.monitor import monitor
    state = {"s": "Printing", "completion": 40.0}

    def handler(req):
        if req.url.path == "/api/job":
            return httpx.Response(200, json={"state": state["s"], "job": {"file": {"name": "part.gcode", "path": "part.gcode"}},
                                             "progress": {"completion": state["completion"], "printTime": 600}})
        return httpx.Response(200, json={})
    pid, w, ad = _worker(client, OctoPrintAdapter, handler)
    for s, comp in [("Printing", 40.0), ("Paused", 41.0), ("Resuming", 41.0), ("Printing", 98.0), ("Finishing", 100.0),
                    ("Operational", 100.0)]:
        state.update(s=s, completion=comp)
        monitor._transitions(w, ad.poll())
    recs = registry.prints.list(where={"printer_id": pid})
    assert [r["status"] for r in recs] == ["success"]


def test_monitor_closes_a_job_when_the_next_one_starts_at_once(client):
    from printos.modules import registry
    from printos.printers.adapters import MoonrakerAdapter
    from printos.printers.monitor import _Worker, monitor
    p = client.post("/api/printers", json={"name": "Voron", "kind": "fdm"}).json()
    printer = registry.printers.get(p["id"])
    ad = MoonrakerAdapter({**printer, "connection": {"base_url": "http://k"}}, None)
    ad.job_result = lambda task: "success" if task == "a.gcode" else None   # Moonraker's job history
    w = _Worker(printer, ad)

    def st(state, f, prog):
        return {"online": True, "state": state, "progress": prog, "filename": f, "task_id": f, "elapsed_s": 60}
    for s in (st("printing", "a.gcode", 0.5), st("printing", "a.gcode", 0.99), st("printing", "b.gcode", 0.01),
              st("finished", "b.gcode", 1.0)):
        monitor._transitions(w, s)
    recs = {r["external_task_id"]: r["status"] for r in registry.prints.list(where={"printer_id": p["id"]})}
    assert recs == {"a.gcode": "success", "b.gcode": "success"}


def test_unreachable_printer_is_an_explained_error(client):
    from printos.modules import registry
    from printos.printers.adapters import OctoPrintAdapter
    from printos.printers.monitor import monitor
    calls = []

    def dead(req):
        raise httpx.ConnectError("No route to host", request=req)

    def alive(req):
        calls.append(req.url.path)
        return httpx.Response(204)
    ids = []
    for name, h in (("A", dead), ("B", alive)):
        pid, w, _ = _worker(client, OctoPrintAdapter, h, name)
        w.status = {"online": True, "state": "printing", "capabilities": ["PRINT_CONTROL"], "filename": "x.gcode"}
        monitor._workers[pid] = w
        ids.append(pid)
    try:
        assert client.post(f"/api/printers/{ids[0]}/command/pause").status_code == 409
        r = client.post("/api/printers/commands", json={"command": "pause", "printer_ids": ids}).json()
        assert [x["ok"] for x in r["results"]] == [False, True] and calls        # B still paused
        monitor._workers[ids[0]].status["state"] = "idle"
        assert client.post(f"/api/printers/{ids[0]}/print", json={"path": "a.gcode"}).status_code == 409
        assert registry.prints.list(where={"printer_id": ids[0]}) == []          # no orphan "planned" record
        assert client.get(f"/api/printers/{ids[0]}/files").status_code == 502
    finally:
        for pid in ids:
            monitor._workers.pop(pid, None)


def test_editing_a_printer_keeps_its_connection(client, monkeypatch):
    from printos.printers.monitor import monitor
    p = client.post("/api/printers", json={"name": "Ender", "kind": "fdm",
                                           "connection": {"type": "serial", "port_name": "COM3"}}).json()
    synced = []
    monkeypatch.setattr(monitor, "sync", lambda pid: synced.append(pid))
    client.patch(f"/api/printers/{p['id']}", json={"name": "Ender 2", "notes": "x"})
    assert synced == []                     # reopening a USB port resets most boards
    client.patch(f"/api/printers/{p['id']}", json={"connection": {"type": "serial", "port_name": "COM4"}})
    assert synced == [p["id"]]


@pytest.mark.skipif(sys.platform == "win32", reason="virtual serial port (pty) is Unix only")
def test_marlin_slow_command_does_not_shift_later_answers():
    from printos.printers.marlin import MarlinAdapter

    class SlowPause(FakeMarlin):
        def handle(self, cmd):
            if cmd == "M25":                    # parking on pause: the "ok" comes after the 4 s timeout
                self.paused = True
                threading.Timer(5.0, lambda: self.reply("ok")).start()
                return
            super().handle(cmd)
    board = SlowPause()
    board.start()
    a = MarlinAdapter({"connection": {"type": "serial", "port_name": board.port, "reset_wait": 0.2}}, None)
    a.open()
    try:
        board.printing, board.file = True, "BENCHY~1.GCO"
        with pytest.raises(Exception):
            a.command("pause")
        time.sleep(1.5)
        s = a.status()                      # before the fix: "idle", no file, no temperatures
        assert s["state"] in ("printing", "paused") and s["filename"] and s["temperatures"].get("extruder") == 205.3
    finally:
        board.stop.set()
        a.close()
