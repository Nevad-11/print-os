"""Machine control from the workshop: each protocol offers only what the machine reports, and every
command is checked before it is sent. Simulators written from each protocol's documentation."""
import json
import sys
from urllib.parse import parse_qs

import httpx
import pytest


# ------------------------------------------------------------------ fake Moonraker (Klipper)
class FakeKlipper:
    OBJECTS = ["webhooks", "configfile", "print_stats", "toolhead", "extruder", "heater_bed", "heater_generic chamber",
               "fan", "fan_generic exhaust", "heater_fan hotend_fan", "neopixel strip", "output_pin caselight",
               "output_pin beeper", "bed_mesh", "probe", "z_tilt", "gcode_macro PURGE", "gcode_macro _HELPER",
               "gcode_macro PAUSE", "gcode_macro PARK"]

    def __init__(self, homed="xyz", objects=None, state="standby"):
        self.homed, self.objects, self.state = homed, objects or self.OBJECTS, state
        self.scripts, self.estop = [], 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p == "/printer/objects/list":
            return httpx.Response(200, json={"result": {"objects": self.objects}})
        if p == "/printer/objects/query":
            st = {"toolhead": {"homed_axes": self.homed, "position": [10.0, 20.0, 5.0, 0.0],
                               "axis_minimum": [0, 0, -2, 0], "axis_maximum": [235, 235, 250, 0]},
                  "configfile": {"save_config_pending": True, "settings": {
                      "extruder": {"max_temp": 290, "control": "pid"}, "heater_bed": {"max_temp": 120, "control": "watermark"},
                      "heater_generic chamber": {"max_temp": 70}, "output_pin caselight": {"pwm": True, "scale": 10},
                      "gcode_macro park": {"description": "Park the head"}, "gcode_macro purge": {"description": "G-Code macro"}}},
                  "print_stats": {"state": self.state},
                  "extruder": {"temperature": 24.5, "target": 0}, "heater_bed": {"temperature": 23.0, "target": 0},
                  "heater_generic chamber": {"temperature": 22.0, "target": 0}, "fan": {"speed": 0.5},
                  "fan_generic exhaust": {"speed": 0}, "neopixel strip": {"color_data": [[0.2, 0.2, 0.2, 0]]},
                  "output_pin caselight": {"value": 5.0}}
            wanted = set(parse_qs(req.url.query.decode(), keep_blank_values=True).keys()) if req.url.query else set(st)
            return httpx.Response(200, json={"result": {"status": {k: v for k, v in st.items() if k in wanted}}})
        if p == "/printer/gcode/script":
            script = json.loads(req.content)["script"]
            self.scripts.append(script)
            if "G1 " in script and not self.homed:
                return httpx.Response(400, json={"error": {"message": "Must home axis first: 10.000 20.000 5.000"}})
            return httpx.Response(200, json={"result": "ok"})
        if p == "/server/gcode_store":
            import time
            return httpx.Response(200, json={"result": {"gcode_store": [
                {"message": "// probe at 10,10 is z=0.012", "time": time.time(), "type": "response"},
                {"message": "G28", "time": time.time(), "type": "command"}]}})
        if p == "/printer/emergency_stop":
            self.estop += 1
            return httpx.Response(200, json={"result": "ok"})
        return httpx.Response(404)


def _moonraker(fake):
    from printos.printers.adapters import MoonrakerAdapter
    a = MoonrakerAdapter({"connection": {"type": "moonraker", "base_url": "http://k"}}, None)
    a._client = lambda: httpx.Client(base_url="http://k", transport=httpx.MockTransport(fake.handler))  # type: ignore
    return a


