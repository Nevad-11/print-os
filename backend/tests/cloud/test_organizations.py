"""An organisation: its name, a second owner, who pays, who leaves. There is always an owner."""
import threading

import pytest

from .conftest import PASSWORD
from .test_accounts import invite

pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture()
def team(app, person):
    """An organisation with an owner, a member who works, one who reads."""
    ada = person("ada")
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET plan = 'business'")
    return ada, invite(app, ada, "bob", "operator"), invite(app, ada, "cat", "viewer")


def me(p):
    return p.me()["user"]["id"]


def role(p, who, to, org=None, password=PASSWORD):
    return p.http.patch(f"/api/organizations/{org or p.org}/members/{who if isinstance(who, str) else me(who)}", json={"role": to, "password": password})


def remove(p, who, org=None, password=PASSWORD):
    return p.http.post(f"/api/organizations/{org or p.org}/members/{me(who)}/remove", json={"password": password})


def roles(p):
    r = p.http.get(f"/api/organizations/{p.org}/members")
    assert r.status_code == 200, r.text
    return {x["name"]: x["role"] for x in r.json()}


def test_only_the_owner(app, team, person):
    (ada, bob, cat), eve = team, person("eve")
    for p, status in ((bob, 403), (cat, 403), (eve, 404)):
        url = f"/api/organizations/{ada.org}"
        assert p.http.get(url + "/members").status_code == status
        assert p.http.patch(url, json={"name": "Mine"}).status_code == status
        assert role(p, p, "owner", ada.org).status_code == status and remove(p, ada, ada.org).status_code == status
    assert role(ada, bob, "admin").status_code == 200           # who administers every workspace still decides nothing here
    assert role(bob, bob, "owner", ada.org).status_code == 403 and remove(bob, cat, ada.org).status_code == 403
    assert role(ada, bob, "owner", password="wrong wrong wrong").status_code == 403
    assert role(ada, eve, "member").status_code == 404 and role(ada, "nonsense", "member").status_code == 404 and role(ada, bob, "king").status_code == 422
    assert roles(ada) == {"Ada": "owner", "Bob": "admin", "Cat": "member"}


def test_its_name(team):
    ada, bob, _ = team
    assert ada.http.patch(f"/api/organizations/{ada.org}", json={"name": "Atelier du port"}).status_code == 200
    assert bob.me()["organizations"][-1]["name"] == "Atelier du port" or "Atelier du port" in str(bob.me()["organizations"])
    assert ada.http.patch(f"/api/organizations/{ada.org}", json={"name": ""}).status_code == 422


def test_handing_over(app, team):
    ada, bob, cat = team
    assert role(ada, ada, "member").status_code == 409 and remove(ada, ada).status_code == 409        # always an owner
    app.state.service.mailer.sent.clear()
    assert role(ada, bob, "owner").status_code == 200
    sent = app.state.service.mailer.sent
    assert sorted(m[0] for m in sent) == ["ada@example.org", "bob@example.org"] and "membre → propriétaire" in sent[0][2]
    assert role(bob, ada, "billing", ada.org).status_code == 200
    assert roles_of(bob, ada.org) == {"Bob": "owner", "Ada": "billing", "Cat": "member"}
    # what was open because of the role stays readable, no more
    space = ada.get("/cloud")
    assert space["role"] == "viewer" and ada.call("POST", "/materials", json={}).status_code == 403
    assert ada.http.get(f"/api/organizations/{ada.org}/members").status_code == 403
    assert [x["action"] for x in bob.get("/cloud/security-log")][:2] == ["organization.role", "organization.role"]
    # the former owner may now delete the account, and everything goes on
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert bob.get("/cloud")["role"] == "admin" and cat.get("/cloud")["role"] == "viewer"


def roles_of(p, org):
    return {x["name"]: x["role"] for x in p.http.get(f"/api/organizations/{org}/members").json()}


def test_a_role_kept_when_it_comes_back(team):
    ada, bob, _ = team
    assert role(ada, bob, "admin").status_code == 200 and bob.get("/cloud")["role"] == "admin"
    assert role(ada, bob, "member").status_code == 200 and bob.get("/cloud")["role"] == "operator"


def test_leaving(app, team):
    ada, bob, cat = team
    assert role(ada, bob, "owner").status_code == 200
    assert remove(ada, cat).status_code == 200
    assert cat.call("GET", "/cloud").status_code == 404 and ada.org not in str(cat.me())
    assert any(m[0] == "cat@example.org" and "a retiré Cat" in m[2] for m in app.state.service.mailer.sent)
    assert remove(ada, ada).status_code == 200                  # one of two owners may go
    assert ada.call("GET", "/cloud").status_code == 404 and roles_of(bob, ada.org) == {"Bob": "owner"}
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT count(*) AS n FROM cloud.workspace_members").fetchone()["n"] == 1      # bob's own


def test_two_owners_at_the_same_moment(team):
    """Each takes the other's place away: one of them stays, whatever the order."""
    ada, bob, _ = team
    assert role(ada, bob, "owner").status_code == 200
    ids, answers, start = {"ada": me(ada), "bob": me(bob)}, {}, threading.Barrier(2)

    def go(p, name, other):
        start.wait()
        answers[name] = role(p, ids[other], "member", ada.org).status_code
    t = [threading.Thread(target=go, args=a) for a in ((ada, "ada", "bob"), (bob, "bob", "ada"))]
    [x.start() for x in t], [x.join() for x in t]
    assert sorted(answers.values()) in ([200, 403], [200, 409])
    who = ada if answers["ada"] == 200 else bob
    assert list(roles_of(who, ada.org).values()).count("owner") == 1
