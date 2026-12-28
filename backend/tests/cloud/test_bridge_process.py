"""The real thing: the service and the Bridge as separate processes, started by their command lines, talking over
a real WebSocket, with a simulated Klipper printer behind the Bridge."""
import contextlib
import importlib.util
import json
import os
import re
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import psycopg
import pytest

from tests.fake_webcam import FakeWebcam
from tests.test_slicing import ACME, FAKE, LIBRARY, cube

from .conftest import APP, HEADERS, OWNER, PASSWORD, URL, url_for
from .fake_moonraker import FakeMoonraker

BACKEND = Path(__file__).resolve().parents[2]


def eventually(check, seconds=20.0, what=""):
    end = time.monotonic() + seconds
    value = None
    while time.monotonic() < end:
        try:
            if value := check():
                return value
        except httpx.HTTPError as e:
            value = e
        time.sleep(0.1)
    raise AssertionError(f"did not happen in time: {what} (last: {value!r})")


def person_at(**kw) -> httpx.Client:
    """Its idle connections are dropped before the server (5 s) does: a request may otherwise leave on one being closed."""
    return httpx.Client(limits=httpx.Limits(keepalive_expiry=2), **kw)


PACKAGED = os.environ.get("PRINTOS_TEST_BRIDGE")          # …/printos-bridge: the packaged Bridge rather than this source


class Process:
    def __init__(self, args, env, log: Path) -> None:
        self.command = [PACKAGED, *args[1:]] if PACKAGED and args[0] == "printos.bridge" else [sys.executable, "-m", *args]
        self.env, self.log = os.environ | {"PRINTOS_LANG": "fr", "PRINTOS_DISABLE_KEYRING": "1"} | env, log
        self.p: subprocess.Popen | None = None

    def start(self) -> None:
        self.p = subprocess.Popen(self.command, cwd=BACKEND, env=self.env, stdout=self.log.open("a"), stderr=subprocess.STDOUT)

    def stop(self, sig=signal.SIGTERM) -> int:
        if self.p and self.p.poll() is None:
            self.p.send_signal(sig)
            return self.p.wait(20)
        return self.p.returncode if self.p else 0

    def text(self) -> str:
        return self.log.read_text() if self.log.exists() else ""