def test_moonraker_controls_follow_the_klipper_config():
    from printos.printers import control
    fake = FakeKlipper()
    a = _moonraker(fake)
    d = control.describe(a, {"state": "idle", "online": True})
    assert d["available"] and d["axes"] == ["x", "y", "z"] and d["homed"] == "xyz" and d["position"] == [10, 20, 5]
    heaters = {h["id"]: h for h in d["heaters"]}
    assert set(heaters) == {"extruder", "heater_bed", "heater_generic chamber"}
    assert heaters["extruder"]["max"] == 290 and heaters["heater_bed"]["max"] == 120   # Klipper's own limits
    assert {f["id"] for f in d["fans"]} == {"fan", "fan_generic exhaust"}             # heater_fan is automatic: not offered
    lights = {x["id"]: x for x in d["lights"]}
    assert set(lights) == {"neopixel strip", "output_pin caselight"}                 # the beeper pin is not a light
    assert lights["output_pin caselight"]["value"] == 0.5 and lights["neopixel strip"]["value"] == 0.2
    cals = {c["id"] for c in d["calibrations"]}
    assert cals == {"bed_mesh", "z_tilt", "probe_accuracy", "pid:extruder"}          # bed is not PID controlled
    assert [m["name"] for m in d["macros"]] == ["PURGE", "PARK"]                       # _HELPER and PAUSE hidden
    assert d["macros"][1]["description"] == "Park the head" and d["macros"][0]["description"] is None
    assert d["save_config"] and d["emergency_stop"] and d["console"]

    run = lambda action, **args: control.execute(a, d, action, args)  # noqa: E731
    run("jog", axis="x", distance=10)
    assert fake.scripts[-1] == "SAVE_GCODE_STATE NAME=PRINTOS_JOG\nG91\nG1 X10 F3000\nRESTORE_GCODE_STATE NAME=PRINTOS_JOG"
    run("jog", axis="z", distance=-0.1)
    assert "G1 Z-0.1 F600" in fake.scripts[-1]
    run("home", axes=["x", "y"])
    assert fake.scripts[-1] == "G28 X Y"
    run("set_temp", heater="heater_generic chamber", target=45)
    assert fake.scripts[-1] == "SET_HEATER_TEMPERATURE HEATER=chamber TARGET=45"
    run("set_fan", fan="fan", speed=1)
    assert fake.scripts[-1] == "M106 S255"
    run("set_fan", fan="fan_generic exhaust", speed=0.4)
    assert fake.scripts[-1] == "SET_FAN_SPEED FAN=exhaust SPEED=0.40"
    run("set_light", light="output_pin caselight", value=1)
    assert fake.scripts[-1] == "SET_PIN PIN=caselight VALUE=10"                       # scaled like the config
    run("set_light", light="neopixel strip", value=0)
    assert fake.scripts[-1].startswith("SET_LED LED=strip RED=0.000")
    r = run("calibrate", id="bed_mesh")
    assert fake.scripts[-1] == "BED_MESH_CALIBRATE" and r["responses"] == ["// probe at 10,10 is z=0.012"]
    run("calibrate", id="pid:extruder", target=210)
    assert fake.scripts[-1] == "PID_CALIBRATE HEATER=extruder TARGET=210"
    run("macro", name="PARK")
    assert fake.scripts[-1] == "PARK"
    run("emergency_stop")
    assert fake.estop == 1

    # refused before anything is sent
    n = len(fake.scripts)
    for action, args, msg in [("set_temp", {"heater": "extruder", "target": 300}, "hors limites"),
                              ("set_temp", {"heater": "extruder2", "target": 200}, "inconnu"),
                              ("set_fan", {"fan": "heater_fan hotend_fan", "speed": 1}, "inconnu"),
                              ("set_light", {"light": "output_pin beeper", "value": 1}, "inconnu"),
                              ("jog", {"axis": "x", "distance": 500}, "100 mm"),
                              ("jog", {"axis": "e", "distance": 1}, "inconnu"),
                              ("macro", {"name": "_HELPER"}, "inconnue"),
                              ("calibrate", {"id": "pid:extruder", "target": 400}, "entre 30"),
                              ("calibrate", {"id": "quad_gantry_level"}, "indisponible"),
                              ("set_temp", {"heater": "extruder", "target": "nan"}, "invalide")]:
        with pytest.raises(control.ControlError, match=msg):
            control.execute(a, d, action, args)
    assert len(fake.scripts) == n


def test_moonraker_unhomed_and_printing_states():
    from printos.printers import control
    fake = FakeKlipper(homed="")
    a = _moonraker(fake)
    d = control.describe(a, {"state": "idle", "online": True})
    with pytest.raises(control.ControlError, match="homing"):
        control.execute(a, d, "jog", {"axis": "x", "distance": 1})
    # calibration needing homing homes first
    control.execute(a, d, "calibrate", {"id": "z_tilt"})
    assert fake.scripts[-1] == "G28\nZ_TILT_ADJUST"
    # while printing: no motion, macros or console; temperatures, fans and lights still allowed
    d = control.describe(_moonraker(FakeKlipper()), {"state": "printing", "online": True})
    assert d["busy"]
    for action, args in [("jog", {"axis": "x", "distance": 1}), ("home", {}), ("macro", {"name": "PARK"}),
                         ("gcode", {"script": "G28"}), ("calibrate", {"id": "bed_mesh"})]:
        with pytest.raises(control.ControlError, match="Impression en cours"):
            control.check(d, action, args)
    control.check(d, "set_temp", {"heater": "extruder", "target": 215})
    control.check(d, "set_fan", {"fan": "fan", "speed": 0.8})
    control.check(d, "emergency_stop", {})
    # a minimal Klipper (no LEDs, probe, macros): nothing of that is offered
    d = control.describe(_moonraker(FakeKlipper(objects=["toolhead", "extruder", "configfile", "print_stats"])),
                         {"state": "idle", "online": True})
    assert d["lights"] == [] and d["fans"] == [] and d["macros"] == [] and [c["id"] for c in d["calibrations"]] == ["pid:extruder"]
    # Klipper's own refusal is shown as is
    a = _moonraker(FakeKlipper(homed=""))
    d = control.describe(a, {"state": "idle", "online": True})
    d["homed"] = None
    with pytest.raises(control.ControlError, match="Must home axis first"):
        control.execute(a, d, "jog", {"axis": "x", "distance": 1})


