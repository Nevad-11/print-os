"""An organisation asks its members for a second factor: what stays closed without one, and what does not."""
import pytest

from printos_cloud import accounts, automations
from printos_cloud.access import READ

from .conftest import PASSWORD
from .test_account_security import clock, forget_attempts, turn_on  # noqa: F401
from .test_accounts import invite

pytestmark = pytest.mark.filterwarnings("ignore")


def ask(p, required=True, org=None, **proof):
    return p.http.put(f"/api/organizations/{org or p.org}/second-factor", json={"required": required, "password": PASSWORD} | proof)


def token(p):
    return next(iter(p.http.cookies.values()))


def test_who_decides(app, person, clock):  # noqa: F811
    ada, eve = person("ada"), person("eve")
    bob = invite(app, ada, "bob", "admin")
    assert ask(ada).status_code == 409                                  # not before having it: nobody closes the door on themself
    phone, _ = turn_on(ada, clock)
    assert ask(ada).status_code == 403                                  # a session left open is not enough
    assert ask(ada, code=phone.next(), password="wrong wrong wrong").status_code == 403
    assert ask(bob, org=ada.org).status_code == 403 and ask(eve, org=ada.org).status_code == 404 and ask(eve, org="nonsense").status_code == 404
    assert not ada.me()["organizations"][0]["factor_required"]
    forget_attempts(app)
    assert ask(ada, code=phone.next()).json() == {"without": 1}
    assert ada.me()["organizations"][0]["factor_required"]
    forget_attempts(app)
    assert ask(ada, required=False, code=phone.next()).status_code == 200
    assert not ada.me()["organizations"][0]["factor_required"]
    assert [x["action"] for x in ada.get("/cloud/security-log")][:2] == ["factor.optional", "factor.required"]


def test_what_stays_closed(app, person, clock):  # noqa: F811
    s, ada = app.state.service, person("ada")
    with s.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET plan = 'business'")
    bob, cat = invite(app, ada, "bob", "operator"), invite(app, ada, "cat", "viewer")
    own = bob.http.post("/api/organizations", json={"name": "Chez Bob"}).json()["id"]
    mine = bob.http.post("/api/workspaces", json={"organization_id": own, "name": "Garage"}).json()["id"]
    with s.db.tx() as c:
        c.execute("UPDATE cloud.users SET email_verified_at = now()")
        c.execute("UPDATE cloud.organization_members SET role = 'admin' WHERE organization_id = %s AND user_id = %s", (ada.org, cat.me()["user"]["id"]))

    def written_to():
        with s.db.tx() as c:
            return sorted(r["email"] for r in c.execute(automations._PEOPLE, {"ws": ada.ws}).fetchall())
    assert written_to() == ["ada@example.org", "bob@example.org", "cat@example.org"] and accounts.still_allowed(s, token(bob), ada.ws, READ)
    phone, _ = turn_on(ada, clock)
    s.mailer.sent.clear()
    assert ask(ada, code=phone.next()).json() == {"without": 2}
    assert sorted(m[0] for m in s.mailer.sent) == ["bob@example.org", "cat@example.org"] and "demande la double" in s.mailer.sent[0][1]

    # every page of the workspace, the ones already open included; their account and their own workspace are not touched
    for method, path in (("GET", "/cloud"), ("GET", "/printers"), ("GET", "/cloud/members"), ("GET", "/events"), ("POST", "/materials"), ("GET", "/cloud/export")):
        for p in (bob, cat):
            assert p.call(method, path, ada.ws, json={} if method == "POST" else None).status_code == 401, path
    assert not accounts.still_allowed(s, token(bob), ada.ws, READ)
    assert written_to() == ["ada@example.org"]
    locked = {w["id"]: (w["locked"], w["permissions"] == []) for w in bob.me()["workspaces"]}
    assert locked == {ada.ws: (True, True), mine: (False, False)}
    assert bob.call("GET", "/cloud", mine).status_code == 200
    assert cat.http.post("/api/workspaces", json={"organization_id": ada.org, "name": "Autre"}).status_code == 403
    assert bob.http.get("/api/me/export").status_code == 200
    people = {m["name"]: m["second_factor"] for m in ada.get("/cloud/members")["members"]}
    assert people == {"Ada": True, "Bob": False, "Cat": False}

    # turned on: the same role as before, at once
    turn_on(bob, clock)
    assert bob.call("GET", "/cloud", ada.ws).status_code == 200 and written_to() == ["ada@example.org", "bob@example.org"]
    forget_attempts(app)
    assert cat.call("GET", "/cloud", ada.ws).status_code == 401
    # no longer asked for
    assert ask(ada, required=False, code=phone.next()).status_code == 200
    assert cat.call("GET", "/cloud", ada.ws).status_code == 200


def test_nobody_is_locked_out_for_good(app, person, clock):  # noqa: F811
    """The owner loses the telephone, or turns it off: the workspace closes, and opens again with a new one."""
    ada = person("ada")
    phone, _ = turn_on(ada, clock)
    assert ask(ada, code=phone.next()).status_code == 200
    forget_attempts(app)
    assert ada.http.post("/api/me/factor/delete", json={"password": PASSWORD, "code": phone.next()}).status_code == 200
    assert ada.call("GET", "/cloud").status_code == 401 and ask(ada, required=False).status_code == 200      # the owner may also give it up
    assert ada.call("GET", "/cloud").status_code == 200


def test_the_log_and_the_list_say_it_only_to_those_who_manage(app, person):
    ada = person("ada")
    bob = invite(app, ada, "bob", "viewer")
    assert "second_factor" not in bob.get("/cloud/members")["members"][0]
