"""The desktop's workshop brought into a workspace: the file is made by the real engine on its own database."""
import contextlib
import gzip
import hashlib
import json
import sqlite3
import threading

import pytest

from printos.core import db, tenancy
from printos.core.config import Settings, get_settings, set_settings

from .conftest import HEADERS
from .test_link import Bridge, eventually, linked, sync  # noqa: F401 - fixture


@pytest.fixture()
def desktop(tmp_path):
    """The engine on a SQLite database of its own, while the service of the test runs on PostgreSQL."""
    @contextlib.contextmanager
    def use(name="pc"):
        cloud, before = db.backend(), get_settings()
        db.set_backend(None)
        set_settings(Settings(data_dir=tmp_path / name, start_background=False))
        try:
            with tenancy.use(None):
                db.init_db()
                yield
        finally:
            db.close_thread_connection()
            set_settings(before)
            db.set_backend(cloud)
    return use


def workshop_of_a_desktop():
    from printos.modules import maintenance, registry, services
    old = registry.materials.create({"kind": "resin", "name": "à supprimer"})
    m = registry.materials.create({"kind": "filament", "name": "PLA Noir", "brand": "Prusa", "price": 25, "package_size": 1000, "low_stock_threshold": 100})
    services.adjust_stock(m["id"], 1000, "Achat")
    f = registry.consumables.create({"name": "Buse 0.4", "quantity": 3, "unit_cost": 8})
    p = registry.printers.create({"name": "Neptune 4", "kind": "fdm", "serial": "SN-SECRET", "power_w": 200, "notes": "près de la fenêtre",
                                  "connection": {"type": "moonraker", "base_url": "http://192.168.1.50:7125"}, "camera": {"url": "rtsp://192.168.1.50/cam"}})
    q = registry.printers.create({"name": "Saturn", "kind": "resin"})
    prof = registry.profiles.create({"name": "0.2 mm", "printer_id": p["id"], "material_id": m["id"], "params": {"layer": 0.2}})
    services.create_print({"name": "effacée", "status": "success"})
    a = services.create_print({"name": "Boîtier", "status": "success", "printer_id": p["id"], "material_id": m["id"], "profile_id": prof["id"], "material_used": 150,
                               "started_at": 1_760_000_000, "duration_s": 7200, "params": {"layers_printed": 300, "sent_file": "/home/moi/boitier.gcode"},
                               "external_task_id": "boitier.gcode", "result_notes": "Très beau"})
    b = services.create_print({"name": "Raté", "status": "failed", "printer_id": p["id"], "material_id": m["id"], "material_used": 50, "started_at": 1_760_100_000, "duration_s": 3600})
    services.create_print({"name": "En cours", "status": "printing", "printer_id": p["id"]})
    with db.transaction() as c:
        c.execute("DELETE FROM prints WHERE name = 'effacée'")
        c.execute("DELETE FROM materials WHERE id = ?", (old["id"],))
    registry.printer_events.create({"printer_id": p["id"], "ts": 1.76e9, "kind": "printer.offline", "message": "Injoignable : http://192.168.1.50:7125 refused", "data": {"ip": "192.168.1.50"}})
    registry.printer_events.create({"printer_id": p["id"], "ts": 1.76e9, "kind": "state", "message": "idle → printing"})
    registry.printer_events.create({"printer_id": p["id"], "ts": 1.76e9, "kind": "note", "message": "Courroie changée"})
    t = maintenance.create({"printer_id": p["id"], "name": "Buse", "metric": "hours", "interval": 100, "consumable_id": f["id"]})
    maintenance.create({"printer_id": q["id"], "name": "FEP", "metric": "prints", "interval": 50})
    registry.maintenance_log.create({"task_id": t["id"], "printer_id": p["id"], "ts": 1.76e9, "name": "Buse", "cost": 8, "consumable_id": f["id"]})
    registry.postprocess_presets.create({"name": "Lavage", "step": "wash", "duration_s": 300})
    # presets of the slicer: one with the address and the key of a machine
    fin = registry.slicer_presets.create({"engine": "orca", "type": "process", "name": "Fin", "inherits": "0.16mm Fine @Acme One", "overrides": {"wall_loops": 4}, "status": "ok"})
    registry.slicer_presets.create({"engine": "orca", "type": "machine", "name": "La mienne", "inherits": "Acme One 0.4 nozzle",
                                    "overrides": {"print_host": "192.168.1.50", "printhost_apikey": "KEY-SECRET", "nozzle_diameter": ["0.6"]}, "status": "broken", "status_message": "C:/orca"})
    gone = registry.slicer_presets.create({"engine": "orca", "type": "filament", "name": "effacé", "inherits": "x", "overrides": {}})
    for entity, i, kind, preset in (("printer", p["id"], "process", f"printos:{fin['id']}"), ("printer", p["id"], "machine", "system:Acme One 0.4 nozzle"),
                                    ("material", m["id"], "filament", f"printos:{gone['id']}"), ("material", old["id"], "filament", "system:Generic PLA @System")):
        registry.slicer_links.create({"engine": "orca", "entity": entity, "entity_id": i, "preset_type": kind, "preset": preset})
    registry.slicer_presets.delete(gone["id"])
    registry.models.create({"name": "Boîtier", "file_path": "/home/moi/boitier.stl"})
    db.set_setting("costs", {"currency": "CHF", "electricity_price_kwh": 0.3, "labor_rate_hour": 30, "failure_rate_pct": 5, "margin_pct": 20})
    return {"printer": p, "print": a, "failed": b, "material": m}