def test_octoprint_controls_from_the_printer_profile():
    from printos.printers import control
    from printos.printers.adapters import OctoPrintAdapter
    sent = []

    def handler(req):
        if req.url.path == "/api/printerprofiles":
            return httpx.Response(200, json={"profiles": {"_default": {"current": True, "heatedBed": True, "heatedChamber": False,
                                                                       "extruder": {"count": 2, "sharedNozzle": False},
                                                                       "axes": {"x": {"speed": 6000}, "y": {"speed": 6000}, "z": {"speed": 200}}}}})
        sent.append((req.url.path, json.loads(req.content)))
        return httpx.Response(204)
    a = OctoPrintAdapter({"connection": {"type": "octoprint", "base_url": "http://o"}}, "KEY")
    a._client = lambda: httpx.Client(base_url="http://o", transport=httpx.MockTransport(handler))  # type: ignore
    d = control.describe(a, {"state": "idle", "online": True, "temperatures": {"tool0": 25, "bed": 24}})
    assert [h["id"] for h in d["heaters"]] == ["tool0", "tool1", "bed"] and d["fans"] == [] and d["lights"] == []
    assert d["calibrations"] == [] and d["console"] == {"responses": False} and d["notes"]
    control.execute(a, d, "jog", {"axis": "z", "distance": 1})
    assert sent[-1] == ("/api/printer/printhead", {"command": "jog", "z": 1.0, "speed": 200})
    control.execute(a, d, "set_temp", {"heater": "tool1", "target": 200})
    assert sent[-1] == ("/api/printer/tool", {"command": "target", "targets": {"tool1": 200.0}})
    control.execute(a, d, "set_temp", {"heater": "bed", "target": 60})
    assert sent[-1] == ("/api/printer/bed", {"command": "target", "target": 60.0})
    control.execute(a, d, "home", {"axes": []})
    assert sent[-1] == ("/api/printer/printhead", {"command": "home", "axes": ["x", "y", "z"]})
    control.execute(a, d, "gcode", {"script": "M106 S128\n\nM107"})
    assert sent[-1] == ("/api/printer/command", {"commands": ["M106 S128", "M107"]})
    with pytest.raises(control.ControlError, match="indisponible"):
        control.check(d, "emergency_stop", {})


def test_bambu_lights_and_fans_only_when_reported():
    from printos.printers import control
    from printos.printers.bambu import BambuAdapter
    a = BambuAdapter({"connection": {"type": "bambu", "host": "10.0.0.9", "serial": "01S00C123456789"}}, "12345678")
    assert not control.describe(a, {"state": "idle", "online": True})["available"]   # nothing received yet
    a.handle({"print": {"gcode_state": "IDLE", "nozzle_temper": 25, "bed_temper": 24, "cooling_fan_speed": "15",
                        "lights_report": [{"node": "chamber_light", "mode": "off"}]}})
    sent = []

    class FakeMqtt:
        def publish(self, topic, payload):
            sent.append(json.loads(payload))
    a._client = FakeMqtt()
    d = control.describe(a, {"state": "idle", "online": True})
    assert [f["id"] for f in d["fans"]] == ["P1"] and d["fans"][0]["speed"] == 1.0   # aux / chamber fans not reported
    assert d["lights"] == [{"id": "chamber_light", "label": "Éclairage du caisson", "kind": "switch", "value": 0.0}]
    control.execute(a, d, "set_light", {"light": "chamber_light", "value": 1})
    assert sent[-1]["system"]["command"] == "ledctrl" and sent[-1]["system"]["led_mode"] == "on"
    control.execute(a, d, "set_temp", {"heater": "heater_bed", "target": 60})
    assert sent[-1]["print"] == {"command": "gcode_line", "param": "M140 S60\n", "sequence_id": sent[-1]["print"]["sequence_id"]}
    with pytest.raises(control.ControlError, match="hors limites"):
        control.check(d, "set_temp", {"heater": "heater_bed", "target": 120})


