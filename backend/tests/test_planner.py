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
    # last launch possible at 19:00 -> ends 05:00, drips until 06:00 (60 min by default), then waits
    # 2 h until the user is back at 08:00 (vs 6 h 45 at once)
    assert j["idle_s"] > 3 * 3600 and j["wait_s"] == pytest.approx(2 * 3600, abs=60)
    assert j["ready"] == pytest.approx(j["end"] + 3600)
    assert plan["baseline"]["wait_h"] > 6.5


def test_resin_drip_time(client):
    """Resin: the part drips on the printer (drip_min, 60 min by default) before it is removed; the next
    print starts after it, and the reminder says so. Adjustable, 0 = none."""
    from printos.modules import planner
    _settings(client)
    _printer(client, "Saturn", "resin")
    _item(client, "A", 2, kind="resin")
    _item(client, "B", 2, kind="resin")
    plan = planner.compute(now=MON_14H - 4 * 3600)
    a, b = plan["jobs"][0], plan["jobs"][1]
    assert a["ready"] == pytest.approx(a["end"] + 3600)
    assert b["start"] >= a["end"] + 3600            # B waits for A to drip and be removed
    unload = next(x for x in plan["actions"] if x.get("unload_item_id") == a["item_id"] or
                  (x["kind"] == "unload" and x["item_id"] == a["item_id"]))
    assert unload["at"] >= a["end"] + 3600 and "60 min" in unload["text"]
    _settings(client, drip_min={"resin": 0, "fdm": 0})
    plan0 = planner.compute(now=MON_14H - 4 * 3600)
    assert plan0["jobs"][0]["ready"] == plan0["jobs"][0]["end"]
    assert plan0["jobs"][1]["start"] < b["start"]
    assert client.put("/api/planner/settings", json={"drip_min": {"resin": -5}}).status_code == 422


def test_assistant_reads_and_edits_the_schedule_and_queue(client):
    """Assistant tools: the plan shows the schedule; update_planning changes only the days and kinds given;
    queue items can be changed, reordered and removed. All of them ask the user first (sensitive)."""
    from printos.assistant import tools
    _settings(client)
    _printer(client, "Saturn", "resin")
    a = _item(client, "A", 2, kind="resin")
    b = _item(client, "B", 2, kind="resin")
    for name in ("update_queue_item", "reorder_queue", "remove_from_queue", "update_planning", "apply_plan"):
        assert tools.TOOLS[name].sensitive and tools.TOOLS[name].summary
    plan, err = tools.execute("workshop_plan", {})
    assert not err and plan["schedule"]["presence"]["0 (lundi)"] == ["08:00-19:00"]
    assert plan["schedule"]["drip_min"]["resin"] == 60 and plan["plan"][0]["item_id"] in (a["id"], b["id"])
    out, err = tools.execute("update_planning", {"changes": {"presence": {"5": ["09:00-12:00"], "0": []},
                                                              "drip_min": {"resin": 45}}})
    assert not err, out
    assert out["presence"]["5 (samedi)"] == ["09:00-12:00"] and out["presence"]["0 (lundi)"] == []
    assert out["presence"]["1 (mardi)"] == ["08:00-19:00"] and out["drip_min"] == {"resin": 45, "fdm": 0}
    out, err = tools.execute("update_planning", {"changes": {"presence": {"2": ["25:00-26:00"]}}})
    assert err
    out, err = tools.execute("update_queue_item", {"item_id": b["id"], "fields": {"urgent": True, "quantity": 3}})
    assert not err and out["urgent"] and out["quantity"] == 3
    out, err = tools.execute("update_queue_item", {"item_id": b["id"], "fields": {"status": "done"}})
    assert err
    out, err = tools.execute("reorder_queue", {"item_ids": [b["id"]]})
    assert not err and [x["id"] for x in out] == [b["id"], a["id"]]
    out, err = tools.execute("remove_from_queue", {"item_id": a["id"]})
    assert not err and [x["id"] for x in tools.t_list_queue()] == [b["id"]]


