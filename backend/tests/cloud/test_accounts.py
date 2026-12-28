"""Accounts, sessions, roles, invitations, limits."""
import re
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from .conftest import HEADERS, PASSWORD, Person


def last_link(app, purpose):
    for _, _, body in reversed(app.state.service.mailer.sent):
        if m := re.search(rf"/#/{purpose}\?token=([\w-]+)", body):
            return m[1]
    raise AssertionError(f"no {purpose} e-mail")


def browser(app):
    from fastapi.testclient import TestClient
    return TestClient(app, headers=HEADERS)


def test_sign_up_in_and_out(app, server, person):
    ada = person("ada")
    me = ada.me()
    assert me["user"]["email"] == "ada@example.org" and not me["user"]["verified"] and me["user"]["lang"] == "fr"
    assert [w["name"] for w in me["workspaces"]] == ["Atelier ada"] and me["workspaces"][0]["role"] == "admin"
    cookie = ada.http.cookies.get("printos_dev")
    b = browser(app)
    b.cookies.set("printos_dev", cookie)
    assert b.get("/api/me").status_code == 200
    assert ada.http.post("/api/auth/logout").status_code == 200
    assert b.get("/api/me").status_code == 401                 # ended on the server, not only in the browser
    for email, password in (("ada@example.org", "wrong wrong wrong"), ("nobody@example.org", PASSWORD)):
        r = b.post("/api/auth/login", json={"email": email, "password": password})
        assert (r.status_code, r.json()["detail"]) == (401, "Adresse ou mot de passe incorrect.")
    r = b.post("/api/auth/login", json={"email": " ADA@example.org ", "password": PASSWORD})
    assert r.status_code == 200
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=lax" in c
    r = b.post("/api/auth/signup", json={"email": "Ada@Example.org", "password": PASSWORD, "name": "x"})
    assert r.status_code == 409
    for bad in ({"email": "pas une adresse"}, {"password": "court"}, {"name": ""}, {"admin": True}):
        r = b.post("/api/auth/signup", json={"email": "x@example.org", "password": PASSWORD, "name": "x"} | bad)
        assert r.status_code == 422 and "court" not in r.json()["detail"].replace("trop court", ""), bad


def test_nothing_secret_is_stored_in_clear(app, person):
    ada = person("ada")
    token = ada.http.cookies.get("printos_dev")
    with app.state.service.db.tx() as c:
        stored = str(c.execute("SELECT * FROM cloud.users").fetchall()) + str(c.execute("SELECT * FROM cloud.sessions").fetchall()) \
            + str(c.execute("SELECT * FROM cloud.user_tokens").fetchall())
    assert PASSWORD not in stored and token not in stored and last_link(app, "verify") not in stored
    assert "$argon2id$" in stored


