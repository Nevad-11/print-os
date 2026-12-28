"""Subscriptions through Stripe, against a stand-in (fake_stripe.py): who may subscribe, what an event changes, what is refused."""
import json
import threading
import time

import pytest
from pydantic import ValidationError

from printos_cloud.billing import signed

from .conftest import PASSWORD
from .fake_stripe import KEY, MONTH, SECRET, FakeStripe, sign
from .test_accounts import invite

PRICES = "pro=price_pro_month,pro=price_pro_year,business=price_business"


@pytest.fixture()
def stripe():
    f = FakeStripe()
    yield f
    f.stop()


@pytest.fixture()
def settings(settings, stripe):
    return type(settings)(**(settings.model_dump() | {"stripe_secret_key": KEY, "stripe_webhook_secret": SECRET, "stripe_prices": PRICES,
                                                      "stripe_api": stripe.url}))


@pytest.fixture()
def tell(server):
    """Stripe sends an event."""
    def send(event, header=None):
        body = json.dumps(event).encode()
        # no cookie, no header of ours, like Stripe
        return server.request("POST", "/api/billing/webhook", content=body, headers={"stripe-signature": header or sign(body), "X-PrintOS-Request": ""})
    return send


def billing(p, action="", **kw):
    return p.http.request("POST" if action else "GET", f"/api/organizations/{p.org}/billing" + (f"/{action}" if action else ""), **kw)


def subscribed(p, stripe, tell, price="price_pro_month"):
    r = billing(p, "checkout", json={"price": price})
    assert r.status_code == 200, r.text
    x = next(s for s in stripe.sessions.values() if s["url"] == r.json()["url"])
    sub = stripe.pay(x["id"])
    assert tell(stripe.event("checkout.session.completed", x)).status_code == 200
    return sub


def plan_of(p):
    return p.me()["organizations"][0]["plan"]["key"]


def test_subscribing(app, person, stripe, tell):
    ada = person("ada")
    b = billing(ada).json()
    assert b["test"] is True and b["plan"]["key"] == "free" and not b["managed"] and not b["granted"] and b["status"] is None
    assert [(o["price"], o["plan"]["key"], o["amount"], o["currency"], o["interval"], o["tax"]) for o in b["offers"]] == [
        ("price_pro_month", "pro", 10, "EUR", "month", "inclusive"), ("price_pro_year", "pro", 100, "EUR", "year", "inclusive"),
        ("price_business", "business", 50, "EUR", "month", "exclusive")]
    r = billing(ada, "checkout", json={"price": "price_pro_month"})
    x = next(iter(stripe.sessions.values()))
    assert r.json() == {"url": x["url"]} and x["organization"] == ada.org
    # Stripe learns an identifier, neither the name nor the address: the person types them there
    assert [c["given"] for c in stripe.customers.values()] == [{"metadata[organization_id]": ada.org}]
    assert "example.org" not in str(stripe.calls)
    assert plan_of(ada) == "free"                                              # nothing is given before the payment

    stripe.pay(x["id"])
    # coming back is not a proof, only a reason to look
    assert billing(ada, "refresh").json()["managed"] is True
    assert plan_of(ada) == "pro"
    assert tell(stripe.event("checkout.session.completed", x)).json() == {"ok": True}
    b = billing(ada).json()
    assert b["status"] == "active" and b["offers"] == [] and b["period_end"] and b["ends_at"] is None
    me = ada.me()
    assert me["billing"] is True and me["organizations"][0]["subscription"] == "active"
    log = [(e["action"], e["person"]) for e in ada.get("/cloud/security-log")]
    assert ("billing.plan", None) in log and ("billing.checkout", "Ada") in log


def test_a_payment_that_did_not_happen_gives_nothing(person, stripe, tell):
    ada = person("ada")
    billing(ada, "checkout", json={"price": "price_pro_month"})
    b = billing(ada, "refresh").json()
    assert b["plan"]["key"] == "free" and not b["managed"]
    x = next(iter(stripe.sessions.values()))
    assert tell(stripe.event("checkout.session.completed", x)).status_code == 200          # says paid, but Stripe knows no subscription
    assert plan_of(ada) == "free"
    stripe.subscribe(x["customer"], status="incomplete")                                    # the bank refused, or the person left
    assert billing(ada, "refresh").json()["plan"]["key"] == "free"
    assert len(billing(ada).json()["offers"]) == 3                                         # may try again


