"""The engine's business code on PostgreSQL, one workspace at a time."""
import sqlite3
import time
from pathlib import Path

import psycopg
import pytest

from .conftest import APP, OWNER, url_for


def test_stock_follows_prints(person):
    ada = person("ada")
    m = ada.post("/materials", {"kind": "filament", "name": "PLA Noir", "brand": "Prusa", "quantity": 1000, "price": 25,
                                "package_size": 1000, "low_stock_threshold": 200})
    p = ada.post("/printers", {"name": "MK4", "kind": "fdm", "power_w": 100})
    pr = ada.post("/prints", {"name": "Support", "status": "printing", "printer_id": p["id"], "material_id": m["id"]})
    r = ada.call("PATCH", f"/prints/{pr['id']}", json={"status": "success", "material_used": 850, "duration_s": 7200})
    assert r.status_code == 200, r.text
    assert r.json()["cost"]["automatic"]
    after = ada.get(f"/materials/{m['id']}")
    assert after["quantity"] == 150
    assert [x["delta"] for x in after["movements"]] == [-850, 1000]
    assert ada.get(f"/printers/{p['id']}")["hours_used"] == 2
    d = ada.get("/dashboard")
    assert d["stats"]["by_status"] == {"success": 1} and d["stats"]["success_rate"] == 1
    assert d["stats"]["material_used"] == [{"kind": "filament", "qty": 850}]
    assert d["stats"]["daily"][0]["ok"] == 1
    assert [x["name"] for x in d["low_stock"]] == ["PLA Noir"]
    # correcting the print gives the material back, as on the desktop
    ada.call("PATCH", f"/prints/{pr['id']}", json={"material_used": 100})
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 900
    assert [(h["kind"], h["print"]["status"], h["print"]["printer"]) for h in ada.get("/search?q=support")] == [("print", "success", "MK4")]


def test_order_search_and_errors(person):
    ada = person("ada")
    for n in ("zinc", "Écrou", "abs", "Bronze"):
        ada.post("/consumables", {"name": n})
    assert [c["name"] for c in ada.get("/consumables")] == ["abs", "Bronze", "Écrou", "zinc"]
    ada.post("/materials", {"kind": "resin", "name": "Résine grise 100%", "notes": "à l'abri d'une lumière vive"})
    for q in ("resine", "GRISE", "lumi", "100%", "l'abri"):
        assert [x["title"] for x in ada.get(f"/search?q={q}")] == ["Résine grise 100%"], q
    assert ada.get("/search?q='):* | !(") == []
    assert ada.call("GET", "/materials/999999").status_code == 404
    assert ada.call("POST", "/profiles", json={"name": "x", "printer_id": 999999}).status_code == 400
    assert ada.call("POST", "/materials", json={"kind": "wood", "name": "x"}).status_code == 422


def test_maintenance_and_timers(person, app):
    ada = person("ada")
    p = ada.post("/printers", {"name": "Saturn", "kind": "resin"})
    t = ada.post("/maintenance/tasks", {"printer_id": p["id"], "name": "FEP", "metric": "prints", "interval": 1})
    pr = ada.post("/prints", {"name": "Dé", "status": "success", "printer_id": p["id"], "params": {"layers_printed": 1200}})
    assert ada.get(f"/maintenance/counters/{p['id']}") == {"hours": 0, "prints": 1, "layers": 1200, "layer_prints": 1}
    assert ada.get("/maintenance/tasks")[0]["state"] == "due"
    app.state.scheduler.slow()
    assert any("FEP" in n["title"] for n in ada.get("/notifications")["items"])
    ada.post(f"/maintenance/tasks/{t['id']}/done", {})
    assert ada.get("/maintenance/tasks")[0]["state"] == "ok"
    assert [x["id"] for x in ada.get("/postprocess/todo")] == [pr["id"]]
    ada.post("/postprocess/timers", {"print_id": pr["id"], "steps": [{"step": "wash", "duration_s": 0.2}, {"step": "cure", "duration_s": 60}]})
    time.sleep(0.3)
    app.state.scheduler.timers()
    steps = sorted(ada.get("/postprocess/timers?active=false"), key=lambda x: x["id"])
    assert [(x["step"], x["status"]) for x in steps] == [("wash", "done"), ("cure", "pending")]
    assert ada.get("/postprocess/todo") == []