def prepared():
    from printos.modules import transfer
    return transfer.write()


def check(who, raw, code=200, ws=None):
    r = who.call("POST", "/cloud/import/check", ws, content=raw)
    assert r.status_code == code, r.text
    return r.json()


def bring(who, raw, code=200, ws=None):
    r = who.call("POST", f"/cloud/import/{hashlib.sha256(raw).hexdigest()}", ws, content=raw)
    assert r.status_code == code, r.text
    return r.json()


def test_nothing_that_must_stay_is_in_the_file(desktop, server):
    with desktop():
        workshop_of_a_desktop()
        raw = prepared()
    text = gzip.decompress(raw).decode()
    for secret in ("192.168.1.50", "SN-SECRET", "moonraker", "rtsp", "/home/moi", "boitier.gcode", "KEY-SECRET", "print_host", "C:/orca"):
        assert secret not in text, secret
    data = json.loads(text)
    assert data["left"] == {"prints_running": 1, "models": 1}
    assert [r[data["tables"]["printer_events"]["columns"].index("message")] for r in data["tables"]["printer_events"]["rows"]][-2:] == ["Injoignable", "Courroie changée"]


def test_the_check_announces_and_the_import_does(person, desktop, plan):
    ada, bob = person("ada"), person("bob")
    bob.post("/materials", {"kind": "resin", "name": "à bob"})               # the numbers here are not those of the desktop
    with desktop():
        workshop_of_a_desktop()
        raw = prepared()
    r = check(ada, raw)
    assert r["problems"] == [] and not r["done"] and r["costs"] and r["merged"] == {} and r["existing"] == {}
    assert r["add"] == {"printers": 2, "materials": 1, "consumables": 1, "profiles": 1, "prints": 2, "printer_events": 5, "inventory_movements": 3,
                        "maintenance_tasks": 2, "maintenance_log": 1, "postprocess_presets": 1, "postprocess_timers": 0, "slicer_presets": 2, "slicer_links": 2}
    assert ada.get("/printers") == [] and ada.get("/materials") == [] and ada.get("/search?q=neptune") == []      # nothing kept

    done = bring(ada, raw)
    assert done["done"] and done["add"] == r["add"]
    printers = {p["name"]: p for p in ada.get("/printers")}
    n = printers["Neptune 4"]
    assert n["power_w"] == 200 and n["notes"] == "près de la fenêtre" and n["serial"] is None and n["connection"] == {"type": "none"}
    assert n["hours_used"] == pytest.approx(3)
    m = ada.get("/materials")[0]
    detail = ada.get(f"/materials/{m['id']}")
    assert detail["quantity"] == 800 and [x["delta"] for x in detail["movements"]] == [-50, -150, 1000]
    prints = {p["name"]: p for p in ada.get("/prints")["items"]}
    box = prints["Boîtier"]
    assert box["printer_id"] == n["id"] and box["material_id"] == m["id"] and box["result_notes"] == "Très beau" and box["cost"]["automatic"]
    assert box["params"] == {"layers_printed": 300} and box["started_at"] == 1_760_000_000
    assert detail["movements"][1]["reason"].endswith(f"#{box['id']} Boîtier") and detail["movements"][1]["print_id"] == box["id"]
    assert ada.get("/profiles")[0]["printer_id"] == n["id"]
    assert ada.get(f"/maintenance/counters/{n['id']}") == {"hours": 3, "prints": 2, "layers": 300, "layer_prints": 1}
    assert ada.get("/maintenance/log")[0]["name"] == "Buse"
    assert ada.get("/settings")["costs"]["currency"] == "CHF"
    assert [x["title"] for x in ada.get("/search?q=boitier")] == ["Boîtier"]
    assert "Très beau" in json.dumps(ada.get("/cloud/export"), ensure_ascii=False)
    # the presets, linked to the machine of here
    presets = {x["name"]: x for x in ada.get("/slicing/orca/presets")}
    assert (presets["Fin"]["overrides"], presets["Fin"]["status"], presets["La mienne"]["overrides"]) == ({"wall_loops": 4}, "unchecked", {"nozzle_diameter": ["0.6"]})
    links = ada.get(f"/slicing/orca/links/printer/{n['id']}")
    assert (links["process"]["ref"], links["machine"]["ref"]) == (f"printos:{presets['Fin']['id']}", "system:Acme One 0.4 nozzle")
    assert ada.get(f"/slicing/orca/links/material/{m['id']}") == {}
    # the imported print gives its material back like any other
    ada.call("PATCH", f"/prints/{box['id']}", json={"material_used": 100})
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 850
    # and new rows do not collide with the imported ones
    assert ada.post("/materials", {"kind": "resin", "name": "nouvelle"})["id"] > m["id"]

    # a second time: refused, nothing doubled
    assert "déjà été importées" in check(ada, raw)["problems"][0]
    assert "déjà été importées" in bring(ada, raw, 409)["detail"]
    assert len(ada.get("/printers")) == 2 and len(ada.get("/materials")) == 2
    # the neighbour has seen nothing
    assert bob.get("/printers") == [] and [x["name"] for x in bob.get("/materials")] == ["à bob"]
    assert [x["action"] for x in ada.get("/cloud/security-log")].count("workspace.import") == 1


