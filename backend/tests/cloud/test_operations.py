"""What keeps the service running for years: what it forgets, what it measures, its backups and their restore."""
import inspect
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from printos_cloud.config import CloudSettings
from printos_cloud.storage import contents

from .conftest import APP, HEADERS, OWNER, PASSWORD, S3, URL, kept, url_for
from .test_library import send
from .test_link import linked, printer, record, sync      # noqa: F401

SOLID = b"solid a\nendsolid a\n"
NO_TOOLS = not (shutil.which("restic") and shutil.which("pg_dump")) and os.environ.get("PRINTOS_CLOUD_TEST_REQUIRED") != "1"
DEPLOY = Path(__file__).resolve().parents[3] / "deploy" / "cloud"


def owner(app):
    return psycopg.connect(url_for(app.state.service.settings.database_url.rsplit("/", 1)[1], OWNER), autocommit=True)


def count(c, table, where="true"):
    return c.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]


# ------------------------------------------------------------------ what is forgotten

def test_what_is_past_its_time_is_forgotten(app, person):
    ada = person("ada")
    printer = ada.post("/printers", {"name": "P1", "kind": "fdm"})["id"]
    with owner(app) as c:
        device = c.execute("INSERT INTO cloud.devices(workspace_id, name, public_key, status, epoch, acked_seq) VALUES (%s, 'b', 'k', 'active', 'e', 9) RETURNING id", (ada.ws,)).fetchone()[0]

        def add(days):
            c.execute("INSERT INTO cloud.security_log(workspace_id, action, at) VALUES (%s, 'x', now() - make_interval(days => %s))", (ada.ws, days))
            c.execute("INSERT INTO cloud.device_events(workspace_id, device_id, epoch, seq, type, received_at) VALUES (%s, %s, 'e', %s, 'print', now() - make_interval(days => %s))", (ada.ws, device, days, days))
            c.execute("INSERT INTO cloud.device_commands(workspace_id, device_id, name, status, created_at, expires_at) VALUES (%s, %s, 'pause', 'ok', now() - make_interval(days => %s), now())", (ada.ws, device, days))
            c.execute("INSERT INTO cloud.print_jobs(id, workspace_id, device_id, printer_id, print_id, printer_name, file_name, status, finished_at) "
                      "VALUES (gen_random_uuid(), %s, %s, 1, 1, 'P1', 'a', 'started', now() - make_interval(days => %s))", (ada.ws, device, days))
            c.execute("INSERT INTO cloud.works(id, workspace_id, device_id, kind, label, inputs, status, finished_at) "
                      "VALUES (gen_random_uuid(), %s, %s, 'slice', 'a', '[]', 'done', now() - make_interval(days => %s))", (ada.ws, device, days))
            c.execute("INSERT INTO cloud.invitations(workspace_id, email, email_key, role, token_hash, expires_at) VALUES (%s, 'x', 'x', 'viewer', %s, now() - make_interval(days => %s))", (ada.ws, uuid.uuid4().hex, days))
            c.execute("INSERT INTO workshop.printer_events(workspace_id, printer_id, ts, kind) VALUES (%s, %s, extract(epoch FROM now()) - %s * 86400, 'x')", (ada.ws, printer, days))
            c.execute("INSERT INTO workshop.audit_log(workspace_id, ts, actor, action) VALUES (%s, extract(epoch FROM now()) - %s * 86400, 'x', 'x')", (ada.ws, days))
        days = (1, 20, 40, 100, 400)
        for d in days:
            add(d)
        # still under way after all this time: not a trace of the past
        c.execute("INSERT INTO cloud.works(id, workspace_id, device_id, kind, label, inputs, created_at) VALUES (gen_random_uuid(), %s, %s, 'slice', 'long', '[]', now() - interval '100 days')", (ada.ws, device))
        kept = lambda: {t: count(c, t, w) for t, w in (  # noqa: E731
            ("cloud.security_log", "action = 'x'"), ("cloud.device_events", "true"), ("cloud.device_commands", "true"), ("cloud.print_jobs", "true"),
            ("cloud.works", "true"), ("cloud.invitations", "true"), ("workshop.printer_events", "kind = 'x'"), ("workshop.audit_log", "action = 'x'"))}
        s = app.state.scheduler
        s.ROWS = 1                                                         # in as many rounds as needed
        s.forget()
        assert kept() == {"cloud.security_log": 4, "cloud.device_events": 2, "cloud.device_commands": 3, "cloud.print_jobs": 4, "cloud.works": 4,
                          "cloud.invitations": 2, "workshop.printer_events": 5, "workshop.audit_log": 5}           # the workshop's own logs stay
        s.s.settings.workshop_log_days, s.s.settings.security_log_days = 90, 30
        s.forget()
        assert kept()["workshop.printer_events"] == kept()["workshop.audit_log"] == 3 and kept()["cloud.security_log"] == 2
        assert ada.get("/printers")[0]["id"] == printer                    # and nothing else
    # the service cannot shorten the security log, whatever it asks
    with app.state.service.db.tx() as c:
        c.execute("SELECT cloud.forget_old(0, 0, 100000)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("DELETE FROM cloud.security_log")
    with owner(app) as c:
        assert count(c, "cloud.security_log", "action = 'x'") == 2


def test_an_event_already_applied_stays_so(linked, app):        # noqa: F811
    """Its mark was forgotten; the Bridge, whose copy of the journal is old, sends it again."""
    ada, b = linked
    with b.connect() as ws:
        ws.send_json({"type": "printers", "items": [printer()]})
        sync(ws, 1)
        done = record(2, status="success", ended_at=4600.0, duration_s=3600)
        ws.send_json({"type": "events", "items": [done]})
        assert ws.receive_json()["seq"] == 2
        job = ada.get("/prints")["items"][0]["id"]
        assert ada.call("PATCH", f"/prints/{job}", json={"status": "failed"}).status_code == 200      # corrected by a person since
        with owner(app) as c:
            c.execute("UPDATE cloud.device_events SET received_at = now() - interval '40 days'")
        app.state.scheduler.forget()
        with owner(app) as c:
            assert count(c, "cloud.device_events") == 0
        ws.send_json({"type": "events", "items": [done]})
        assert ws.receive_json() == {"type": "ack", "seq": 2}
        assert ada.get(f"/prints/{job}")["status"] == "failed"
        sync(ws, 3)                                                        # and the next ones are applied
        with owner(app) as c:
            assert count(c, "cloud.device_events") == 1


# ------------------------------------------------------------------ health and measures

def test_health(app, server):
    r = server.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True
    s = app.state.scheduler
    assert set(s.ages()) >= {"cloud-scheduler", "cloud-plans", "cloud-automations", "cloud-retention"}
    s._ended["cloud-plans"] -= s.PATIENCE + 120                            # a round that never ends
    r = server.get("/api/health")
    assert r.status_code == 503 and r.json()["ok"] is False


def test_health_without_the_database(app, server, database):
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"ALTER DATABASE {database} ALLOW_CONNECTIONS false")
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (database,))
        try:
            t = time.monotonic()
            assert server.get("/api/health").status_code == 503 and time.monotonic() - t < 8
        finally:
            c.execute(f"ALTER DATABASE {database} ALLOW_CONNECTIONS true")
    for _ in range(40):                                                    # and it comes back by itself
        if server.get("/api/health").status_code == 200:
            return
        time.sleep(0.5)
    raise AssertionError("the service did not find its database again")


