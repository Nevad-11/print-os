# Printer drivers

PRINT OS talks to every printer through a **driver**. All drivers return the same status format and accept the same commands, so the interface (live state, machine control page, queue, plan, camera watch, maintenance counters) works the same for every brand.

## Built-in drivers

| Driver | Machines | How far it is checked |
|---|---|---|
| `sdcp` — SDCP v3 | Elegoo Saturn 3 / 4 Ultra, Mars 4 / 5 Ultra, Centauri Carbon and other recent ChituSystems boards | Monitoring and camera **used on a real Saturn 4 Ultra 12K**; file upload against a simulator |
| `moonraker` — Klipper | Elegoo Neptune 4, Creality K1 / Ender 3 V3 (open or rooted firmware), Sovol, Qidi, Voron, any Klipper machine | Monitoring **used with a real Neptune 4**; file upload against a simulator |
| `octoprint` | Any FDM printer behind OctoPrint | Official API, simulator |
| `prusalink` | Prusa MK4 / MK4S / MK3.9, XL, MINI, Core One, MK3 with PrusaLink | Official API (REST v1), simulator |
| `bambu` — Bambu Lab LAN | X1 / X1C / X1E, P1P / P1S, A1 / A1 mini | **Community documentation** (protocol not published by Bambu Lab), simulator. Monitoring, pause / resume / stop; no file upload, no camera |
| `serial` — USB / serial Marlin | Creality Ender / CR, Anycubic Kobra / Vyper / i3 Mega, Prusa MK3 over USB, Artillery, Sovol, Elegoo Neptune 1–3 | Marlin G-code reference, simulated board on a virtual serial port. Starts files already on the SD card |

A "simulator" is a fake printer written from the protocol documentation and used by the automated tests (`backend/tests/test_drivers.py`). It shows the driver follows the documentation; it does not prove a given firmware behaves exactly the same.

## Discovery

`GET /api/printers/discover?scan=false|true`

- Elegoo / Chitu answer an SDCP UDP broadcast on port 3000.
- Bambu Lab printers broadcast SSDP messages on UDP port 2021.
- USB / serial ports are listed from the operating system.
- With `scan=true`, every address of the computer's /24 network is probed on the usual ports of Moonraker (7125, 80), PrusaLink (80) and OctoPrint (80, 5000). It only reads public "version" endpoints and stops at short timeouts.

## Common status format

Every adapter publishes dictionaries like this (missing values are `null`):

```python
{
  "online": True,
  "state": "printing",            # idle | printing | paused | finished | error | offline | busy | unknown
  "state_label": "Printing",      # the machine's own wording, translated when possible
  "progress": 0.42,               # 0..1
  "layer_current": 120, "layer_total": 300,
  "elapsed_s": 3600, "remaining_s": 4380,
  "filename": "benchy.gcode", "task_id": "…",   # task_id identifies one job (a new id = a new print)
  "temperatures": {"extruder": 214.8, "extruder_target": 215, "heater_bed": 60, "heater_bed_target": 60},
  "error": None,
  "camera": None,                 # or {"type": "mjpeg" | "rtsp", "url": …}
  "detected": {                   # what the machine reports about itself (stored, firmware changes logged)
    "firmware": "6.2.0", "protocol_version": "2.0.0", "model": "Prusa MK4",
    "features": ["PRINT_CONTROL", "FILE_TRANSFER", "TEMPERATURES"],
  },
}
```

Commands: `pause`, `resume`, `stop`, `camera_on`, `camera_off`. `supported_commands(status)` returns only those the machine accepts **now**; the interface shows nothing else.

File operations (optional): `list`, `upload`, `start`, `delete`, with `formats` (accepted file extensions).

## Machine control (workshop)

**Printers › a printer › Machine control**, or **Printers › Machine control** on a printer card.

`GET /api/printers/{id}/controls` describes what the machine really offers, read from the machine itself; `POST /api/printers/{id}/control` `{action, args}` checks the command against that description before sending it (`backend/printos/printers/control.py`). A control the machine does not report is not shown.