def test_forged_requests_are_refused(app, person):
    ada = person("ada")
    path = f"/api/w/{ada.ws}/materials"
    body = {"kind": "resin", "name": "x"}
    ada.http.headers.pop("X-PrintOS-Request")
    assert ada.http.post(path, json=body).status_code == 403
    ada.http.headers["X-PrintOS-Request"] = "1"
    assert ada.http.post(path, json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert ada.http.post(path, json=body, headers={"Origin": "http://testserver"}).status_code == 201
    r = ada.http.get("/api/me")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store" and "default-src 'none'" in r.headers["content-security-policy"]


def test_too_many_attempts(app, server, person):
    person("ada")
    left = 600 - time.time() % 600        # attempts are counted per ten minutes of the clock: not across two of them
    if left < 20:
        time.sleep(left + 0.5)
    b = browser(app)
    codes = [b.post("/api/auth/login", json={"email": "ada@example.org", "password": "wrong wrong wrong"}).status_code for _ in range(12)]
    assert codes == [401] * 10 + [429] * 2
    r = b.post("/api/auth/login", json={"email": "ada@example.org", "password": PASSWORD})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # who keeps failing does not keep out the person themselves, who is elsewhere
    assert TestClient(app, headers=HEADERS, client=("198.51.100.7", 1)).post("/api/auth/login", json={"email": "ada@example.org", "password": PASSWORD}).status_code == 200


def test_attempts_are_counted_by_subscriber(app, server):
    """By IPv6 everybody holds a whole network: changing address inside it is not being someone else."""
    def ask(address: str) -> int:
        return TestClient(app, headers=HEADERS, client=(address, 1)).post("/api/auth/forgot", json={"email": f"{uuid.uuid4().hex}@example.org"}).status_code
    left = 3600 - time.time() % 3600
    if left < 20:
        time.sleep(left + 0.5)
    assert [ask(f"2001:db8:1:2::{n:x}") for n in range(1, 12)] == [200] * 10 + [429]
    assert ask("2001:db8:1:2:ffff:ffff:ffff:ffff") == 429 and ask("2001:db8:1:3::1") == 200 and ask("198.51.100.7") == 200


def test_verify_and_reset(app, person):
    ada = person("ada")
    token = last_link(app, "verify")
    b = browser(app)
    assert b.post("/api/auth/verify", json={"token": token}).status_code == 200
    assert b.post("/api/auth/verify", json={"token": token}).status_code == 400          # once
    assert ada.me()["user"]["verified"]
    before = len(app.state.service.mailer.sent)
    assert b.post("/api/auth/forgot", json={"email": "nobody@example.org"}).json() == b.post("/api/auth/forgot", json={"email": "ada@example.org"}).json()
    assert len(app.state.service.mailer.sent) == before + 1
    token = last_link(app, "reset")
    assert b.post("/api/auth/verify", json={"token": token}).status_code == 400          # a link serves its own purpose only
    assert b.post("/api/auth/reset", json={"token": token, "password": "another long password"}).status_code == 200
    assert ada.http.get("/api/me").status_code == 401                                    # every session ended
    assert b.post("/api/auth/login", json={"email": "ada@example.org", "password": PASSWORD}).status_code == 401
    assert b.post("/api/auth/login", json={"email": "ada@example.org", "password": "another long password"}).status_code == 200


def test_sessions_password_export_delete(app, person):
    ada = person("ada")
    b = browser(app)
    b.post("/api/auth/login", json={"email": "ada@example.org", "password": PASSWORD})
    s = ada.http.get("/api/me/sessions").json()
    assert len(s) == 2 and sum(x["current"] for x in s) == 1
    ada.http.delete(f"/api/me/sessions/{next(x['id'] for x in s if not x['current'])}")
    assert b.get("/api/me").status_code == 401
    assert ada.http.post("/api/me/password", json={"current": "nope", "password": "another long password"}).status_code == 403
    assert ada.http.post("/api/me/password", json={"current": PASSWORD, "password": "another long password"}).status_code == 200
    assert ada.http.get("/api/me").status_code == 200
    e = ada.http.get("/api/me/export").json()
    assert e["account"]["email"] == "ada@example.org" and "argon2" not in str(e) and e["workspaces"] == [] and e["organizations"][0]["role"] == "owner"
    ada.post("/materials", {"kind": "resin", "name": "x"})
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 403
    assert ada.http.post("/api/me/delete", json={"password": "another long password"}).status_code == 200
    with app.state.service.db.tx(workspace=ada.ws) as c:
        for t in ("cloud.users", "cloud.organizations", "cloud.workspaces", "cloud.sessions", "workshop.materials"):
            assert c.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] == 0, t
        assert "ada@example.org" not in str(c.execute("SELECT * FROM cloud.security_log").fetchall())


def invite(app, host, name, role):
    r = host.call("POST", "/cloud/invitations", json={"email": f"{name}@example.org", "role": role})
    assert r.status_code == 201, r.text
    guest = Person(app, name, workspace=None)
    r = guest.http.post("/api/invitations/accept", json={"token": r.json()["link"].split("token=")[1]})
    assert r.status_code == 200, r.text
    guest.ws = r.json()["workspace_id"]
    return guest


def test_invitation(app, person, plan):
    ada, eve = person("ada"), person("eve")
    plan(ada.org, "pro")
    r = ada.call("POST", "/cloud/invitations", json={"email": "Bob@example.org", "role": "operator"})
    token = r.json()["link"].split("token=")[1]
    assert eve.http.post("/api/invitations/show", json={"token": token}).json() == {
        "email": "Bob@example.org", "role": "operator", "workspace": "Atelier ada", "organization": "Ada"}
    assert eve.http.post("/api/invitations/accept", json={"token": token}).status_code == 403      # sent to someone else
    bob = person("bob", workspace=None)
    assert bob.http.post("/api/invitations/accept", json={"token": token}).status_code == 200
    assert bob.http.post("/api/invitations/accept", json={"token": token}).status_code == 404      # once
    assert [(w["name"], w["role"]) for w in bob.me()["workspaces"]] == [("Atelier ada", "operator")]
    people = ada.get("/cloud/members")
    assert {(m["email"], m["role"]) for m in people["members"]} == {("ada@example.org", "admin"), ("bob@example.org", "operator")} and not people["invitations"]
    assert "email" not in bob.get("/cloud/members", ada.ws)["members"][0]
    bob_id = next(m["id"] for m in people["members"] if m["role"] == "operator")
    # removed: refused at the very next request
    assert ada.call("DELETE", f"/cloud/members/{bob_id}").status_code == 200
    assert bob.call("GET", "/materials", ada.ws).status_code == 404
    assert [o["name"] for o in bob.me()["organizations"]] == ["Bob"]


