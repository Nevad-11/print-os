"""Workshop planner: presence windows, durations (slicer, G-code, history, learned factor), plan vs queue order."""
from datetime import date, datetime

import pytest

MON_14H = datetime(2030, 1, 7, 14, 0).timestamp()      # a Monday
WEEK = {str(d): [{"start": "08:00", "end": "19:00"}] for d in range(5)}


def _settings(client, **kw):
    body = {"presence": WEEK, **kw}
    r = client.put("/api/planner/settings", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _printer(client, name, kind, **kw):
    return client.post("/api/printers", json={"name": name, "kind": kind, **kw}).json()


def _item(client, name, hours, **kw):
    r = client.post("/api/queue", json={"name": name, "duration_estimate_s": hours * 3600, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _present(ts):
    d = datetime.fromtimestamp(ts)
    return d.weekday() < 5 and 8 * 60 <= d.hour * 60 + d.minute <= 19 * 60


def test_intervals_overnight_and_absences():
    from printos.modules.planner import Presence, PlannerSettings, presence_intervals
    s = PlannerSettings(presence={"0": [{"start": "22:00", "end": "02:00"}], "1": [{"start": "08:00", "end": "12:00"}]},
                        absences=[{"start": date(2030, 1, 15), "end": date(2030, 1, 15)}])
    iv = presence_intervals(s, MON_14H, 9)
    spans = [(datetime.fromtimestamp(a), datetime.fromtimestamp(b)) for a, b in iv]
    assert spans[0] == (datetime(2030, 1, 7, 22), datetime(2030, 1, 8, 2))
    assert spans[1] == (datetime(2030, 1, 8, 8), datetime(2030, 1, 8, 12))
    # Tuesday 15th is an absence: no window that day
    assert not any(a.date() == date(2030, 1, 15) for a, _ in spans)
    p = Presence(iv)
    assert not p.present(MON_14H) and p.next_present(MON_14H) == iv[0][0]
    # 15 min of preparation inside the window
    assert p.launch_at(MON_14H, 900) == iv[0][0] + 900
    assert p.latest_launch(datetime(2030, 1, 8, 5).timestamp(), 900, MON_14H) == iv[0][1]


def test_gcode_estimates(client):
    from printos.modules.planner import gcode_estimate_text as g
    assert g("; estimated printing time (normal mode) = 1d 2h 3m 4s\n") == 93784
    assert g(";FLAVOR:Marlin\n;TIME:5400\n;TIME_ELAPSED:10\n") == 5400
    assert g("; total estimated time: 2h 30m\n") == 9000
    assert g(";   Build time: 3 hours 5 minutes\n") == 11100
    assert g("G28\nG1 X0\n") is None
    p = _printer(client, "Neptune", "fdm")
    it = client.post("/api/queue", json={"name": "Clip", "printer_id": p["id"]}).json()
    code = b"G28\n" * 10 + b"; estimated printing time (normal mode) = 1h 2m 3s\n"
    r = client.post(f"/api/queue/{it['id']}/file", files={"file": ("clip.gcode", code, "text/plain")})
    assert r.status_code == 200, r.text
    it = r.json()
    assert it["duration_estimate_s"] == 3723 and it["duration_source"] == "gcode"
    # a value typed by the user wins and is not overwritten by a new file
    it = client.patch(f"/api/queue/{it['id']}", json={"duration_estimate_s": 4000}).json()
    assert it["duration_source"] == "user"
    it = client.post(f"/api/queue/{it['id']}/file", files={"file": ("clip.gcode", code, "text/plain")}).json()
    assert it["duration_estimate_s"] == 4000


def test_not_configured_and_validation(client):
    assert client.get("/api/planner/plan").json()["configured"] is False
    r = client.put("/api/planner/settings", json={"presence": {"0": [{"start": "25:00", "end": "26:00"}]}})
    assert r.status_code == 422
    r = client.put("/api/planner/settings", json={"presence": {"9": []}})
    assert r.status_code == 422


def test_plan_beats_queue_order_and_respects_presence(client):
    from printos.modules import planner
    _settings(client)
    p = _printer(client, "Neptune 4", "fdm")
    for name, h in (("A", 1), ("B", 13), ("C", 2)):
        _item(client, name, h, printer_id=p["id"])
    plan = planner.compute(now=MON_14H)
    base, opt = plan["baseline"], plan["metrics"]
    # queue order: B launched mid-afternoon ends in the night
    assert base["ends_while_away"] == 1 and base["wait_h"] > 3
    assert opt["wait_h"] < base["wait_h"] / 2 and opt["planned"] == 3
    for j in plan["jobs"]:
        assert _present(j["prep"]) and _present(j["start"]), j
    b = next(j for j in plan["jobs"] if j["name"] == "B")
    assert b["wait_s"] <= 2 * 3600
    kinds = [a["kind"] for a in plan["actions"]]
    assert kinds.count("launch") == 3 and "unload" in kinds
    # deterministic
    assert [(j["name"], j["start"]) for j in planner.compute(now=MON_14H)["jobs"]] == \
           [(j["name"], j["start"]) for j in plan["jobs"]]


def test_two_printers_urgent_due_and_unplanned(client):
    from printos.modules import planner
    _settings(client, handling_min={"resin": 20, "fdm": 10})
    r1, r2 = _printer(client, "Saturn A", "resin"), _printer(client, "Saturn B", "resin")
    _item(client, "Lot", 3, kind="resin", quantity=2)
    late = _item(client, "Commande", 2, kind="resin", urgent=True, due_at=MON_14H + 3 * 3600)
    client.post("/api/queue", json={"name": "Sans durée", "kind": "resin"})
    plan = planner.compute(now=MON_14H)
    used = {j["printer_id"] for j in plan["jobs"]}
    assert used == {r1["id"], r2["id"]}
    cmd = next(j for j in plan["jobs"] if j["item_id"] == late["id"])
    assert cmd["start"] == min(j["start"] for j in plan["jobs"]) and cmd["late_s"] == 0
    assert cmd["start"] == pytest.approx(MON_14H + 20 * 60)
    assert any(u["name"] == "Sans durée" and "Durée inconnue" in u["reason"] for u in plan["unplanned"])


def test_history_and_learned_factor(client):
    from printos.modules import planner, services
    _settings(client)
    p = _printer(client, "Neptune 4", "fdm")
    t0 = MON_14H - 10 * 86400
    for k in range(3):     # real prints took 20 % longer than estimated
        services.create_print({"name": f"Old {k}", "printer_id": p["id"], "status": "success",
                               "started_at": t0 + k * 86400, "ended_at": t0 + k * 86400 + 3600,
                               "duration_s": 3600, "params": {"duration_estimate_s": 3000}})
    services.create_print({"name": "Support", "printer_id": p["id"], "status": "success",
                           "started_at": t0, "ended_at": t0 + 5400, "duration_s": 5400})
    _item(client, "Pièce", 1, printer_id=p["id"])
    client.post("/api/queue", json={"name": "Support", "printer_id": p["id"]})       # no estimate: history
    plan = planner.compute(now=MON_14H)
    assert plan["factors"][str(p["id"])] == {"factor": 1.2, "samples": 3}
    piece = next(j for j in plan["jobs"] if j["name"] == "Pièce")
    sup = next(j for j in plan["jobs"] if j["name"] == "Support")
    assert piece["duration_s"] == pytest.approx(4320) and piece["source"] == "user"
    assert sup["duration_s"] == pytest.approx(5400) and sup["source"] == "history"


def test_busy_printer_apply_and_reminders(client, monkeypatch):
    from printos.core import notify as notify_mod
    from printos.modules import planner, registry
    _settings(client)
    p1, p2 = _printer(client, "FDM 1", "fdm"), _printer(client, "FDM 2", "fdm")
    running = _item(client, "En cours", 4, printer_id=p1["id"])
    r = client.post(f"/api/queue/{running['id']}/launch", json={"printer_id": p1["id"], "mode": "manual"})
    assert r.status_code == 200, r.text
    registry.prints.update(r.json()["print_id"], {"started_at": MON_14H - 3600})
    a = _item(client, "Long", 5, kind="fdm")
    b = _item(client, "Court", 1, kind="fdm")
    plan = planner.compute(now=MON_14H)
    st = next(x for x in plan["printers"] if x["id"] == p1["id"])
    assert st["current"]["name"] == "En cours" and st["free_at"] == pytest.approx(MON_14H + 3 * 3600)
    out = client.post("/api/planner/apply", json={"assign_printers": True}).json()
    assert out["ordered"] == 2
    items = {i["id"]: i for i in client.get("/api/queue").json()}
    assert items[a["id"]]["printer_id"] and items[b["id"]]["printer_id"]
    # reminder once when the launch window opens and the printer is free
    sent = []
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **k: sent.append(a) or 1)
    planner.reminders._last = 0
    plan = planner.compute(now=MON_14H)
    first = min((x for x in plan["actions"] if x["kind"] == "launch"), key=lambda x: x["at"])
    at = first["at"] + 30
    assert planner.reminders.tick(now=at) >= 1 and "Plan" in sent[0][0]
    planner.reminders._last = 0
    assert planner.reminders.tick(now=at + 60) == 0
    assert registry.queue_items.get(running["id"])["status"] == "printing"


def test_energy_offpeak(client):
    from printos.modules import planner
    _settings(client, offpeak=[{"start": "22:00", "end": "06:00"}], price_peak_kwh=0.30, price_offpeak_kwh=0.10,
              eco="strong", presence={str(d): [{"start": "08:00", "end": "23:00"}] for d in range(7)})
    _printer(client, "Gros FDM", "fdm", power_w=1000)
    _item(client, "Longue", 8, kind="fdm")
    plan = planner.compute(now=MON_14H)
    j = plan["jobs"][0]
    assert j["energy_cost"] is not None and 0 <= j["offpeak_share"] <= 1
    # launched at 22:00 (off-peak start) rather than right away
    assert datetime.fromtimestamp(j["start"]).hour == 22 and j["offpeak_share"] == 1
    assert plan["metrics"]["energy_cost"] < 8 * 0.30
    _settings(client, eco="off", presence={str(d): [{"start": "08:00", "end": "23:00"}] for d in range(7)})
    assert planner.compute(now=MON_14H)["jobs"][0]["start"] == pytest.approx(MON_14H + 600)


def test_assistant_tool(client):
    from printos.assistant import tools
    _settings(client)
    p = _printer(client, "Neptune 4", "fdm")
    _item(client, "Pièce", 2, printer_id=p["id"])
    res, err = tools.execute("workshop_plan", {})
    assert not err and res["configured"] and res["plan"][0]["printer"] == "Neptune 4"
    assert not tools.TOOLS["workshop_plan"].sensitive


def test_resin_part_not_left_overnight(client):
    """Resin: a finished part waiting all night costs more than idling the printer: launch is delayed."""
    from printos.modules import planner
    _settings(client)
    _printer(client, "Saturn", "resin")
    _item(client, "Figurine", 10, kind="resin")
    plan = planner.compute(now=MON_14H)
    j = plan["jobs"][0]
    # last launch possible at 19:00 -> ends 05:00, 3 h before the user is back (vs 7 h 45 at once)
    assert j["idle_s"] > 3 * 3600 and j["wait_s"] == pytest.approx(3 * 3600, abs=60)
    assert plan["baseline"]["wait_h"] > 7