def test_a_connection_that_died_while_resting_serves_nobody(app, server, database):
    assert server.get("/api/health").status_code == 200
    for c in app.state.service.db.pool._pool:
        c.printos_seen = 0.0                                               # as after a quiet night
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (database,))
    t = time.monotonic()
    assert server.get("/api/health").status_code == 200 and time.monotonic() - t < 1        # replaced before the request sees it


def test_no_metrics_without_a_token(server):
    assert server.get("/api/metrics").status_code == 404


@pytest.fixture()
def measured(settings):
    from fastapi.testclient import TestClient

    from printos.core.events import bus
    from printos_cloud.app import create_app
    settings.metrics_token = "m" * 24
    bus._subs.clear()
    app = create_app(settings)
    with TestClient(app, headers=HEADERS) as c:
        c.app_ = app
        yield c


def test_metrics(measured):
    from .conftest import Person
    ada = Person(measured.app_, "ada")
    ada.get("/printers")
    assert ada.call("GET", "/printers/999").status_code == 404
    logging.getLogger("printos.cloud.x").error("something went wrong for ada@example.org")
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer " + "é" * 24}):
        assert measured.get("/api/metrics", headers={k: v.encode() for k, v in headers.items()}).status_code == 401
    r = measured.get("/api/metrics", headers={"Authorization": "Bearer " + "m" * 24})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain; version=0.0.4")
    text = r.text
    # every line is one that Prometheus reads
    line = re.compile(r'(# (HELP|TYPE) printos_\w+ .+|printos_\w+(\{\w+="[^"\\]*"(,\w+="[^"\\]*")*\})? -?[0-9.e+-]+)')
    assert all(line.fullmatch(x) for x in text.splitlines()), [x for x in text.splitlines() if not line.fullmatch(x)]
    value = lambda name: float(re.search(rf"^{re.escape(name)} (\S+)$", text, re.M)[1])  # noqa: E731
    assert value('printos_requests_total{part="workspace",status="2xx"}') >= 1 and value('printos_requests_total{part="workspace",status="4xx"}') == 1
    assert value('printos_total{of="people"}') == 1 and value('printos_total{of="workspaces"}') == 1 and value("printos_database_up") == 1
    assert value('printos_errors_total{logger="printos.cloud.x"}') == 1 and value('printos_disk_bytes{state="free"}') > 0
    # written by nightly.sh; absent until then, which an alert can tell from an old one
    assert "last_backup" not in text
    saved = measured.app_.state.service.settings.data_dir / "last-backup"
    saved.write_text("2026-01-01T03:00:12Z")
    os.utime(saved, (1767236412, 1767236412))
    assert "printos_last_backup_time_seconds 1767236412\n" in measured.get("/api/metrics", headers={"Authorization": "Bearer " + "m" * 24}).text
    assert value('printos_request_seconds_bucket{part="workspace",le="+Inf"}') == value('printos_request_seconds_count{part="workspace"}')
    # of nobody in particular
    assert not any(x in text for x in ("ada", "Atelier", ada.ws, ada.org))