def test_only_an_administrator_and_within_the_plan(person, desktop, plan):
    ada, bob = person("ada"), person("bob", workspace=None)
    plan(ada.org, "pro")
    token = ada.post("/cloud/invitations", {"email": bob.email, "role": "operator"})["link"].split("token=")[1]
    bob.http.post("/api/invitations/accept", json={"token": token}).raise_for_status()
    plan(ada.org, "free")
    with desktop():
        workshop_of_a_desktop()
        raw = prepared()
    check(bob, raw, 403, ada.ws)
    bring(bob, raw, 403, ada.ws)
    for n in ("A", "B"):
        ada.post("/printers", {"name": n, "kind": "fdm"})
    ada.http.request("PUT", f"/api/w/{ada.ws}/settings/costs", json={"currency": "EUR"}).raise_for_status()
    r = check(ada, raw)
    assert r["problems"] == ["Avec ce fichier, l'espace aurait 4 imprimantes ; la formule « Découverte » en permet 3."]
    assert r["existing"] == {"printers": 2} and not r["costs"]
    bring(ada, raw, 409)
    assert len(ada.get("/printers")) == 2 and ada.get("/settings")["costs"]["currency"] == "EUR"


def test_a_file_changed_by_hand(person, desktop, app):
    """Nothing but rows of the known tables, of the right type, linked to each other inside the file."""
    ada, bob = person("ada"), person("bob")
    theirs = bob.post("/printers", {"name": "à bob", "kind": "fdm"})["id"]
    with desktop():
        workshop_of_a_desktop()
        good = json.loads(gzip.decompress(prepared()))

    def edited(change):
        d = json.loads(json.dumps(good))
        change(d)
        return gzip.compress(json.dumps(d).encode())

    def cell(table, column, value, row=0):
        def change(d):
            t = d["tables"][table]
            if column not in t["columns"]:
                t["columns"].append(column)
                [r.append(None) for r in t["rows"]]
            t["rows"][row][t["columns"].index(column)] = value
        return change
    bad = [cell("printers", "connection", '{"type":"moonraker","base_url":"http://10.0.0.1"}'), cell("printers", "workspace_id", bob.ws),
           cell("printers", "kind", "laser"), cell("printers", "name", None), cell("printers", "name", 3), cell("printers", "name", "\ud800"),
           cell("printers", "id", 2), cell("printers", "id", -1), cell("printers", "id", 1.5), cell("printers", "build_x", "1; DROP TABLE"),
           cell("printers", "created_at", 1e300), cell("printers", "created_at", True), cell("printers", "hours_used", float("nan")), cell("printers", "specs", "[1"),
           cell("printers", "specs", "3"), cell("prints", "params", '{"layers_printed": "abc"}'), cell("prints", "params", '{"x": NaN}'),
           cell("materials", "quantity", 1e400), cell("materials", "name) VALUES (1); --", "x"), cell("prints", "status", "x" * 300_000),
           cell("slicer_presets", "overrides", "[1]"), cell("slicer_presets", "engine", "cura"), cell("slicer_presets", "type", "printer"), cell("slicer_presets", "status", "ok"),
           cell("slicer_links", "entity", "print"), cell("slicer_links", "preset", "C:/x.json"),
           lambda d: d["tables"].update(audit_log={"columns": ["id"], "rows": []}), lambda d: d["tables"].update({"cloud.users": {"columns": ["id"], "rows": [[1]]}}),
           lambda d: d["tables"].update(printers=[]), lambda d: d["tables"]["printers"]["rows"].append([1]), lambda d: d.update(schema_version=999),
           lambda d: d.update(version=2), lambda d: d.update(format="x"), lambda d: d.update(costs={"currency": "EUR", "margin_pct": -5}), lambda d: d.update(tables=None)]
    for i, change in enumerate(bad):
        if i % 25 == 0:
            with app.state.service.db.tx() as c:
                c.execute("DELETE FROM cloud.rate_limits WHERE key LIKE 'import:%%'")
        assert check(ada, edited(change), 400)["detail"], i
    with app.state.service.db.tx() as c:
        c.execute("DELETE FROM cloud.rate_limits WHERE key LIKE 'import:%%'")
    for raw in (b"", b"x", b"PK\x03\x04", gzip.compress(b""), gzip.compress(b"[]"), gzip.compress(b"null"), gzip.compress(b"[" * 100_000), prepared_part(good)):
        assert check(ada, raw, 400)["detail"]
    many = json.dumps(good | {"tables": {"printers": {"columns": ["id"], "rows": [[]] * 1_600_000}}}).encode()
    for raw in (gzip.compress(bytes(40 << 20)), bytes(9 << 20), gzip.compress(many)):
        assert check(ada, raw, 413)["detail"].startswith("Fichier trop volumineux")
    assert ada.get("/printers") == []

    # a link to a number that is not in the file never reaches a row of the database
    raw = edited(cell("prints", "printer_id", theirs + 1000))
    assert bring(ada, raw)["add"]["prints"] == 2
    assert sorted((p["printer_id"] is None) for p in ada.get("/prints")["items"]) == [False, True]
    assert bob.get(f"/printers/{theirs}")["hours_used"] == 0
    assert bring_other(ada, edited(lambda d: None), raw) == 409


