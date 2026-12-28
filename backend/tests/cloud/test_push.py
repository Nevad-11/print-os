"""Notifications pushed to the browsers of the members, on a push service of ours that opens them."""
import json
import time

import psycopg
import pytest

from printos_cloud import webhooks, webpush
from printos_cloud.config import CloudSettings
from printos_cloud.push import Push

from .conftest import url_for
from .fake_push import Browser, FakePush, opened, signer
from .test_assistant import join
from .test_link import eventually

KEY = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"      # not a secret: the example of RFC 8291


@pytest.fixture()
def settings(settings):
    return CloudSettings(**(settings.model_dump() | {"push_key": KEY, "private_webhooks": True}))


@pytest.fixture()
def fake():
    f = FakePush()
    yield f
    f.stop()


@pytest.fixture()
def phone(fake):
    n = iter(range(100))
    return lambda who, ws=None, **more: _on(who, Browser(fake, f"{who.name}-{next(n)}"), ws, **more)


def _on(who, browser, ws=None, **more):
    r = who.call("PUT", "/cloud/push", ws, json=browser.subscription | more)
    assert r.status_code == 200, r.text
    return browser


def tell(app, ws, title, body="", level="info"):
    from printos.core import tenancy
    from printos.core.notify import notify
    with tenancy.use(app.state.service.tenant(ws, "fr")):
        notify(title, body, level)


def rows(app, table, ws=None):
    url = app.state.service.settings.database_url.rsplit("/", 1)[1].split("?")[0]
    with psycopg.connect(url_for(url)) as c:
        return c.execute(f"SELECT count(*) FROM cloud.{table}").fetchone()[0]


def test_the_example_of_the_standard():
    """RFC 8291, appendix A: what the browser of the example can read, byte for byte."""
    u = webpush.unb64
    mine, theirs = webpush.read_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), webpush.read_key(KEY)
    text, auth, salt = b"When I grow up, I want to be a watermelon", u("BTBZMqHH6r4Tts7J_aSIgg"), u("DGv6ra1nlYgDCS1FRnbzlw")
    out = webpush.sealed(text, webpush.point(theirs.public_key()), auth, mine, salt)
    assert webpush.b64(out) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                                "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")
    assert opened(out, theirs, auth) == text
    assert webpush.sealed(text, webpush.point(theirs.public_key()), auth) != webpush.sealed(text, webpush.point(theirs.public_key()), auth)


def test_settings():
    ok = {"env": "development", "database_url": "postgresql://x"}
    assert KEY not in repr(CloudSettings(**ok, push_key=webpush.new_key())) and len(webpush.new_key()) == 43
    for wrong in ("x", "A" * 43, KEY + "AA", "é" * 43):
        with pytest.raises(ValueError, match="PUSH_KEY"):
            CloudSettings(**ok, push_key=wrong)


def test_a_notification_reaches_the_telephone(app, person, phone, fake):
    ada = person("ada")
    assert ada.get("/cloud/push") == {"key": webpush.b64(webpush.point(app.state.service.push.key.public_key())), "endpoint": None, "alerts_only": False}
    p = phone(ada)
    assert ada.get("/cloud/push")["endpoint"] == p.subscription["endpoint"]
    eventually(lambda: p.told())
    assert (p.told()[0]["title"], p.told()[0]["body"], p.told()[0]["id"]) == ("Notifications activées", "Cet appareil sera prévenu pour « Atelier ada ».", None)
    tell(app, ada.ws, "Impression terminée", "Le Buste est prêt : 40 °C", "success")
    eventually(lambda: len(p.told()) == 2)
    n = ada.get("/notifications")["items"][0]
    assert p.told()[1] == {"title": "Impression terminée", "body": "Le Buste est prêt : 40 °C", "id": n["id"], "space": ada.ws}
    # nothing readable on the way, signed for that push service only
    path, headers, body = fake.got[1]
    assert b"Buste" not in body and "Buste" not in str(headers) and "Atelier" not in str(headers)
    who, claims = signer(headers["Authorization"])
    assert who == ada.get("/cloud/push")["key"] and claims["aud"] == fake.url and claims["sub"] == "http://testserver" and time.time() < claims["exp"] < time.time() + 86400
    assert (headers["Content-Encoding"], headers["TTL"], headers["Urgency"]) == ("aes128gcm", "14400", "normal")
    eventually(lambda: rows(app, "pushes") == 0)                           # nothing of what was said stays
    # off
    assert ada.call("DELETE", "/cloud/push").json()["endpoint"] is None
    tell(app, ada.ws, "Encore")
    time.sleep(0.3)
    assert rows(app, "pushes") == 0 and len(p.told()) == 2


def test_only_the_alerts(app, person, phone, fake):
    ada = person("ada")
    p = phone(ada, alerts_only=True)
    eventually(lambda: p.told())
    for level in ("info", "success", "warning", "error"):
        tell(app, ada.ws, level, level=level)
    eventually(lambda: len(p.told()) == 3)
    assert sorted(x["title"] for x in p.told()[1:]) == ["error", "warning"] and {h["Urgency"] for _, h, _ in fake.got[1:]} == {"high"}
    # changed on the same device: one line, and not welcomed twice
    _on(ada, p, alerts_only=False)
    assert ada.get("/cloud/push")["alerts_only"] is False and rows(app, "push_devices") == 1
    tell(app, ada.ws, "info", level="info")
    eventually(lambda: len(p.told()) == 4)