def test_the_token_is_long_enough(settings):
    with pytest.raises(ValueError, match="20 characters"):
        CloudSettings(**(settings.model_dump() | {"metrics_token": "short"}))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux only")
def test_the_keys_cannot_be_read_by_what_it_starts(tmp_path):
    """A program of the same user (compute.py starts some on files received from outside) looks for them in /proc."""
    from printos_cloud.__main__ import _keep_to_itself
    script = ("import logging, os, subprocess, sys\n" + inspect.getsource(_keep_to_itself) + "if sys.argv[1] == 'yes':\n    _keep_to_itself()\n"
              "print(subprocess.run(['cat', f'/proc/{os.getpid()}/environ'], capture_output=True).stdout.decode())\nprint('ended')")
    # as in production, not as root, who reads everything
    who = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
    out = {how: subprocess.run([os.path.realpath(sys.executable), "-I", "-c", script, how], capture_output=True, text=True, cwd="/",
                               env={"PATH": os.environ["PATH"], "PRINTOS_CLOUD_SECRET_KEY": "a-key"}, **who).stdout for how in ("yes", "no")}
    assert "a-key" in out["no"], "this test proves nothing here"
    assert "ended" in out["yes"] and "a-key" not in out["yes"]


# ------------------------------------------------------------------ backup and restore

def run(script, env):
    # AWS_CA_BUNDLE: what a computer behind a proxy may need is refused by rclone for a server without TLS
    return subprocess.run(["sh", str(DEPLOY / script)], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "AWS_CA_BUNDLE"} | env, timeout=100)


def named(bucket, folder=""):
    """The settings of a bucket (nothing for a folder), as the scripts read them."""
    return {f"PRINTOS_CLOUD_{k.upper()}": v + (folder if k == "s3_url" else "") for k, v in bucket.items()}


@pytest.fixture()
def empty():
    """A database without anything, as on a new server."""
    name = f"printos_r_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name} OWNER {OWNER}")
    yield name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.mark.skipif(NO_TOOLS, reason="needs restic and pg_dump")
