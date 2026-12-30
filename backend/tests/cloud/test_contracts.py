"""Ending a paid contract from the service: who may, what is written down, what Stripe is told, what is said by e-mail."""
import datetime as dt
import re
import time

import pytest

from printos_cloud import contracts
from printos_cloud.billing import WITHDRAWAL_DAYS

from .conftest import PASSWORD
from .test_accounts import invite
from .test_billing import billing, plan_of, settings, stripe, subscribed, tell  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore")


def ask(p, kind="termination", http=None, org=None, token=None, name="Ada Lovelace", email="ada@example.org"):
    return (http or p.http).post(f"/api/contracts/{org or p.org}/end", json={"kind": kind, "name": name, "email": email, "token": token})


def show(p, token=None, http=None):
    return (http or p.http).post("/api/contracts/show", json={"token": token})


def mails(app, word):
    return [m for m in app.state.service.mailer.sent if word in m[1]]


def rows(app, sql="SELECT * FROM cloud.contract_ends ORDER BY asked_at"):
    with app.state.service.db.tx() as c:
        return c.execute(sql).fetchall()


def back_in_time(app, **columns):
    with app.state.service.db.tx() as c:
        for k, v in columns.items():
            c.execute(f"UPDATE cloud.subscriptions SET {k} = now() + %s::interval WHERE provider_customer IS NOT NULL", (v,))


def test_terminating(app, person, stripe, tell):  # noqa: F811
    ada = person("ada")
    assert show(ada).json() == {"name": "Ada", "email": "ada@example.org", "contracts": []} and ask(ada).status_code == 404
    sub = subscribed(ada, stripe, tell)
    (x,) = show(ada).json()["contracts"]
    assert x["organization"] == {"id": ada.org, "name": "Ada"} and x["reference"] == sub["id"] and x["plan"] == "Pro" and not x["terminated"]
    assert ask(ada, name="  ").status_code == 422 and ask(ada, email="nobody").status_code == 422
    assert ask(ada, name="A\0da").status_code == 400 and ask(ada, email="ada@example.org\nBcc: x@example.org").status_code == 422 and rows(app) == []

    r = ask(ada, name="Ada\n Lovelace", email="ada@elsewhere.example").json()
    end = dt.datetime.fromtimestamp(sub["items"]["data"][0]["current_period_end"], dt.timezone.utc)
    assert r["done"] is True and dt.datetime.fromisoformat(r["ends_at"]) == end and r["refunded"] is None
    assert sub["cancel_at_period_end"] is True and sub["status"] == "active" and stripe.notes == []       # paid until then, and kept until then
    b = billing(ada).json()
    assert b["plan"]["key"] == "pro" and b["ends_at"] and b["asked"] == []
    # acknowledged where it was asked, and at the address of the account
    said = mails(app, "résiliation")
    assert [m[0] for m in said] == ["ada@elsewhere.example", "ada@example.org"]
    for part in ("Demandeur : Ada Lovelace\n", sub["id"], r["id"], end.strftime("%d/%m/%Y"), "(UTC)", "« Pro »"):
        assert part in said[0][2], part
    (e,) = rows(app)
    assert e["told_at"] and e["done_at"] and e["name"] == "Ada Lovelace" and e["problem"] is None
    assert ask(ada).status_code == 409                                                                    # once is enough
    assert ("contract.termination", "Ada") in [(x["action"], x["person"]) for x in ada.get("/cloud/security-log")]
    assert ada.http.get("/api/me/export").json()["contracts_ended"][0]["email"] == "ada@elsewhere.example"


def test_withdrawing(app, person, stripe, tell):  # noqa: F811
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    stripe.bill(sub, 2400)                                      # changed for a dearer plan the next day
    unpaid = stripe.bill(sub, 500, "open")
    assert billing(ada).json()["withdraw_until"] == show(ada).json()["contracts"][0]["withdraw_until"] is not None
    r = ask(ada, "withdrawal").json()
    assert r["done"] and r["refunded"] == 34 and r["currency"] == "EUR"
    assert sub["status"] == "canceled" and sorted(a for _, a in stripe.notes) == [1000, 2400] and unpaid["status"] == "void"
    assert plan_of(ada) == "free" and show(ada).json()["contracts"] == []
    (m,) = mails(app, "rétractation")
    assert "34,00 EUR" in m[2] and "Il prend fin aujourd'hui" in m[2]
    assert ask(ada, "withdrawal").status_code == 404
    # another contract may follow, with the same rights
    subscribed(ada, stripe, tell, "price_pro_year")
    assert ask(ada, "withdrawal").json()["refunded"] == 100


