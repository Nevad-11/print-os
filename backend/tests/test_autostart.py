"""Automatic launch from the workshop plan: night starts after a plate confirmation, fully automatic
printers, and every check made before a print starts on its own."""
from datetime import datetime

import pytest

MON_18H = datetime(2030, 1, 7, 18, 0).timestamp()      # a Monday, user present 08:00-19:00
TUE_08H = datetime(2030, 1, 8, 8, 0).timestamp()
WEEK = {str(d): [{"start": "08:00", "end": "19:00"}] for d in range(5)}


def _setup(client, hours=10, kind="fdm"):
    # no drip time here: these tests are about when the printer starts by itself
    assert client.put("/api/planner/settings", json={"presence": WEEK, "drip_min": {"resin": 0, "fdm": 0}}).status_code == 200
    p = client.post("/api/printers", json={"name": "Voron", "kind": kind}).json()
    it = client.post("/api/queue", json={"name": "Boîtier", "duration_estimate_s": hours * 3600,
                                         "printer_id": p["id"], "kind": kind}).json()
    return p, it


def _present(ts):
    d = datetime.fromtimestamp(ts)
    return d.weekday() < 5 and 8 <= d.hour + d.minute / 60 <= 19


def test_plate_confirmed_mode_plans_a_night_start(client):
    from printos.modules import planner
    p, it = _setup(client, kind="resin")
    # without automatic launch: the launch needs the user, so the 10 h resin print is launched
    # before 19:00 and the part waits hours in the night (2 h at most is acceptable for resin)
    off = planner.compute(now=MON_18H)["jobs"][0]
    assert _present(off["start"]) and off["auto"] is None and off["wait_s"] > 2 * 3600
    assert client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "confirm"}).status_code == 200
    plan = planner.compute(now=MON_18H)
    j = plan["jobs"][0]
    # plate confirmed before leaving, start in the night, end when the user is back
    assert j["auto"] == "confirm" and not _present(j["start"])
    assert j["end"] == pytest.approx(TUE_08H, abs=60) and j["wait_s"] < 120
    assert j["wait_s"] < off["wait_s"] - 2 * 3600
    arm = next(a for a in plan["actions"] if a["kind"] == "arm")
    assert _present(arm["at"]) and arm["until"] == pytest.approx(datetime(2030, 1, 7, 19, 0).timestamp())
    assert "démarrage automatique" in arm["text"]
    assert next(x for x in plan["printers"] if x["id"] == p["id"])["autostart"] == "confirm"


def test_fully_automatic_mode_needs_no_presence(client):
    from printos.modules import planner
    p, it = _setup(client, hours=2)
    client.post("/api/queue", json={"name": "Second", "duration_estimate_s": 2 * 3600, "printer_id": p["id"]})
    client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "auto"})
    sat = datetime(2030, 1, 12, 10, 0).timestamp()      # Saturday: no presence at all
    plan = planner.compute(now=sat)
    assert [j["auto"] for j in plan["jobs"]] == ["auto", "auto"]
    assert plan["jobs"][0]["start"] == pytest.approx(sat) and plan["jobs"][1]["start"] == pytest.approx(sat + 7200)
    assert [a["kind"] for a in plan["actions"]] == ["auto", "auto"]


@pytest.fixture()
def launchable(client, monkeypatch):
    """A printer that is online, free and accepts upload + start (the real launch is recorded)."""
    from printos.modules import printqueue
    from printos.printers.monitor import monitor
    state = {"state": "idle"}

    class Ops:
        can_start = can_upload = True
        formats = ["gcode"]
    monkeypatch.setattr(monitor, "status", lambda pid: {"online": state["state"] != "offline", "state": state["state"]})
    monkeypatch.setattr(monitor, "file_ops", lambda pid: Ops())
    launched = []

    def launch(i, p, m, actor="user"):
        from printos.modules import registry
        launched.append((i, p, m, actor))
        pr = registry.prints.create({"name": "x", "printer_id": p, "status": "printing", "started_at": 0})
        registry.queue_items.update(i, {"status": "printing", "current_print_id": pr["id"]})
        return {}
    monkeypatch.setattr(printqueue, "launch", launch)
    sent = []
    from printos.core import notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **k: sent.append(a) or 1)
    return {"state": state, "launched": launched, "notified": sent}


def _connected(client, p):
    from printos.modules import registry
    registry.printers.update(p["id"], {"connection": {"type": "moonraker", "base_url": "http://k"}})


