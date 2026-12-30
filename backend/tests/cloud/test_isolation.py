"""One person can never read or change what belongs to another workspace, whatever the request.

Three independent walls are tested separately: membership (API), the workspace of the transaction (engine
queries), and PostgreSQL itself (row-level security, foreign keys), which holds even if the first two fail."""
import json
import re
import threading
import time

import psycopg
import pytest

from .conftest import APP, OWNER, HEADERS, url_for

NOBODY = "00000000-0000-4000-8000-000000000000"


def workspace_routes(app):
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/w/{workspace_id}"):
            for m in methods:
                yield m.upper(), re.sub(r"\{(?!workspace_id)[^}]+\}", "1", path)


def test_every_workspace_route_refuses_a_stranger(person, app, server):
    from fastapi.testclient import TestClient
    ada, eve = person("ada"), person("eve")
    routes = list(workspace_routes(app))
    assert len(routes) > 60
    anonymous = TestClient(app, headers=HEADERS)
    for method, path in routes:
        hers = eve.http.request(method, path.replace("{workspace_id}", ada.ws), json={})
        none = eve.http.request(method, path.replace("{workspace_id}", NOBODY), json={})
        # same answer for "not yours" and "does not exist": existence is not revealed
        assert (hers.status_code, hers.json()) == (404, {"detail": "Espace de travail introuvable"}), (method, path)
        assert (none.status_code, none.json()) == (hers.status_code, hers.json())
        assert anonymous.request(method, path.replace("{workspace_id}", ada.ws), json={}).status_code == 401, (method, path)
    for odd in ("", "x", ada.ws.upper(), ada.ws + "%00", f"{ada.ws}'--", "../" + ada.ws):
        assert eve.http.get(f"/api/w/{odd}/materials").status_code in (404, 401), odd


def fill(who):
    p = who.post("/printers", {"name": f"Imprimante {who.name}", "kind": "resin"})
    m = who.post("/materials", {"kind": "resin", "name": f"Résine {who.name}", "quantity": 500, "low_stock_threshold": 600})
    c = who.post("/consumables", {"name": f"FEP {who.name}", "quantity": 1})
    pr = who.post("/prints", {"name": f"Figurine {who.name}", "status": "success", "printer_id": p["id"], "material_id": m["id"], "material_used": 10})
    f = who.post("/profiles", {"name": f"Profil {who.name}", "printer_id": p["id"], "material_id": m["id"]})
    t = who.post("/maintenance/tasks", {"printer_id": p["id"], "name": f"Nettoyage {who.name}", "metric": "prints", "interval": 1})
    g = who.post("/postprocess/timers", {"print_id": pr["id"], "steps": [{"step": "wash", "duration_s": 600}]})
    preset = who.post("/postprocess/presets", {"name": f"Lavage {who.name}", "step": "wash", "duration_s": 60})
    q = who.post("/queue", {"name": f"Buste {who.name}", "printer_id": p["id"], "material_id": m["id"], "duration_estimate_s": 7200, "quantity": 2})
    r = who.call("POST", f"/queue/{q['id']}/file", files={"file": (f"{who.name}.ctb", f"couches de {who.name}".encode())})
    assert r.status_code == 200, r.text
    au = who.post("/automations", {"name": f"Alerte {who.name}", "trigger": {"type": "event", "event": "stock.low"},
                                   "actions": [{"type": "report", "report": "stock"}, {"type": "notify", "title": f"Stock de {who.name}"}]})
    assert who.post(f"/automations/{au['id']}/run")["status"] == "ok"
    r = who.call("PUT", "/planner/settings", json=who.get("/planner/settings") | {
        "presence": {str(d): [{"start": "00:00", "end": "24:00"}] for d in range(7)}, "absences": []})
    assert r.status_code == 200, r.text
    return {"printers": p["id"], "materials": m["id"], "consumables": c["id"], "prints": pr["id"], "profiles": f["id"],
            "maintenance/tasks": t["id"], "postprocess/presets": preset["id"], "queue": q["id"], "group": g,
            "automations": au["id"], "report": who.get(f"/automations/{au['id']}/runs")[0]["message"].split(" | ")[0].split()[-1]}