def test_who_may_withdraw(app, person, stripe, tell):  # noqa: F811
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["start_date"] = int(time.time()) - WITHDRAWAL_DAYS * 86400 - 60
    billing(ada, "refresh")
    assert billing(ada).json()["withdraw_until"] is None and ask(ada, "withdrawal").status_code == 409
    sub["start_date"] += 3600
    billing(ada, "refresh")
    assert billing(ada).json()["withdraw_until"]
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.organizations SET kind = 'business'")
    assert billing(ada).json()["withdraw_until"] is None and ask(ada, "withdrawal").status_code == 409
    assert sub["status"] == "active" and rows(app) == [] and stripe.notes == []
    assert ask(ada).json()["done"]                              # but may always leave


def test_withdrawing_after_terminating(person, stripe, tell):  # noqa: F811
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    assert ask(ada).json()["done"] and show(ada).json()["contracts"][0]["terminated"]
    assert ask(ada, "withdrawal").json()["refunded"] == 10 and sub["status"] == "canceled"


def test_nothing_is_paid_any_more(person, stripe, tell):  # noqa: F811
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "unpaid"
    billing(ada, "refresh")
    r = ask(ada).json()
    assert r["done"] and sub["status"] == "canceled" and abs(dt.datetime.fromisoformat(r["ends_at"]).timestamp() - time.time()) < 60


def test_a_change_of_plan_was_waiting(person, stripe, tell):  # noqa: F811
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["schedule"] = "sub_sched_1"
    assert ask(ada).json()["done"] and sub["schedule"] is None and sub["cancel_at_period_end"]


def test_other_people(app, person, stripe, tell):  # noqa: F811
    ada, eve = person("ada"), person("eve")
    sub = subscribed(ada, stripe, tell)
    assert ask(eve, org=ada.org).status_code == 404 and show(eve).json()["contracts"] == []
    assert ask(ada, org="nonsense").status_code == 404
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET plan = 'business' WHERE provider IS NOT NULL")
    bob = invite(app, ada, "bob", "admin")                      # works there, but does not pay
    assert ask(bob, org=ada.org).status_code == 404 and show(bob).json()["contracts"] == []
    ada.http.cookies.clear()
    assert show(ada).status_code == 401 and ask(ada).status_code == 401
    assert sub["cancel_at_period_end"] is False and rows(app) == []


def test_without_the_password(app, person, server, stripe, tell):  # noqa: F811
    ada, eve = person("ada"), person("eve")
    sub = subscribed(ada, stripe, tell)

    def link(email, **more):
        assert server.post("/api/contracts/link", json={"email": email, **more}).json() == {"ok": True}
    link("nobody@example.org")
    link("eve@example.org")
    assert mails(app, "votre contrat") == []                    # said to nobody: the answer is the same
    server.cookies.clear()
    link("ADA@example.org", kind="withdrawal")
    (m,) = mails(app, "votre contrat")
    token = re.search(r"/#/contract-withdrawal\?token=(\S+)", m[2])[1]
    assert m[0] == "ada@example.org"
    assert show(ada, token, server).json()["contracts"][0]["reference"] == sub["id"]
    assert show(ada, token[:-1] + ("a" if token[-1] != "a" else "b"), server).status_code == 400
    # it opens nothing else
    for path in ("/api/auth/reset", "/api/auth/verify", "/api/auth/email", "/api/auth/restore"):
        assert server.post(path, json={"token": token} | ({"password": PASSWORD} if "reset" in path else {})).status_code == 400
    assert server.get("/api/me").status_code == 401
    assert ask(ada, "withdrawal", server, token=token).json()["refunded"] == 10
    assert plan_of(ada) == "free"
    link("ada@example.org")
    assert len(mails(app, "votre contrat")) == 1                # nothing left to end
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.user_tokens SET expires_at = now()")
    assert show(ada, token, server).status_code == 400
    assert server.post("/api/contracts/link", json={"email": "ada@example.org"}).status_code == 200
    assert server.post("/api/contracts/link", json={"email": "ada@example.org"}).status_code == 429
    assert eve.http.get("/api/me").status_code == 200


