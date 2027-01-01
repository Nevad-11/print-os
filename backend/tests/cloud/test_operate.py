"""What whoever runs the service does (operate.py), is told (alerts.py), and the name they give it."""
import json
import os
import time

import pytest

from printos.core import i18n
from printos_cloud.__main__ import main
from printos_cloud.alerts import Alerts

from .conftest import APP, HEADERS, OWNER, PASSWORD, Person, url_for


@pytest.fixture()
def operator(app, server, database, monkeypatch):
    for k, v in {"ENV": "development", "DATABASE_URL": url_for(database, APP), "OWNER_DATABASE_URL": url_for(database, OWNER), "PUBLIC_URL": "https://app.example.org"}.items():
        monkeypatch.setenv("PRINTOS_CLOUD_" + k, v)
    yield lambda *a: main(list(a))
    i18n.reset_cache()
    i18n.brand = "PRINT OS"


def browser(app):
    from fastapi.testclient import TestClient
    return TestClient(app, headers=HEADERS)


def test_someone_new_is_invited(app, operator, capsys, caplog):
    app.state.service.settings.signup = "invite"
    b = browser(app)
    body = {"email": "New@example.org", "password": PASSWORD, "name": "New"}
    assert b.post("/api/auth/signup", json=body).status_code == 403
    assert operator("invite", "not an address") == 2
    assert operator("invite", "New@example.org") == 0
    first = capsys.readouterr().out.split("token=")[1].split()[0]
    assert "Votre accès" in caplog.text
    assert operator("invite", "new@example.org") == 0                       # sent again: the first link is no good any more
    token = capsys.readouterr().out.split("token=")[1].split()[0]
    assert b.post("/api/invitations/show", json={"token": first}).status_code == 404
    assert b.post("/api/invitations/show", json={"token": token}).json() == {"email": "new@example.org", "role": None, "workspace": None, "organization": None}
    assert b.post("/api/auth/signup", json=body | {"invitation": first}).status_code == 403
    assert b.post("/api/auth/signup", json=body | {"invitation": token, "email": "other@example.org"}).status_code == 403
    assert b.post("/api/auth/signup", json=body | {"invitation": token}).status_code == 201
    assert b.post("/api/invitations/show", json={"token": token}).status_code == 404 and operator("invite", "new@example.org") == 1
    with app.state.service.db.tx() as c:
        assert not c.execute("SELECT 1 FROM cloud.welcomes").fetchone()
        with pytest.raises(Exception, match="permission denied"):           # the service cannot invite by itself
            c.execute("INSERT INTO cloud.welcomes(email_key, email, token_hash, expires_at) VALUES ('a', 'a', 'a', now())")


def test_an_account_is_closed_and_opened_again(app, operator, person, capsys):
    ada = person("ada")
    assert operator("suspend", "nobody@example.org") == 1 and operator("suspend", " Ada@example.org ") == 0
    assert ada.http.get("/api/me").status_code == 401
    sign_in = {"email": ada.email, "password": PASSWORD}
    assert browser(app).post("/api/auth/login", json=sign_in).status_code == 401 and operator("suspend", ada.email) == 1
    assert operator("restore", ada.email) == 0 and browser(app).post("/api/auth/login", json=sign_in).status_code == 200
    with app.state.service.db.tx() as c:
        assert [r["action"] for r in c.execute("SELECT action FROM cloud.security_log WHERE details ? 'operator' ORDER BY id")] == ["account.suspend", "account.restore"]


def test_who_is_there_and_with_which_plan(app, operator, person, capsys):
    ada = person("ada")
    ada.post("/printers", {"name": "x", "kind": "fdm"})
    assert operator("plan", ada.email, "--plan", "gold") == 2 and operator("plan", "nobody@example.org", "--plan", "pro") == 1
    assert operator("plan", ada.email, "--plan", "pro") == 0 and ada.me()["organizations"][0]["plan"]["key"] == "pro"
    with app.state.service.db.tx() as c:                                    # paid for: Stripe says which
        c.execute("UPDATE cloud.subscriptions SET provider_subscription = 'sub_x'")
    assert operator("plan", ada.email, "--plan", "free") == 1
    operator("invite", "waiting@example.org")
    capsys.readouterr()
    assert operator("people") == 0
    out = capsys.readouterr().out
    assert "ada@example.org" in out and "waiting@example.org" in out and [x.split() for x in out.splitlines() if x.startswith("Ada")][0][1:] == ["pro", "active", "1", "1", "0", "1", "0"]