def test_simultaneous_writes_are_not_lost(person):
    from concurrent.futures import ThreadPoolExecutor
    ada = person("ada")
    m = ada.post("/materials", {"kind": "filament", "name": "PETG", "quantity": 1000})
    with ThreadPoolExecutor(12) as pool:
        r = list(pool.map(lambda _: ada.call("POST", f"/materials/{m['id']}/stock", json={"delta": -10, "reason": "x"}).status_code, range(60)))
    assert set(r) == {200}
    assert ada.get(f"/materials/{m['id']}")["quantity"] == 400


def test_same_tables_as_the_engine(database):
    """The workshop schema follows the engine's: a column added there must be added here."""
    from printos.core.db import MIGRATIONS
    lite = sqlite3.connect(":memory:")
    for m in MIGRATIONS:
        lite.executescript(m)
    names = [r[0] for r in lite.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%' "
                                        "AND name NOT LIKE 'search_index%'")]
    kind = {"INTEGER": {"integer", "bigint"}, "REAL": {"double precision"}, "TEXT": {"text"}}
    with psycopg.connect(url_for(database, OWNER)) as c:
        for t in names:
            pg = {r[0]: (r[1], r[2] == "NO") for r in c.execute(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = 'workshop' AND table_name = %s", (t,))}
            assert pg.pop("workspace_id") == ("uuid", True), t
            if t == "audit_log":
                pg.pop("user_id")
            if t in ("conversations", "attachments"):
                assert pg.pop("owner_id") == ("uuid", True)          # private to a person, see test_assistant.py
            assert pg.keys() == {r[1] for r in lite.execute(f"PRAGMA table_info({t})")}, t
            for _, col, typ, notnull, _, pk in lite.execute(f"PRAGMA table_info({t})"):
                assert pg[col][0] in kind[typ] and pg[col][1] == bool(notnull or pk), (t, col)


def test_every_engine_route_has_a_place():
    """No feature disappears silently: each route is served, answered by the cloud, or listed as still to do."""
    from printos.api import camera, library, planning, printfiles, slicing, studio, system, workshop
    from printos_cloud.modules import PENDING, REPLACED, policy
    prefixes = [p for _, ps, _ in PENDING.values() for p in ps]
    known = policy()
    for m in (camera, library, planning, printfiles, slicing, studio, system, workshop):
        for r in m.router.routes:
            for method in r.methods:
                served = (method, r.path) in known or f"{method} {r.path}" in REPLACED
                assert served or any(r.path.startswith(p) for p in prefixes), f"{method} {r.path}"


def test_same_versions_as_the_engine():
    """The same code runs with both lists of packages."""
    root = Path(__file__).parents[2]
    engine, cloud = ({line.split("#")[0].strip() for line in (root / f).read_text().splitlines()} - {""}
                     for f in ("requirements.txt", "requirements-cloud.txt"))
    assert {r.split("==")[0] for r in cloud - engine} == {"psycopg[binary]", "psycopg_pool", "httpx2"}      # httpx2: comes with the AI packages, named because it is used directly


def test_migrations_are_applied_once_and_never_edited(database, monkeypatch, tmp_path):
    from printos_cloud import database as d
    assert d.migrate(url_for(database, OWNER), APP) == []
    for f in d.MIGRATIONS.glob("*.sql"):
        (tmp_path / f.name).write_text(f.read_text() + "\n-- edited\n")
    monkeypatch.setattr(d, "MIGRATIONS", tmp_path)
    with pytest.raises(RuntimeError, match="changed after being applied"):
        d.migrate(url_for(database, OWNER), APP)


def test_desktop_engine_is_untouched(data_dir):
    """Without the cloud nothing changes: SQLite, no tenant, secrets allowed."""
    from printos.core import db, tenancy
    from printos.core.secrets import secrets_store
    from printos.modules import registry
    assert db.backend() is None and tenancy.current() is None
    db.init_db()
    assert registry.materials.create({"kind": "resin", "name": "x"})["id"] == 1
    secrets_store.set("printer:1:api_key", "abc")
    assert secrets_store.get("printer:1:api_key") == "abc"
