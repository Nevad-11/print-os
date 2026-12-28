import io
import time

import numpy as np
import pytest
import trimesh

from .conftest import drain


def _box_stl(size=(20, 20, 20)) -> bytes:
    buf = io.BytesIO()
    trimesh.creation.box(size).export(buf, file_type="stl")
    return buf.getvalue()


def _wait_job(client, job_id, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "error", "cancelled"):
            return j
        time.sleep(0.1)
    raise AssertionError("job timeout")


def test_auth_required(client):
    from fastapi.testclient import TestClient
    assert client.get("/api/health").json()["ok"]
    anon = TestClient(client.app)
    assert anon.get("/api/dashboard").status_code == 401
    assert anon.get("/api/dashboard?token=wrong").status_code == 401
    assert anon.get("/api/dashboard?token=test-token").status_code == 200


def test_printer_from_catalog(client):
    cat = client.get("/api/printers/catalog").json()
    saturn = next(c for c in cat if c["id"] == "elegoo-saturn-4-ultra-12k")
    assert saturn["build_x"] == 218.88 and saturn["power_w"] is None  # unknown values stay unknown
    r = client.post("/api/printers", json={
        "name": "Saturn", "kind": "resin", "manufacturer": "Elegoo", "model": saturn["model"],
        "catalog_id": saturn["id"], "build_x": saturn["build_x"], "build_y": saturn["build_y"],
        "build_z": saturn["build_z"], "specs": saturn["specs"],
        "connection": {"type": "sdcp", "host": "192.168.1.50"}})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    p = client.get(f"/api/printers/{pid}").json()
    assert p["catalog"]["id"] == saturn["id"]
    assert p["live"]["state"] in ("unmonitored", "connecting", "offline")
    assert client.post("/api/printers", json={"name": "x", "kind": "laser"}).status_code == 422
    key = client.put(f"/api/printers/{pid}/api-key", json={"value": "secret-abcdef1234"}).json()
    assert key == {"configured": True, "hint": "…1234"}
    assert "secret-abcdef1234" not in client.get(f"/api/printers/{pid}").text


def test_stock_low_and_notifications(client):
    m = client.post("/api/materials", json={"kind": "resin", "name": "Standard Grey", "brand": "Elegoo",
                                            "price": 30, "package_size": 1000, "quantity": 600,
                                            "low_stock_threshold": 200}).json()
    r = client.post(f"/api/materials/{m['id']}/stock", json={"delta": -450, "reason": "test"})
    assert r.json()["quantity"] == 150
    drain()
    notes = client.get("/api/notifications").json()
    assert any(n["title"] == "Stock bas" and "150" in n["body"] for n in notes["items"])
    detail = client.get(f"/api/materials/{m['id']}").json()
    assert [mv["delta"] for mv in detail["movements"]] == [-450, 600]


def test_print_lifecycle_deducts_stock_once(client):
    pr = client.post("/api/printers", json={"name": "Saturn", "kind": "resin", "power_w": 100}).json()
    m = client.post("/api/materials", json={"kind": "resin", "name": "R", "quantity": 1000, "price": 40,
                                            "package_size": 1000}).json()
    p = client.post("/api/prints", json={"name": "Figurine", "status": "printing", "printer_id": pr["id"],
                                         "material_id": m["id"]}).json()
    assert p["started_at"]
    done = client.patch(f"/api/prints/{p['id']}", json={"status": "success", "material_used": 42.5,
                                                         "duration_s": 7200}).json()
    assert done["ended_at"] and done["status"] == "success"
    # cost estimated with the workshop rates when the print ends (no electricity price set yet: material only)
    assert done["cost"]["automatic"] and done["cost"]["total_cost"] == pytest.approx(1.70)
    client.patch(f"/api/prints/{p['id']}", json={"result_notes": "parfait"})
    assert client.get(f"/api/materials/{m['id']}").json()["quantity"] == pytest.approx(957.5)
    drain()
    assert any(n["title"] == "Impression terminée" for n in client.get("/api/notifications").json()["items"])
    assert client.get(f"/api/printers/{pr['id']}").json()["hours_used"] == pytest.approx(2.0)
    cost = client.post(f"/api/prints/{p['id']}/cost", json={"electricity_price_kwh": 0.25}).json()
    # 42.5 ml * 0.04 = 1.70 ; 0.1 kW * 2 h * 0.25 = 0.05
    assert cost["total_cost"] == pytest.approx(1.75)
    st = client.get("/api/stats?days=7").json()
    assert st["by_status"]["success"] == 1 and st["success_rate"] == 1.0