def test_protocols_without_machine_control():
    from printos.printers import control
    from printos.printers.adapters import BaseAdapter, SdcpAdapter
    from printos.printers.prusalink import PrusaLinkAdapter
    for a in (PrusaLinkAdapter({"connection": {"type": "prusalink", "base_url": "http://p"}}, "x"),
              SdcpAdapter({"connection": {"type": "sdcp", "host": "1.2.3.4"}}, None)):
        d = control.describe(a, {"state": "idle", "online": True})
        assert not d["available"] and d["reason"]
        with pytest.raises(control.ControlError):
            control.check(d, "home", {})
    assert not control.describe(BaseAdapter({}, None), {"state": "offline", "online": False})["available"]


@pytest.mark.skipif(sys.platform == "win32", reason="virtual serial port (pty) is Unix only")
def test_marlin_controls_from_m115_capabilities():
    from printos.printers import control
    from printos.printers.marlin import MarlinAdapter
    from tests.test_drivers import FakeMarlin

    class Board(FakeMarlin):
        def handle(self, cmd):
            if cmd == "M115":
                self.reply(f"FIRMWARE_NAME:{self.firmware} PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 V2 EXTRUDER_COUNT:1")
                for c in ("SDCARD:1", "AUTOLEVEL:1", "EEPROM:1", "TOGGLE_LIGHTS:1", "CASE_LIGHT_BRIGHTNESS:0", "EMERGENCY_PARSER:0"):
                    self.reply("Cap:" + c)
                self.reply("ok")
                return
            super().handle(cmd)
    board = Board()
    board.start()
    a = MarlinAdapter({"connection": {"type": "serial", "port_name": board.port, "baudrate": 115200, "reset_wait": 0.2}}, None)
    a.open()
    try:
        d = control.describe(a, a.status())
        assert [h["id"] for h in d["heaters"]] == ["extruder", "heater_bed"]
        assert d["lights"] == [{"id": "case", "label": "Éclairage du caisson", "kind": "switch", "value": None}]
        assert [c["id"] for c in d["calibrations"]] == ["g29"] and not d["emergency_stop"] and d["fans"] == []
        control.execute(a, d, "jog", {"axis": "y", "distance": -10})
        control.execute(a, d, "set_temp", {"heater": "heater_bed", "target": 60})
        control.execute(a, d, "set_light", {"light": "case", "value": 1})
        control.execute(a, d, "calibrate", {"id": "g29"})
        r = control.execute(a, d, "gcode", {"script": "M105"})
        assert any("T:205.3" in ln for ln in r["responses"])
        sent = board.received
        for cmd in ("G91", "G1 Y-10 F3000", "G90", "M140 S60", "M355 S1", "G28", "G29", "M500"):
            assert cmd in sent, cmd
    finally:
        a.close()
        board.stop.set()


def test_control_api_checks_and_audits(client):
    from printos.modules import registry
    from printos.printers.monitor import _Worker, monitor
    fake = FakeKlipper()
    p = client.post("/api/printers", json={"name": "Voron", "kind": "fdm"}).json()
    a = _moonraker(fake)
    w = _Worker(registry.printers.get(p["id"]), a)
    w.status = {**w.status, "online": True, "state": "idle"}
    monitor._workers[p["id"]] = w
    try:
        d = client.get(f"/api/printers/{p['id']}/controls").json()
        assert d["available"] and len(d["heaters"]) == 3
        r = client.post(f"/api/printers/{p['id']}/control", json={"action": "set_temp", "args": {"heater": "extruder", "target": 210}})
        assert r.status_code == 200 and fake.scripts[-1].endswith("TARGET=210")
        r = client.post(f"/api/printers/{p['id']}/control", json={"action": "set_temp", "args": {"heater": "extruder", "target": 999}})
        assert r.status_code == 409 and "hors limites" in r.json()["detail"]
        r = client.post(f"/api/printers/{p['id']}/control", json={"action": "home", "args": {"axes": []}})
        assert r.status_code == 200 and r.json()["job"]["id"]           # long command: background job
        from printos.core.jobs import jobs
        import time
        for _ in range(50):
            if jobs.get(r.json()["job"]["id"]).public()["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert fake.scripts[-1] == "G28"
        assert client.post(f"/api/printers/{p['id']}/control", json={"action": "reboot"}).status_code == 422
        from printos.core.db import connect
        with connect() as c:
            rows = c.execute("SELECT details FROM audit_log WHERE action='printer.control'").fetchall()
        assert len(rows) == 2 and json.loads(rows[0][0])["args"] == {"heater": "extruder", "target": 210.0}
    finally:
        monitor._workers.pop(p["id"], None)
