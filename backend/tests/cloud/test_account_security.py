"""Second factor, change of address and its undoing, passwords found in leaks."""
import hashlib
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from printos_cloud import factor, security

from .conftest import APP, OWNER, PASSWORD, accepted_before_429, url_for
from .test_accounts import browser, last_link

NEW = "another long password"


@pytest.fixture()
def clock(monkeypatch):
    """The time that the codes are computed from; the rest of the service keeps the real one."""
    class Clock:
        now = float(int(time.time()) // 30 * 30 + 5)

        def time(self):
            return self.now
    c = Clock()
    monkeypatch.setattr(factor, "time", c)
    return c


class Phone:
    """An authenticator application."""

    def __init__(self, secret, clock):
        import base64
        self.secret, self.clock = base64.b32decode(secret), clock

    def code(self, ahead=0):
        return factor.totp(self.secret, int(self.clock.now) // 30 + ahead)

    def next(self):
        self.clock.now += 30
        return self.code()


def turn_on(p, clock):
    r = p.http.post("/api/me/factor", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    phone = Phone(r.json()["secret"], clock)
    r = p.http.post("/api/me/factor/confirm", json={"code": phone.code()})
    assert r.status_code == 200, r.text
    return phone, r.json()["codes"]


def login(app, code=None, email="ada@example.org", password=PASSWORD):
    b = browser(app)
    r = b.post("/api/auth/login", json={"email": email, "password": password} | ({"code": code} if code else {}))
    return b, r


def forget_attempts(app):
    with app.state.service.db.tx() as c:
        c.execute("DELETE FROM cloud.rate_limits")


def test_the_codes_are_those_of_the_standard():
    # RFC 6238, appendix B (its eight digits, of which six are used)
    for t, code in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")):
        assert factor.totp(b"12345678901234567890", t // 30) == code[-6:]


def test_turning_it_on(app, person, clock):
    ada = person("ada")
    assert ada.me()["user"]["second_factor"] == {"available": True, "on": False, "codes": 0} and browser(app).get("/api/auth/config").json()["second_factor"] is True
    other, _ = login(app)
    assert other.get("/api/me").status_code == 200
    assert ada.http.post("/api/me/factor", json={"password": "wrong wrong"}).status_code == 403
    r = ada.http.post("/api/me/factor", json={"password": PASSWORD}).json()
    assert r["uri"] == f"otpauth://totp/PRINT%20OS:ada%40example.org?secret={r['secret']}&issuer=PRINT%20OS"
    # shown is not proved: nothing is asked at sign-in yet, and a wrong code turns nothing on
    assert login(app)[1].json() == {"ok": True}
    phone = Phone(r["secret"], clock)
    assert ada.http.post("/api/me/factor/confirm", json={"code": "000000" if phone.code() != "000000" else "000001"}).status_code == 400
    assert not ada.me()["user"]["second_factor"]["on"]
    r = ada.http.post("/api/me/factor/confirm", json={"code": f" {phone.code()[:3]} {phone.code()[3:]} "})
    codes = r.json()["codes"]
    assert len(set(codes)) == 10 and all(re.fullmatch(r"(\w{4}-){3}\w{4}", x) for x in codes)
    assert ada.me()["user"]["second_factor"] == {"available": True, "on": True, "codes": 10}
    assert other.get("/api/me").status_code == 401                       # opened with the password alone
    assert ada.http.post("/api/me/factor", json={"password": PASSWORD}).status_code == 409
    assert ada.http.post("/api/me/factor/confirm", json={"code": phone.next()}).status_code == 400
    assert app.state.service.mailer.sent[-1][1] == "Double authentification activée"
    with app.state.service.db.tx() as c:
        stored = str(c.execute("SELECT * FROM cloud.user_factors").fetchall()) + str(c.execute("SELECT * FROM cloud.recovery_codes").fetchall())
    import base64
    assert base64.b32encode(phone.secret).decode() not in stored and repr(phone.secret)[2:-1] not in stored and not any(x in stored for x in codes)


def test_signing_in_with_it(app, person, clock):
    ada = person("ada")
    phone, codes = turn_on(ada, clock)
    b, r = login(app)
    assert r.json() == {"ok": False, "second_factor": True} and "set-cookie" not in r.headers and b.get("/api/me").status_code == 401
    # someone who does not know the password is not told that there is a second factor
    assert login(app, password="wrong wrong wrong")[1].json() == login(app, email="nobody@example.org")[1].json()
    assert login(app, phone.code())[1].status_code == 401                 # the one that turned it on: used
    good = phone.next()
    b, r = login(app, good)
    assert r.json() == {"ok": True} and b.get("/api/me").status_code == 200
    assert login(app, good)[1].status_code == 401                         # seen over a shoulder, too late
    assert login(app, phone.code(-1))[1].status_code == 401               # older than one already used
    forget_attempts(app)
    clock.now += 90
    assert login(app, phone.code(-2))[1].status_code == 401 and login(app, phone.code(2))[1].status_code == 401
    assert login(app, phone.code(1))[1].status_code == 200                # a telephone half a minute ahead
    forget_attempts(app)
    # without the telephone
    assert login(app, codes[0].lower().replace("-", " "))[1].status_code == 200
    assert login(app, codes[0])[1].status_code == 401 and login(app, "AAAA-AAAA-AAAA-AAAA")[1].status_code == 401
    assert ada.me()["user"]["second_factor"]["codes"] == 9
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT count(*) AS n FROM cloud.security_log WHERE action = 'login.refused' AND details ->> 'factor' = 'true'").fetchone()["n"] >= 5


def test_the_same_code_twice_at_once(app, person, clock, monkeypatch):
    ada = person("ada")
    phone, codes = turn_on(ada, clock)
    vault, together = app.state.service.vault, threading.Barrier(4)
    opened = vault.open
    monkeypatch.setattr(vault, "open", lambda *a: (together.wait(10), opened(*a))[1])      # all four have read "not used yet"
    for code in (phone.next(), codes[0]):
        answers = []
        gate = threading.Barrier(4)

        def go():
            gate.wait()
            answers.append(factor.check(app.state.service, ada.me()["user"]["id"], code))
        ts = [threading.Thread(target=go) for _ in range(4)]
        [t.start() for t in ts], [t.join() for t in ts]
        assert sorted(answers) == [False, False, False, True]


def test_guessing_the_code(app, person, clock):
    ada = person("ada")
    phone, codes = turn_on(ada, clock)
    forget_attempts(app)
    uid = ada.me()["user"]["id"]

    def guess():
        class R:
            status_code = 200
        try:
            factor.check(app.state.service, uid, "123456")
        except security.TooMany:
            R.status_code = 429
        return R
    assert accepted_before_429(guess, 5) <= 10
    assert login(app, phone.next())[1].status_code == 429                 # even the right one, for a while
    assert login(app, codes[3])[1].status_code == 200                     # but its owner is not locked out


def test_turning_it_off_and_new_codes(app, person, clock):
    ada = person("ada")
    assert ada.http.post("/api/me/factor/codes", json={"password": PASSWORD}).status_code == 409
    phone, codes = turn_on(ada, clock)
    for body in ({"password": PASSWORD}, {"password": PASSWORD, "code": "nope"}, {"password": "wrong wrong", "code": codes[0]}):
        assert ada.http.post("/api/me/factor/delete", json=body).status_code == 403
        assert ada.http.post("/api/me/factor/codes", json=body).status_code == 403
    assert ada.me()["user"]["second_factor"] == {"available": True, "on": True, "codes": 10}  # a wrong password does not use a code up
    forget_attempts(app)
    fresh = ada.http.post("/api/me/factor/codes", json={"password": PASSWORD, "code": phone.next()}).json()["codes"]
    assert not set(fresh) & set(codes)
    assert login(app, codes[1])[1].status_code == 401 and login(app, fresh[1])[1].status_code == 200
    assert ada.http.post("/api/me/factor/delete", json={"password": PASSWORD, "code": fresh[2]}).status_code == 200
    assert ada.me()["user"]["second_factor"] == {"available": True, "on": False, "codes": 0} and login(app)[1].json() == {"ok": True}
    assert app.state.service.mailer.sent[-1][1] == "Double authentification désactivée"
    turn_on(ada, clock)                                                    # and on again, with another secret


def test_a_new_password_does_not_get_round_it(app, person, clock):
    ada = person("ada")
    phone, _ = turn_on(ada, clock)
    browser(app).post("/api/auth/forgot", json={"email": ada.email})
    assert browser(app).post("/api/auth/reset", json={"token": last_link(app, "reset"), "password": NEW}).status_code == 200
    assert login(app, password=NEW)[1].json() == {"ok": False, "second_factor": True}
    assert login(app, phone.next(), password=NEW)[1].json() == {"ok": True}


def test_each_their_own(app, person, clock):
    ada, eve = person("ada"), person("eve")
    phone, codes = turn_on(ada, clock)
    eve_phone, _ = turn_on(eve, clock)
    assert login(app, eve_phone.next())[1].status_code == 401
    assert login(app, codes[0], email=eve.email)[1].status_code == 401
    assert login(app, phone.code())[1].status_code == 200
    # the secret of one, copied on the row of the other, opens nothing
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.user_factors SET last_step = 0, secret = (SELECT secret FROM cloud.user_factors WHERE user_id = %s) WHERE user_id = %s",
                  (eve.me()["user"]["id"], ada.me()["user"]["id"]))
    assert login(app, eve_phone.next())[1].status_code == 401


def test_changing_the_key_of_the_service(app, person, clock, database, monkeypatch, capsys):
    import base64

    from printos_cloud.__main__ import main
    from printos_cloud.vault import Vault, read_keys
    ada = person("ada")
    phone, codes = turn_on(ada, clock)
    old, new = app.state.service.settings.secret_key, base64.b64encode(b"n" * 32).decode()
    for k, v in {"ENV": "development", "DATABASE_URL": url_for(database, APP), "OWNER_DATABASE_URL": url_for(database, OWNER), "SECRET_KEY": f"{new},{old}"}.items():
        monkeypatch.setenv("PRINTOS_CLOUD_" + k, v)
    assert main(["rekey"]) == 0 and "first key: 1" in capsys.readouterr().out
    app.state.service.vault = Vault(read_keys(new))
    assert login(app, phone.next())[1].status_code == 200
    app.state.service.vault = None                                         # key lost: the recovery codes still open
    assert login(app, phone.next())[1].status_code == 401 and login(app, codes[0])[1].status_code == 200
    assert browser(app).get("/api/auth/config").json()["second_factor"] is False
    eve = person("eve")
    assert eve.http.post("/api/me/factor", json={"password": PASSWORD}).status_code == 409

    # telephone and codes lost: whoever runs the service, once sure of who asks
    assert main(["factor-off", "nobody@example.org"]) == 1
    assert main(["factor-off", " Ada@example.org"]) == 0
    assert ada.http.get("/api/me").status_code == 401 and login(app)[1].json() == {"ok": True}
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT details FROM cloud.security_log WHERE action = 'factor.off'").fetchone()["details"] == {"operator": True}


def verified(app, p):
    assert browser(app).post("/api/auth/verify", json={"token": last_link(app, "verify")}).status_code == 200


def sent_to(app, address):
    return [m for m in app.state.service.mailer.sent if m[0] == address]


def test_changing_the_address(app, person, clock):
    ada = person("ada")
    verified(app, ada)
    person("eve")
    ask = lambda **b: ada.http.post("/api/me/email", json={"email": "ada@new.example", "password": PASSWORD} | b).status_code  # noqa: E731
    assert ask(password="wrong wrong") == 403 and ask(email="not an address") == 422 and ask(email="Eve@example.org") == 409 and ask() == 200
    assert ada.me()["user"]["email"] == "ada@example.org"                  # nothing before the link is opened
    browser(app).post("/api/auth/forgot", json={"email": "ada@example.org"})
    old_reset, token = last_link(app, "reset"), last_link(app, "email")
    assert not any(token in m[2] for m in sent_to(app, "ada@example.org"))
    b = browser(app)
    assert b.post("/api/auth/verify", json={"token": token}).status_code == 400
    assert b.post("/api/auth/email", json={"token": token}).json() == {"ok": True}
    assert b.post("/api/auth/email", json={"token": token}).status_code == 400
    me = ada.me()["user"]
    assert me["email"] == "ada@new.example" and me["verified"]
    assert login(app, email="ADA@new.example")[1].json() == {"ok": True} and login(app)[1].status_code == 401
    # a link sent earlier to the former address does not open the account any more
    assert b.post("/api/auth/reset", json={"token": old_reset, "password": NEW}).status_code == 400
    assert "« restore" not in str(sent_to(app, "ada@new.example")) and "/#/restore?token=" in sent_to(app, "ada@example.org")[-1][2]


def test_an_address_taken_meanwhile(app, person):
    ada = person("ada")
    assert ada.http.post("/api/me/email", json={"email": "bob@example.org", "password": PASSWORD}).status_code == 200
    token = last_link(app, "email")
    person("bob")
    assert browser(app).post("/api/auth/email", json={"token": token}).status_code == 409
    assert ada.me()["user"]["email"] == "ada@example.org"


def test_an_address_mistyped_at_sign_up(app, person):
    """It may be the one of someone else, who must not be able to take the account back."""
    ada = person("ada")
    assert ada.http.post("/api/me/email", json={"email": "right@example.org", "password": PASSWORD}).status_code == 200
    before = len(sent_to(app, "ada@example.org"))
    assert browser(app).post("/api/auth/email", json={"token": last_link(app, "email")}).status_code == 200
    assert len(sent_to(app, "ada@example.org")) == before and ada.me()["user"]["email"] == "right@example.org"


def test_taking_the_account_back(app, person, clock):
    """Someone knew the password: they change the address, twice, turn on a second factor of theirs, and change the password."""
    ada = person("ada")
    verified(app, ada)
    thief, _ = login(app)

    def move(to):
        assert thief.post("/api/me/email", json={"email": to, "password": PASSWORD}).status_code == 200
        assert browser(app).post("/api/auth/email", json={"token": last_link(app, "email")}).status_code == 200
        return last_link(app, "restore")
    mine, theirs = move("thief@evil.example"), move("thief2@evil.example")
    thief.ada = None
    r = thief.post("/api/me/factor", json={"password": PASSWORD}).json()
    assert thief.post("/api/me/factor/confirm", json={"code": Phone(r["secret"], clock).code()}).status_code == 200

    r = browser(app).post("/api/auth/restore", json={"token": mine})
    assert r.status_code == 200
    assert thief.get("/api/me").status_code == 401
    assert login(app)[1].status_code == 401                                # the password someone else knew
    assert browser(app).post("/api/auth/restore", json={"token": theirs}).status_code == 400      # their own way back is closed
    assert browser(app).post("/api/auth/reset", json={"token": r.json()["reset"], "password": NEW}).status_code == 200
    b, r = login(app, password=NEW)
    assert r.json() == {"ok": True} and b.get("/api/me").json()["user"] | {"id": 0} == {
        "id": 0, "email": "ada@example.org", "name": "Ada", "lang": "fr", "verified": True, "second_factor": {"available": True, "on": False, "codes": 0}}


def test_the_way_back_of_the_first_owner_stays(app, person, clock):
    """The other person uses theirs first."""
    ada = person("ada")
    verified(app, ada)
    phone, _ = turn_on(ada, clock)

    def move(to):
        assert ada.http.post("/api/me/email", json={"email": to, "password": PASSWORD}).status_code == 403      # the second factor is asked for
        assert ada.http.post("/api/me/email", json={"email": to, "password": PASSWORD, "code": phone.next()}).status_code == 200
        assert browser(app).post("/api/auth/email", json={"token": last_link(app, "email")}).status_code == 200
        return last_link(app, "restore")
    first, second = move("b@evil.example"), move("c@evil.example")
    assert browser(app).post("/api/auth/restore", json={"token": second}).status_code == 200
    r = browser(app).post("/api/auth/restore", json={"token": first})
    assert r.status_code == 200
    browser(app).post("/api/auth/reset", json={"token": r.json()["reset"], "password": NEW})
    # a second factor older than the change is the owner's: it stays
    assert login(app, password=NEW)[1].json() == {"ok": False, "second_factor": True}
    assert login(app, phone.next(), password=NEW)[1].json() == {"ok": True}


def test_a_password_change_is_told(app, person):
    ada = person("ada")
    assert ada.http.post("/api/me/password", json={"current": PASSWORD, "password": NEW}).status_code == 200
    assert app.state.service.mailer.sent[-1][:2] == ("ada@example.org", "Mot de passe changé")


@pytest.fixture()
def leaks():
    """A stand-in for Pwned Passwords, that knows one password."""
    known, asked = hashlib.sha1(b"password123456").hexdigest().upper(), []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            asked.append((self.path, dict(self.headers)))
            body = "\r\n".join(["0002EEFFB2CCA91812B5CC9956854E22BEB:4"] + ([f"{known[5:]}:71"] if self.path.endswith(known[:5]) else [])
                               + [hashlib.sha1(NEW.encode()).hexdigest().upper()[5:] + ":0"]).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.asked, server.known = asked, known
    yield server
    server.shutdown()
    server.server_close()


def test_a_password_found_in_a_leak(app, person, leaks, caplog):
    s = app.state.service.settings
    s.leaked_passwords = f"http://127.0.0.1:{leaks.server_port}"
    ada = person("ada")
    sign_up = lambda p, **b: browser(app).post("/api/auth/signup", json={"email": "bob@example.org", "name": "Robert Martin", "password": p} | b)  # noqa: E731
    r = sign_up("password123456")
    assert r.status_code == 422 and "fuite" in r.json()["detail"]
    assert ada.http.post("/api/me/password", json={"current": PASSWORD, "password": "password123456"}).status_code == 422
    browser(app).post("/api/auth/forgot", json={"email": ada.email})
    token = last_link(app, "reset")
    assert browser(app).post("/api/auth/reset", json={"token": token, "password": "password123456"}).status_code == 422
    assert browser(app).post("/api/auth/reset", json={"token": token, "password": NEW}).status_code == 200      # zero times: padding; and the link still served
    # five characters of a hash, and nothing about the person
    assert all(re.fullmatch(r"/range/[0-9A-F]{5}", p) for p, _ in leaks.asked) and leaks.known[5:] not in str(leaks.asked)
    assert "example.org" not in str(leaks.asked).lower() and leaks.asked[0][1]["Add-Padding"] == "true"
    # the service does not answer: nobody is kept out
    s.leaked_passwords = "http://127.0.0.1:9"
    assert sign_up("password123456").status_code == 201 and "not checked" in caplog.text


def test_a_password_that_says_who_one_is(app, person):
    ada = person("ada")
    for password, about in (("robert martin", {}), ("Bob.martin@example.org", {"email": "bob.martin@example.org"}), ("BOB.MARTIN", {"email": "bob.martin@example.org"})):
        r = browser(app).post("/api/auth/signup", json={"email": "bob@example.org", "name": "Robert Martin", "password": password} | about)
        assert r.status_code == 422 and "deviner" in r.json()["detail"], password
    assert ada.http.post("/api/me/password", json={"current": PASSWORD, "password": "ada@example.org"}).status_code == 422


@pytest.mark.parametrize("given, kept", [("true", "https://api.pwnedpasswords.com"), ("false", ""), ("", ""), ("https://leaks.example/", "https://leaks.example")])
def test_the_setting(settings, given, kept):
    assert type(settings)(**(settings.model_dump() | {"leaked_passwords": given})).leaked_passwords == kept
    with pytest.raises(ValueError):
        type(settings)(**(settings.model_dump() | {"leaked_passwords": "http://leaks.example"}))


def test_deleting_the_account_asks_for_it_too(app, person, clock):
    ada = person("ada")
    phone, _ = turn_on(ada, clock)
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 403
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD, "code": phone.next()}).status_code == 200
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT (SELECT count(*) FROM cloud.user_factors) + (SELECT count(*) FROM cloud.recovery_codes) AS n").fetchone()["n"] == 0