@pytest.fixture()
def cloud(database, bucket, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = Process(["printos_cloud", "serve"], {
        "PRINTOS_CLOUD_ENV": "development", "PRINTOS_CLOUD_DATABASE_URL": url_for(database, APP), "PRINTOS_CLOUD_PUBLIC_URL": f"http://127.0.0.1:{port}",
        "PRINTOS_CLOUD_PORT": str(port), "PRINTOS_CLOUD_DATA_DIR": str(tmp_path / "cloud"), "PRINTOS_CLOUD_SIGNUP": "open",
        "PRINTOS_CLOUD_SECRET_KEY": "dGhpcyBrZXkgaXMgb25seSBmb3IgdGhlIHRlc3RzISE="}, tmp_path / "cloud.log")          # not a secret: tests only
    proc.url = f"http://127.0.0.1:{port}"
    proc.start()
    eventually(lambda: httpx.get(proc.url + "/api/health").status_code == 200, what="service started")
    yield proc
    assert proc.stop() in (0, -signal.SIGTERM), proc.text()       # uvicorn ends cleanly, then hands the signal back
    assert "Application shutdown complete" in proc.text()


@pytest.fixture()
def bridge(tmp_path):
    folder = tmp_path / "bridge"
    base = ["printos.bridge", "--data-dir", str(folder)]

    def cli(*args, code=0):
        r = subprocess.run([*Process([*base, *args], {}, folder).command], cwd=BACKEND, env=os.environ | {"PRINTOS_LANG": "fr", "PRINTOS_DISABLE_KEYRING": "1"},
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == code, r.stdout + r.stderr
        return r.stdout + r.stderr
    proc = Process([*base, "run"], {}, tmp_path / "bridge.log")
    proc.cli, proc.folder = cli, folder
    yield proc
    proc.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_from_the_printer_to_the_screen(cloud, bridge, database, tmp_path):
    printer = FakeMoonraker(seconds=3600)
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    assert http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"}).status_code == 201
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]

    # association: the code, then the same fingerprint on both sides, then the approval
    code = http.post(ws + "/cloud/bridges/codes").json()["code"]
    assert "Adresse du cloud invalide" in bridge.cli("pair", code, "--cloud", "http://192.0.2.1", code=2)
    out = bridge.cli("pair", code, "--cloud", cloud.url, "--name", "Garage", "--yes")
    assert "« Atelier » de « Ada »" in out
    assert "inconnu" in bridge.cli("pair", code, "--cloud", cloud.url, "--yes", code=2)            # used
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    seen = http.get(ws + "/cloud/bridges").json()[0]
    assert seen["status"] == "pending" and seen["fingerprint"] == re.search(r"[A-Z2-7]{5}(-[A-Z2-7]{5}){3}", out)[0]
    bridge.start()
    eventually(lambda: "link: pending" in bridge.text(), what="waiting for approval")
    assert http.get(ws + "/printers").json() == []                                                 # nothing before approval
    http.post(ws + f"/cloud/bridges/{seen['id']}/approve")

    def live():
        r = http.get(ws + "/printers").json()
        return r[0]["live"] if r else {}

    def prints():
        return http.get(ws + "/prints").json()["items"]
    eventually(lambda: live().get("state") == "idle", what="printer seen")
    printer.print("boitier.gcode")
    eventually(lambda: live().get("state") == "printing" and live().get("temperatures", {}).get("extruder") == 214.8, what="printing seen")
    eventually(lambda: [(p["name"], p["status"]) for p in prints()] == [("boitier.gcode", "printing")], what="print recorded")
    pid = http.get(ws + "/printers").json()[0]["id"]

    # acting on the machine: only once allowed on the Bridge itself, without restarting it
    assert live()["commands"] == [] and http.post(ws + f"/printers/{pid}/command/pause").status_code == 409 and printer.orders == []
    bridge.cli("allow", "machine_control")
    eventually(lambda: live().get("commands") == ["pause", "stop"], what="permission declared")
    assert http.post(ws + f"/printers/{pid}/command/pause").status_code == 200
    assert printer.orders == ["pause"]
    eventually(lambda: live().get("state") == "paused", what="paused")
    assert http.post(ws + f"/printers/{pid}/command/resume").status_code == 200 and printer.orders == ["pause", "resume"]
    bridge.cli("deny", "machine_control")
    eventually(lambda: live().get("control_locked"), what="permission withdrawn")

    # no more cloud: the Bridge goes on, and reports what happened when the service is back
    cloud.stop()
    eventually(lambda: bridge.text().count("link: offline"), what="cut seen")
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {database}_kept TEMPLATE {database} OWNER {OWNER}")
    time.sleep(1)
    printer.finish()

    def local():
        with sqlite3.connect(f"file:{bridge.folder / 'printos.db'}?mode=ro", uri=True) as c:
            return [r[0] for r in c.execute("SELECT status FROM prints ORDER BY id")]
    eventually(lambda: local() == ["success"], what="end of print followed without the cloud")
    cloud.start()
    eventually(lambda: [(p["name"], p["status"]) for p in prints()] == [("boitier.gcode", "success")], 40, what="end of print reported")

    # the Bridge disappears without a word, then comes back
    bridge.stop(signal.SIGKILL)
    eventually(lambda: live().get("state") == "bridge_offline", what="Bridge offline shown")
    printer.print("couvercle.gcode")
    bridge.start()
    eventually(lambda: live().get("state") == "printing", what="Bridge back")
    eventually(lambda: [p["status"] for p in prints()] == ["printing", "success"], what="second print")

    # the service comes back from a backup made before these two prints ended or began: the Bridge tells them again
    cloud.stop()
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {database} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {database} TEMPLATE {database}_kept OWNER {OWNER}")
        c.execute(f"DROP DATABASE {database}_kept")
    cloud.start()
    eventually(lambda: [(p["name"], p["status"]) for p in prints()] == [("couvercle.gcode", "printing"), ("boitier.gcode", "success")], 40, what="told again")
    assert "restored from a backup" in bridge.text()

    # revoked: it stops talking to the cloud, not to the printer
    assert http.delete(ws + f"/cloud/bridges/{seen['id']}").status_code == 200
    eventually(lambda: "link: revoked" in bridge.text(), what="revocation seen")
    printer.finish("cancelled")
    eventually(lambda: local() == ["success", "cancelled"], what="still followed locally")
    assert [p["status"] for p in prints()] == ["printing", "success"]

    # the printer's address and the Bridge's key never left
    address = printer.url.split("//")[1]
    with psycopg.connect(url_for(database)) as c:
        for schema, table in c.execute("SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('cloud','workshop')").fetchall():
            for row in c.execute(f"SELECT t::text FROM {schema}.{table} t").fetchall():
                assert address not in row[0], (table, row)
    assert URL and address not in cloud.text() and code not in cloud.text() + bridge.text()
    assert "Traceback" not in cloud.text() + bridge.text(), cloud.text() + bridge.text()
    printer.close()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_from_the_queue_to_a_printed_part(cloud, bridge, tmp_path):
    """Service, Bridge and printer as three programs: allowed on the Bridge only, checked, cancelled, cut, reported."""
    printer = FakeMoonraker(seconds=3600)
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    code = http.post(ws + "/cloud/bridges/codes").json()["code"]
    bridge.cli("pair", code, "--cloud", cloud.url, "--name", "Garage", "--yes")
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.start()
    pid = eventually(lambda: http.get(ws + "/printers").json(), what="printer")[0]["id"]
    eventually(lambda: http.get(ws + "/printers").json()[0]["live"].get("state") == "idle", what="printer seen")
    gcode = b"G28\n" + os.urandom(6 << 20)
    it = http.post(ws + "/queue", json={"name": "Support", "kind": "fdm", "quantity": 2}).json()["id"]
    assert http.post(ws + f"/queue/{it}/file", files={"file": ("support étagère.gcode", gcode)}).status_code == 200

    def launch():
        return http.post(ws + f"/queue/{it}/launch", json={"printer_id": pid, "mode": "send"})

    def item():
        return next((x for x in http.get(ws + "/queue").json() if x["id"] == it), None)
    r = launch()
    assert r.status_code == 400 and "n'est pas autorisé par « Garage »" in r.json()["detail"] and not printer.files
    bridge.cli("allow", "remote_prints")
    eventually(lambda: http.get(ws + f"/printers/{pid}/files/capabilities").json()["available"], what="permission declared")
    job = launch().json()["job"]["id"]
    eventually(lambda: http.get(ws + f"/jobs/{job}").json()["status"] == "done", what="started")
    assert printer.files == {"support étagère.gcode": gcode} and printer.orders == ["start support étagère.gcode"]
    eventually(lambda: item()["status"] == "printing" and [(p["name"], p["status"]) for p in http.get(ws + "/prints").json()["items"]]
               == [("Support (1/2)", "printing")], what="print followed")
    printer.finish()
    eventually(lambda: item()["status"] == "queued" and item()["done_count"] == 1, what="copy counted")

    # the service stops while the machine receives the file: no start without its word, and nothing is lost
    receive, gate = printer.receive, threading.Event()
    printer.receive = lambda *a: gate.wait(20) and receive(*a)
    job = launch().json()["job"]["id"]
    eventually(lambda: http.get(ws + f"/jobs/{job}").json()["progress"] >= 0.5, what="on its way to the machine")
    cloud.stop()
    gate.set()
    time.sleep(1.5)
    assert len(printer.orders) == 1
    cloud.start()
    eventually(lambda: len(printer.orders) == 2, 40, what="started once the service is back")
    eventually(lambda: item()["status"] == "printing" and http.get(ws + "/prints").json()["items"][0]["status"] == "printing", 40, what="reported")
    printer.finish()
    eventually(lambda: item() is None, what="last copy")
    assert [(p["name"], p["status"]) for p in http.get(ws + "/prints").json()["items"]] == [("Support (2/2)", "success"), ("Support (1/2)", "success")]
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log, log
    printer.close()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_camera_from_the_workshop_to_the_browser(cloud, bridge, tmp_path):
    """Service, Bridge, printer and camera as four programs: nothing without permission, pictures while watched, then nothing."""
    printer, webcam = FakeMoonraker(seconds=3600), FakeWebcam()
    printer.webcam = webcam.url
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.start()

    def live():
        return next(iter(http.get(ws + "/printers").json()), {}).get("live") or {}
    eventually(lambda: live().get("has_camera"), what="camera announced")
    camera = ws + f"/printers/{http.get(ws + '/printers').json()[0]['id']}/camera"
    assert live()["camera_locked"] and http.get(camera + "/stream").status_code == 409 and not webcam.asked
    bridge.cli("allow", "cameras")
    eventually(lambda: live().get("camera_locked") is False, what="permission declared")

    def look(n):
        """n pictures, then the page is closed."""
        got, buf = [], bytearray()
        with http.stream("GET", camera + "/stream") as r:
            assert r.status_code == 200, r.read()
            for chunk in r.iter_bytes():
                buf += chunk
                got += extract_jpegs(buf)
                if len(got) >= n:
                    return got
    from printos.camera.hub import extract_jpegs
    got = look(4)
    assert len(set(got)) == len(got) and all(len(x) < 200_000 and b"CAM-0042" not in x for x in got)
    assert http.get(camera).json()["stream"]["fps"] <= 2.1
    eventually(lambda: webcam.watching == 0, 40, what="camera let go once nobody watches")
    assert webcam.asked == 1
    # withdrawn in the workshop while someone looks: it stops at once
    seen = []
    t = threading.Thread(target=lambda: seen.append(look(1000)), daemon=True)
    t.start()
    eventually(lambda: webcam.watching == 1, what="watched again")
    bridge.cli("deny", "cameras")
    t.join(10)
    assert not t.is_alive() and http.get(camera + "/stream").status_code == 409
    # the Bridge ends: the camera's own connection is closed properly
    bridge.cli("allow", "cameras")
    eventually(lambda: live().get("camera_locked") is False, what="permission declared")
    look(1)
    assert bridge.stop() == 0
    eventually(lambda: webcam.watching == 0, 5, what="closed")
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and webcam.url.split("//")[1] not in cloud.text(), log
    printer.close()
    webcam.close()


def test_a_timelapse_from_the_workshop_to_the_workspace(cloud, bridge, database):
    """Asked from the browser, filmed and encoded in the workshop while the service is away, then kept in the workspace."""
    import psycopg
    printer, webcam = FakeMoonraker(seconds=3600), FakeWebcam()
    printer.webcam = webcam.url
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    wid = http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    ws = f"/api/w/{wid}"
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    printer.print("boitier.gcode")
    bridge.start()

    def live():
        return next(iter(http.get(ws + "/printers").json()), {}).get("live") or {}

    def films():
        return http.get(ws + "/timelapses").json()

    def workshop():
        with sqlite3.connect(bridge.folder / "printos.db") as c:
            return c.execute("SELECT id, status FROM timelapses ORDER BY id DESC").fetchone()
    eventually(lambda: live().get("has_camera"), what="camera announced")
    eventually(lambda: http.get(ws + "/prints").json()["items"], what="print under way")
    start = ws + f"/printers/{http.get(ws + '/printers').json()[0]['id']}/timelapses"
    r = http.post(start, json={"interval_s": 1, "fps": 10})
    assert live()["timelapse_locked"] and r.status_code == 409 and "ne sont pas partagés" in r.json()["detail"] and not webcam.asked
    bridge.cli("allow", "timelapses")
    eventually(lambda: live().get("timelapse_locked") is False, what="permission declared")
    r = http.post(start, json={"interval_s": 1, "fps": 10})
    assert r.status_code == 201 and (r.json()["status"], r.json()["fps"]) == ("recording", 10), r.text
    assert http.post(start, json={}).status_code == 409
    # the service goes away; the workshop goes on filming, ends with the print and encodes
    cloud.stop()
    time.sleep(3)
    printer.finish()
    eventually(lambda: workshop()[1] == "done", 40, "encoded without the service")
    cloud.start()
    film = eventually(lambda: next((t for t in films() if t["video_path"]), None), 60, "film arrived")
    pr, = http.get(ws + "/prints").json()["items"]
    assert (film["status"], film["film"], film["print_id"], pr["status"]) == ("done", None, pr["id"], "success") and film["frames"] >= 2
    kept = (bridge.folder / "timelapses" / str(workshop()[0]) / "timelapse.mp4").read_bytes()
    assert http.get(ws + f"/timelapses/{film['id']}/video").content == kept and len(films()) == 1
    assert http.get(ws + f"/timelapses/{film['id']}/poster").content.startswith(b"\xff\xd8")
    # no room left: it waits in the workshop, and comes once there is some
    with psycopg.connect(url_for(database), autocommit=True) as c:
        c.execute("INSERT INTO workshop.files(workspace_id, key, size) VALUES (%s, 'models/huge.stl', 1073741824)", (wid,))
        second = http.post(start, json={"interval_s": 1, "fps": 10}).json()
        time.sleep(2.5)
        assert http.post(ws + f"/timelapses/{second['id']}/stop").status_code == 200
        eventually(lambda: films()[0]["film"] == "full", 40, "no room")
        c.execute("DELETE FROM workshop.files WHERE key = 'models/huge.stl'")
    bridge.stop()
    bridge.start()
    eventually(lambda: films()[0]["video_path"], 40, "second film arrived")
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and webcam.url.split("//")[1] not in cloud.text() and str(bridge.folder) not in cloud.text(), log
    printer.close()
    webcam.close()


def test_an_alert_from_the_workshop_to_the_workspace(cloud, bridge):
    """The failure watch set from the browser, run by the Bridge alone, and its alert, which a cut does not lose."""
    printer, webcam = FakeMoonraker(seconds=2400, layers=2400), FakeWebcam()       # one layer per second
    printer.webcam = webcam.url
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=60)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.cli("allow", "failure_watch")
    printer.print("boitier.gcode")
    bridge.start()
    eventually(lambda: http.get(ws + "/prints").json()["items"], what="print under way")
    path = ws + f"/printers/{http.get(ws + '/printers').json()[0]['id']}"
    eventually(lambda: http.get(ws + "/printers").json()[0]["live"].get("has_camera"), what="camera announced")
    known = http.get(path + "/camera").json()
    assert known["layers"] is True and known["settings"]["watch"]["enabled"] is False

    def checks():
        return http.get(path + "/watch?limit=200").json()["checks"]
    r = http.put(path + "/camera", json={"watch": known["settings"]["watch"] | {"enabled": True, "every_n_layers": 1, "start_layer": 1, "delay_s": 0, "still_checks": 50}})
    assert r.status_code == 200 and r.json()["settings"]["watch"]["enabled"], r.text
    first = eventually(checks, 30, "first check")[0]
    assert (first["verdict"], first["alerted"], first["image"]) == ("ok", 0, None)
    assert http.post(path + "/watch/test").status_code == 200
    # the service goes away, and the camera is hidden meanwhile
    cloud.stop()
    webcam.dark = True

    def told():
        with sqlite3.connect(bridge.folder / "printos.db") as c:
            return c.execute("SELECT COUNT(*) FROM watch_checks WHERE alerted = 1").fetchone()[0]
    eventually(told, 30, "alert in the workshop")
    cloud.start()
    alert = eventually(lambda: next((c for c in checks() if c["alerted"]), None), 60, "alert arrived")
    pr, = http.get(ws + "/prints").json()["items"]
    assert (alert["verdict"], alert["print_id"], alert["reason"][:11]) == ("suspect", pr["id"], "Image noire")
    r = http.get(ws + f"/watch/checks/{alert['id']}/image")
    assert r.headers["content-type"] == "image/jpeg" and r.content.startswith(b"\xff\xd8") and b"CAM-0042" not in r.content
    assert [n["title"] for n in http.get(ws + "/notifications").json()["items"] if n["source"] == "watch"] == ["Échec possible : Neptune 4"]
    assert http.post(ws + f"/watch/checks/{alert['id']}/dismiss").json()["dismissed"] == 1
    assert http.get(path + "/watch").json()["active"]["print_id"] == pr["id"]
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and webcam.url.split("//")[1] not in cloud.text() and str(bridge.folder) not in cloud.text(), log
    printer.close()
    webcam.close()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_machine_handled_from_the_workspace(cloud, bridge):
    """Its commands and its files, asked to the service, allowed and carried out by the Bridge alone."""
    printer = FakeMoonraker(seconds=3600)
    printer.files, printer.slow = {"boite.gcode": b"G28\n", "vieux.gcode": b"G28\n"}, 2.5
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=60)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.start()
    eventually(lambda: (http.get(ws + "/printers").json() or [{"live": {}}])[0]["live"].get("state") == "idle", what="printer seen")
    path = ws + f"/printers/{http.get(ws + '/printers').json()[0]['id']}"

    def control(action, **args):
        return http.post(path + "/control", json={"action": action, "args": args})
    assert "pas autorisées par « Garage »" in http.get(path + "/controls").json()["reason"] and control("home").status_code == 409
    assert http.get(path + "/files").status_code == 409 and not printer.scripts
    for what in ("manual_control", "printer_files", "remote_prints"):
        bridge.cli("allow", what)
    eventually(lambda: http.get(path + "/controls").json()["available"] and http.get(path + "/files/capabilities").json()["stored"]["available"], what="permissions declared")

    # a homing goes on after its answer, even if the service is restarted meanwhile
    assert "homing" in control("jog", axis="x", distance=10).json()["detail"]
    job = control("home", axes=[]).json()["job"]["id"]
    assert http.get(ws + f"/jobs/{job}").json()["status"] == "running"
    cloud.stop()
    cloud.start()
    eventually(lambda: (r := http.get(ws + f"/jobs/{job}")).status_code == 200 and r.json()["status"] == "done", 40, what="homing done")
    printer.slow = 0
    assert control("jog", axis="x", distance=10).json() == {"ok": True} and "G1 X10" in printer.scripts[-1]
    assert control("set_temp", heater="extruder", target=200).status_code == 200 and printer.targets["extruder"] == 200
    hot = eventually(lambda: next(h for h in http.get(path + "/controls").json()["heaters"] if h["id"] == "extruder")["off_in"], what="told when it is switched off")
    assert 1700 < hot <= 1800

    # its files
    assert {f["name"] for f in http.get(path + "/files").json()} == {"boite.gcode", "vieux.gcode"}
    assert http.post(path + "/files/delete", json={"paths": ["vieux.gcode"]}).json() == {"deleted": ["vieux.gcode"], "failed": []}
    r = http.post(path + "/print", json={"path": "boite.gcode", "name": "Boîte"})
    assert r.status_code == 200, r.text
    assert printer.orders == ["delete vieux.gcode", "start boite.gcode"]
    eventually(lambda: [(p["id"], p["name"], p["status"]) for p in http.get(ws + "/prints").json()["items"]] == [(r.json()["print_id"], "Boîte", "printing")], what="its print followed")
    assert "Impression en cours" in control("home").json()["detail"]
    assert control("emergency_stop").status_code == 200 and printer.orders[-1] == "emergency stop"
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and printer.url.split("//")[1] not in cloud.text(), log
    printer.close()