def test_the_operator_is_told_once(app, server, monkeypatch):
    s = app.state.service
    s.settings.operator_email = "me@example.org"
    said = lambda: [x[1] for x in s.mailer.sent if x[0] == "me@example.org"]  # noqa: E731
    monkeypatch.setattr("printos_cloud.alerts.shutil.disk_usage", lambda _: type("D", (), {"free": 90, "total": 100}))
    scheduler = type("S", (), {"failures": {}, "stuck": lambda self: False})()
    a = Alerts(s, scheduler)
    now, hour = time.time(), 3600.0
    s.metrics.errors.by_logger.clear()
    a.check(now)
    assert said() == []
    a.check(now + 27 * hour)                                                # never a backup since the first start
    assert said() == ["[PRINT OS] à regarder : sauvegarde"]
    Alerts(s, scheduler).check(now + 28 * hour)                             # started again in between
    assert len(said()) == 1
    a.check(now + 52 * hour)
    assert len(said()) == 2                                                 # a day later, still none
    (s.settings.data_dir / "last-backup").write_text("")
    os.utime(s.settings.data_dir / "last-backup", (now + 52 * hour,) * 2)
    a.check(now + 53 * hour)
    assert said()[-1] == "[PRINT OS] retour à la normale : sauvegarde" and json.loads(a.file.read_text())["told"] == {}
    s.metrics.errors.by_logger["printos.x"] += 1
    scheduler.failures["cloud-plans"] = 3
    a.check(now + 54 * hour)
    assert said()[-1] == "[PRINT OS] à regarder : tâches du service, erreurs"
    a.check(now + 54.2 * hour)                                              # no new error, the job goes on again
    assert said()[-1] == "[PRINT OS] retour à la normale : tâches du service" and len(said()) == 5
    monkeypatch.setattr("printos_cloud.alerts.shutil.disk_usage", lambda _: type("D", (), {"free": 10, "total": 100}))

    def down(*a, **k):
        raise OSError("no mail server")
    monkeypatch.setattr(s.mailer, "send", down)
    with pytest.raises(OSError):
        a.check(now + 55 * hour)
    monkeypatch.undo()
    monkeypatch.setattr("printos_cloud.alerts.shutil.disk_usage", lambda _: type("D", (), {"free": 10, "total": 100}))
    a.check(now + 55.1 * hour)                                              # tried again
    assert said()[-1] == "[PRINT OS] à regarder : disque"


def test_another_name_everywhere(settings, tmp_path):
    from fastapi.testclient import TestClient

    from printos_cloud.app import create_app
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "cloud.html").write_text('<!doctype html>\n<html lang="fr"><title>PRINT OS Cloud</title></html>')
    (web / "sw.js").write_text('const t = "PRINT OS";')
    (web / "assets" / "manifest-x.webmanifest").write_text('{"name": "PRINT OS Cloud"}')
    settings.web_dir, settings.brand = web, "Couche & Co"
    try:
        app = create_app(settings)
        with TestClient(app, headers=HEADERS) as c:
            page = c.get("/")
            assert page.headers["content-type"].startswith("text/html") and 'data-brand="Couche &amp; Co" lang="fr"><title>Couche &amp; Co Cloud' in page.text
            assert c.get("/sw.js").text == 'const t = "Couche & Co";' and "javascript" in c.get("/sw.js").headers["content-type"]
            assert c.get("/assets/manifest-x.webmanifest").json() == {"name": "Couche & Co Cloud"}
            ada = Person(app, "ada", workspace=None)
            assert "Couche & Co Cloud" in app.state.service.mailer.sent[-1][2] and "PRINT OS" not in app.state.service.mailer.sent[-1][2]
            uri = ada.http.post("/api/me/factor", json={"password": PASSWORD}).json()["uri"]
            assert "issuer=Couche%20%26%20Co" in uri
    finally:
        i18n.brand = "PRINT OS"
