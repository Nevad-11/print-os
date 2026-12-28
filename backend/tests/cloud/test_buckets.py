"""Files in an S3-compatible bucket. The whole suite runs on a real server when PRINTOS_CLOUD_TEST_S3 says where one is
(conftest.py); here, what a real server does not do when asked: break down, cut an answer, refuse a key."""
import hashlib
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient

from printos_cloud import buckets
from printos_cloud.buckets import Bucket, StorageDown
from printos_cloud.config import CloudSettings

from .conftest import HEADERS, kept, url_for
from .test_library import on_disk, send, usage

KEYS = {"s3_region": "here", "s3_key_id": "key", "s3_secret": "not a secret: tests only"}


class FakeS3:
    """A bucket in memory. `failures`: what the next requests get instead of their answer: a status, "cut", "hang up"."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.asked: list[tuple[str, str]] = []
        self.failures: list = []
        self.down = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a): pass

            def answer(self, status, body=b"", **headers):
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def handle_one(self):
                u = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                key = unquote(u.path).removeprefix("/files").lstrip("/")
                fake.asked.append((self.command, key))
                failure = 503 if fake.down else fake.failures.pop(0) if fake.failures else None
                if failure == "hang up":
                    self.close_connection = True
                    return
                if isinstance(failure, int):
                    return self.answer(failure, b"<Error><Code>Broken</Code><Message>/secret/path</Message></Error>")
                if hashlib.sha256(body).hexdigest() != self.headers["x-amz-content-sha256"] or "Credential=key/" not in self.headers["Authorization"]:
                    return self.answer(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
                if self.command == "PUT":
                    source = self.headers.get("x-amz-copy-source")
                    if source and unquote(source).removeprefix("/files/") not in fake.objects:
                        return self.answer(404)
                    fake.objects[key] = fake.objects[unquote(source).removeprefix("/files/")] if source else body
                    return self.answer(200)
                if self.command == "DELETE":
                    fake.objects.pop(key, None)
                    return self.answer(204)
                if not key:
                    prefix = parse_qs(u.query)["prefix"][0] if "prefix=" in u.query and parse_qs(u.query).get("prefix") else ""
                    items = "".join(f"<Contents><Key>{escape(k)}</Key><Size>{len(v)}</Size></Contents>" for k, v in sorted(fake.objects.items()) if k.startswith(prefix))
                    return self.answer(200, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>{items}</ListBucketResult>'.encode())
                if key not in fake.objects:
                    return self.answer(404)
                data = fake.objects[key]
                if failure == "cut":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data[:len(data) // 2])
                    self.close_connection = True
                    return
                self.answer(200, data, ETag='"x"')
            do_GET = do_PUT = do_HEAD = do_DELETE = handle_one
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/files"


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setattr(buckets.time, "sleep", lambda s: None)
    f = FakeS3()
    yield f
    f.http.shutdown()
    f.http.server_close()


@pytest.fixture()
def bucket(fake):
    """Every service of this file, on the fake server (instead of the fixture of conftest.py)."""
    return KEYS | {"s3_url": fake.url}


def test_the_signature(tmp_path, monkeypatch):
    """The example published by Amazon (GET with a range), so that what our own servers accept is not all we know."""
    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2013, 5, 24, tzinfo=UTC)
    monkeypatch.setattr(buckets, "datetime", Then)
    b = Bucket("https://examplebucket.s3.amazonaws.com/x", "us-east-1", "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", tmp_path)
    monkeypatch.setattr(b, "host", "examplebucket.s3.amazonaws.com")
    h = b._signed("GET", "/", "max-keys=2&prefix=J", buckets.EMPTY, {})
    assert h["Authorization"].endswith("SignedHeaders=host;x-amz-content-sha256;x-amz-date, Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


def test_settings(tmp_path):
    ok = {"env": "production", "database_url": "postgresql://x", "public_url": "https://x.example", "mailer": "smtp", "smtp_host": "h", "mail_from": "a@x.example", "data_dir": tmp_path} \
        | KEYS | {"s3_url": "https://s3.example.com/bucket/folder"}
    assert CloudSettings(**ok).s3_url and "not a secret" not in repr(CloudSettings(**ok))
    for wrong in ({"s3_url": "http://s3.example.com/bucket"}, {"s3_url": "https://s3.example.com"}, {"s3_url": "https://key:secret@s3.example.com/bucket"}, {"s3_secret": ""}, {"s3_key_id": ""}):
        with pytest.raises(ValueError):
            CloudSettings(**ok | wrong)


def test_a_store_that_fails_and_comes_back(person, fake, settings, app, caplog):
    ada = person("ada")
    fake.failures = [503, "hang up"]                                       # both are asked again, and nobody sees it
    m = send(ada, b"solid a").json()
    assert ada.call("GET", f"/models/{m['id']}/file").content == b"solid a" and list(fake.objects) == [f"{ada.ws}/files/{m['file_path']}"]
    # not there for longer: said, and nothing half done
    fake.failures = [503] * 3
    r = send(ada, b"solid b")
    assert r.status_code == 503 and r.json()["detail"] == "Les fichiers sont momentanément indisponibles. Réessayez dans un instant."
    assert ada.get("/models")["total"] == 1 and usage(ada) == pytest.approx(7)
    fake.failures = [500] * 3
    assert ada.call("GET", f"/models/{m['id']}/file").status_code == 503
    fake.failures = [403]                                                  # no use asking again
    before = len(fake.asked)
    assert ada.call("GET", f"/models/{m['id']}/file").status_code == 503 and len(fake.asked) == before + 1
    assert "Broken" in caplog.text and "/secret/path" not in caplog.text and "not a secret" not in caplog.text and m["file_path"] not in caplog.text
    # deleted while it is away: done for the person, and the content goes at the next round
    fake.down = True
    assert ada.call("DELETE", f"/models/{m['id']}").status_code == 200 and usage(ada) == 0 and len(fake.objects) == 1
    app.state.scheduler.files()
    assert len(fake.objects) == 1
    fake.down = False
    app.state.scheduler.files()
    assert fake.objects == {}


def test_an_answer_cut_in_the_middle(person, fake, app):
    ada = person("ada")
    m = send(ada, b"solid " + b"a" * 200_000).json()
    files = app.state.service.files.contents
    key = f"{ada.ws}/files/{m['file_path']}"
    for read in (files.open, lambda k: files.local(k).__enter__()):
        fake.failures = ["cut"]
        with pytest.raises(StorageDown):
            read(key)
    assert list(files.incoming().iterdir()) == []                          # nothing half read stays
    with files.local(key) as p:
        assert p.suffix == ".stl" and p.read_bytes() == fake.objects[key]
    assert list(files.incoming().iterdir()) == []


def test_a_key_stays_in_its_place(fake, tmp_path):
    b = Bucket(fake.url, "here", "key", KEYS["s3_secret"], tmp_path)
    for key in ("../x", "a/../../x", "/x", "a//x", "a/./x", ""):
        with pytest.raises(FileNotFoundError):
            b.put(key, b"x")
    assert fake.asked == []


def test_it_starts_only_with_a_bucket_that_answers(app, fake):
    fake.failures = [403] * 3
    with pytest.raises(StorageDown), TestClient(app, headers=HEADERS):
        pass


def test_verify(app, server, person, fake, database, settings, monkeypatch, capsys):
    from printos_cloud.__main__ import main

    from .conftest import OWNER
    ada = person("ada")
    a, b = send(ada, b"solid a").json(), send(ada, b"solid b").json()
    for k, v in (KEYS | {"s3_url": fake.url, "env": "development", "database_url": settings.database_url, "owner_database_url": url_for(database, OWNER), "data_dir": str(settings.data_dir)}).items():
        monkeypatch.setenv("PRINTOS_CLOUD_" + k.upper(), v)
    assert main(["verify", "--contents"]) == 0 and "2 good, 0 missing" in capsys.readouterr().out
    everything = Bucket.all
    with monkeypatch.context() as m:                                       # one stored after the list was read
        m.setattr(Bucket, "all", lambda self, prefix="": [x for x in everything(self, prefix) if not x["key"].endswith(b["file_path"])])
        assert main(["verify"]) == 0 and "2 good, 0 missing" in capsys.readouterr().out
    fake.objects[f"{ada.ws}/files/{a['file_path']}"] = b"solid c"
    del fake.objects[f"{ada.ws}/files/{b['file_path']}"]
    fake.objects["elsewhere/files/x"] = b"x"
    assert main(["verify", "--contents"]) == 1
    out = capsys.readouterr().out
    assert "content changed" in out and "missing" in out and "0 good, 2 missing or damaged, 1 not in the database" in out


def test_a_deleted_workspace(person, fake, settings):
    ada, eve = person("ada"), person("eve")
    for i in range(3):
        send(ada, b"solid a%d" % i)
    send(eve, b"solid e")
    assert len(on_disk(settings, ada.ws)) == 3
    ada.post("/cloud/delete", {"name": "Atelier ada"})
    assert list(kept(settings)) == [k for k in kept(settings) if k.startswith(eve.ws)] and len(kept(settings)) == 1


def test_two_services_never_share_a_folder(fake, tmp_path):
    one, two = (Bucket(f"{fake.url}/{x}", "here", "key", KEYS["s3_secret"], tmp_path) for x in ("a é", "b"))
    one.put("w/x", b"1")
    two.put("w/x", b"2")
    assert [(x["key"], x["size"]) for x in one.all()] == [("w/x", 1)] and one.open("w/x").read() == b"1" and two.open("w/x").read() == b"2"
    one.copy("w/x", "w/y")
    with pytest.raises(FileNotFoundError):
        one.copy("w/nothing", "w/z")
    one.delete("w/x")
    assert sorted(fake.objects) == ["a é/w/y", "b/w/x"]