def orca(folder: Path) -> str:
    """An OrcaSlicer installed in the workshop: the program and its presets (tests/fake_orca.py)."""
    presets = folder / "OrcaSlicer" / "resources" / "profiles"
    presets.mkdir(parents=True)
    (presets / "Acme.opc").write_text(json.dumps(ACME), "utf-8")
    (presets / "OrcaFilamentLibrary.opc").write_text(json.dumps(LIBRARY), "utf-8")
    exe = folder / "OrcaSlicer" / "orca-slicer"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    exe.chmod(0o755)
    return str(exe)


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_model_sliced_from_the_workspace(cloud, bridge, tmp_path):
    """The model goes to the workshop, its OrcaSlicer slices it, the result comes back, whichever of the two restarts."""
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=60)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.env |= {"PRINTOS_ORCA_PATH": orca(tmp_path), "FAKE_ORCA_DELAY": "0.4"}
    bridge.start()

    def engine():
        return http.get(ws + "/slicing/engines").json()[0]
    eventually(lambda: http.get(ws + "/cloud/bridges").json()[0]["online"], what="connected")
    assert not engine()["compatible"] and "Aucun ordinateur" in engine()["problems"][0]
    bridge.cli("allow", "computing")
    e = eventually(lambda: (x := engine())["compatible"] and x, what="allowed")
    assert (e["version"], e["source"], e["path"]) == ("2.5.2", "Garage", None)
    names = {x["name"] for x in http.get(ws + "/slicing/orca/catalog").json()["presets"]}
    assert {"Acme One 0.4 nozzle", "0.20mm Standard @Acme One", "Generic PLA @System"} <= names
    presets = {"machine": "system:Acme One 0.4 nozzle", "process": "system:0.20mm Standard @Acme One", "filament": "system:Generic PLA @System"}
    model = http.post(ws + "/models", files={"file": ("cube.stl", cube(), "model/stl")}).json()["id"]
    r = http.post(ws + "/slicing/orca/resolve", json={"presets": presets, "overrides": {"process": {"wall_loops": 5}}})
    assert r.status_code == 200 and r.json()["values"]["wall_loops"] == "5" and "210" not in str(r.json()["values"]["nozzle_temperature"]), r.text
    # a process preset of another machine: refused by OrcaSlicer itself, said here
    r = http.post(ws + "/slicing/orca/resolve", json={"presets": presets | {"process": "system:0.20mm Standard @Other One"}})
    assert r.status_code == 409, r.text

    def slice_(**changes):
        r = http.post(ws + "/slicing/jobs", json={"models": [{"model_id": model, "copies": 2}], "presets": presets, "start": True} | changes)
        assert r.status_code == 201, r.text
        return r.json()

    def job(j):
        return http.get(ws + f"/slicing/jobs/{j['id']}").json()

    def ended(j):
        return eventually(lambda: (x := job(j))["status"] not in ("queued", "running") and x, 45, what="slicing ended")
    # the service restarts during it: the workshop goes on and brings the result to the new one
    j = slice_(overrides={"process": {"wall_loops": 5}})
    eventually(lambda: job(j)["status"] == "running", what="started")
    cloud.stop()
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service back")
    done = ended(j)
    assert (done["status"], done["engine_version"]) == ("done", "2.5.2"), done
    out = done["outputs"]
    gcode = http.get(ws + f"/slicing/jobs/{j['id']}/files/{out['plates'][0]['gcode']}")
    assert gcode.status_code == 200 and b"G1" in gcode.content and http.get(ws + f"/slicing/jobs/{j['id']}/files/{out['project_3mf']}").content[:2] == b"PK"
    assert http.get(ws + f"/slicing/jobs/{j['id']}/plates/1/preview").status_code == 200
    assert http.get(ws + f"/slicing/jobs/{j['id']}/files/{out['settings']}").json()["wall_loops"] in ("5", ["5"])
    it = http.post(ws + f"/slicing/jobs/{j['id']}/queue", json={}).json()
    assert it["duration_estimate_s"] == done["stats"]["summary"]["time_s"]
    # the Bridge killed during another one: started again there, from the model already received
    eventually(lambda: engine()["compatible"], what="connected again")       # the result may come back before
    j = slice_()
    eventually(lambda: job(j)["status"] == "running", what="started")
    bridge.stop(signal.SIGKILL)
    bridge.start()
    assert ended(j)["status"] == "done"
    # cancelled: the program is stopped there
    j = slice_()
    eventually(lambda: job(j)["status"] == "running", what="started")
    http.post(ws + f"/slicing/jobs/{j['id']}/cancel")
    assert job(j)["status"] == "cancelled"
    # too large for the machine: its own words come back
    big = http.post(ws + "/models", files={"file": ("grand.stl", cube(400), "model/stl")}).json()["id"]
    j = slice_(models=[{"model_id": big}])
    failed = ended(j)
    assert (failed["status"], failed["error_code"]) == ("error", -50), failed
    # nothing of it stays in the workshop, and nothing is taken once it is no longer allowed
    eventually(lambda: not [f for f in (bridge.folder / "bridge-works").rglob("*") if f.is_file()], what="folder emptied")
    bridge.cli("deny", "computing")
    eventually(lambda: not engine()["compatible"], what="withdrawn")
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and str(tmp_path / "OrcaSlicer") not in cloud.text(), log