def test_each_their_own(app, person, phone, fake):
    ada, bob, eve = person("ada"), person("bob"), person("eve")
    join(ada, bob, "viewer")
    a, b, e = phone(ada), phone(bob, ada.ws), phone(eve)
    own = phone(bob)
    eventually(lambda: len(fake.got) == 4)
    tell(app, ada.ws, "Pour ada et bob")
    tell(app, eve.ws, "Pour eve")
    eventually(lambda: len(fake.got) == 7)
    seen = lambda p: [x["title"] for x in p.told()[1:]]  # noqa: E731
    assert (seen(a), seen(b), seen(e), seen(own)) == (["Pour ada et bob"], ["Pour ada et bob"], ["Pour eve"], [])
    assert b.told()[1]["name"] == "Atelier ada" and "name" not in a.told()[1]          # said to whoever has several
    # nobody else's workspace, nor their device
    assert eve.call("GET", "/cloud/push", ada.ws).status_code == 404 and eve.call("PUT", "/cloud/push", ada.ws, json=e.subscription).status_code == 404
    assert eve.call("DELETE", "/cloud/push").status_code == 200 and rows(app, "push_devices") == 3
    # removed from the workspace: told nothing more of it, not even what was waiting
    member = next(m for m in ada.get("/cloud/members")["members"] if m["email"] == bob.email)
    assert ada.call("DELETE", f"/cloud/members/{member.get('user_id') or member['id']}").status_code == 200
    tell(app, ada.ws, "Sans bob")
    eventually(lambda: len(seen(a)) == 2 and rows(app, "push_devices") == 2)
    assert seen(b) == ["Pour ada et bob"]


def test_signed_out(app, person, phone):
    ada = person("ada")
    p = phone(ada)
    eventually(lambda: p.told())
    ada.http.post("/api/auth/logout")
    tell(app, ada.ws, "Personne")
    time.sleep(0.3)
    assert rows(app, "push_devices") == 0 and rows(app, "pushes") == 0 and len(p.told()) == 1


def test_someone_else_at_the_same_browser(app, person, phone, fake):
    """Without signing out, the former session still lives; what it was told must not show to the next person."""
    ada, bob = person("ada"), person("bob")
    p = phone(ada)
    _on(bob, p)
    eventually(lambda: len(p.told()) == 2)
    tell(app, ada.ws, "Pour ada")
    tell(app, bob.ws, "Pour bob")
    eventually(lambda: len(p.told()) == 3)
    time.sleep(0.2)
    assert p.told()[-1]["title"] == "Pour bob" and len(p.told()) == 3 and ada.get("/cloud/push")["endpoint"] is None


def test_a_browser_that_took_it_back(app, person, phone, fake):
    ada = person("ada")
    p = phone(ada)
    eventually(lambda: p.told())
    fake.answers[p.path] = [410]
    tell(app, ada.ws, "Trop tard")
    eventually(lambda: rows(app, "push_devices") == 0 and rows(app, "pushes") == 0)
    assert ada.get("/cloud/push")["endpoint"] is None


def test_a_service_that_fails_for_a_while(app, person, phone, fake, monkeypatch):
    monkeypatch.setattr("printos_cloud.push.RETRIES", (0.0, 0.0, 0.0))
    ada = person("ada")
    p = phone(ada)
    eventually(lambda: p.told())
    fake.answers[p.path] = [503, 429, 201]
    tell(app, ada.ws, "Insister")
    eventually(lambda: len(p.told()) == 4 and rows(app, "pushes") == 0)
    fake.answers[p.path] = [503]                          # for good: four times, then given up
    tell(app, ada.ws, "Renoncer")
    eventually(lambda: len(p.told()) == 8 and rows(app, "pushes") == 0)
    fake.answers[p.path] = [400]                          # no use asking again
    tell(app, ada.ws, "Refusé")
    eventually(lambda: len(p.told()) == 9 and rows(app, "pushes") == 0)
    time.sleep(0.3)
    assert len(p.told()) == 9 and rows(app, "push_devices") == 1


