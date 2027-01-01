"""The look at a server before it is opened (check.py), against servers of this computer."""
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from printos_cloud import check
from printos_cloud.check import BAD, GOOD, LOOK, Check, resolvers, txt
from printos_cloud.config import CloudSettings


@pytest.fixture()
def web():
    state = {"/api/health": (200, "{}"), "/mentions-legales": (200, "<html>"), "/conditions": (200, "")}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            code, body = state.get(self.path, (404, ""))
            self.send_response(code)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield state, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture()
def look(web, tmp_path):
    def make(**kw):
        return Check(CloudSettings(**({"env": "development", "database_url": "postgresql://x@db/x", "public_url": web[1], "data_dir": tmp_path} | kw)), web[1])
    return make


def found(c: Check, how: str) -> str:
    return " | ".join(t for h, t in c.found if h == how)


def test_a_service_that_answers(look, web):
    c = look()
    c.pages()
    assert not found(c, BAD) and "mentions légales" in found(c, GOOD) and "liens absents" in found(c, LOOK)
    web[0]["/api/health"] = (503, "")
    web[0]["/mentions-legales"] = (200, '<meta name="robots" content="noindex">')
    c = look()
    c.pages()
    assert "503" in found(c, BAD) and "brouillon" in found(c, BAD)
    del web[0]["/mentions-legales"]
    c = look()
    c.pages()
    assert "pas écrit" in found(c, BAD)


def test_nobody_answers(look):
    c = look(public_url="http://127.0.0.1:9")
    c.pages()
    assert "ne répond pas" in found(c, BAD)


def test_backup_and_settings(look, tmp_path, monkeypatch):
    c = look(secret_key="dGhpcyBrZXkgaXMgb25seSBmb3IgdGhlIHRlc3RzISE=", operator_email="me@example.org")
    c.keeping()
    c.settings()
    assert "aucune sauvegarde" in found(c, LOOK) and "PUSH_KEY" in found(c, LOOK) and "rien n'est vendu" in found(c, GOOD)
    (tmp_path / "last-backup").write_text("")
    os.utime(tmp_path / "last-backup", (time.time() - 30 * 3600,) * 2)
    c = look()
    c.keeping()
    assert "il y a 30 h" in found(c, BAD)
    sells = dict(stripe_secret_key="sk_test_x", stripe_webhook_secret="whsec_x", stripe_prices="pro=price_x")
    for live, word in ((False, "mode test"), (True, "RÉELS")):
        c = look(**(sells | ({"stripe_secret_key": "sk_live_x", "stripe_live": True} if live else {})))
        c.settings()
        assert word in found(c, LOOK)


def test_the_whole_says_whether_it_is_ready(look, monkeypatch, capsys):
    monkeypatch.setattr(check.socket, "getaddrinfo", lambda h, port, *a, **k: [(2, 1, 6, "", ("127.0.0.1", port))])
    c = look()
    assert c.run("") == 0 and "0 problème(s)" in capsys.readouterr().out and "pas envoyés" in found(c, LOOK)

    def nowhere(*a, **k):
        raise OSError("no such name")
    monkeypatch.setattr(check.socket, "getaddrinfo", nowhere)
    c = look()
    assert c.run("") == 1 and "enregistrement A" in found(c, BAD) and "non vérifiés" in found(c, LOOK)


def dns(records: list[bytes], wrong: bool = False) -> int:
    """A name server that gives these TXT records to one question, next to another kind of record."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))

    def serve() -> None:
        data, who = s.recvfrom(4096)
        end = data.index(b"\0", 12) + 5
        out = (b"xx" if wrong else data[:2]) + struct.pack(">HHHHH", 0x8180, 1, len(records) + 1, 0, 0) + data[12:end]
        out += b"\xc0\x0c" + struct.pack(">HHIH", 5, 1, 60, 2) + b"\xc0\x0c"
        for r in records:
            parts = [r[i:i + 255] for i in range(0, len(r), 255)]
            body = b"".join(bytes([len(p)]) + p for p in parts)
            out += b"\xc0\x0c" + struct.pack(">HHIH", 16, 1, 60, len(body)) + body
        s.sendto(out, who)
        s.close()
    threading.Thread(target=serve, daemon=True).start()
    return s.getsockname()[1]


def test_who_may_send_for_a_name(tmp_path):
    long = b"v=spf1 " + b"include:a.example " * 20 + b"-all"
    assert txt("example.org", "127.0.0.1", dns([b"other", long])) == ["other", long.decode()]
    assert txt("exemplé.fr", "127.0.0.1", dns([])) == []
    with pytest.raises(OSError):
        txt("example.org", "127.0.0.1", dns([b"x"], wrong=True))
    (tmp_path / "r").write_text("search x\nnameserver 10.0.0.1\nnameserver ::1\n")
    assert resolvers(tmp_path / "r") == ["10.0.0.1"] and resolvers(tmp_path / "none") == []


def test_the_mail_provider(look, monkeypatch):
    smtp = dict(mailer="smtp", smtp_host="smtp.example.org", smtp_user="u", smtp_password="p", mail_from="X <service@example.org>")
    monkeypatch.setattr(check, "resolvers", lambda: ["127.0.0.1"])
    monkeypatch.setattr(check, "txt", lambda name, server: ["v=spf1 -all"] if name == "example.org" else [])
    sent = []

    class Smtp:
        good = True

        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def starttls(self, **k): ...

        def login(self, u, p):
            if not Smtp.good:
                raise check.smtplib.SMTPAuthenticationError(535, b"no")

        def send_message(self, m): sent.append(m)
    monkeypatch.setattr("smtplib.SMTP", Smtp)
    c = look(**smtp)
    c.mail("me@example.org")
    assert "SPF de example.org présent" in found(c, GOOD) and "DMARC de example.org absent" in found(c, LOOK) and sent[0]["To"] == "me@example.org"
    Smtp.good = False
    c = look(**smtp)
    c.mail("me@example.org")
    assert "535" in found(c, BAD) and len(sent) == 1