def test_scan_and_add_from_the_browser(tmp_path, monkeypatch):
    """The commands on the Bridge's side: references only, local permission, once per identifier, expiry."""
    from printos.bridge import ai, cameras, commands, films, library, prints, protocol as p, works
    from printos.bridge.store import BridgeStore
    from printos.core import db
    from printos.core.config import Settings, set_settings
    from printos.modules import registry
    from printos.printers.monitor import monitor
    set_settings(Settings(data_dir=tmp_path, token="", start_background=False))
    db.init_db()
    monitor.enabled = False
    store = BridgeStore()
    runner = commands.CommandRunner(store, prints.PrintJobs(store), cameras.Cameras(store), films.Films(store, lambda: False), works.Works(store, lambda: False), library.LibraryCopy(store, lambda: False), ai.Models(store))
    monkeypatch.setattr(commands, "discover_all", lambda *a: {"found": [
        {"driver": "moonraker", "name": "neptune", "connection": {"type": "moonraker", "base_url": "http://192.168.1.20:7125"}, "known": False},
        {"driver": "bambu", "name": "X1C", "connection": {"type": "bambu", "host": "192.168.1.21"}, "known": False},
        # without a name of their own, the engine shows an address or a serial number: not something to send
        {"driver": "moonraker", "name": "192.168.1.22", "connection": {"type": "moonraker", "base_url": "http://192.168.1.22:7125"}, "known": False},
        {"driver": "bambu", "name": "uuid:01S00C", "connection": {"type": "bambu", "host": "192.168.1.23", "serial": "01S00C"}, "known": False}], "errors": {}})

    def run(name, args, id_="1", expires=30.0, at=None):
        return runner.run(p.Command(id=id_, name=name, args=args, by="Ada", expires_in=expires), at if at is not None else time.monotonic())
    r = run("printers.scan", {}, "a")
    assert r.status == "ok" and "192.168" not in r.model_dump_json() and "01S00C" not in r.model_dump_json()
    klipper, bambu, *others = r.found
    assert [f.name for f in others] == [f.driver_name for f in others]
    assert not klipper.needs_code and bambu.needs_code
    r = run("printers.add", {"found": klipper.ref, "name": "Neptune", "kind": "fdm"}, "b")
    assert r.status == "ok" and registry.printers.get(int(r.printer.split("-")[0]))["connection"]["base_url"] == "http://192.168.1.20:7125"
    klipper_ref = r.printer
    assert run("printers.add", {"found": klipper.ref, "name": "Neptune", "kind": "fdm"}, "b") == r and len(registry.printers.list()) == 1   # same order received twice
    assert run("printers.add", {"found": bambu.ref, "name": "X1C", "kind": "fdm"}, "c").status == "refused"
    assert run("printers.add", {"found": "x" * 16, "name": "x", "kind": "fdm"}, "d").status == "error"
    assert run("printers.add", {"found": klipper.ref, "name": "x", "kind": "fdm", "connection": {"base_url": "http://evil"}}, "e").status == "error"
    calls = []
    monkeypatch.setattr(monitor, "command", lambda pid, action: calls.append((pid, action)))
    assert run("printer.command", {"printer": klipper_ref, "action": "stop"}, "f").status == "refused"          # not allowed here
    store.allow("machine_control", True)
    assert run("printer.command", {"printer": klipper_ref, "action": "stop"}, "g", at=time.monotonic() - 60).status == "refused"    # too late
    assert run("printer.command", {"printer": klipper_ref, "action": "M112"}, "h").status == "error" and calls == []
    for _ in range(2):
        assert run("printer.command", {"printer": klipper_ref, "action": "stop"}, "i").status == "ok"
    # another machine that has the same number since a backup was restored
    assert run("printer.command", {"printer": "1-1600000000000", "action": "stop"}, "k").status == "error"
    assert calls == [(1, "stop")]
    store.allow("discovery", False)
    assert run("printers.scan", {}, "j").status == "refused"
    with db.connect() as c:
        actors = {x["actor"] for x in c.execute("SELECT actor FROM audit_log WHERE action LIKE 'bridge.%'")}
    assert actors == {"cloud:Ada"}
    store.close()