def test_roles(app, person, plan):
    """Every engine route opened in the cloud, for every role."""
    from printos_cloud.access import ROLES
    from printos_cloud.modules import policy
    ada = person("ada")
    plan(ada.org, "business")
    guests = {r: invite(app, ada, r, r) for r in ("viewer", "operator")} | {"admin": ada}
    n = 0
    for (method, path), (_, permission) in policy().items():
        for role, who in guests.items():
            if role == "admin" and method != "GET":
                continue
            r = who.call(method, re.sub(r"\{[^}]+\}", "999", path), json={})
            assert (r.status_code == 403) == (permission not in ROLES[role]), (role, method, path, r.status_code)
            n += 1
    assert n > 120
    viewer, operator = guests["viewer"], guests["operator"]
    for who in (viewer, operator):
        for method, path in (("POST", "/printers"), ("PATCH", "/cloud"), ("POST", "/cloud/bridges/codes"), ("POST", "/cloud/invitations"),
                             ("POST", "/cloud/delete"), ("GET", "/cloud/export"), ("GET", "/cloud/security-log")):
            r = who.call(method, path, json={"name": "Atelier ada", "kind": "fdm", "email": "x@example.org", "role": "admin"})
            assert r.status_code == 403, (method, path, r.text)
    # nobody raises their own role
    me = viewer.me()["user"]["id"]
    assert viewer.call("PATCH", f"/cloud/members/{me}", json={"role": "admin"}).status_code == 403
    r = viewer.http.post("/api/workspaces", json={"organization_id": ada.org, "name": "x"})
    assert r.status_code == 403


def test_limits_are_checked_by_the_server(app, person, plan):
    from concurrent.futures import ThreadPoolExecutor
    ada = person("ada")
    r = ada.http.post("/api/workspaces", json={"organization_id": ada.org, "name": "Deuxième"})
    assert r.status_code == 402 and "Découverte" in r.json()["detail"]
    with ThreadPoolExecutor(8) as pool:       # simultaneous requests do not go past the limit
        codes = list(pool.map(lambda i: ada.call("POST", "/printers", json={"name": f"P{i}", "kind": "fdm"}).status_code, range(8)))
    assert sorted(codes) == [201] * 3 + [402] * 5
    assert len(ada.get("/printers")) == 3
    assert ada.get("/cloud")["usage"]["printers"] == 3
    plan(ada.org, "pro")
    assert ada.call("POST", "/printers", json={"name": "P9", "kind": "fdm"}).status_code == 201
    plan(ada.org, "free")                     # going down never deletes: only additions stop
    assert len(ada.get("/printers")) == 4 and ada.call("POST", "/printers", json={"name": "P10", "kind": "fdm"}).status_code == 402


def test_the_free_plan_is_not_multiplied(app, person, plan):
    from concurrent.futures import ThreadPoolExecutor
    ada = person("ada")
    with ThreadPoolExecutor(6) as pool:       # one more than the personal one, however many are asked for at once
        answers = list(pool.map(lambda i: ada.http.post("/api/organizations", json={"name": f"O{i}"}), range(6)))
    assert sorted(r.status_code for r in answers) == [201] + [402] * 5
    assert "Découverte" in next(r for r in answers if r.status_code == 402).json()["detail"]
    plan(ada.org, "pro")                      # whoever pays for one may have another
    assert ada.http.post("/api/organizations", json={"name": "Suivante"}).status_code == 201
    assert ada.http.post("/api/organizations", json={"name": "Encore"}).status_code == 402


