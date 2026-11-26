"""Machine control from the workshop: move axes, home, heat, fans, lights, calibrations, macros.

Every connection protocol says what it really offers, read from the machine when it can be read:
  * Moonraker (Klipper): the configured objects (/printer/objects/list) — heaters, fans, LEDs and
    light pins, bed mesh / Z tilt / gantry levelling / screws, probe, macros — the toolhead state
    (homed axes, position, limits) and Klipper's own temperature limits;
  * OctoPrint: the printer profile (number of extruders, heated bed, heated chamber, axis speeds);
  * Marlin over USB: the M115 capability report (case light, auto bed levelling, EEPROM,
    emergency parser) and the temperature report (heated bed present or not);
  * Bambu Lab: the report fields the printer sends (lights, fans) — community protocol;
  * PrusaLink and SDCP (resin) have no machine control in their API: nothing is offered.

A command is checked against that description before it is sent (unknown heater, temperature above
the limit, axis motion while printing…), so the interface never shows a button the machine refuses
by design. Long commands (homing, calibrations, macros) run as background jobs.
Nothing here is a copy of Moonraker / Mainsail code: only their documented HTTP API is used.
"""
from __future__ import annotations

import re
import time
from typing import Any

import httpx

from ..core.i18n import N_, tr
from .adapters import AdapterError, BaseAdapter

JOG_STEPS = [0.1, 1, 10, 50]
LIGHT_RX = re.compile(r"light|led|lamp|lumi|caselight|chamber_?light", re.I)
BUSY_STATES = ("printing", "paused", "busy")
LONG = {"home", "calibrate", "macro", "save_config"}
# limits when the machine does not report its own (OctoPrint, Marlin, Bambu)
DEFAULT_MAX = {"extruder": 300.0, "heater_bed": 130.0, "chamber": 80.0}


class ControlError(AdapterError):
    pass


def unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason}


def _base(protocol: str, status: dict[str, Any]) -> dict[str, Any]:
    return {"available": True, "protocol": protocol, "state": status.get("state"),
            "busy": status.get("state") in BUSY_STATES, "axes": [], "jog_steps": JOG_STEPS, "homed": None,
            "position": None, "limits": None, "home": False, "motors_off": False, "heaters": [], "fans": [],
            "lights": [], "calibrations": [], "macros": [], "console": None, "emergency_stop": False,
            "save_config": False, "notes": []}


def _heater_label(name: str) -> str:
    if name == "extruder":
        return tr("Buse")
    m = re.fullmatch(r"extruder(\d+)", name)
    if m:
        return tr("Buse {0}", int(m.group(1)) + 1)
    if name in ("heater_bed", "bed"):
        return tr("Plateau")
    if name == "chamber":
        return tr("Caisson")
    m = re.fullmatch(r"tool(\d+)", name)
    if m:
        return tr("Buse {0}", int(m.group(1)) + 1)
    return name.split(" ", 1)[-1].replace("_", " ")