def everything(who, ws=None):
    paths = ("/printers", "/materials", "/consumables", "/prints", "/profiles", "/maintenance/tasks", "/maintenance/log", "/postprocess/presets",
             "/postprocess/timers?active=false", "/postprocess/todo", "/dashboard", "/notifications", "/cloud/members", "/cloud/bridges",
             "/cloud/security-log", "/cloud/export", "/queue?include_finished=true", "/planner/settings", "/planner/plan", "/jobs", "/automations", "/search?q=resine", "/search?q=figurine", "/search?q=imprimante")
    return {p: who.get(p, ws) for p in paths}


def without_time(x):
    """The same answer, minus what passes by itself (time left on a timer)."""
    if isinstance(x, dict):
        return {k: without_time(v) for k, v in x.items() if k not in ("remaining_s", "server_time", "now")}
    return [without_time(v) for v in x] if isinstance(x, list) else x


def test_someone_elses_ids_do_not_exist(person):
    ada, eve = person("ada"), person("eve")
    a, e = fill(ada), fill(eve)
    before = everything(ada)
    text = json.dumps(everything(eve))
    assert re.findall(r"(?i)\bada\b.{20}", text) == [] and re.search(r"(?i)\beve\b", text)      # not "hebdomadaire"
    assert "Buste eve" in json.dumps(everything(eve)["/planner/plan"]["jobs"])
    for kind in ("printers", "materials", "consumables", "prints", "profiles", "maintenance/tasks", "postprocess/presets", "queue", "automations"):
        assert a[kind] != e[kind]
        for method, body in (("GET", None), ("PATCH", {"name": "volé"}), ("DELETE", None)):
            r = eve.call(method, f"/{kind}/{a[kind]}", json=body)
            assert r.status_code in (404, 405, 422) or (method == "DELETE" and r.status_code == 200), (method, kind, r.text)
    # references to her things from mine
    for path, body in (("/prints", {"name": "x", "status": "planned", "printer_id": a["printers"]}),
                       ("/prints", {"name": "x", "status": "planned", "material_id": a["materials"]}),
                       ("/profiles", {"name": "x", "printer_id": a["printers"]}),
                       ("/queue", {"name": "x", "printer_id": a["printers"]}),
                       ("/queue", {"name": "x", "kind": "resin", "material_id": a["materials"]}),
                       ("/planner/pins", {"item_id": a["queue"], "printer_id": e["printers"], "start_at": time.time() + 7200}),
                       ("/planner/pins", {"item_id": e["queue"], "printer_id": a["printers"], "start_at": time.time() + 7200}),
                       (f"/queue/{a['queue']}/launch", {"printer_id": a["printers"], "mode": "manual"}),
                       (f"/queue/{e['queue']}/launch", {"printer_id": a["printers"], "mode": "manual"}),
                       ("/maintenance/tasks", {"printer_id": a["printers"], "name": "x", "metric": "prints", "interval": 1}),
                       ("/postprocess/timers", {"print_id": a["prints"], "steps": [{"step": "wash", "duration_s": 1}]})):
        r = eve.call("POST", path, json=body)
        assert r.status_code in (400, 404), (path, r.status_code, r.text)
    for path in (f"/materials/{a['materials']}/stock", f"/maintenance/tasks/{a['maintenance/tasks']}/done", f"/prints/{a['prints']}/cost",
                 f"/printers/{a['printers']}/command/stop", f"/printers/{a['printers']}/reconnect", f"/printers/{a['printers']}/events",
                 f"/postprocess/todo/{a['prints']}/dismiss", f"/queue/{a['queue']}/reset", f"/queue/{a['queue']}/split", f"/queue/{a['queue']}/finish"):
        r = eve.call("POST", path, json={"delta": -5, "reason": "x", "message": "x"})
        assert r.status_code in (400, 404, 409, 422), (path, r.status_code, r.text)
    assert eve.call("POST", f"/queue/{a['queue']}/file", files={"file": ("x.ctb", b"x")}).status_code in (400, 404)
    assert eve.call("DELETE", f"/queue/{a['queue']}/file").status_code in (400, 404)
    assert eve.call("GET", f"/printers/{a['printers']}/files/capabilities").status_code == 404
    for method, path in (("POST", f"/automations/{a['automations']}/run"), ("PATCH", f"/automations/{a['automations']}")):
        assert eve.call(method, path, json={"enabled": False}).status_code == 404
    assert eve.get(f"/automations/{a['automations']}/runs") == []
    assert ada.call("GET", f"/reports/file/{a['report']}").status_code == 200
    r = eve.call("GET", f"/reports/file/{a['report']}")          # both can have a report of the same second
    assert r.status_code == 404 or "Résine ada" not in r.text
    eve.call("POST", "/queue/reorder", json={"ids": [a["queue"], e["queue"]]})
    eve.call("POST", "/planner/apply", json={"assign_printers": True})
    eve.call("DELETE", "/planner/pins")
    eve.call("POST", "/notifications/read-all")
    eve.call("DELETE", "/notifications")
    after = everything(ada)
    for x in (before, after):
        x["/cloud/export"].pop("exported_at")
        x.pop("/cloud/security-log")                # her own two exports are in it
        plan = x["/planner/plan"]                   # its times move with the clock
        x["/planner/plan"] = (plan["pins"], [(j["name"], j["printer_id"], j["item_id"]) for j in plan["jobs"]])
    differs = [p for p in before if without_time(before[p]) != without_time(after[p])]
    assert differs == [], [(before[p], after[p]) for p in differs]