def test_cost_calculator_warnings(client):
    m = client.post("/api/materials", json={"kind": "filament", "name": "PLA", "price": 20, "package_size": 1000,
                                            "density_g_cm3": 1.24}).json()
    pr = client.post("/api/printers", json={"name": "FDM", "kind": "fdm", "purchase_price": 500,
                                            "lifetime_hours": 5000}).json()
    c = client.post("/api/costs/calculate", json={"printer_id": pr["id"], "material_id": m["id"],
                                                  "model_volume_cm3": 10, "print_hours": 3,
                                                  "margin_pct": 50}).json()
    # 10 cm3 * 1.24 g = 12.4 g * 0.02 = 0.248 ; amortisation 0.1/h * 3 = 0.3
    assert c["material_quantity"] == pytest.approx(12.4)
    assert c["subtotal"] == pytest.approx(0.548)
    assert c["price_per_unit"] == pytest.approx(0.822)
    assert any("Puissance" in w for w in c["warnings"])
    assert not c["complete"]


def test_library_analysis_report_and_search(client):
    r = client.post("/api/models", files={"file": ("cube.stl", _box_stl(), "application/octet-stream")},
                    data={"name": "Cube test", "category": "Calibration", "tags": "cube, test"})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    dup = client.post("/api/models", files={"file": ("cube2.stl", _box_stl(), "application/octet-stream")}).json()
    assert dup["duplicate_of"] == mid
    assert client.post("/api/models", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    job = client.post(f"/api/models/{mid}/analyze", json={"min_wall_mm": 0.8}).json()
    j = _wait_job(client, job["id"])
    assert j["status"] == "done", j
    m = client.get(f"/api/models/{mid}").json()
    assert m["analysis"]["metrics"]["volume_cm3"] == pytest.approx(8.0)
    assert m["stats"]["printable"] is True
    assert client.get(f"/api/analysis/model-{mid}/overlays").status_code == 200
    rep = client.post(f"/api/models/{mid}/report").json()
    assert client.get(f"/api/reports/file/{rep['name']}").status_code == 200
    assert client.get("/api/reports/file/..%2Fprintos.db").status_code == 404
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    assert client.put(f"/api/models/{mid}/thumbnail", content=png).status_code == 200
    assert client.get(f"/api/models/{mid}/thumbnail").content == png
    hits = client.get("/api/search?q=calibr").json()
    assert any(h["kind"] == "model" and h["id"] == mid for h in hits)
    file = client.get(f"/api/models/{mid}/file")
    assert file.status_code == 200 and len(file.content) > 100


def test_search_tells_prints_of_the_same_name_apart(client):
    pid = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm"}).json()["id"]
    good = client.post("/api/prints", json={"name": "Boîtier", "status": "success", "printer_id": pid, "started_at": 1000, "ended_at": 2000}).json()["id"]
    bad = client.post("/api/prints", json={"name": "Boîtier", "status": "failed"}).json()["id"]
    hits = {h["id"]: h for h in client.get("/api/search?q=boitier").json()}
    assert hits[good]["print"] == {"status": "success", "at": 1000, "printer": "Neptune"}
    assert hits[bad]["print"]["status"] == "failed" and hits[bad]["print"]["printer"] is None and hits[bad]["print"]["at"] > 1000
    assert "{}" not in "".join(h["snippet"] for h in hits.values())                                        # an empty setting is not a word


def test_backup_restore_roundtrip(client):
    client.post("/api/materials", json={"kind": "resin", "name": "Avant", "quantity": 1})
    job = client.post("/api/backups").json()
    assert _wait_job(client, job["id"])["status"] == "done"
    name = client.get("/api/backups").json()[0]["name"]
    assert client.post(f"/api/backups/{name}/verify").json()["ok"]
    client.post("/api/materials", json={"kind": "resin", "name": "Après", "quantity": 1})
    assert len(client.get("/api/materials").json()) == 2
    res = client.post(f"/api/backups/{name}/restore").json()
    assert res["safety_backup"].endswith("before-restore.zip")
    names = [m["name"] for m in client.get("/api/materials").json()]
    assert names == ["Avant"]
    assert any(h["title"] == "Avant" for h in client.get("/api/search?q=avant").json())
    # corrupted archive is rejected
    bad = client.post("/api/backups/import", files={"file": ("x.zip", b"not a zip", "application/zip")})
    assert bad.status_code in (400, 500)


def test_automation_validation_and_schedule(client):
    items = client.get("/api/automations").json()["items"]
    assert any(a["name"] == "Alerte de stock bas" for a in items)
    bad = client.post("/api/automations", json={"name": "x", "trigger": {"type": "event", "event": "nope"},
                                                 "actions": [{"type": "notify"}]})
    assert bad.status_code == 400
    ok = client.post("/api/automations", json={
        "name": "Rapport stock", "trigger": {"type": "schedule", "every_minutes": 60},
        "actions": [{"type": "report", "report": "stock"}]})
    assert ok.status_code == 201
    run = client.post(f"/api/automations/{ok.json()['id']}/run").json()
    assert run["status"] == "ok" and "rapport stock-" in run["message"]
    from printos.modules.automation import Engine, render
    assert Engine.due({"every_minutes": 60}, None, 1000)
    assert not Engine.due({"every_minutes": 60}, 1000, 1000 + 59 * 60)
    assert render("{name} {__class__} {missing}", {"name": "A"}) == "A  "


def test_memory_crud(client):
    m = client.post("/api/memory", json={"content": "Résine grise : 2,5 s d'exposition validés", "category": "réglages"}).json()
    assert client.patch(f"/api/memory/{m['id']}", json={"pinned": True}).json()["pinned"] == 1
    assert any(h["kind"] == "memory" for h in client.get("/api/search?q=exposition").json())
    assert client.delete(f"/api/memory/{m['id']}").json() == {"deleted": m["id"]}


def test_bad_inputs_are_refused_not_crashing(client, data_dir):
    """Found by fuzzing: these inputs used to raise an internal error (HTTP 500)."""
    # path too long for the file system
    r = client.put("/api/settings/simulation", json={"ccx_path": "a" * 5000})
    assert r.status_code == 400
    # an explicit null in a memory patch keeps the stored value
    m = client.post("/api/memory", json={"content": "Buse 0.4 trempée", "pinned": True}).json()
    r = client.patch(f"/api/memory/{m['id']}", json={"content": "Buse 0.6", "pinned": None, "category": None})
    assert r.status_code == 200 and r.json()["pinned"] == 1 and r.json()["category"] == "general" and r.json()["content"] == "Buse 0.6"
    # attachment for a conversation that does not exist: 404 and nothing written
    r = client.post("/api/assistant/attachments?conversation_id=999", files={"file": ("x.txt", b"hello")})
    assert r.status_code == 404
    assert not any(p.is_file() for p in (data_dir / "attachments").rglob("*"))


def test_simulation_material_presets(client):
    from printos.simulation.fea import SimParams
    r = client.get("/api/simulation/presets")
    assert r.status_code == 200
    ps = {p["id"]: p for p in r.json()}
    assert {"pla", "petg", "abs", "asa", "pc", "pa", "tpu", "resin_standard", "resin_tough"} <= set(ps)
    for p in ps.values():
        # every profile is accepted by the solver parameters and says it is not a datasheet
        SimParams(youngs_modulus_mpa=p["youngs_modulus_mpa"], poisson_ratio=p["poisson_ratio"], strength_mpa=p["strength_mpa"])
        assert p["note"] and p["warning"]
    assert ps["pla"]["youngs_modulus_mpa"] > ps["tpu"]["youngs_modulus_mpa"]
    client.put("/api/settings/language", json={"language": "en"})
    en = {p["id"]: p for p in client.get("/api/simulation/presets").json()}
    assert en["resin_standard"]["name"] == "Standard resin"
    assert "not a datasheet" in en["pla"]["warning"]


def test_builtin_automation_texts_follow_the_language(client):
    from printos.core import i18n
    from printos.core.db import transaction
    from printos.modules import automation, registry
    # an older install stored the built-in automations translated in the language of its first start
    with transaction() as c:
        c.execute("UPDATE automations SET name = 'Print failure alert' WHERE name LIKE '%chec d''impression'")
    a = next(x for x in registry.automations.list(limit=100) if x["name"] == "Print failure alert")
    registry.automations.update(a["id"], {"actions": [{"type": "notify", "level": "error", "title": "Print interrupted",
                                                       "body": "{name} — {printer_name} ({status}) {failure_reason}"}]})
    i18n.set_lang("fr")
    names = [x["name"] for x in client.get("/api/automations").json()["items"]]
    assert "Alerte d'échec d'impression" in names and "Print failure alert" not in names
    automation.engine._action(registry.automations.get(a["id"])["actions"][0],
                              {"name": "Clip", "printer_name": "Neptune", "status": "failed", "failure_reason": None})
    n = client.get("/api/notifications").json()["items"][0]
    assert n["title"] == "Impression interrompue" and n["body"] == "Clip — Neptune (échouée)"
    i18n.set_lang("en")
    assert "Print failure alert" in [x["name"] for x in client.get("/api/automations").json()["items"]]
    # a text written by the user is kept as it is
    registry.automations.update(a["id"], {"name": "Mon alerte"})
    assert "Mon alerte" in [x["name"] for x in client.get("/api/automations").json()["items"]]


def test_printer_form_sends_only_editable_fields():
    """The printer form of the interface sends PRINTER_FIELDS only (the record carries camera, detected…
    that PrinterPatch refuses): the list must match the schema."""
    import re
    from pathlib import Path
    from printos.api.schemas import PrinterIn
    src = (Path(__file__).parents[2] / "frontend" / "src" / "pages" / "Printers.tsx").read_text(encoding="utf-8")
    m = re.search(r"const PRINTER_FIELDS = \[(.*?)\];", src, re.S)
    assert m, "PRINTER_FIELDS not found in Printers.tsx"
    assert set(re.findall(r'"(\w+)"', m.group(1))) == set(PrinterIn.model_fields)


def test_stylesheet_braces_balanced():
    """A stray brace in styles.css silently drops the rule after it (it once disabled the violet colour)."""
    import re
    from pathlib import Path
    css = (Path(__file__).parents[2] / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r'"(?:[^"\\]|\\.)*"', '""', css)
    depth = 0
    for n, line in enumerate(css.splitlines(), 1):
        for ch in line:
            depth += {"{": 1, "}": -1}.get(ch, 0)
            assert depth >= 0, f"unmatched '}}' near line {n} (comments removed)"
    assert depth == 0, "unclosed '{' in styles.css"


def test_automation_webhook_and_reports(client):
    """On the desktop a webhook leaves at once, to any address the person chose, and each failure is said."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got, answer = [], [200]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(answer[0])
            self.end_headers()

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    a = client.post("/api/automations", json={"name": "Rapport", "trigger": {"type": "schedule", "every_minutes": 1}, "actions": [
        {"type": "webhook", "url": f"http://127.0.0.1:{server.server_port}/"}, {"type": "report", "report": "stock"}, {"type": "report", "report": "stock"}]}).json()
    r = client.post(f"/api/automations/{a['id']}/run").json()
    assert r["status"] == "ok" and got == [{"source": "PRINT OS", "event": "manual", "name": "Test manuel", "printer_name": "—"}]
    names = [m.split()[-1] for m in r["message"].split(" | ")[1:]]
    assert len(set(names)) == 2 and all(client.get(f"/api/reports/file/{n}").status_code == 200 for n in names)
    answer[0] = 500
    before = client.get("/api/notifications").json()["unread"]
    for _ in range(2):
        assert client.post(f"/api/automations/{a['id']}/run").json()["status"] == "error"
    failed = [n for n in client.get("/api/notifications").json()["items"] if n["title"] == "Automatisation en échec : Rapport"]
    assert len(failed) == 2 and client.get("/api/notifications").json()["unread"] > before
    assert "email" not in client.get("/api/automations").json()["action_types"] and "bridge.offline" not in client.get("/api/automations").json()["event_types"]
    server.shutdown()