def test_a_new_association_does_not_inherit_the_journal(tmp_path):
    from printos.bridge.store import BridgeStore
    from printos.core.config import Settings, set_settings
    set_settings(Settings(data_dir=tmp_path, token="", start_background=False))
    s = BridgeStore()
    s.associate({"cloud": "https://a", "device_id": "1"})
    first = s.link["epoch"]
    assert s.add_print({"id": "1-1", "status": "printing"}) and not s.add_print({"id": "1-1", "status": "printing"})
    s.add_print({"id": "1-1", "status": "success"})
    s.add_log({"printer": "1-1"})
    assert [(e["seq"], e["type"]) for e in s.waiting()] == [(2, "print"), (3, "printer_log")]          # the latest state replaces the one still waiting
    s.acknowledged(2)
    assert s.count() == 1
    s.associate({"cloud": "https://b", "device_id": "2"})
    assert s.count() == 0 and s.link["epoch"] != first and s.add_print({"id": "1-1", "status": "success"})
    s.close()


def test_a_printer_is_described_before_what_happens_on_it(tmp_path):
    """A machine added while it is printing: its print must not reach the cloud before the machine itself."""
    import json
    import threading

    from printos.bridge.link import BridgeLink
    from printos.bridge.store import BridgeStore
    from printos.core import db
    from printos.core.config import Settings, set_settings
    from printos.modules import registry, services
    from printos.printers.monitor import monitor
    set_settings(Settings(data_dir=tmp_path, token="", start_background=False))
    db.init_db()
    monitor.enabled = False
    store = BridgeStore()
    store.associate({"cloud": "https://a", "device_id": "1"})
    link, sent = BridgeLink(store), []

    class Socket:
        def recv(self, timeout):
            time.sleep(0.02)
            raise TimeoutError

        def send(self, text):
            sent.append(json.loads(text))
    t = threading.Thread(target=link._exchange, args=(Socket(), 0, "1", dict(store.policy)))
    t.start()
    try:
        eventually(lambda: any(m["type"] == "printers" for m in sent), what="first description")
        pid = registry.printers.create({"name": "Neptune", "kind": "fdm", "connection": {"type": "none"}})["id"]
        services.create_print({"name": "a.gcode", "printer_id": pid, "status": "printing", "source": "moonraker", "external_task_id": "a"}, actor="monitor")
        link.collect_prints()
        eventually(lambda: any(m["type"] == "events" for m in sent), what="print sent")
    finally:
        link._stop.set()
        t.join(10)
        store.close()
    described = next(i for i, m in enumerate(sent) if m["type"] == "printers" and any(x["id"].startswith(f"{pid}-") for x in m["items"]))
    assert described < next(i for i, m in enumerate(sent) if m["type"] == "events")