def test_presets_beside_those_of_the_workspace(person, desktop, app):
    """A preset already there is not doubled, another one of the same name is renamed, what a file adds by hand is not taken."""
    ada = person("ada")
    with app.state.service.db.tx(workspace=ada.ws) as c:
        for row in (("machine", "La mienne", "Acme One 0.4 nozzle", '{"nozzle_diameter": ["0.8"]}'), ("process", "Fin", "0.16mm Fine @Acme One", '{"wall_loops": 4}')):
            same = c.execute("INSERT INTO workshop.slicer_presets(engine, type, name, inherits, overrides, created_at, updated_at) VALUES ('orca', %s, %s, %s, %s, 1, 1) RETURNING id", row).fetchone()
    with desktop():
        workshop_of_a_desktop()
        d = json.loads(gzip.decompress(prepared()))
    t = d["tables"]["slicer_presets"]
    i = next(i for i, r in enumerate(t["rows"]) if "La mienne" in r)
    t["rows"][i][t["columns"].index("overrides")] = json.dumps({"nozzle_diameter": ["0.6"], "post_process": ["calc.exe"], "print_host": "x", "inconnu": 1})
    raw = gzip.compress(json.dumps(d).encode())
    assert check(ada, raw)["add"]["slicer_presets"] == 1
    bring(ada, raw)
    got = {x["name"]: x["overrides"] for x in ada.get("/slicing/orca/presets")}
    assert got == {"Fin": {"wall_loops": 4}, "La mienne": {"nozzle_diameter": ["0.8"]}, "La mienne (2)": {"nozzle_diameter": ["0.6"]}}
    n = next(p for p in ada.get("/printers") if p["name"] == "Neptune 4")
    assert ada.get(f"/slicing/orca/links/printer/{n['id']}")["process"]["ref"] == f"printos:{same['id']}"