def test_a_code_or_an_invitation_serves_once_even_at_the_same_instant(app, server, person):
    from concurrent.futures import ThreadPoolExecutor
    from .test_link import Bridge
    ada, bob = person("ada"), person("bob")
    code = ada.post("/cloud/bridges/codes")["code"]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: Bridge(server, code).r.status_code, range(8)))
    assert sorted(codes) == [200] + [404] * 7 and len(ada.get("/cloud/bridges")) == 1
    token = ada.post("/cloud/invitations", {"email": bob.email, "role": "viewer"})["link"].split("token=")[1]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: bob.http.post("/api/invitations/accept", json={"token": token}).status_code, range(8)))
    assert sorted(codes) == [200] + [404] * 7 and len(ada.get("/cloud/members")["members"]) == 2


def test_addresses_and_secrets_stay_in_the_workshop(app, person):
    ada = person("ada")
    for conn in ({"type": "moonraker", "base_url": "http://192.168.1.10"}, {"type": "sdcp", "host": "192.168.1.11"}):
        r = ada.call("POST", "/printers", json={"name": "x", "kind": "fdm", "connection": conn})
        assert r.status_code == 422, r.text
    p = ada.post("/printers", {"name": "x", "kind": "fdm"})
    assert ada.call("PATCH", f"/printers/{p['id']}", json={"connection": {"type": "sdcp", "host": "10.0.0.1"}}).status_code == 422
    assert ada.call("PUT", f"/printers/{p['id']}/api-key", json={"api_key": "x"}).status_code == 404
    with app.state.service.db.tx(workspace=ada.ws) as c, pytest.raises(Exception, match="connection_stays_local"):
        c.execute("UPDATE workshop.printers SET connection = '{\"type\":\"sdcp\",\"host\":\"10.0.0.1\"}'")


def test_workspace_deletion(app, person):
    ada = person("ada")
    ada.post("/materials", {"kind": "resin", "name": "x"})
    assert ada.call("POST", "/cloud/delete", json={"name": "autre"}).status_code == 400
    assert ada.call("POST", "/cloud/delete", json={"name": "Atelier ada"}).status_code == 200
    assert ada.call("GET", "/materials").status_code == 404
    with app.state.service.db.tx(workspace=ada.ws) as c:
        assert c.execute("SELECT count(*) AS n FROM workshop.materials").fetchone()["n"] == 0


@pytest.mark.parametrize("mode", ["closed", "invite"])
def test_closed_sign_up(settings, mode):
    from fastapi.testclient import TestClient
    from printos_cloud.app import create_app
    with TestClient(create_app(settings.model_copy(update={"signup": mode})), headers=HEADERS) as c:
        r = c.post("/api/auth/signup", json={"email": "x@example.org", "password": PASSWORD, "name": "x"})
        assert r.status_code == 403


def test_public_addresses(settings):
    """What a visitor is given to follow: only what was set, and never an address that is not one."""
    from fastapi.testclient import TestClient
    from pydantic import ValidationError
    from printos_cloud.app import create_app
    from printos_cloud.config import CloudSettings

    def told(**given):
        with TestClient(create_app(settings.model_copy(update=given)), headers=HEADERS) as c:
            return c.get("/api/auth/config").json()["links"]
    assert told() == {}
    assert told(terms_url="https://example.org/terms", contact_url="mailto:hello@example.org") == {"terms": "https://example.org/terms", "contact": "mailto:hello@example.org"}
    base = {"env": "development", "database_url": "postgresql://a@db/x", "public_url": "http://127.0.0.1:8790"}
    assert CloudSettings(**base, download_url=" https://example.org/get ").links == {"download": "https://example.org/get"}
    for bad in ({"terms_url": "javascript:alert(1)"}, {"download_url": "http://example.org"}, {"privacy_url": "mailto:hello@example.org"}, {"contact_url": "hello@example.org"}, {"download_url": "https://"}):
        with pytest.raises(ValidationError):
            CloudSettings(**base, **bad)


def test_production_settings_are_checked():
    from pydantic import ValidationError
    from printos_cloud.config import CloudSettings
    ok = {"env": "production", "database_url": "postgresql://a@db/x", "public_url": "https://app.example.org", "mailer": "smtp", "smtp_host": "mail.example.org",
          "mail_from": "x@example.org"}
    assert CloudSettings(**ok).cookie_name.startswith("__Host-")
    for bad in ({"public_url": "http://app.example.org"}, {"mailer": "log"}):
        with pytest.raises(ValidationError):
            CloudSettings(**(ok | bad))