def test_a_backup_brings_everything_back(app, database, bucket, empty, tmp_path, monkeypatch, capsys):
    from fastapi.testclient import TestClient

    from printos.core.events import bus
    from printos_cloud.__main__ import main
    from printos_cloud.app import create_app

    from .conftest import Person
    with TestClient(app, headers=HEADERS):
        ada, eve = Person(app, "ada"), Person(app, "eve")
        ada.post("/materials", {"kind": "resin", "name": "Grise", "quantity": 800})
        model = send(ada, SOLID).json()
        eve.post("/materials", {"kind": "resin", "name": "Secret d'Eve"})
        (tmp_path / "password").write_text("not a secret: tests only")
        data = app.state.service.settings.data_dir
        env = {"RESTIC_REPOSITORY": str(tmp_path / "repository"), "RESTIC_PASSWORD_FILE": str(tmp_path / "password"), "RESTIC_CACHE_DIR": str(tmp_path / "cache"),
               "PRINTOS_CLOUD_DATA_DIR": str(data), "PRINTOS_CLOUD_OWNER_DATABASE_URL": url_for(database, OWNER)} | named(bucket)
        subprocess.run(["restic", "init", "--quiet"], env=os.environ | env, check=True, capture_output=True)
        gone = send(ada, SOLID + b"\n").json()
        for _ in range(2):
            r = run("backup.sh", env)
            assert r.returncode == 0 and "backup done" in r.stdout, r.stderr
            assert not list(data.rglob("backup"))                              # no readable copy of the database stays
            if gone:                                                           # what is deleted leaves the next backup
                ada.call("DELETE", f"/models/{gone['id']}")
                gone = None
        everything = b"".join(f.read_bytes() for f in (tmp_path / "repository").rglob("*") if f.is_file())
        assert b"ada@example.org" not in everything and "Secret d'Eve".encode() not in everything

        # what comes after it is not in it
        ada.post("/materials", {"kind": "resin", "name": "Après"})
        new = env | {"PRINTOS_CLOUD_DATA_DIR": str(tmp_path / "restored"), "PRINTOS_CLOUD_OWNER_DATABASE_URL": url_for(empty, OWNER)} | named(bucket, "/restored")
        r = run("restore.sh", new)
        assert r.returncode == 0, r.stderr
        for again in (env, new):                                               # neither the living service nor a finished restore is written over
            r = run("restore.sh", again)
            assert r.returncode == 1 and "nothing done" in r.stderr
    for k, v in {"ENV": "development", "DATABASE_URL": url_for(empty, APP), "OWNER_DATABASE_URL": url_for(empty, OWNER), "DATA_DIR": str(tmp_path / "restored")}.items():
        monkeypatch.setenv("PRINTOS_CLOUD_" + k, v)
    for k, v in named(bucket, "/restored").items():
        monkeypatch.setenv(k, v)
    capsys.readouterr()
    assert main(["verify", "--contents"]) == 0
    assert re.fullmatch(r"files: [1-9]\d* good, 0 missing or damaged, 0 not in the database\n", capsys.readouterr().out)
    assert main(["migrate"]) == 0 and "up to date" in capsys.readouterr().out

    settings = CloudSettings(**(app.state.service.settings.model_dump() | {"database_url": url_for(empty, APP), "data_dir": tmp_path / "restored"}
                                | ({"s3_url": bucket["s3_url"] + "/restored"} if bucket else {})))
    bus._subs.clear()
    restored = create_app(settings)
    with TestClient(restored, headers=HEADERS) as b:                       # it refuses to start with a role that would bypass the isolation
        assert b.post("/api/auth/login", json={"email": "ada@example.org", "password": PASSWORD}).status_code == 200
        assert [m["name"] for m in b.get(f"/api/w/{ada.ws}/materials").json()] == ["Grise"]
        assert b.get(f"/api/w/{ada.ws}/models/{model['id']}/file").content == SOLID
        assert b.get(f"/api/w/{eve.ws}/materials").status_code == 404      # and still each their own
        assert b.post(f"/api/w/{ada.ws}/materials", json={"kind": "resin", "name": "Encore"}).status_code == 201      # numbers go on after the last one
        with restored.state.service.db.tx(workspace=ada.ws) as c:
            assert {r["name"] for r in c.execute("SELECT name FROM workshop.materials")} == {"Grise", "Encore"}

    # a file lost or damaged is seen
    files, name = contents(settings), next(k for k in kept(settings) if k.endswith(".stl"))
    files.put(name, SOLID.replace(b"solid a", b"solid b"))                 # same size: only a full reading tells
    assert main(["verify"]) == 0
    capsys.readouterr()
    assert main(["verify", "--contents"]) == 1 and "content changed" in capsys.readouterr().out
    files.put(name, SOLID + b"x")
    assert main(["verify"]) == 1 and "bytes instead of" in capsys.readouterr().out
    files.delete(name)
    capsys.readouterr()
    assert main(["verify"]) == 1 and "missing" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() != 0 or NO_TOOLS, reason="needs root, restic and pg_dump")