# --------------------------------------------------------------------- Moonraker
def _moonraker_controls(a: Any, status: dict[str, Any]) -> dict[str, Any]:
    with a._client() as c:
        r = c.get("/printer/objects/list")
        r.raise_for_status()
        objs: list[str] = (r.json().get("result") or {}).get("objects") or []
        heaters = [o for o in objs if o in ("extruder", "heater_bed") or re.fullmatch(r"extruder\d+", o)
                   or o.startswith("heater_generic ")]
        fans = [o for o in objs if o == "fan" or o.startswith("fan_generic ")]
        leds = [o for o in objs if o.split(" ")[0] in ("led", "neopixel", "dotstar", "pca9533", "pca9632")]
        pins = [o for o in objs if o.startswith("output_pin ") and LIGHT_RX.search(o.split(" ", 1)[1])]
        q = {"toolhead": "homed_axes,position,axis_minimum,axis_maximum", "configfile": "settings,save_config_pending",
             "print_stats": "state"}
        for o in heaters + fans + leds + pins:
            q[o] = ""
        r = c.get("/printer/objects/query", params=q)
        r.raise_for_status()
        st = (r.json().get("result") or {}).get("status") or {}
    cfg = (st.get("configfile") or {}).get("settings") or {}
    d = _base("moonraker", status)
    th = st.get("toolhead")
    if th is not None:
        d["axes"] = ["x", "y", "z"]
        d["homed"] = str(th.get("homed_axes") or "")
        d["position"] = [round(float(v), 3) for v in (th.get("position") or [])[:3]] or None
        lo, hi = th.get("axis_minimum") or [], th.get("axis_maximum") or []
        if len(lo) >= 3 and len(hi) >= 3:
            d["limits"] = {ax: [lo[i], hi[i]] for i, ax in enumerate("xyz")}
        d["home"] = d["motors_off"] = True
    for o in heaters:
        s = st.get(o) or {}
        conf = cfg.get(o.lower()) or {}
        d["heaters"].append({"id": o, "label": _heater_label(o), "current": s.get("temperature"),
                             "target": s.get("target"), "max": float(conf.get("max_temp") or DEFAULT_MAX.get(o, 120)),
                             "pid": conf.get("control") == "pid"})
    for o in fans:
        d["fans"].append({"id": o, "label": tr("Ventilateur de pièce") if o == "fan" else o.split(" ", 1)[1].replace("_", " "),
                          "speed": (st.get(o) or {}).get("speed")})
    for o in leds:
        cd = (st.get(o) or {}).get("color_data") or [[0]]
        d["lights"].append({"id": o, "label": o.split(" ", 1)[1].replace("_", " "), "kind": "pwm",
                            "value": round(max(cd[0]) if cd and cd[0] else 0, 3)})
    for o in pins:
        conf = cfg.get(o.lower()) or {}
        scale = float(conf.get("scale") or 1) or 1
        d["lights"].append({"id": o, "label": o.split(" ", 1)[1].replace("_", " "), "kind": "pwm" if conf.get("pwm") else "switch",
                            "value": round(float((st.get(o) or {}).get("value") or 0) / scale, 3), "scale": scale})
    cal = [("bed_mesh", "bed_mesh", N_("Maillage du plateau"), "BED_MESH_CALIBRATE", True),
           ("z_tilt", "z_tilt", N_("Réglage de l'inclinaison Z"), "Z_TILT_ADJUST", True),
           ("quad_gantry_level", "quad_gantry_level", N_("Mise à niveau du portique"), "QUAD_GANTRY_LEVEL", True),
           ("screws_tilt_adjust", "screws_tilt_adjust", N_("Réglage des vis du plateau (mesure)"), "SCREWS_TILT_CALCULATE", True),
           ("probe_accuracy", "probe", N_("Précision du palpeur"), "PROBE_ACCURACY", True)]
    for cid, obj, label, cmd, home in cal:
        if obj in objs or (obj == "probe" and "bltouch" in objs):
            d["calibrations"].append({"id": cid, "label": tr(label), "command": cmd, "needs_home": home})
    for h in d["heaters"]:
        if h["pid"]:
            d["calibrations"].append({"id": f"pid:{h['id']}", "label": tr("Calibration PID — {0}", h["label"]),
                                      "command": "PID_CALIBRATE", "needs_home": False, "target": True,
                                      "heater": h["id"], "max": h["max"]})
    for o in objs:
        if o.startswith("gcode_macro "):
            name = o.split(" ", 1)[1]
            if name.startswith("_") or name.upper() in ("PAUSE", "RESUME", "CANCEL_PRINT"):
                continue
            desc = (cfg.get(o.lower()) or {}).get("description")
            d["macros"].append({"name": name, "description": desc if desc and desc != "G-Code macro" else None})
    d["console"] = {"responses": True}
    d["emergency_stop"] = True
    d["save_config"] = bool((st.get("configfile") or {}).get("save_config_pending"))
    return d


def _klipper_name(heater: str) -> str:
    return heater.split(" ", 1)[1] if heater.startswith("heater_generic ") else heater