def test_old_news_and_too_much_of_it(app, person, phone, fake, monkeypatch):
    ada = person("ada")
    p = phone(ada)
    eventually(lambda: p.told())
    push: Push = app.state.service.push
    push.stop()
    tell(app, ada.ws, "Hier")
    url = app.state.service.settings.database_url.rsplit("/", 1)[1].split("?")[0]
    with psycopg.connect(url_for(url)) as c:
        c.execute("UPDATE cloud.pushes SET created_at = now() - interval '61 minutes'")
    assert push.work() is False and rows(app, "pushes") == 0 and len(p.told()) == 1
    monkeypatch.setattr("printos_cloud.push.PER_DAY", 2)                   # the first one counted already
    for i in range(3):
        tell(app, ada.ws, f"n° {i}")
    while push.work():
        pass
    assert [x["title"] for x in p.told()[1:]] == ["n° 0"] and rows(app, "pushes") == 0 and rows(app, "push_devices") == 1
    assert len(ada.get("/notifications")["items"]) == 4                    # all of them are in the page
    # long ones fit what every push service takes
    monkeypatch.setattr("printos_cloud.push.PER_DAY", 100)
    tell(app, ada.ws, "é" * 300, "\n\"" * 2000)
    while push.work():
        pass
    assert len(p.told()[-1]["title"]) == 200 and p.told()[-1]["body"] and len(fake.got[-1][2]) <= 4096
    tell(app, ada.ws, "\x01" * 200, "\x01" * 500)                          # six bytes each once written
    while push.work():
        pass
    assert p.told()[-1]["title"] == "\x01" * 200 and p.told()[-1]["body"] == "" and len(fake.got[-1][2]) <= 4096


def test_one_at_a_time_per_workspace(app, person, phone):
    """A slow push service holds up its own workspace, not the others. And the database shows each person their own lines only."""
    ada, bob, eve = person("ada"), person("bob"), person("eve")
    join(ada, bob, "viewer")
    a, b, e = phone(ada), phone(bob, ada.ws), phone(eve)
    eventually(lambda: rows(app, "pushes") == 0 and all(len(p.told()) == 1 for p in (a, b, e)))
    s = app.state.service
    s.push.stop()
    tell(app, ada.ws, "Pour deux personnes")
    tell(app, eve.ws, "Pour eve")
    def take():
        with s.db.tx() as c:
            return c.execute("SELECT user_id::text, workspace_id::text FROM cloud.next_push(60)").fetchone()
    first, second = take(), take()
    assert {first["workspace_id"], second["workspace_id"]} == {ada.ws, eve.ws} and take() is None
    assert rows(app, "pushes") == 3                                        # the third one waits for its workspace, it is not lost
    who = second["user_id"] if second["workspace_id"] == eve.ws else first["user_id"]
    with s.db.tx(user=who) as c:
        for table in ("push_devices", "pushes"):
            assert [str(x["workspace_id"]) for x in c.execute(f"SELECT workspace_id FROM cloud.{table}").fetchall()] == [eve.ws]
            assert c.execute(f"DELETE FROM cloud.{table} WHERE workspace_id = %s", (ada.ws,)).rowcount == 0
    with s.db.tx() as c:                                                   # and nothing to whoever is nobody
        assert c.execute("SELECT count(*) AS n FROM cloud.push_devices").fetchone()["n"] == 0


def test_addresses_and_keys_refused(app, person, fake):
    ada = person("ada")
    good = Browser(fake, "x").subscription
    keys = good["keys"]
    for wrong in ({"endpoint": "ftp://x/y"}, {"endpoint": "https://user:secret@push.example/x"}, {"keys": keys | {"auth": "AAAA"}}, {"keys": keys | {"p256dh": "A" * 87}},
                  {"keys": keys | {"p256dh": "é"}}):
        r = ada.call("PUT", "/cloud/push", json=good | wrong)
        assert (r.status_code, r.json()["detail"]) == (400, "Ce navigateur a donné une adresse de notification inutilisable."), wrong
    assert ada.call("PUT", "/cloud/push", json=good | {"more": 1}).status_code == 422
    assert ada.call("PUT", "/cloud/push", json=good, headers={"X-PrintOS-Request": ""}).status_code == 403
    assert rows(app, "push_devices") == 0


def test_never_towards_the_servers_own_network(settings, person, app, monkeypatch, fake):
    """In production, the guard of the webhooks: private addresses refused when it is given and when it is called."""
    ada = person("ada")
    app.state.service.settings.private_webhooks = False
    b = Browser(fake, "x").subscription
    for inside in ("https://10.0.0.1/x", "https://127.0.0.1/x", "http://push.example/x", "https://[::1]/x", "https://push.example:22/x"):
        assert ada.call("PUT", "/cloud/push", json=b | {"endpoint": inside}).status_code == 400, inside
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 443))])
    assert ada.call("PUT", "/cloud/push", json=b | {"endpoint": f"https://push.example:{fake.http.server_port}/x"}).status_code == 200
    eventually(lambda: rows(app, "pushes") == 0)
    assert fake.got == []


def test_not_offered_without_a_key(settings, person, app, fake):
    app.state.service.push.stop()
    app.state.service.push = None
    ada = person("ada")
    assert ada.get("/cloud/push")["key"] is None
    assert ada.call("PUT", "/cloud/push", json=Browser(fake, "x").subscription).status_code == 404


def test_the_account_says_it_and_takes_it_away(app, person, phone):
    ada = person("ada")
    p = phone(ada)
    told = ada.http.get("/api/me/export").json()["devices_told"]
    assert [(x["name"], x["alerts_only"]) for x in told] == [("Atelier ada", False)] and p.subscription["endpoint"] not in json.dumps(told)
    ada.post("/cloud/delete", {"name": "Atelier ada"})
    eventually(lambda: rows(app, "push_devices") == 0)