def prepared_part(data):
    return gzip.compress(json.dumps(data).encode())[:-200]


def bring_other(who, sent, reviewed):
    return who.call("POST", f"/cloud/import/{hashlib.sha256(reviewed).hexdigest()}", content=sent).status_code


def test_details_of_a_print_stay_readable(person):
    """A value the counters cannot add up is refused at the door: it would break the maintenance page."""
    ada = person("ada")
    p = ada.post("/printers", {"name": "A", "kind": "resin"})
    ok = ada.post("/prints", {"name": "x", "status": "success", "printer_id": p["id"], "params": {"layers_printed": "120", "note": "libre"}})
    assert ok["params"] == {"layers_printed": 120, "note": "libre"}
    for params in ('{"layers_printed": "abc"}', '{"layers_printed": -1}', '{"x": NaN}', '{"x": "\\u0000"}'):
        r = ada.call("POST", "/prints", content=f'{{"name": "y", "status": "success", "printer_id": {p["id"]}, "params": {params}}}', headers={"Content-Type": "application/json"})
        assert r.status_code == 400, (params, r.text)
    assert ada.get(f"/maintenance/counters/{p['id']}")["layers"] == 120 and ada.get("/postprocess/todo")


def test_every_link_between_rows_is_known():
    """A column added to the engine that points to another row must be rewritten by the import, or stay out of the file."""
    from printos.modules.transfer import LEFT, TABLES
    lite = sqlite3.connect(":memory:")
    for m in db.MIGRATIONS:
        lite.executescript(m)
    names = {r[0] for r in lite.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(LEFT.values()) <= names - set(TABLES)
    for name, t in TABLES.items():
        links = {r[3]: r[2] for r in lite.execute(f"PRAGMA foreign_key_list({name})")}
        refs = {k: v for k, v in t.refs.items() if isinstance(v, str)}
        assert all(v[0] in t.columns and set(v[1].values()) <= set(TABLES) for v in t.refs.values() if not isinstance(v, str))
        ids = {r[1] for r in lite.execute(f"PRAGMA table_info({name})") if r[1].endswith("_id")} - {"catalog_id", "group_id"}
        assert {k: v for k, v in links.items() if k not in t.local}.items() <= refs.items(), name
        assert ids - set(t.local) == set(t.refs), name
        assert {r[1] for r in lite.execute(f"PRAGMA table_info({name})")} == {*t.columns, *t.local}, name


def follow(ws, *printers):
    ws.send_json({"type": "printers", "items": [
        {"id": r, "name": n, "kind": "fdm", "manufacturer": None, "model": None, "build": [None, None, None], "live": {"online": True, "state": "idle"}} for r, n in printers]})


def told(seq, r, printer, **data):
    return {"seq": seq, "ts": 1000.0 + seq, "type": "print", "data": {"id": r, "printer": printer, "name": "x", "started_at": 1_760_000_000} | data}


def test_a_machine_its_bridge_already_reported(linked, desktop):  # noqa: F811
    """The Bridge came first: the file completes its machine and its prints, and nothing is counted twice."""
    from printos.bridge.protocol import ref
    ada, b = linked
    with desktop():
        w = workshop_of_a_desktop()
        raw = prepared()
    p, done, failed = ref(w["printer"]), ref(w["print"]), ref(w["failed"])
    with b.connect() as ws:
        follow(ws, (p, "Neptune 4"))
        ws.send_json({"type": "events", "items": [
            told(1, done, p, name="Boîtier", status="success", duration_s=7200, ended_at=1_760_007_200),
            told(2, failed, p, name="Raté", status="printing"),                       # its end has not arrived yet
            told(3, "99-1700000000000", p, name="Plus récente", status="success", duration_s=1800, ended_at=1_770_000_000),
            {"seq": 4, "ts": 1.76e9 + 0.4, "type": "printer_log", "data": {"printer": p, "kind": "printer.offline", "message": "Injoignable"}}]})
        assert ws.receive_json()["seq"] == 4
        pid = ada.get("/printers")[0]["id"]
        assert ada.get(f"/printers/{pid}")["hours_used"] == pytest.approx(2.5)
        task = ada.post("/maintenance/tasks", {"printer_id": pid, "name": "Courroies", "metric": "hours", "interval": 2})
        used = next(t for t in ada.get("/maintenance/tasks") if t["id"] == task["id"])["used"]

        r = check(ada, raw)
        assert r["problems"] == [] and r["merged"] == {"printers": 1, "prints": 2} and r["add"]["printers"] == 1 and r["add"]["prints"] == 0
        assert r["existing"] == {"prints": 1}
        bring(ada, raw)

        def state():
            n = ada.get(f"/printers/{pid}")
            prints = {x["name"]: x for x in ada.get("/prints")["items"]}
            return n, prints, ada.get("/materials")[0]
        n, prints, m = state()
        log = [e["kind"] for e in ada.get(f"/printers/{pid}/events")]
        assert len(ada.get("/printers")) == 2 and len(prints) == 3 and n["connection"] == {"type": "bridge"} and n["live"]["online"]
        assert n["hours_used"] == pytest.approx(3.5) and n["power_w"] == 200 and n["notes"] == "près de la fenêtre"
        assert prints["Boîtier"]["material_id"] == m["id"] and prints["Boîtier"]["result_notes"] == "Très beau" and prints["Boîtier"]["cost"]["lines"]
        assert prints["Raté"]["status"] == "failed" and m["quantity"] == 800
        assert log.count("print.success") == 2 and log.count("printer.offline") == 1 and "note" in log
        after = next(t for t in ada.get("/maintenance/tasks") if t["id"] == task["id"])
        assert after["used"] == pytest.approx(used)                                    # not due because of a past now known

        # the end that was on its way arrives: already counted
        ws.send_json({"type": "events", "items": [told(5, failed, p, name="Raté", status="failed", duration_s=3600, ended_at=1_760_103_600)]})
        assert ws.receive_json()["seq"] == 5
        n2, prints2, m2 = state()
        assert n2["hours_used"] == pytest.approx(3.5) and m2["quantity"] == 800 and len(prints2) == 3
        ada.call("PATCH", f"/prints/{prints['Boîtier']['id']}", json={"status": "planned"})      # and everything can still be undone
        n3, _, m3 = state()
        assert n3["hours_used"] == pytest.approx(1.5) and m3["quantity"] == 950


def test_a_bridge_that_comes_after_the_import(person, server, desktop):
    from printos.bridge.protocol import ref
    ada = person("ada")
    with desktop():
        w = workshop_of_a_desktop()
        raw = prepared()
    bring(ada, raw)
    names = {p["name"]: p["id"] for p in ada.get("/printers")}
    p, failed = ref(w["printer"]), ref(w["failed"])

    def associate():
        b = Bridge(server, ada.post("/cloud/bridges/codes")["code"])
        ada.post(f"/cloud/bridges/{b.id}/approve")
        return b
    b = associate()
    with b.connect() as ws:
        follow(ws, (p, "Neptune"))
        ws.send_json({"type": "events", "items": [told(1, failed, p, name="Raté", status="failed", duration_s=3600, ended_at=1_760_103_600)]})
        ws.receive_json()
        n = ada.get(f"/printers/{names['Neptune 4']}")
        assert n["live"]["online"] and n["connection"] == {"type": "bridge"} and n["hours_used"] == pytest.approx(3)
        assert {x["name"]: x["id"] for x in ada.get("/printers")} == names and ada.get("/prints")["total"] == 2
    ada.call("DELETE", f"/cloud/bridges/{b.id}").raise_for_status()
    # associated again: still the same machine, whether it was imported or not
    with associate().connect() as ws:
        follow(ws, (p, "Neptune"), ("50-1700000000000", "Nouvelle"))
        eventually(lambda: len(ada.get("/printers")) == 3)
        assert ada.get(f"/printers/{names['Neptune 4']}")["live"]["online"]


def test_the_same_file_twice_at_once(person, desktop):
    ada = person("ada")
    with desktop():
        workshop_of_a_desktop()
        raw = prepared()
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(ada.call("POST", f"/cloud/import/{hashlib.sha256(raw).hexdigest()}", content=raw).status_code)) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409, 409] and len(ada.get("/printers")) == 2 and ada.get("/prints")["total"] == 2
    # everything it brought is deleted here: it can be brought again
    for path in ("printers", "materials", "consumables", "profiles"):
        for x in ada.get(f"/{path}"):
            ada.call("DELETE", f"/{path}/{x['id']}").raise_for_status()
    for x in ada.get("/prints")["items"]:
        ada.call("DELETE", f"/prints/{x['id']}").raise_for_status()
    assert bring(ada, raw)["add"]["prints"] == 2


