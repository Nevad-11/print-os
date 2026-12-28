"""Machines handled from the cloud, on the Bridge's side: what must be allowed here, what is refused whoever asks, what
is switched off again, and the files a printer keeps. The machine is a simulated Klipper; the cloud is played by the test."""
import json
import time
import uuid
from types import SimpleNamespace

import pytest

from tests.cloud.fake_moonraker import FakeMoonraker


def eventually(check, seconds=10.0, what=""):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if r := check():
            return r
        time.sleep(0.02)
    raise AssertionError(f"did not happen in time: {what}")


@pytest.fixture()
def shop(client, data_dir, monkeypatch):
    from printos.bridge import protocol as p
    from printos.bridge.link import BridgeLink
    from printos.bridge.store import BridgeStore
    from printos.printers.adapters import MoonrakerAdapter
    from printos.printers.monitor import monitor
    monkeypatch.setattr(monitor, "enabled", True)
    monkeypatch.setattr(MoonrakerAdapter, "poll_interval", 0.05)
    machine = FakeMoonraker(seconds=3600)
    machine.files = {"boite.gcode": b"G28\n", "séries/vis.gcode": b"G28\nG1\n"}
    store = BridgeStore()
    store.associate({"cloud": "http://127.0.0.1:9", "device_id": str(uuid.uuid4())})
    for what in ("manual_control", "printer_files", "remote_prints"):
        store.allow(what, True)
    link = BridgeLink(store)                       # not started: the test plays the cloud
    printer = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm", "connection": {"type": "moonraker", "base_url": machine.url}}).json()
    state = lambda: monitor.status(printer["id"])["state"]  # noqa: E731
    eventually(lambda: state() == "idle", what="connected")
    s = SimpleNamespace(client=client, store=store, link=link, machine=machine, printer=printer, state=state, machines=link.runner.machines, ref=p.ref(printer))

    def command(name, expect="ok", /, printer=s.ref, id=None, **args):
        r = link.runner.run(p.Command(id=id or str(uuid.uuid4()), name=name, by="Ada", expires_in=40, args={"printer": printer, **args}), time.monotonic())
        assert r.status == expect, r
        p.Result.model_validate_json(p.dump(r))                 # the cloud can read it
        return r

    def ended(ref):
        eventually(lambda: command("machine.task", task=ref).task.status != "running", what="task over")
        return command("machine.task", task=ref).task
    s.command, s.ended = command, ended
    s.audit = lambda: [e for e in client.get("/api/audit").json() if e["action"].startswith("bridge.")]
    yield s
    link.stop()
    monitor.stop_all()
    machine.close()


def test_what_the_machine_offers(shop):
    d = shop.command("machine.describe").machine
    assert d.available and d.axes == ["x", "y", "z"] and d.homed == "" and not d.busy
    assert {h.id: h.max for h in d.heaters} == {"extruder": 300, "heater_bed": 110}
    assert {m.name: m.description for m in d.macros} == {"PARK": "Range la tête", "PREHEAT": "Chauffe pour le PETG"}
    said = d.model_dump_json()
    assert "console" not in said and shop.machine.url.split("//")[1] not in said
    assert shop.audit() == []                                  # looking changes nothing, and is asked every few seconds


def test_commands(shop):
    assert shop.command("machine.control", "error", action="jog", axis="x", distance=10).message           # not homed: refused by the engine
    assert shop.machine.scripts == []
    ref = shop.command("machine.control", action="home", axes=[]).started
    assert shop.ended(ref).status == "done" and shop.machine.homed == "xyz"
    assert shop.command("machine.control", action="jog", axis="x", distance=10).started is None
    assert "G1 X10" in shop.machine.scripts[-1]
    t = shop.ended(shop.command("machine.control", action="macro", name="PARK").started)
    assert t.status == "done" and t.responses == ["// probe at 10,10 is z=0.012"] and shop.machine.scripts[-1] == "PARK"
    n = len(shop.machine.scripts)
    for wrong in ({"action": "macro", "name": "FIRMWARE_RESTART"}, {"action": "macro", "name": "PARK\nM112"}, {"action": "set_temp", "heater": "extruder", "target": 301},
                  {"action": "set_temp", "heater": "chamber", "target": 40}, {"action": "gcode", "script": "M112"}, {"action": "jog", "axis": "x", "distance": 101},
                        {"action": "jog", "axis": "x; M112", "distance": 1}, {"action": "macro", "name": "PARK", "script": "M112"}, {"action": "calibrate", "id": "z_tilt"}):
        shop.command("machine.control", "error", **wrong)
    assert len(shop.machine.scripts) == n
    shop.command("machine.control", "error", printer="999-1700000000000", action="home")
    shop.command("machine.control", action="emergency_stop")
    assert shop.machine.orders == ["emergency stop"]
    log = [(e["actor"], e["details"]["args"]["action"], e["details"]["status"]) for e in shop.audit()]
    assert ("cloud:Ada", "home", "ok") in log and ("cloud:Ada", "macro", "error") in log and ("cloud:Ada", "emergency_stop", "ok") in log