CALCULIX = shutil.which("ccx") and importlib.util.find_spec("gmsh")


@pytest.mark.skipif(sys.platform == "win32" or not CALCULIX, reason="needs gmsh and CalculiX")
def test_a_model_simulated_from_the_workspace(cloud, bridge):
    """The part goes to the workshop, its gmsh and its CalculiX do the work, the result comes back."""
    import trimesh
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=60)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.start()
    eventually(lambda: http.get(ws + "/cloud/bridges").json()[0]["online"], what="connected")
    assert not http.get(ws + "/simulation/status").json()["ready"]
    bridge.cli("allow", "computing")
    assert eventually(lambda: (x := http.get(ws + "/simulation/status").json())["ready"] and x, what="allowed")["computer"] == "Garage"

    def simulate(shape, **changes):
        m = http.post(ws + "/models", files={"file": ("poteau.stl", shape.export(file_type="stl"), "model/stl")}).json()["id"]
        r = http.post(ws + f"/models/{m}/simulate", json={"youngs_modulus_mpa": 2000, "poisson_ratio": 0.35, "strength_mpa": 40, "force_n": [0, 0, -100], "mesh_size_mm": 3} | changes)
        assert r.status_code == 200, r.text
        return m, r.json()["id"]

    def job(i):
        return http.get(ws + f"/jobs/{i}").json()

    def ended(i):
        return eventually(lambda: (x := job(i))["status"] not in ("queued", "running") and x, 60, what="simulation ended")
    # the connection of the service cut during it: the workshop goes on and brings the result to the new one
    m, i = simulate(trimesh.creation.box((10, 10, 40)))
    cloud.stop()
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service back")
    done = ended(i)
    assert done["status"] == "done", done
    r = http.get(ws + f"/simulation/runs/{done['result']['run_id']}").json()
    assert r["model_id"] == m and r["results"]["displacement_max_mm"] == pytest.approx(0.02, rel=0.1) and r["results"]["safety_factor"] > 10
    assert max(r["field"]["displacement"]) == pytest.approx(r["results"]["displacement_max_mm"], rel=0.01) and len(r["field"]["positions"]) > 300
    # stopped on the page: it stops there, and the next one is computed
    eventually(lambda: http.get(ws + "/simulation/status").json()["ready"], what="connected again")
    _, i = simulate(trimesh.creation.box((60, 60, 60)), mesh_size_mm=2.5)
    eventually(lambda: job(i)["progress"] > 0.05, 30, what="started")
    assert http.post(ws + f"/jobs/{i}/cancel").json() == {"ok": True} and job(i)["status"] == "cancelled"
    # what the engine refuses is said with its own words
    flat = trimesh.creation.box((10, 10, 40))
    flat.update_faces([k not in (0, 1) for k in range(len(flat.faces))])
    _, i = simulate(flat)
    failed = ended(i)
    assert failed["status"] == "error" and failed["error"] and "Bridge" not in failed["error"], failed
    eventually(lambda: not [f for f in (bridge.folder / "bridge-works").rglob("*") if f.is_file()], what="folder emptied")
    log = cloud.text() + bridge.text()
    assert "Traceback" not in log and str(bridge.folder) not in cloud.text(), log


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_question_to_a_model_of_the_workshop(cloud, bridge):
    """Asked in the browser, answered by the model server of the workshop's computer, with a tool of the workspace on the way."""
    from .test_assistant import Model
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=60)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    bridge.cli("pair", http.post(ws + "/cloud/bridges/codes").json()["code"], "--cloud", cloud.url, "--name", "Garage", "--yes")
    http.post(ws + f"/cloud/bridges/{http.get(ws + '/cloud/bridges').json()[0]['id']}/approve")
    bridge.start()
    eventually(lambda: http.get(ws + "/cloud/bridges").json()[0]["online"], what="connected")
    mine = {"id": "garage", "type": "workshop", "name": "Garage", "model": "small", "enabled": True}
    assert http.put(ws + "/settings/ai", json={"default_provider": "garage", "providers": [mine]}).status_code == 200

    def test():
        return http.post(ws + "/settings/ai/garage/test").json()
    assert "Aucun ordinateur de l'atelier" in test()["error"]
    model = Model()
    # allowed and given a server while it runs
    bridge.cli("allow", "assistant")
    eventually(lambda: "aucun serveur de modèles" in test().get("error", ""), what="allowed, without a server")
    assert "small" in bridge.cli("ai", model.url)
    model.script = ["ok", [("list_materials", {})], "Il reste 1 kg de PLA."]
    assert test()["ok"] and http.get(ws + "/settings/ai/garage/models").json() == ["small"]
    http.post(ws + "/materials", json={"kind": "filament", "name": "PLA gris", "quantity": 1000})
    cid = http.post(ws + "/assistant/conversations").json()["id"]
    assert http.post(ws + f"/assistant/conversations/{cid}/messages", json={"text": "Que reste-t-il ?"}).json() == {"status": "working"}

    def ended():
        c = http.get(ws + f"/assistant/conversations/{cid}").json()
        return not c["working"] and c["messages"][-1]
    assert eventually(ended, what="answered")["content"]["text"] == "Il reste 1 kg de PLA."
    asked = [x for x in model.seen if "model" in x]
    assert len(asked) == 3 and "PLA gris" in str(asked[-1]["messages"][-1]) and {x["path"] for x in asked} == {"/v1/chat/completions"}
    model.server.shutdown()
    model.server.server_close()
    http.post(ws + f"/assistant/conversations/{cid}/messages", json={"text": "Et maintenant ?"})
    assert "Garage" in (said := eventually(ended, what="said that it is off")["content"]["text"]) and "est-il démarré" in said
    bridge.cli("deny", "assistant")
    eventually(lambda: "Aucun ordinateur de l'atelier" in test().get("error", ""), what="withdrawn")
    # neither what was asked nor the address of the server is in a log
    for text in (cloud.text(), bridge.text()):
        assert "Que reste-t-il" not in text and "PLA gris" not in text and "Traceback" not in text