def test_machines_already_followed_are_known_after_the_update(database, monkeypatch, tmp_path):
    """What the Bridges reported before this version keeps its place (migration 0004 on a database in use)."""
    import psycopg
    from printos_cloud import database as d
    from .conftest import APP, OWNER, URL, url_for
    old, name = tmp_path / "old", f"{database}_old"
    old.mkdir()
    for f in sorted(d.MIGRATIONS.glob("*.sql"))[:3]:
        (old / f.name).write_bytes(f.read_bytes())
    now = d.MIGRATIONS
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name} OWNER {OWNER}")
    try:
        monkeypatch.setattr(d, "MIGRATIONS", old)
        d.migrate(url_for(name, OWNER), APP)
        ws = "00000000-0000-4000-8000-000000000001"
        with psycopg.connect(url_for(name)) as c:
            c.execute("SET session_replication_role = replica")            # these rows alone, without the account around them
            c.execute("INSERT INTO cloud.workspaces(id, organization_id, name) VALUES (%s, %s, 'A')", (ws, ws))
            for table, column in (("device_printers", "printer_id"), ("device_prints", "print_id")):
                c.execute(f"INSERT INTO workshop.{table}(workspace_id, device_id, local_id, {column}) VALUES (%s, %s, '4-1700000000000', 12)", (ws, ws))
        monkeypatch.setattr(d, "MIGRATIONS", now)
        assert d.migrate(url_for(name, OWNER), APP) == [f.name for f in sorted(now.glob("*.sql"))[3:]]
        with psycopg.connect(url_for(name)) as c:
            assert c.execute("SELECT kind, ref, row_id, imported FROM workshop.local_rows ORDER BY kind").fetchall() == [
                ("print", "4-1700000000000", 12, False), ("printer", "4-1700000000000", 12, False)]
    finally:
        with psycopg.connect(URL, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_a_bridge_only_touches_its_own_machines(linked, server, plan):  # noqa: F811
    """A second Bridge that names the records of the first one (a copied folder, or worse) gets its own rows."""
    ada, one = linked
    plan(ada.org, "pro")
    p, x = "1-1700000000000", "7-1700000000000"
    with one.connect() as a:
        follow(a, (p, "Neptune"))
        a.send_json({"type": "events", "items": [told(1, x, p, name="Support", status="printing")]})
        a.receive_json()
        two = Bridge(server, ada.post("/cloud/bridges/codes")["code"])
        ada.post(f"/cloud/bridges/{two.id}/approve")
        with two.connect() as b:
            follow(b, (p, "Copie"))
            b.send_json({"type": "events", "items": [told(1, x, p, name="Copie", status="failed", duration_s=60, ended_at=1_760_000_060)]})
            b.receive_json()
        printers = {i["name"]: i["id"] for i in ada.get("/printers")}
        assert set(printers) == {"Neptune", "Copie"}
        assert sorted((i["name"], i["status"], i["printer_id"]) for i in ada.get("/prints")["items"]) == [
            ("Copie", "failed", printers["Copie"]), ("Support", "printing", printers["Neptune"])]
        # and the first one goes on with its own
        a.send_json({"type": "events", "items": [told(2, x, p, name="Support", status="success", duration_s=600, ended_at=1_760_000_600)]})
        a.receive_json()
        assert sorted((i["name"], i["status"]) for i in ada.get("/prints")["items"]) == [("Copie", "failed"), ("Support", "success")]


def test_a_sender_who_leaves_is_no_error_of_the_service(person, app):
    """A computer switched off in the middle of a file: nothing to answer, nothing kept, nobody alerted."""
    import asyncio
    ada = person("ada")
    sent = []
    said = iter([{"type": "http.request", "body": b"half of it", "more_body": True}, {"type": "http.disconnect"}])

    async def receive():
        return next(said)

    async def send(m):
        sent.append(m)
    cookie = "; ".join(f"{k}={v}" for k, v in ada.http.cookies.items())
    headers = [(k.lower().encode(), v.encode()) for k, v in {**HEADERS, "Cookie": cookie, "Host": "testserver"}.items()]
    path = f"/api/w/{ada.ws}/cloud/import/{'0' * 64}"
    asyncio.run(app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
                     "query_string": b"", "root_path": "", "headers": headers, "client": ("127.0.0.1", 1), "server": ("testserver", 80)}, receive, send))
    assert sent == [] and not list(app.state.service.settings.data_dir.rglob("*.part*"))