def test_one_long_command_at_a_time(shop):
    shop.machine.slow = 0.4
    first = shop.command("machine.control", action="macro", name="PARK")
    assert "déjà en cours" in shop.command("machine.control", "refused", action="home").message
    assert shop.command("machine.task", task=first.started).task.status == "running"
    assert shop.ended(first.started).status == "done"
    shop.machine.slow = 0
    # an answer lost on the way: the same command, asked again, is not carried out twice
    again = str(uuid.uuid4())
    ref = shop.command("machine.control", id=again, action="macro", name="PARK").started
    n = shop.ended(ref) and shop.machine.scripts.count("PARK")
    assert shop.command("machine.control", id=again, action="macro", name="PARK").started == ref and shop.machine.scripts.count("PARK") == n
    assert shop.command("machine.task", task="nothing").task.status == "unknown"
    # each machine answers for its own commands only
    from printos.bridge import protocol as p
    other = shop.client.post("/api/printers", json={"name": "Autre", "kind": "fdm"}).json()
    assert shop.command("machine.task", printer=p.ref(other), task=ref).task.status == "unknown"


def test_nothing_without_permission(shop):
    for what in ("manual_control", "printer_files", "remote_prints"):
        shop.store.allow(what, False)
    for name, args in (("machine.describe", {}), ("machine.control", {"action": "home"}), ("machine.control", {"action": "emergency_stop"}), ("machine.task", {"task": "x"}),
                       ("files.list", {}), ("files.delete", {"paths": ["boite.gcode"]}), ("files.start", {"job": str(uuid.uuid4()), "path": "boite.gcode", "name": "x"})):
        assert "Non autorisé" in shop.command(name, "refused", **args).message
    assert not shop.machine.scripts and not shop.machine.orders and len(shop.machine.files) == 2
    # each one alone
    shop.store.allow("printer_files", True)
    assert shop.command("files.list").files
    shop.command("files.start", "refused", job=str(uuid.uuid4()), path="boite.gcode", name="x")
    shop.command("machine.describe", "refused")


def test_what_is_heated_from_afar_does_not_stay_hot(shop):
    from printos.bridge import machines
    heaters = lambda: {h.id: h for h in shop.command("machine.describe").machine.heaters}  # noqa: E731
    shop.command("machine.control", action="set_temp", heater="extruder", target=210)
    left = heaters()["extruder"].off_in
    assert machines.HEAT_FOR - 5 < left <= machines.HEAT_FOR and heaters()["heater_bed"].off_in is None
    shop.machines.cool()
    assert shop.machine.targets["extruder"] == 210                      # not yet

    def late():
        shop.store.update("heat", lambda heat: {k: v | {"until": time.time() - 1} for k, v in heat.items()})
    late()
    shop.machines.cool()
    assert shop.machine.targets["extruder"] == 0 and shop.store.get("heat") == {}
    said, = [e["data"] for e in shop.store.waiting() if e["type"] == "printer_log"]
    assert "coupé après 30 min" in said["message"]
    # a macro that leaves something hot; what the workshop has set since is theirs
    shop.ended(shop.command("machine.control", action="macro", name="PREHEAT").started)
    assert {h.id for h in heaters().values() if h.off_in} == {"extruder", "heater_bed"}
    shop.machine.targets["heater_bed"] = 90.0
    late()
    shop.machines.cool()
    assert shop.machine.targets == {"extruder": 0, "heater_bed": 90.0} and shop.store.get("heat") == {}
    # a print uses it, now or later: left alone for good
    shop.command("machine.control", action="set_temp", heater="extruder", target=210)
    shop.machine.print("boite.gcode")
    eventually(lambda: shop.state() == "printing", what="printing")
    n = len(shop.machine.scripts)
    shop.machines.cool()
    assert shop.store.get("heat") == {} and len(shop.machine.scripts) == n
    # and nothing moves meanwhile
    assert "Impression en cours" in shop.command("machine.control", "error", action="home").message
    # switched off by hand: nothing left to watch
    shop.machine.finish()
    eventually(lambda: shop.state() != "printing", what="over")
    shop.command("machine.control", action="set_temp", heater="extruder", target=210)
    shop.command("machine.control", action="set_temp", heater="extruder", target=0)
    assert shop.store.get("heat") == {}