def test_prints_placed_by_hand(client, monkeypatch):
    """Dragging a print in the calendar pins it; the rest of the plan is arranged around it."""
    from printos.modules import planner
    monkeypatch.setattr(planner._time, "time", lambda: MON_14H)
    _settings(client)
    a, b = _printer(client, "Neptune A", "fdm"), _printer(client, "Neptune B", "fdm")
    resin = _printer(client, "Saturn", "resin")
    lot = _item(client, "Lot", 2, quantity=2, kind="fdm")
    other = _item(client, "Autre", 3, kind="fdm")
    plan = planner.compute(now=MON_14H)
    assert len(plan["jobs"]) == 3 and plan["pins"] == []
    # one copy of the lot on printer B, Tuesday 9:00
    tue9 = datetime(2030, 1, 8, 9, 0).timestamp()
    r = client.post("/api/planner/pins", json={"item_id": lot["id"], "printer_id": b["id"], "start_at": tue9 + 70})
    assert r.status_code == 200, r.text
    pin = r.json()
    assert pin["start_at"] == tue9   # snapped to 5 minutes
    plan = planner.compute(now=MON_14H)
    assert len(plan["jobs"]) == 3 and len(plan["pins"]) == 1
    pinned = [j for j in plan["jobs"] if j["pin_id"]]
    assert len(pinned) == 1 and pinned[0]["printer_id"] == b["id"] and pinned[0]["start"] == tue9
    assert pinned[0]["pin_warning"] is None and pinned[0]["printers"] == [a["id"], b["id"]]
    # nothing overlaps on a printer (preparation to removal), the other copy is still planned
    for pid in (a["id"], b["id"]):
        js = sorted((j for j in plan["jobs"] if j["printer_id"] == pid), key=lambda j: j["start"])
        for x, y in zip(js, js[1:]):
            assert x["ready"] <= y["prep"], (x, y)
    assert sum(1 for j in plan["jobs"] if j["item_id"] == lot["id"]) == 2
    # the launch reminders follow the pin
    assert any(ac["kind"] == "launch" and ac["printer_id"] == b["id"] and ac["start"] == tue9 for ac in plan["actions"])
    # moving the pin; a time when nobody is there is kept, with a warning
    tue3 = datetime(2030, 1, 8, 3, 0).timestamp()
    client.post("/api/planner/pins", json={"item_id": lot["id"], "printer_id": b["id"], "start_at": tue3, "pin_id": pin["id"]})
    j = next(j for j in planner.compute(now=MON_14H)["jobs"] if j["pin_id"])
    assert j["start"] == tue3 and "pas là" in j["pin_warning"]
    # a time already past is moved to the earliest possible launch, with a warning
    client.post("/api/planner/pins", json={"item_id": lot["id"], "printer_id": b["id"], "start_at": MON_14H - 7200, "pin_id": pin["id"]})
    j = next(j for j in planner.compute(now=MON_14H)["jobs"] if j["pin_id"])
    assert j["start"] == pytest.approx(MON_14H + 10 * 60) and "dépassée" in j["pin_warning"]
    # refused: wrong technology, more pins than copies left, an unknown item
    assert client.post("/api/planner/pins", json={"item_id": other["id"], "printer_id": resin["id"], "start_at": tue9}).status_code == 400
    client.post("/api/planner/pins", json={"item_id": lot["id"], "printer_id": a["id"], "start_at": tue9})
    assert client.post("/api/planner/pins", json={"item_id": lot["id"], "printer_id": a["id"], "start_at": tue9 + 9000}).status_code == 400
    assert client.post("/api/planner/pins", json={"item_id": 999, "printer_id": a["id"], "start_at": tue9}).status_code == 400
    assert len(planner.load_pins()) == 2
    # one copy less to print uses up the earliest pin; the item leaving the queue drops the rest
    assert client.patch(f"/api/queue/{lot['id']}", json={"quantity": 1}).status_code == 200
    planner.compute(now=MON_14H)
    pins = planner.load_pins()
    assert len(pins) == 1 and pins[0]["start_at"] == tue9
    # back to automatic
    assert client.delete(f"/api/planner/pins/{pins[0]['id']}").json()["removed"] == 1
    assert all(j["pin_id"] is None for j in planner.compute(now=MON_14H)["jobs"])
    client.post("/api/planner/pins", json={"item_id": other["id"], "printer_id": a["id"], "start_at": tue9})
    client.delete(f"/api/queue/{other['id']}")
    planner.compute(now=MON_14H)
    assert planner.load_pins() == []
    assert client.delete("/api/planner/pins").json()["removed"] == 0