def test_the_folders_stay_those_of_the_service(database, empty, tmp_path):
    """The backup runs as root, the service does not: it must still be able to write, before and after a restore."""
    (tmp_path / "password").write_text("not a secret: tests only")
    data, new = tmp_path / "data", tmp_path / "new"
    data.mkdir()
    os.chown(data, 65534, 65534)
    env = {"RESTIC_REPOSITORY": str(tmp_path / "repository"), "RESTIC_PASSWORD_FILE": str(tmp_path / "password"), "RESTIC_CACHE_DIR": str(tmp_path / "cache"),
           "PRINTOS_CLOUD_DATA_DIR": str(data), "PRINTOS_CLOUD_OWNER_DATABASE_URL": url_for(database, OWNER)}
    subprocess.run(["restic", "init", "--quiet"], env=os.environ | env, check=True, capture_output=True)
    r = run("backup.sh", env)                                              # nothing was stored yet
    assert r.returncode == 0, r.stderr
    r = run("restore.sh", env | {"PRINTOS_CLOUD_DATA_DIR": str(new), "PRINTOS_CLOUD_OWNER_DATABASE_URL": url_for(empty, OWNER)})
    assert r.returncode == 0, r.stderr
    assert {f.stat().st_uid for f in (data, data / "workspaces", new, new / "workspaces")} == {65534}


@pytest.mark.skipif(NO_TOOLS, reason="needs restic and pg_dump")
def test_a_backup_that_fails_says_so(app, server, person, tmp_path):
    person("ada")
    (tmp_path / "password").write_text("not a secret: tests only")
    env = {"RESTIC_REPOSITORY": str(tmp_path / "repository"), "RESTIC_PASSWORD_FILE": str(tmp_path / "password"), "RESTIC_CACHE_DIR": str(tmp_path / "cache"),
           "PRINTOS_CLOUD_DATA_DIR": str(app.state.service.settings.data_dir), "PRINTOS_CLOUD_OWNER_DATABASE_URL": url_for("no_such_database", OWNER)}
    subprocess.run(["restic", "init", "--quiet"], env=os.environ | env, check=True, capture_output=True)
    r = run("backup.sh", env)
    assert r.returncode != 0 and "backup done" not in r.stdout
    out = subprocess.run(["restic", "snapshots", "--tag", "printos"], env=os.environ | env, capture_output=True, text=True).stdout
    assert "printos.dump" not in out                                       # nothing that looks like a good one
    assert not (app.state.service.settings.data_dir / "backup").exists()


@pytest.mark.skipif(not S3 or not shutil.which("rclone"), reason="needs an S3-compatible server (PRINTOS_CLOUD_TEST_S3) and rclone")
def test_moving_to_a_bucket(settings, bucket, tmp_path):
    """From the disk of the server to a bucket, the service still running during the first copy."""
    from fastapi.testclient import TestClient

    from printos.core.events import bus
    from printos_cloud.app import create_app

    from .conftest import Person
    before = CloudSettings(**(settings.model_dump() | dict.fromkeys(bucket, "") | {"s3_region": "x"}))
    env = named(bucket) | {"PRINTOS_CLOUD_DATA_DIR": str(settings.data_dir)}
    bus._subs.clear()
    app = create_app(before)
    with TestClient(app, headers=HEADERS):
        ada = Person(app, "ada")
        one = send(ada, SOLID).json()
        assert run("bucket.sh", env).returncode == 0
        two = send(ada, SOLID + b"\n").json()
    r = run("bucket.sh", env)
    assert r.returncode == 0 and "files copied" in r.stdout, r.stderr
    assert kept(settings) == kept(before) and len(kept(before)) >= 2       # nothing deleted, nothing missing
    bus._subs.clear()
    with TestClient(create_app(settings), headers=HEADERS) as b:
        assert b.post("/api/auth/login", json={"email": ada.email, "password": PASSWORD}).status_code == 200
        assert [b.get(f"/api/w/{ada.ws}/models/{m['id']}/file").content for m in (one, two)] == [SOLID, SOLID + b"\n"]
    assert run("bucket.sh", env | {"PRINTOS_CLOUD_S3_URL": "https://host"}).returncode == 1


def test_what_the_images_copy_reaches_docker():
    """Dockerfile.dockerignore lets in what it names only: a file added to a COPY and not there stops the build."""
    folder = Path(__file__).parents[3] / "deploy" / "cloud"
    let_in = [x[1:] for x in (folder / "Dockerfile.dockerignore").read_text().split() if x.startswith("!")]
    asked = [x for line in (folder / "Dockerfile").read_text().splitlines() if line.startswith("COPY ") and "--from" not in line for x in line.split()[1:-1]]
    assert len(asked) > 6
    assert [x for x in asked if not any(x.rstrip("/") == y or x.startswith(y + "/") for y in let_in)] == []