def test_the_signature(person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "canceled"
    e = stripe.event("customer.subscription.deleted", sub)
    body = json.dumps(e).encode()
    good = sign(body)
    digest = good.split("v1=")[1].split(",")[0]
    for header in ("", "nonsense", sign(body, "whsec_other"), sign(body + b" "), sign(body, at=time.time() - 400), sign(body, at=time.time() + 400),
                   good.replace("v1=", "v0="), f"t={int(time.time())}", f"v1={digest}", good.replace(digest, digest[:-1]), f"t=1e9,v1={digest}"):
        r = tell(e, header or "x")
        assert r.status_code == 400, header
    assert plan_of(ada) == "pro" and not signed(body, "t=1,v1=é", SECRET)
    rolling = f"{good.split(',')[0]},v1={'0' * 64},v1={digest}"                              # two secrets while one replaces the other
    assert tell(e, rolling).status_code == 200
    assert plan_of(ada) == "free" and ada.me()["organizations"][0]["subscription"] is None    # nothing left to cancel


def test_an_event_of_the_live_mode_or_of_nobody(person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "canceled"
    assert tell(stripe.event("customer.subscription.deleted", sub, livemode=True)).status_code == 400
    assert tell({"id": "evt_x"}).status_code == 400 and tell([]).status_code == 400
    n = len(stripe.calls)
    assert tell(stripe.event("customer.subscription.updated", {"customer": "cus_someone_else"})).status_code == 200
    assert tell(stripe.event("charge.succeeded", sub)).status_code == 200                   # not one that is listened to
    assert len(stripe.calls) == n and plan_of(ada) == "pro"


def test_the_same_event_twice(app, person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    e = stripe.event("customer.subscription.updated", sub)
    assert tell(e).status_code == 200
    n = len(stripe.calls)
    assert tell(e).status_code == 200
    assert len(stripe.calls) == n
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT count(*) AS n FROM cloud.billing_events WHERE id = %s", (e["id"],)).fetchone()["n"] == 1


def test_events_in_the_wrong_order(person, stripe, tell):
    """An event carries the state of the moment it was made: only what Stripe says now counts."""
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    before = json.loads(json.dumps(sub))
    sub["status"] = "canceled"
    assert tell(stripe.event("customer.subscription.deleted", sub)).status_code == 200
    assert tell(stripe.event("customer.subscription.updated", before)).status_code == 200    # an older one, "active", arrives last
    assert tell(stripe.event("invoice.paid", {"customer": sub["customer"]})).status_code == 200
    assert plan_of(ada) == "free"


def test_two_readings_at_once(app, person, stripe, tell):
    """The first one asked Stripe before the cancellation, and answers after the second."""
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    b, inside = app.state.service.billing, []

    def meanwhile(method, path):
        if path == "/v1/subscriptions" and not inside:
            inside.append(1)
            old = json.loads(json.dumps(sub))

            def second():
                sub["status"] = "canceled"
                b.sync(ada.org)
                stripe.subs[sub["id"]] = old             # what the first reading saw
            t = threading.Thread(target=second)
            t.start()
            t.join()
            threading.Timer(0.3, lambda: stripe.subs.update({sub["id"]: sub})).start()
    stripe.before = meanwhile
    write, seen = b._write, []

    def slow(row, found):
        seen.append(found["status"])
        time.sleep(0.4 if len(seen) == 2 else 0)
        return write(row, found)
    b._write = slow
    b.sync(ada.org)
    assert seen == ["canceled", "active", "canceled"] and plan_of(ada) == "free"


def test_a_failed_payment_then_paid(person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "past_due"
    tell(stripe.event("invoice.payment_failed", {"customer": sub["customer"]}))
    b = billing(ada).json()
    assert b["plan"]["key"] == "pro" and b["status"] == "past_due" and b["managed"]          # Stripe asks again: nothing is cut yet
    assert ada.me()["organizations"][0]["subscription"] == "past_due"
    sub["status"] = "unpaid"                                                                 # Stripe gave up
    tell(stripe.event("customer.subscription.updated", sub))
    b = billing(ada).json()
    assert b["plan"]["key"] == "free" and b["managed"] and b["offers"] == []                 # to be paid on the portal, not a second one
    assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 409
    assert billing(ada, "portal").status_code == 200
    sub["status"] = "active"
    tell(stripe.event("invoice.paid", {"customer": sub["customer"]}))
    assert plan_of(ada) == "pro"


def test_going_down_below_what_exists(person, stripe, tell):
    """Nothing is deleted nor locked: only additions are refused."""
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    for i in range(5):
        ada.post("/printers", {"name": f"P{i}", "kind": "fdm"})
    sub["status"] = "canceled"
    tell(stripe.event("customer.subscription.deleted", sub))
    ps = ada.get("/printers")
    assert len(ps) == 5 and ada.get("/cloud")["plan"]["limits"]["printers"] == 3
    r = ada.call("POST", "/printers", json={"name": "P5", "kind": "fdm"})
    assert r.status_code == 402 and "Découverte" in r.json()["detail"]
    assert ada.call("PATCH", f"/printers/{ps[0]['id']}", json={"name": "Renamed"}).status_code == 200


def test_changing_and_cancelling_on_the_portal(person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    r = billing(ada, "portal").json()["url"]
    assert sub["customer"] in r and "settings%2Fbilling" in r
    sub["items"]["data"][0]["price"] = stripe.prices["price_business"]
    tell(stripe.event("customer.subscription.updated", sub))
    assert plan_of(ada) == "business"
    sub["cancel_at_period_end"] = True
    tell(stripe.event("customer.subscription.updated", sub))
    b = billing(ada).json()
    assert b["plan"]["key"] == "business" and b["ends_at"] == b["period_end"] is not None    # paid until then
    sub |= {"cancel_at_period_end": False, "cancel_at": int(time.time()) + MONTH}
    tell(stripe.event("customer.subscription.updated", sub))
    assert billing(ada).json()["ends_at"]


def test_a_price_nobody_linked_to_a_plan(person, stripe, tell, caplog):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["items"]["data"][0]["price"] = stripe._price("price_forgotten", 1)
    tell(stripe.event("customer.subscription.updated", sub))
    assert plan_of(ada) == "pro" and "PRINTOS_CLOUD_STRIPE_PRICES" in caplog.text           # a mistake of ours does not cut a customer


def test_no_second_subscription(app, person, stripe, tell, caplog):
    ada = person("ada")
    first = billing(ada, "checkout", json={"price": "price_pro_month"}).json()["url"]
    second = billing(ada, "checkout", json={"price": "price_business"}).json()["url"]
    assert first != second and len(stripe.customers) == 1
    a, b = stripe.sessions.values()
    assert a["status"] == "expired" and b["status"] == "open"                                # the first page can no longer be paid
    stripe.pay(b["id"])
    # the event has not arrived yet: Stripe is asked before anything
    assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 409
    assert plan_of(ada) == "business"
    service = app.state.service.billing
    with service._alone(ada.org):                                                             # a double click
        assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 409
    stripe.subscribe(a["customer"])                                                          # made by hand in Stripe
    service.sync(ada.org)
    assert "2 subscriptions at once" in caplog.text


def test_a_plan_given_by_hand_is_not_sold_again(app, person, plan, stripe):
    ada = person("ada")
    plan(ada.org, "business")
    b = billing(ada).json()
    assert b["granted"] and b["offers"] == [] and not b["managed"]
    assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 409
    assert billing(ada, "portal").status_code == 409
    app.state.service.billing.reconcile()
    assert plan_of(ada) == "business" and not stripe.customers


def test_who_may(app, person, plan, stripe, tell):
    ada, eve = person("ada"), person("eve")
    plan(ada.org, "pro")
    bob = invite(app, ada, "bob", "admin")
    plan(ada.org, "free")
    subscribed(ada, stripe, tell)
    bob.org = eve.org = ada.org
    n = len(stripe.calls)
    for action, body in (("", {}), ("refresh", {}), ("portal", {}), ("checkout", {"json": {"price": "price_pro_month"}})):
        assert billing(eve, action, **body).status_code == 404, action                       # not theirs: does not exist
        assert billing(bob, action, **body).status_code == 403, action                       # administrator of a workspace, not of the purse
        assert app.state.service and server_without_session(app, ada.org, action, body) == 401, action
    assert len(stripe.calls) == n
    shared = next(o for o in bob.me()["organizations"] if o["id"] == ada.org)
    assert shared["subscription"] is None
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.organization_members SET role = 'billing' WHERE organization_id = %s AND role = 'member'", (ada.org,))
    assert billing(bob).status_code == 200 and billing(bob, "portal").status_code == 200
    # another site cannot make a signed-in person subscribe
    for headers in ({"X-PrintOS-Request": ""}, {"Origin": "https://evil.example"}):
        assert ada.http.post(f"/api/organizations/{ada.org}/billing/portal", headers=headers).status_code == 403


def server_without_session(app, org, action, body):
    from fastapi.testclient import TestClient

    from .conftest import HEADERS
    c = TestClient(app, headers=HEADERS)
    return c.request("POST" if action else "GET", f"/api/organizations/{org}/billing" + (f"/{action}" if action else ""), **body).status_code


def test_one_customer_each(person, stripe, tell):
    ada, eve = person("ada"), person("eve")
    subscribed(ada, stripe, tell)
    assert plan_of(ada) == "pro" and plan_of(eve) == "free"
    subscribed(eve, stripe, tell, "price_business")
    assert plan_of(ada) == "pro" and plan_of(eve) == "business" and len(stripe.customers) == 2
    assert billing(eve, "checkout", json={"price": "price_unknown"}).status_code == 400
    mine = billing(ada, "portal").json()["url"]
    assert mine != billing(eve, "portal").json()["url"]


def test_stripe_does_not_answer(app, person, stripe, tell, caplog):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "canceled"
    e = stripe.event("customer.subscription.deleted", sub)
    stripe.down = 10**6
    assert tell(e).status_code == 503                                                         # so that it is sent again
    r = billing(ada, "portal")
    assert r.status_code == 503 and "paiement" in r.json()["detail"] and KEY not in caplog.text
    assert app.state.service.billing.reconcile() == 0
    assert plan_of(ada) == "pro"                                                              # nobody is cut because Stripe is down
    # nor deleted while still being charged
    r = ada.http.post("/api/me/delete", json={"password": PASSWORD})
    assert r.status_code == 503 and ada.http.get("/api/me").status_code == 200
    stripe.down = 0
    assert tell(e).status_code == 200 and plan_of(ada) == "free"


def test_an_answer_lost_on_the_way(person, stripe):
    ada = person("ada")
    billing(ada)
    for path in ("/v1/customers", "/v1/checkout/sessions"):
        stripe.lose = ("POST", path)
        assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 200
        assert stripe.lose is None
    assert len(stripe.customers) == 1 and [x["status"] for x in stripe.sessions.values()] == ["expired", "open"]
    stripe.down = 1                                                                             # a passing trouble is not shown to anyone
    assert billing(ada, "portal").status_code == 200


def test_stopped_before_writing_the_customer_down(app, person, stripe):
    ada = person("ada")
    billing(ada, "checkout", json={"price": "price_pro_month"})
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET provider = NULL, provider_customer = NULL, revision = 0")
    assert billing(ada, "checkout", json={"price": "price_pro_month"}).status_code == 200
    assert len(stripe.customers) == 1                                                          # Stripe gives the same one again


def test_an_event_that_never_arrived(app, person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    sub["status"] = "canceled"
    b = app.state.service.billing
    assert b.reconcile() == 0 and plan_of(ada) == "pro"                                       # looked at a moment ago
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET checked_at = now() - interval '7 hours' WHERE provider IS NOT NULL")
        c.execute("INSERT INTO cloud.billing_events(id, type, organization_id, received_at) VALUES ('evt_old', 'x', %s, now() - interval '61 days')", (ada.org,))
    assert b.reconcile() == 1 and plan_of(ada) == "free"
    with app.state.service.db.tx() as c:
        assert "evt_old" not in str(c.execute("SELECT id FROM cloud.billing_events").fetchall())


def test_the_key_of_another_account(app, person, stripe, tell):
    """Customers this Stripe never heard of: a mistake of the operator, not thousands of cancellations."""
    ada = person("ada")
    subscribed(ada, stripe, tell)
    kept, stripe.customers = stripe.customers, {}
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET checked_at = NULL")
    app.state.service.billing.reconcile()
    assert plan_of(ada) == "pro"
    stripe.customers = kept
    # deleted there: another story
    next(iter(kept.values()))["deleted"] = True
    assert tell(stripe.event("customer.deleted", next(iter(kept.values())))).status_code == 200
    assert plan_of(ada) == "free"
    subscribed(ada, stripe, tell)
    assert plan_of(ada) == "pro" and len(kept) == 2


def test_from_the_test_mode_to_real_payments(app, person, stripe, tell):
    ada = person("ada")
    subscribed(ada, stripe, tell)
    b = app.state.service.billing
    b.live, b.provider = True, "stripe"
    assert not billing(ada).json()["managed"]
    b.reconcile()
    assert plan_of(ada) == "free"                                                             # nobody paid for it


def test_deleting_the_account_ends_the_subscription(app, person, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    billing_events = lambda c: c.execute("SELECT count(*) AS n FROM cloud.billing_events").fetchone()["n"]  # noqa: E731
    assert ada.http.post("/api/me/delete", json={"password": "wrong password"}).status_code == 403
    assert sub["status"] == "active"
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert sub["status"] == "canceled"
    assert tell(stripe.event("customer.subscription.deleted", sub)).status_code == 200         # about someone who left
    with app.state.service.db.tx() as c:
        assert billing_events(c) == 0


def test_a_payment_page_left_open_when_the_account_goes(person, stripe):
    ada = person("ada")
    billing(ada, "checkout", json={"price": "price_pro_month"})
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert next(iter(stripe.sessions.values()))["status"] == "expired"


def test_a_shared_organisation_keeps_its_subscription(app, person, plan, stripe, tell):
    ada = person("ada")
    sub = subscribed(ada, stripe, tell)
    bob = invite(app, ada, "bob", "operator")
    assert bob.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert sub["status"] == "active" and plan_of(ada) == "pro"
    invite(app, ada, "carol", "operator")
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 409     # sole owner: refused, and nothing ended
    assert sub["status"] == "active"


@pytest.mark.parametrize("wrong, said", [
    ({"stripe_secret_key": "sk_live_x"}, "live key"), ({"stripe_secret_key": "rk_live_x"}, "live key"), ({"stripe_secret_key": "pk_test_x"}, "expected sk_test"),
    ({"stripe_webhook_secret": ""}, "go together"), ({"stripe_prices": ""}, "go together"), ({"stripe_webhook_secret": "abc"}, "whsec_"),
    ({"stripe_prices": "pro"}, "price_"), ({"stripe_prices": "pro=price_1,business=price_1"}, "each price once"),
    ({"env": "production", "public_url": "https://x.example", "mailer": "smtp", "smtp_host": "h", "mail_from": "a@x.example"}, "development only")])
def test_settings_refused(settings, wrong, said):
    with pytest.raises(ValidationError, match=said) as e:
        type(settings)(**(settings.model_dump() | wrong))
    assert SECRET not in repr(settings) and KEY not in repr(settings) and e


def test_real_payments_are_a_decision_of_their_own(settings):
    live = type(settings)(**(settings.model_dump() | {"stripe_secret_key": "sk_live_x", "stripe_live": True}))
    assert live.stripe_live_key and not settings.stripe_live_key


def test_only_a_plan_that_exists_can_be_sold(settings):
    from printos_cloud.app import create_app
    for prices in ("gold=price_1", "free=price_1"):
        with pytest.raises(ValueError, match="cannot|not a plan that can be sold"):
            create_app(type(settings)(**(settings.model_dump() | {"stripe_prices": prices})))


def test_the_operator_checks_the_prices(monkeypatch, settings, stripe, capsys):
    from printos_cloud import __main__ as cli
    for k in ("database_url", "public_url", "stripe_secret_key", "stripe_webhook_secret", "stripe_prices", "stripe_api"):
        monkeypatch.setenv("PRINTOS_CLOUD_" + k.upper(), getattr(settings, k))
    monkeypatch.setenv("PRINTOS_CLOUD_ENV", "development")
    assert cli.main(["billing"]) == 0
    said = capsys.readouterr().out
    assert "nobody is charged" in said and "pro: 10.0 EUR every 1 month, tax inclusive (price_pro_month)" in said
    stripe.prices["price_business"]["active"] = False
    assert cli.main(["billing"]) == 1 and "price_business" in capsys.readouterr().out
    del stripe.prices["price_business"]
    assert cli.main(["billing"]) == 2 and KEY not in str(capsys.readouterr())


def test_a_price_that_cannot_be_shown_is_not_offered(app, person, stripe):
    ada = person("ada")
    stripe.prices["price_pro_year"]["unit_amount"] = None                                    # by steps
    stripe.prices["price_business"]["active"] = False
    stripe.prices["price_pro_month"] |= {"currency": "jpy", "unit_amount": 1500}
    o, = billing(ada).json()["offers"]
    assert o["amount"] == 1500 and o["currency"] == "JPY"