def test_program_and_start_with_checks(client, launchable):
    from printos.modules import autostart
    import time
    p, it = _setup(client)
    _connected(client, p)
    now = time.time()
    start = now + 4 * 3600
    body = {"printer_id": p["id"], "item_id": it["id"], "start_at": start, "plate_confirmed": True}
    # mode off: refused
    assert client.post("/api/planner/autostart", json=body).status_code == 409
    client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "confirm"})
    # no sliced file attached: refused with the reason
    r = client.post("/api/planner/autostart", json=body)
    assert r.status_code == 409 and "fichier" in r.json()["detail"]
    client.post(f"/api/queue/{it['id']}/file", files={"file": ("boitier.gcode", b"; estimated printing time = 10h\nG28\n")})
    # plate not confirmed: refused
    assert client.post("/api/planner/autostart", json={**body, "plate_confirmed": False}).status_code == 409
    r = client.post("/api/planner/autostart", json=body)
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["launch"] == "send" and e["mode"] == "confirm"
    with pytest.raises(autostart.AutostartError, match="déjà programmé"):
        autostart.program(p["id"], it["id"], start, plate_confirmed=True, now=now)
    assert client.get("/api/planner/autostart").json()["programmed"][0]["id"] == e["id"]
    # the plan shows it on the printer and does not plan the item again
    from printos.modules import planner
    plan = planner.compute(now=now)
    st = next(x for x in plan["printers"] if x["id"] == p["id"])
    assert st["current"]["programmed_at"] == start and plan["jobs"] == [] and len(plan["programmed"]) == 1
    s = autostart.Starter()
    assert s.tick(now=start - 600)["notified"] == 0
    assert s.tick(now=start - 100)["notified"] == 1 and "2 min" in launchable["notified"][-1][0]
    assert s.tick(now=start - 50)["notified"] == 0          # warned once
    out = s.tick(now=start + 5)
    assert out["started"] == 1 and launchable["launched"] == [(it["id"], p["id"], "send", "autostart")]
    assert autostart.schedule() == []


@pytest.mark.parametrize("case,why", [
    ("late", "30 min"),
    ("printed", "depuis la confirmation"),
    ("busy", "état"),
    ("mode_off", None),
])
def test_start_refused_when_unsafe(client, launchable, case, why):
    from printos.modules import autostart, registry
    p, it = _setup(client)
    _connected(client, p)
    client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "confirm"})
    client.post(f"/api/queue/{it['id']}/file", files={"file": ("boitier.gcode", b"G28\n")})
    start = MON_18H + 3600
    autostart.program(p["id"], it["id"], start, plate_confirmed=True, now=MON_18H)
    at = start + 10
    if case == "late":
        at = start + 31 * 60
    elif case == "printed":       # someone printed after the plate was confirmed
        registry.prints.create({"name": "autre", "printer_id": p["id"], "status": "success", "started_at": MON_18H + 600})
    elif case == "busy":
        launchable["state"]["state"] = "printing"
    elif case == "mode_off":       # turning the mode off cancels what was programmed
        client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "off"})
        assert autostart.schedule() == []
        return
    out = autostart.Starter().tick(now=at)
    assert out.get("started", 0) == 0 and out["dropped"] == 1 and launchable["launched"] == []
    assert why in launchable["notified"][-1][1] and autostart.schedule() == []


def test_fully_automatic_printer_programs_itself(client, launchable, monkeypatch):
    from printos.modules import autostart, planner
    p, it = _setup(client, hours=2)
    _connected(client, p)
    client.post(f"/api/queue/{it['id']}/file", files={"file": ("boitier.gcode", b"G28\n")})
    client.put(f"/api/planner/autostart/printers/{p['id']}", json={"mode": "auto"})
    sat = datetime(2030, 1, 12, 10, 0).timestamp()
    real = planner.compute
    monkeypatch.setattr(planner, "compute", lambda now=None, budget=6000: real(sat, budget))
    s = autostart.Starter()
    out = s.tick(now=sat)
    assert out["programmed"] == 1
    out = s.tick(now=sat + 1)
    assert out["started"] == 1 and launchable["launched"][0][2:] == ("send", "autostart")
    # a busy fully automatic printer waits (no drop) until the 30 min limit
    it2 = client.post("/api/queue", json={"name": "Suite", "duration_estimate_s": 3600, "printer_id": p["id"]}).json()
    client.post(f"/api/queue/{it2['id']}/file", files={"file": ("suite.gcode", b"G28\n")})
    autostart.program(p["id"], it2["id"], sat + 100, now=sat)
    launchable["state"]["state"] = "printing"
    assert s.tick(now=sat + 200).get("waiting") == 1 and len(autostart.schedule()) == 1