def test_heat_survives_a_restart_and_a_cut(shop):
    from printos.bridge.machines import Machines
    from printos.printers.monitor import monitor
    shop.command("machine.control", action="set_temp", heater="heater_bed", target=60)
    again = Machines(shop.store)                               # PRINT OS was closed, then opened
    shop.store.update("heat", lambda heat: {k: v | {"until": time.time() - 1} for k, v in heat.items()})
    worker = monitor._workers.pop(shop.printer["id"])          # out of reach for now
    again.cool()
    assert shop.store.get("heat") and shop.machine.targets["heater_bed"] == 60
    monitor._workers[shop.printer["id"]] = worker
    again.cool()
    assert shop.store.get("heat") == {} and shop.machine.targets["heater_bed"] == 0


def test_files_of_the_machine(shop):
    found = shop.command("files.list").files
    assert [(f.path, f.name, f.size) for f in found] == [("séries/vis.gcode", "vis.gcode", 7), ("boite.gcode", "boite.gcode", 4)]
    assert "n'est plus sur l'imprimante" in shop.command("files.delete", "error", paths=["boite.gcode", "../../moonraker.conf"]).message
    assert len(shop.machine.files) == 2                        # all or nothing: no path that the machine does not list itself
    assert shop.command("files.delete", paths=["séries/vis.gcode"]).failed == []
    assert list(shop.machine.files) == ["boite.gcode"] and shop.machine.orders == ["delete séries/vis.gcode"]
    assert [e["action"] for e in shop.audit()] == ["bridge.files.delete"] * 2


def test_a_long_list_fits_in_one_message(shop):
    from printos.bridge import protocol as p
    shop.machine.files = {f"{'é' * 200}-{i}.gcode": b"" for i in range(1200)}
    r = shop.command("files.list")
    assert 100 < len(r.files) < 1000 and len(p.dump(r).encode()) < p.MAX_MESSAGE
    assert r.files[0].name.endswith("-1199.gcode")             # the latest first


def test_starting_a_file_already_there(shop):
    from printos.modules import registry
    job = str(uuid.uuid4())
    shop.command("files.start", "error", job=str(uuid.uuid4()), path="nulle-part.gcode", name="x")
    assert registry.prints.list() == [] and shop.machine.orders == []
    shop.command("files.start", job=job, path="boite.gcode", name="Boîte")
    assert shop.machine.orders == ["start boite.gcode"]
    assert "n'est pas libre" in shop.command("files.start", "refused", job=str(uuid.uuid4()), path="boite.gcode", name="x").message
    eventually(lambda: shop.state() == "printing", what="printing")
    eventually(lambda: [x["status"] for x in registry.prints.list()] == ["printing"], what="recorded")
    shop.link.collect_prints()
    told = [(e["type"], e["data"].get("job"), e["data"]["status"]) for e in shop.store.waiting() if e["type"] in ("print", "print_job")]
    assert told == [("print_job", job, "started"), ("print", job, "printing")]           # the cloud recognises its own request
    assert registry.prints.list()[0]["name"] == "Boîte"


def test_a_start_the_machine_refuses(shop, monkeypatch):
    from printos.modules import registry
    monkeypatch.setattr(shop.machine, "start", lambda file: None)
    job = str(uuid.uuid4())
    r = shop.command("files.start", "error", job=job, path="boite.gcode", name="Boîte")
    assert shop.machine.url.split("//")[1].split(":")[0] not in r.message and registry.prints.list() == []
    assert [e["data"]["status"] for e in shop.store.waiting() if e["type"] == "print_job"] == ["failed"]
    assert json.dumps(shop.store.get("heat", {})) == "{}"


def test_a_stop_is_never_behind_other_commands(shop):
    import queue
    from printos.bridge import protocol as p
    for _ in range(4):
        assert shop.link._busy.acquire(blocking=False)
    results = queue.SimpleQueue()
    ask = lambda name, **args: shop.link._start(p.Command(id=str(uuid.uuid4()), name=name, by="Ada", expires_in=40, args={"printer": shop.ref, **args}), results)  # noqa: E731
    ask("machine.describe")
    assert results.get(timeout=5).status == "refused"
    ask("machine.control", action="emergency_stop")
    assert results.get(timeout=5).status == "ok" and shop.machine.orders == ["emergency stop"]