@pytest.mark.skipif(sys.platform == "win32", reason="a terminal of Unix")
def test_a_bridge_set_up_by_questions(cloud, bridge, tmp_path):
    """What someone sees who opens the program on a workshop computer: typed at a real terminal, up to the printers in the workspace."""
    import pty
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    assert http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"}).status_code == 201
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    c = http.post(ws + "/cloud/bridges/codes").json()
    here, there = pty.openpty()
    command = [x for x in bridge.command if x != "run"]
    p = subprocess.Popen(command, cwd=BACKEND, env=bridge.env, stdin=there, stdout=there, stderr=there, start_new_session=True)
    os.close(there)
    screen = ""

    def until(text, answer):
        nonlocal screen
        end = time.monotonic() + 60
        while text not in screen:
            assert time.monotonic() < end and p.poll() is None, f"{text!r} not asked:\n{screen}"
            if select.select([here], [], [], 0.5)[0]:
                with contextlib.suppress(OSError):                     # it ended: said by the check above
                    screen += os.read(here, 65536).decode(errors="ignore")
        seen, screen = screen, screen[screen.index(text) + len(text):]
        os.write(here, f"{answer}\n".encode())
        return seen
    try:
        until("Adresse", c["cloud"])
        until("Code", c["code"])
        assert "« Atelier » de « Ada »" in until("Continuer ?", "o")
        said = until("Chercher les imprimantes de ce réseau ?", "n")
        seen = http.get(ws + "/cloud/bridges").json()[0]
        assert seen["status"] == "pending" and seen["fingerprint"] in said
        until("Numéros à changer", "2")
        until("Autoriser ?", "o")
        assert "[x] mettre en pause" in until("Numéros à changer", "")
        until("Le démarrer avec cet ordinateur ?", "n")
        until("Le lancer maintenant, dans cette fenêtre ?", "o")
        assert http.post(ws + f"/cloud/bridges/{seen['id']}/approve").status_code == 200
        eventually(lambda: http.get(ws + "/cloud/bridges").json()[0]["online"], what="linked")
        assert http.get(ws + "/cloud/bridges").json()[0]["policy"]["machine_control"] is True
        # another command, while it runs in that window
        printer = FakeMoonraker(seconds=3600)
        bridge.cli("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
        eventually(lambda: [x["live"].get("state") for x in http.get(ws + "/printers").json()] == ["idle"], what="printer added while it runs")
        assert "arrêté" in bridge.cli("stop") and p.wait(20) == 0
        printer.close()
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
        os.close(here)