def test_live_messages_stay_in_their_workspace(person):
    from printos.core import tenancy
    from printos.core.events import bus
    ada, eve = person("ada"), person("eve")
    seen = {}

    class Screen:
        def __init__(self, name):
            self.name = name
            seen[name] = []

        def put_nowait(self, m):
            seen[self.name].append(m)
    service = ada.http.app.state.service
    for who in (ada, eve):
        with tenancy.use(service.tenant(who.ws, "fr")):
            bus.open_stream(Screen(who.name))
    ada.post("/printers", {"name": "Secrète", "kind": "fdm"})
    m = ada.post("/materials", {"kind": "filament", "name": "PLA", "quantity": 300, "low_stock_threshold": 200})
    ada.call("POST", f"/materials/{m['id']}/stock", json={"delta": -200, "reason": "x"})
    bus.drain()
    assert seen["ada"] and not seen["eve"]


# ------------------------------------------------------------------ PostgreSQL alone

@pytest.fixture()
def two(person):
    ada, eve = person("ada"), person("eve")
    return ada, eve, fill(ada), fill(eve)


def tables(c):
    return [r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'workshop'")]


def test_database_hides_other_workspaces(two, database):
    ada, eve, a, _ = two
    with psycopg.connect(url_for(database, APP), autocommit=True) as c:
        names = tables(c)
        assert len(names) > 25
        for t in names:         # no workspace chosen: nothing at all
            assert c.execute(f"SELECT count(*) FROM workshop.{t}").fetchone()[0] == 0, t
        c.execute("SELECT set_config('app.workspace_id', %s, false)", (eve.ws,))
        for t in names:
            others = c.execute(f"SELECT count(*) FROM workshop.{t} WHERE workspace_id <> %s", (eve.ws,)).fetchone()[0]
            assert others == 0, t
        assert c.execute("UPDATE workshop.materials SET quantity = 0 WHERE id = %s", (a["materials"],)).rowcount == 0
        assert c.execute("DELETE FROM workshop.materials WHERE id = %s", (a["materials"],)).rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):       # writing into another workspace
            c.execute("INSERT INTO workshop.materials(workspace_id, kind, name, created_at, updated_at) VALUES (%s, 'resin', 'x', 0, 0)", (ada.ws,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):       # moving a row there
            c.execute("UPDATE workshop.materials SET workspace_id = %s", (ada.ws,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation):         # pointing at one of its rows
            c.execute("INSERT INTO workshop.prints(name, status, printer_id, created_at, updated_at) VALUES ('x', 'planned', %s, 0, 0)", (a["printers"],))


def test_messages_to_send_stay_in_their_workspace(two, database, app):
    ada, eve, a, _ = two
    app.state.service.automations.stop()
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.users SET email_verified_at = now()")
    for who in (ada, eve):
        x = who.post("/automations", {"name": "x", "trigger": {"type": "event", "event": "stock.low"}, "actions": [{"type": "email", "title": f"Secret de {who.name}"}]})
        assert who.post(f"/automations/{x['id']}/run")["status"] == "pending"
    with psycopg.connect(url_for(database, APP), autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM cloud.outgoing").fetchone()[0] == 0
        c.execute("SELECT set_config('app.workspace_id', %s, false)", (eve.ws,))
        assert "Secret de ada" not in str(c.execute("SELECT * FROM cloud.outgoing").fetchall()) and c.execute("SELECT count(*) FROM cloud.outgoing").fetchone()[0] == 1
        assert c.execute("UPDATE cloud.outgoing SET done_at = now() WHERE workspace_id = %s", (ada.ws,)).rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO cloud.outgoing(workspace_id, run_id, kind, content) VALUES (%s, 1, 'webhook', '{}')", (ada.ws,))
        # the function that finds the next one tells only which it is
        row = c.execute("SELECT * FROM cloud.next_outgoing('email', 60)").fetchone()
        assert len(row) == 2


def test_service_role_cannot_lift_the_protections(database):
    with psycopg.connect(url_for(database, APP), autocommit=True) as c:
        for sql in ("ALTER TABLE workshop.materials DISABLE ROW LEVEL SECURITY", "DROP POLICY own_workspace ON workshop.materials",
                    "SET ROLE printos_test_owner", "TRUNCATE workshop.materials", "DELETE FROM cloud.security_log",
                    "UPDATE cloud.security_log SET action = 'x'", "DELETE FROM public.printos_migrations", "CREATE TABLE workshop.x (a int)"):
            with pytest.raises(psycopg.Error):
                c.execute(sql)
        assert c.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()[0] is False
        everywhere = c.execute("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'workshop' "
                               "AND c.relkind = 'r' AND NOT (relrowsecurity)").fetchall()
        assert everywhere == []


def test_service_refuses_a_dangerous_role(settings, database):
    from printos_cloud.app import create_app
    from fastapi.testclient import TestClient
    for user in (OWNER, None):
        s = settings.model_copy(update={"database_url": url_for(database, user)})
        with pytest.raises(RuntimeError):
            with TestClient(create_app(s)):
                pass


def test_threads_do_not_mix_workspaces(person):
    """Many people at once on the same pool of connections."""
    people = [person(n) for n in ("ada", "bob", "eve", "zoe")]
    for p in people:
        p.post("/materials", {"kind": "resin", "name": f"Résine {p.name}", "quantity": 1000})
    wrong = []

    def work(p):
        for _ in range(25):
            names = {m["name"] for m in p.get("/materials")}
            if names != {f"Résine {p.name}"}:
                wrong.append((p.name, names))
            mid = p.get("/materials")[0]["id"]
            p.call("POST", f"/materials/{mid}/stock", json={"delta": -1, "reason": "x"})
    threads = [threading.Thread(target=work, args=(p,)) for p in people for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not wrong
    assert [p.get("/materials")[0]["quantity"] for p in people] == [925] * 4