def test_stripe_does_not_answer(app, person, stripe, tell):  # noqa: F811
    """It counts from the moment it was asked, and is done later."""
    s, ada = app.state.service, person("ada")
    sub = subscribed(ada, stripe, tell)
    stripe.down = 2
    r = ask(ada, "withdrawal").json()
    assert r["done"] is False and r["refunded"] is None and sub["status"] == "active"
    (m,) = mails(app, "rétractation")
    assert "au plus tard dans les 14 jours" in m[2]
    assert ask(ada, "withdrawal").status_code == 409 and billing(ada).json()["asked"] == ["withdrawal"]
    assert rows(app)[0]["problem"].startswith("500")
    with s.db.tx() as c:
        c.execute("UPDATE cloud.contract_ends SET asked_at = asked_at - interval '1 hour'")
    # the refund goes through but its answer is lost: it is not made twice
    stripe.lose = ("POST", "/v1/credit_notes")
    stripe.before = lambda *_: None
    contracts.every_hour(s)
    contracts.every_hour(s)
    assert stripe.notes == [(next(iter(stripe.invoices)), 1000)] and sub["status"] == "canceled"
    (e,) = rows(app)
    assert e["done_at"] and e["problem"] is None and e["refunded"] == 1000 and len(mails(app, "rétractation")) == 1
    assert plan_of(ada) == "free"


def test_one_that_breaks_does_not_hold_the_others(app, person, stripe, tell, monkeypatch):  # noqa: F811
    s, ada, bob = app.state.service, person("ada"), person("bob")
    for p in (ada, bob):
        subscribed(p, stripe, tell)
        stripe.down = 2
        assert ask(p).json()["done"] is False
    with s.db.tx() as c:
        c.execute("UPDATE cloud.contract_ends SET asked_at = asked_at - interval '1 hour'")
    settle = contracts._settle
    monkeypatch.setattr(contracts, "_settle", lambda s, b, e: settle(s, b, e) if e["organization_id"] == bob.org else {}["unexpected"])
    contracts.every_hour(s)
    assert {r["organization_id"]: (r["done_at"] is not None, r["problem"]) for r in rows(app)} == {ada.org: (False, "'unexpected'"), bob.org: (True, None)}
    monkeypatch.setattr(contracts, "_settle", settle)
    contracts.every_hour(s)
    assert all(r["done_at"] and not r["problem"] for r in rows(app))


def test_the_acknowledgement_leaves_later(app, person, stripe, tell, monkeypatch):  # noqa: F811
    s, ada = app.state.service, person("ada")
    subscribed(ada, stripe, tell)
    send = s.mailer.send
    monkeypatch.setattr(s.mailer, "send", lambda *a, **k: (_ for _ in ()).throw(OSError("no mail server")))
    assert ask(ada).json()["done"] and rows(app)[0]["told_at"] is None
    monkeypatch.setattr(s.mailer, "send", send)
    contracts.every_hour(s)
    assert mails(app, "résiliation") == []                      # just asked: whoever answers the request is still at it
    with s.db.tx() as c:
        c.execute("UPDATE cloud.contract_ends SET asked_at = asked_at - interval '1 hour'")
    contracts.every_hour(s)
    contracts.every_hour(s)
    assert len(mails(app, "résiliation")) == 1


def test_deleting_the_account_waits_for_the_refund(app, person, stripe, tell):  # noqa: F811
    ada = person("ada")
    subscribed(ada, stripe, tell)
    stripe.down = 2
    assert ask(ada, "withdrawal").json()["done"] is False
    stripe.down = 2
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 503
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert [a for _, a in stripe.notes] == [1000]


def test_a_year_is_not_renewed_in_silence(app, person, stripe, tell):  # noqa: F811
    s, ada, bob = app.state.service, person("ada"), person("bob")
    subscribed(ada, stripe, tell, "price_pro_year")
    subscribed(bob, stripe, tell)                               # by the month
    contracts._announce(s, s.billing)
    assert mails(app, "se renouvelle") == []
    back_in_time(app, period_end="50 days", period_start="-315 days")
    with s.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET period_start = period_end - interval '30 days' WHERE organization_id = %s", (bob.org,))
    assert contracts._announce(s, s.billing) == 1
    (m,) = mails(app, "se renouvelle")
    assert m[0] == "ada@example.org" and "/#/contract-end" in m[2] and "« Pro »" in m[2]
    assert contracts._announce(s, s.billing) == 0               # once for each renewal
    back_in_time(app, period_end="51 days", ends_at="51 days")
    assert contracts._announce(s, s.billing) == 0               # already ended


def test_not_offered_without_payments(app, person):
    if app.state.service.billing is None:
        assert person("ada").http.post("/api/contracts/show", json={}).status_code == 404