| | Moonraker (Klipper) | OctoPrint | USB Marlin | Bambu Lab | PrusaLink, SDCP (resin) |
|---|---|---|---|---|---|
| Read from | configured objects, toolhead, `configfile` | printer profile | M115 capabilities, M105 | report fields | — |
| Move X / Y / Z (0.1 / 1 / 10 / 50 mm), home, motors off | ✓ (moves refused on an axis not homed) | ✓ | ✓ | ✓ (`gcode_line`) | — |
| Heaters | every `extruder*`, `heater_bed`, `heater_generic`, with Klipper's own `max_temp` | each tool, bed, chamber from the profile (limits 300 / 130 / 80 °C) | nozzle, bed if reported, chamber if `CHAMBER_TEMPERATURE` | nozzle, bed | — |
| Fans | part fan, `fan_generic` (automatic hotend / controller fans are not offered) | — (console) | — (console) | those present in the report | — |
| Lights | `led`, `neopixel`, `dotstar`, `pca9533/9632`; `output_pin` whose name says light / LED / lamp (scaled like the config) | — | case light (`TOGGLE_LIGHTS`, `CASE_LIGHT_BRIGHTNESS`) | lights in `lights_report` | — |
| Calibrations | bed mesh, Z tilt, gantry levelling, bed screws, probe accuracy, PID per heater (homing first when needed); SAVE_CONFIG when results are pending | — | G29 (+ M500 with `EEPROM`) | — | — |
| Macros | every `gcode_macro` except `_…`, PAUSE, RESUME, CANCEL_PRINT, with its description | — | — | — | — |
| G-code console | ✓ with replies | send only | ✓ with replies | — | — |
| Emergency stop | ✓ | — | with `EMERGENCY_PARSER` | — | — |

While a print runs (or is paused), moves, homing, calibrations, macros and the console are refused. Temperatures, fans, lights and the emergency stop stay available. Temperatures are checked against the limit of each heater. Long commands (homing, calibrations, macros) run as background jobs. Every command is written to the audit log.

Checked against simulators written from each documentation (`backend/tests/test_control.py`); not yet on a real machine.

## Writing a driver for another brand (plugin)

1. Create a Python file in the `plugins` folder of the PRINT OS data folder (Settings › Printer drivers shows the exact path).
2. Define an adapter and a `DRIVER`:

```python
# plugins/acme.py
import time
import httpx
from printos.printers.adapters import AdapterError, BaseAdapter
from printos.printers.drivers import ConnField, Driver


class AcmeAdapter(BaseAdapter):
    protocol = "acme"
    poll_interval = 5.0          # seconds between two poll() calls

    def poll(self):
        host = self.conn.get("host") or ""
        r = httpx.get(f"http://{host}/status", headers={"Token": self.secret or ""}, timeout=5)
        r.raise_for_status()
        s = r.json()
        return {
            "online": True,
            "state": {"PRINTING": "printing", "PAUSED": "paused"}.get(s["state"], "idle"),
            "state_label": s["state"], "progress": s.get("percent", 0) / 100,
            "filename": s.get("file"), "task_id": s.get("job_id"),
            "temperatures": {"extruder": s.get("nozzle")},
            "detected": {"firmware": s.get("fw"), "features": ["PRINT_CONTROL"]},
            "updated_at": time.time(),
        }

    def supported_commands(self, status):
        return {"printing": ["pause", "stop"], "paused": ["resume", "stop"]}.get(status.get("state"), [])

    def command(self, name, args=None):
        host = self.conn.get("host") or ""
        r = httpx.post(f"http://{host}/{name}", headers={"Token": self.secret or ""}, timeout=5)
        if r.status_code >= 400:
            raise AdapterError(f"Acme answered {r.status_code}")
        return {"ok": True}


DRIVER = Driver(
    "acme", "Acme printers", AcmeAdapter,
    fields=[ConnField("host", "IP address", required=True, placeholder="192.168.1.90"),
            ConnField("token", "Token", "password", secret=True)],
    vendors=["Acme"], kinds=("fdm",), machines="Acme One, Acme Two",
)
```

3. Restart PRINT OS. The driver appears in the printer form and in Settings › Printer drivers, marked **"External driver (not checked by PRINT OS)"**. A plugin that fails to load is listed with its error and never stops the application.

Notes:
- A field with `secret=True` is stored in the system credential store, never in the database; the adapter receives it as `self.secret`.
- Long-lived connections (WebSocket, MQTT, serial) override `run(stop, publish)` instead of `poll()`; see `bambu.py` and `marlin.py`.
- Implement `_detect()` to return the firmware / protocol version once per connection, and `job_result(task)` if the printer can say whether the last job succeeded or was cancelled.
- A plugin runs with the same rights as PRINT OS: only install files whose origin you know.

[← Back to the README](../README.md)