def _moonraker_script(a: Any, script: str, timeout: float) -> list[str]:
    t0 = time.time()
    with a._client() as c:
        c.timeout = httpx.Timeout(10, read=timeout)   # homing, bed mesh: the request ends with the command
        r = c.post("/printer/gcode/script", json={"script": script})
        if r.status_code >= 400:
            try:
                msg = (r.json().get("error") or {}).get("message") or r.text
            except ValueError:
                msg = r.text
            raise ControlError(tr("Klipper a refusé la commande : {0}", str(msg)[:300]))
        out = []
        try:
            g = c.get("/server/gcode_store", params={"count": 40})
            for e in (g.json().get("result") or {}).get("gcode_store") or []:
                if e.get("type") == "response" and float(e.get("time") or 0) >= t0 - 1:
                    out.append(str(e.get("message")))
        except (httpx.HTTPError, ValueError):
            pass
        return out[-20:]


def _moonraker_run(a: Any, action: str, args: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    if action == "emergency_stop":
        with a._client() as c:
            r = c.post("/printer/emergency_stop")
            if r.status_code >= 400:
                raise ControlError(tr("Moonraker a répondu {0}: {1}", r.status_code, r.text[:200]))
        return {"ok": True}
    script, timeout = _klipper_script(action, args, d)
    return {"ok": True, "responses": _moonraker_script(a, script, timeout)}


def _klipper_script(action: str, args: dict[str, Any], d: dict[str, Any]) -> tuple[str, float]:
    if action == "jog":
        ax, dist, f = args["axis"].upper(), args["distance"], args["feedrate"]
        return (f"SAVE_GCODE_STATE NAME=PRINTOS_JOG\nG91\nG1 {ax}{_n(dist)} F{int(f)}\n"
                "RESTORE_GCODE_STATE NAME=PRINTOS_JOG", 60)
    if action == "home":
        return ("G28 " + " ".join(a.upper() for a in args["axes"])).strip(), 300
    if action == "motors_off":
        return "M84", 15
    if action == "set_temp":
        return f"SET_HEATER_TEMPERATURE HEATER={_klipper_name(args['heater'])} TARGET={_n(args['target'])}", 15
    if action == "set_fan":
        if args["fan"] == "fan":
            return f"M106 S{round(args['speed'] * 255)}", 15
        return f"SET_FAN_SPEED FAN={args['fan'].split(' ', 1)[1]} SPEED={args['speed']:.2f}", 15
    if action == "set_light":
        light = args["_light"]
        v = args["value"]
        name = light["id"].split(" ", 1)[1]
        if light["id"].startswith("output_pin "):
            return f"SET_PIN PIN={name} VALUE={_n(v * light.get('scale', 1))}", 15
        return f"SET_LED LED={name} RED={v:.3f} GREEN={v:.3f} BLUE={v:.3f} WHITE={v:.3f}", 15
    if action == "calibrate":
        cal = args["_calibration"]
        if cal["id"].startswith("pid:"):
            return f"PID_CALIBRATE HEATER={_klipper_name(cal['heater'])} TARGET={_n(args['target'])}", 1800
        pre = "G28\n" if cal.get("needs_home") and set(d.get("homed") or "") != {"x", "y", "z"} else ""
        return pre + cal["command"], 1800
    if action == "macro":
        return args["name"], 1800
    if action == "save_config":
        return "SAVE_CONFIG", 60
    if action == "gcode":
        return args["script"], 600
    raise ControlError(tr("Commande non supportée: {0}", action))


def _n(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


# --------------------------------------------------------------------- OctoPrint
def _octoprint_controls(a: Any, status: dict[str, Any]) -> dict[str, Any]:
    with a._client() as c:
        r = c.get("/api/printerprofiles")
        r.raise_for_status()
        prof = next((p for p in (r.json().get("profiles") or {}).values() if p.get("current")), {}) or {}
    d = _base("octoprint", status)
    if status.get("state") == "offline":
        return unavailable(tr("OctoPrint n'est pas connecté à l'imprimante."))
    d["axes"], d["home"], d["motors_off"] = ["x", "y", "z"], True, True
    axes = prof.get("axes") or {}
    d["feedrates"] = {k: (axes.get(k) or {}).get("speed") for k in ("x", "y", "z")}
    ext = prof.get("extruder") or {}
    n = 1 if ext.get("sharedNozzle") else max(1, int(ext.get("count") or 1))
    temps = status.get("temperatures") or {}
    for i in range(n):
        tid = f"tool{i}"
        d["heaters"].append({"id": tid, "label": tr("Buse") if n == 1 else _heater_label(tid), "current": temps.get(tid),
                             "target": temps.get(f"{tid}_target"), "max": DEFAULT_MAX["extruder"]})
    if prof.get("heatedBed", True):
        d["heaters"].append({"id": "bed", "label": tr("Plateau"), "current": temps.get("bed"), "target": temps.get("bed_target"),
                             "max": DEFAULT_MAX["heater_bed"]})
    if prof.get("heatedChamber"):
        d["heaters"].append({"id": "chamber", "label": tr("Caisson"), "current": temps.get("chamber"),
                             "target": temps.get("chamber_target"), "max": DEFAULT_MAX["chamber"]})
    d["console"] = {"responses": False}
    d["notes"].append(tr("OctoPrint ne signale ni les ventilateurs ni l'éclairage : utilisez la console G-code "
                         "(ex. M106 S255) si votre firmware les gère."))
    d["notes"].append(tr("Limites de température par défaut de PRINT OS ({0} °C buse, {1} °C plateau) : OctoPrint "
                         "ne transmet pas celles du firmware.", int(DEFAULT_MAX["extruder"]), int(DEFAULT_MAX["heater_bed"])))
    return d


def _octoprint_run(a: Any, action: str, args: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    def post(path: str, body: dict[str, Any]) -> None:
        with a._client() as c:
            r = c.post(path, json=body)
            if r.status_code >= 400:
                raise ControlError(tr("OctoPrint a répondu {0}: {1}", r.status_code, r.text[:200]))
    if action == "jog":
        post("/api/printer/printhead", {"command": "jog", args["axis"]: args["distance"], "speed": int(args["feedrate"])})
    elif action == "home":
        post("/api/printer/printhead", {"command": "home", "axes": args["axes"] or ["x", "y", "z"]})
    elif action == "set_temp":
        h, t = args["heater"], args["target"]
        if h.startswith("tool"):
            post("/api/printer/tool", {"command": "target", "targets": {h: t}})
        else:
            post(f"/api/printer/{h}", {"command": "target", "target": t})
    elif action == "motors_off":
        post("/api/printer/command", {"commands": ["M84"]})
    elif action == "gcode":
        post("/api/printer/command", {"commands": [ln for ln in args["script"].splitlines() if ln.strip()]})
    else:
        raise ControlError(tr("Commande non supportée: {0}", action))
    return {"ok": True}


# --------------------------------------------------------------------- Marlin (USB)
def _marlin_controls(a: Any, status: dict[str, Any]) -> dict[str, Any]:
    if not getattr(a, "ser", None):
        return unavailable(tr("Imprimante non connectée"))
    caps = (a.info or {}).get("caps") or {}
    d = _base("serial", status)
    d["axes"], d["home"], d["motors_off"] = ["x", "y", "z"], True, True
    temps = status.get("temperatures") or {}
    for h in ("extruder", "heater_bed", "chamber"):
        if h in temps and (h == "extruder" or temps.get(h) is not None):
            if h == "chamber" and not caps.get("CHAMBER_TEMPERATURE"):
                continue
            d["heaters"].append({"id": h, "label": _heater_label(h), "current": temps.get(h), "target": temps.get(f"{h}_target"),
                                 "max": DEFAULT_MAX[h]})
    if caps.get("TOGGLE_LIGHTS") or caps.get("CASE_LIGHT_BRIGHTNESS"):
        d["lights"].append({"id": "case", "label": tr("Éclairage du caisson"),
                            "kind": "pwm" if caps.get("CASE_LIGHT_BRIGHTNESS") else "switch", "value": None})
    if caps.get("AUTOLEVEL"):
        d["calibrations"].append({"id": "g29", "label": tr("Nivellement automatique du plateau (G29)"), "command": "G29",
                                  "needs_home": True, "save": bool(caps.get("EEPROM"))})
    d["console"] = {"responses": True}
    d["emergency_stop"] = bool(caps.get("EMERGENCY_PARSER"))
    d["notes"].append(tr("Le firmware Marlin ne signale pas ses ventilateurs : utilisez la console G-code (ex. M106 S255)."))
    return d


def _marlin_run(a: Any, action: str, args: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    tx = a.tx
    lines: list[str] = []
    if action == "jog":
        for cmd in ("G91", f"G1 {args['axis'].upper()}{_n(args['distance'])} F{int(args['feedrate'])}", "G90"):
            lines += tx(cmd, 30)
    elif action == "home":
        lines += tx(("G28 " + " ".join(x.upper() for x in args["axes"])).strip(), 120)
    elif action == "motors_off":
        lines += tx("M84")
    elif action == "set_temp":
        code = {"extruder": "M104", "heater_bed": "M140", "chamber": "M141"}[args["heater"]]
        lines += tx(f"{code} S{_n(args['target'])}")
    elif action == "set_light":
        v = args["value"]
        lines += tx(f"M355 S1 P{round(v * 255)}" if args["_light"]["kind"] == "pwm" and v > 0 else f"M355 S{1 if v > 0 else 0}")
    elif action == "calibrate":
        lines += tx("G28", 120)
        lines += tx("G29", 600)
        if args["_calibration"].get("save"):
            lines += tx("M500")
    elif action == "emergency_stop":
        lines += tx("M112", 5)
    elif action == "gcode":
        for ln in args["script"].splitlines():
            if ln.strip():
                lines += tx(ln.strip(), 120)
    else:
        raise ControlError(tr("Commande non supportée: {0}", action))
    return {"ok": True, "responses": [ln for ln in lines if ln][-20:]}


# --------------------------------------------------------------------- Bambu Lab
BAMBU_FANS = [("cooling_fan_speed", 1, N_("Ventilateur de pièce")), ("big_fan1_speed", 2, N_("Ventilateur auxiliaire")),
              ("big_fan2_speed", 3, N_("Ventilateur du caisson"))]


def _bambu_controls(a: Any, status: dict[str, Any]) -> dict[str, Any]:
    rep = getattr(a, "report", {}) or {}
    if not rep:
        return unavailable(tr("Aucun état reçu de l'imprimante pour l'instant."))
    d = _base("bambu", status)
    d["axes"], d["home"], d["motors_off"] = ["x", "y", "z"], True, True
    if rep.get("nozzle_temper") is not None:
        d["heaters"].append({"id": "extruder", "label": tr("Buse"), "current": rep.get("nozzle_temper"),
                             "target": rep.get("nozzle_target_temper"), "max": DEFAULT_MAX["extruder"]})
    if rep.get("bed_temper") is not None:
        d["heaters"].append({"id": "heater_bed", "label": tr("Plateau"), "current": rep.get("bed_temper"),
                             "target": rep.get("bed_target_temper"), "max": 110.0})
    for key, idx, label in BAMBU_FANS:
        if rep.get(key) is not None:
            try:
                sp = int(rep[key]) / 15
            except (TypeError, ValueError):
                sp = None
            d["fans"].append({"id": f"P{idx}", "label": tr(label), "speed": sp})
    for lt in rep.get("lights_report") or []:
        node = lt.get("node")
        if node:
            d["lights"].append({"id": node, "label": tr("Éclairage du caisson") if node == "chamber_light" else node.replace("_", " "),
                                "kind": "switch", "value": 1.0 if lt.get("mode") == "on" else 0.0})
    d["notes"].append(tr("Protocole Bambu Lab non officiel : selon le firmware, les commandes G-code demandent le mode "
                         "« LAN uniquement » et le « mode développeur » sur l'imprimante."))
    return d


def _bambu_run(a: Any, action: str, args: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    def gcode(text: str) -> None:
        a._request({"print": {"command": "gcode_line", "param": text + "\n"}})
    if action == "jog":
        gcode(f"G91\nG1 {args['axis'].upper()}{_n(args['distance'])} F{int(args['feedrate'])}\nG90")
    elif action == "home":
        gcode(("G28 " + " ".join(x.upper() for x in args["axes"])).strip())
    elif action == "motors_off":
        gcode("M84")
    elif action == "set_temp":
        gcode(f"{'M104' if args['heater'] == 'extruder' else 'M140'} S{int(args['target'])}")
    elif action == "set_fan":
        gcode(f"M106 {args['fan']} S{round(args['speed'] * 255)}")
    elif action == "set_light":
        a._request({"system": {"command": "ledctrl", "led_node": args["light"], "led_mode": "on" if args["value"] > 0 else "off",
                               "led_on_time": 500, "led_off_time": 500, "loop_times": 0, "interval_time": 0}})
    else:
        raise ControlError(tr("Commande non supportée: {0}", action))
    return {"ok": True}


# --------------------------------------------------------------------- dispatch + checks
PROTOCOLS = {"moonraker": (_moonraker_controls, _moonraker_run), "octoprint": (_octoprint_controls, _octoprint_run),
             "serial": (_marlin_controls, _marlin_run), "bambu": (_bambu_controls, _bambu_run)}
NO_CONTROL = {"prusalink": N_("L'API PrusaLink ne permet que de gérer les impressions (pause, reprise, arrêt) : pas de "
                              "déplacement, de chauffe ni d'éclairage à distance."),
              "sdcp": N_("Le protocole SDCP des imprimantes résine ne propose pas de commande machine (déplacement, "
                         "éclairage) : seules les commandes d'impression sont disponibles."),
              "none": N_("Aucune connexion configurée.")}


def describe(adapter: BaseAdapter, status: dict[str, Any]) -> dict[str, Any]:
    if status.get("state") == "offline" or not status.get("online", True):
        return unavailable(tr("Imprimante hors ligne"))
    fns = PROTOCOLS.get(adapter.protocol)
    if not fns:
        return unavailable(tr(NO_CONTROL.get(adapter.protocol, N_("Ce type de connexion ne propose pas de commande machine."))))
    try:
        d = fns[0](adapter, status)
    except (httpx.HTTPError, OSError, ValueError) as e:
        return unavailable(tr("Injoignable : {0}", e))
    d.setdefault("busy", status.get("state") in BUSY_STATES)
    return d


def _num(v: Any, name: str) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ControlError(tr("Valeur invalide pour {0}", name)) from None
    if f != f or f in (float("inf"), float("-inf")):
        raise ControlError(tr("Valeur invalide pour {0}", name))
    return f


def check(d: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
    """Validates a command against what the machine announced. Returns the cleaned arguments."""
    if not d.get("available"):
        raise ControlError(d.get("reason") or tr("Commande machine indisponible"))
    busy = d.get("busy")
    motion = {"jog", "home", "motors_off", "calibrate", "macro", "save_config", "gcode"}
    if busy and action in motion:
        raise ControlError(tr("Impression en cours : déplacements, calibrations, macros et console sont bloqués. "
                              "Mettez en pause ou arrêtez l'impression d'abord."))
    out: dict[str, Any] = {}
    if action == "jog":
        ax = str(args.get("axis", "")).lower()
        if ax not in d["axes"]:
            raise ControlError(tr("Axe inconnu : {0}", ax))
        dist = _num(args.get("distance"), "distance")
        if not 0 < abs(dist) <= 100:
            raise ControlError(tr("Déplacement limité à 100 mm par commande"))
        if d.get("homed") is not None and ax not in d["homed"]:
            raise ControlError(tr("Axe {0} non référencé : faites d'abord le homing", ax.upper()))
        default = 600 if ax == "z" else 3000
        f = (d.get("feedrates") or {}).get(ax) or default
        out = {"axis": ax, "distance": dist, "feedrate": min(float(f), 12000.0)}
    elif action == "home":
        axes = [str(x).lower() for x in (args.get("axes") or [])]
        if not d.get("home") or any(x not in d["axes"] for x in axes):
            raise ControlError(tr("Homing indisponible pour ces axes"))
        out = {"axes": axes}
    elif action == "motors_off":
        if not d.get("motors_off"):
            raise ControlError(tr("Commande indisponible sur cette machine"))
    elif action == "set_temp":
        h = next((x for x in d["heaters"] if x["id"] == args.get("heater")), None)
        if not h:
            raise ControlError(tr("Élément chauffant inconnu : {0}", args.get("heater")))
        t = _num(args.get("target"), "target")
        if not 0 <= t <= h["max"]:
            raise ControlError(tr("Température hors limites pour {0} : 0 à {1} °C", h["label"], int(h["max"])))
        out = {"heater": h["id"], "target": round(t, 1)}
    elif action == "set_fan":
        f = next((x for x in d["fans"] if x["id"] == args.get("fan")), None)
        if not f:
            raise ControlError(tr("Ventilateur inconnu : {0}", args.get("fan")))
        s = _num(args.get("speed"), "speed")
        if not 0 <= s <= 1:
            raise ControlError(tr("Vitesse entre 0 et 100 %"))
        out = {"fan": f["id"], "speed": s}
    elif action == "set_light":
        lt = next((x for x in d["lights"] if x["id"] == args.get("light")), None)
        if not lt:
            raise ControlError(tr("Éclairage inconnu : {0}", args.get("light")))
        v = _num(args.get("value"), "value")
        if not 0 <= v <= 1:
            raise ControlError(tr("Intensité entre 0 et 100 %"))
        out = {"light": lt["id"], "value": (1.0 if v > 0 else 0.0) if lt["kind"] == "switch" else v, "_light": lt}
    elif action == "calibrate":
        cal = next((x for x in d["calibrations"] if x["id"] == args.get("id")), None)
        if not cal:
            raise ControlError(tr("Calibration indisponible sur cette machine"))
        out = {"_calibration": cal}
        if cal.get("target"):
            t = _num(args.get("target"), "target")
            if not 30 <= t <= cal["max"]:
                raise ControlError(tr("Température de calibration entre 30 et {0} °C", int(cal["max"])))
            out["target"] = t
    elif action == "macro":
        name = str(args.get("name") or "")
        if name not in [m["name"] for m in d["macros"]]:
            raise ControlError(tr("Macro inconnue : {0}", name))
        out = {"name": name}
    elif action == "save_config":
        if not d.get("save_config"):
            raise ControlError(tr("Aucune modification de configuration à enregistrer"))
    elif action == "emergency_stop":
        if not d.get("emergency_stop"):
            raise ControlError(tr("Arrêt d'urgence indisponible sur cette machine"))
    elif action == "gcode":
        if not d.get("console"):
            raise ControlError(tr("Console G-code indisponible sur cette machine"))
        script = str(args.get("script") or "").strip()
        if not script or len(script) > 2000 or len(script.splitlines()) > 50:
            raise ControlError(tr("Console : 1 à 50 lignes de G-code"))
        out = {"script": script}
    else:
        raise ControlError(tr("Commande non supportée: {0}", action))
    return out


def execute(adapter: BaseAdapter, d: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
    clean = check(d, action, args)
    fns = PROTOCOLS[adapter.protocol]
    try:
        return fns[1](adapter, action, clean, d)
    except AdapterError:
        raise
    except (httpx.HTTPError, OSError) as e:
        raise ControlError(tr("Injoignable : {0}", e)) from e


def public_args(args: dict[str, Any]) -> dict[str, Any]:
    """Arguments as recorded in the audit log (internal lookups removed)."""
    return {k: v for k, v in args.items() if not k.startswith("_")}
