"""The desktop application as a Bridge: the real engine and the real service, each in its own process."""
import hashlib
import io
import os
import signal
import socket
import sqlite3
import sys

import httpx
import pytest

from .conftest import HEADERS, PASSWORD
from .fake_moonraker import FakeMoonraker
from .test_bridge_process import Process, cloud, eventually, person_at  # noqa: F401 - fixture


@pytest.fixture()
def desktop(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    folder = tmp_path / "desktop"
    proc = Process(["printos.main", "--port", str(port), "--token", "t", "--data-dir", str(folder)],
                   {"PRINTOS_TAILNET_BIN": "/nonexistent"}, tmp_path / "desktop.log")
    if engine := os.environ.get("PRINTOS_TEST_ENGINE"):       # the packaged engine (PyInstaller) instead of the sources
        proc.command = [engine, *proc.command[3:]]
    proc.folder = folder
    proc.http = person_at(base_url=f"http://127.0.0.1:{port}/api", headers={"Authorization": "Bearer t"}, timeout=60)
    proc.ready = lambda: eventually(lambda: proc.http.get("/printers").status_code == 200, 40, "desktop started")
    proc.start()
    proc.ready()
    yield proc
    proc.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_the_desktop_application_is_a_bridge(cloud, desktop):  # noqa: F811
    printer = FakeMoonraker(seconds=3600)
    app = desktop.http
    # nothing exists before the association
    st = app.get("/bridge").json()
    assert st["linked"] is False and not (desktop.folder / "bridge.db").exists()
    assert app.request("DELETE", "/bridge").json()["linked"] is False and not (desktop.folder / "bridge.db").exists()
    r = app.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}})
    assert r.status_code == 201

    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    code = http.post(ws + "/cloud/bridges/codes").json()["code"]

    # a print finished before the association is not sent
    printer.print("avant.gcode")
    eventually(lambda: app.get("/prints").json()["total"] == 1, what="first print followed")
    printer.finish()
    eventually(lambda: app.get("/prints").json()["items"][0]["status"] == "success", what="first print ended")

    assert app.post("/bridge/check", json={"cloud": "http://192.0.2.1", "code": code}).status_code == 400
    assert app.post("/bridge/check", json={"cloud": cloud.url, "code": "AAAAA-AAAAA"}).status_code == 400
    assert app.post("/bridge/check", json={"cloud": cloud.url + "/", "code": code}).json() == {"workspace": "Atelier", "organization": "Ada", "cloud": cloud.url}
    st = app.post("/bridge/pair", json={"cloud": cloud.url, "code": code, "name": "PC"}).json()
    seen = http.get(ws + "/cloud/bridges").json()[0]
    assert st["linked"] and st["fingerprint"] == seen["fingerprint"] and st["permissions"] == {"discovery": True, "machine_control": False, "remote_prints": False, "cameras": False, "timelapses": False, "failure_watch": False,
                                                                                                     "manual_control": False, "printer_files": False, "computing": False, "library": False, "assistant": False}
    eventually(lambda: app.get("/bridge").json()["state"] == "pending", what="waiting for approval")
    http.post(ws + f"/cloud/bridges/{seen['id']}/approve")

    def state():
        return app.get("/bridge").json()["state"]

    def live():
        r = http.get(ws + "/printers").json()
        return r[0]["live"] if r else {}

    def prints():
        return sorted((p["name"], p["status"]) for p in http.get(ws + "/prints").json()["items"])
    eventually(lambda: state() == "online" and live().get("state"), what="printer seen in the cloud")
    app.post("/backups", json={}).raise_for_status()
    name = eventually(lambda: [b["name"] for b in app.get("/backups").json()], what="backup made")[0]
    printer.print("un.gcode")
    eventually(lambda: prints() == [("un.gcode", "printing")], what="print seen in the cloud")
    pid = http.get(ws + "/printers").json()[0]["id"]
    assert http.post(ws + f"/printers/{pid}/command/pause").status_code == 409 and printer.orders == []
    app.put("/bridge/permissions", json={"what": "machine_control", "allowed": True})
    eventually(lambda: live().get("commands") == ["pause", "stop"], what="permission declared")
    assert http.post(ws + f"/printers/{pid}/command/pause").status_code == 200 and printer.orders == ["pause"]
    http.post(ws + f"/printers/{pid}/command/resume")
    printer.finish()
    eventually(lambda: prints() == [("un.gcode", "success")], what="end seen in the cloud")

    # a backup is restored: the next print gets a number already used, and must not replace the one in the cloud
    def number(name):
        with sqlite3.connect(f"file:{desktop.folder / 'printos.db'}?mode=ro", uri=True) as c:
            return [r[0] for r in c.execute("SELECT id FROM prints WHERE name LIKE ?", (name + "%",))]
    before = number("un")
    app.post(f"/backups/{name}/restore").raise_for_status()
    assert number("un") == []
    eventually(lambda: live().get("online") and live()["state"] in ("idle", "finished"), what="printer followed after the restore")
    printer.print("deux.gcode")
    eventually(lambda: prints() == [("deux.gcode", "printing"), ("un.gcode", "success")], what="both prints kept")
    assert number("deux") == before and len(http.get(ws + "/printers").json()) == 1

    # restarted: linked again by itself
    desktop.stop(signal.SIGKILL)
    eventually(lambda: live().get("state") == "bridge_offline", what="offline shown")
    desktop.start()
    desktop.ready()
    eventually(lambda: live().get("state") == "printing", what="linked again")

    # dissociated on the computer: silent at once, the printer still followed
    st = app.request("DELETE", "/bridge").json()
    assert st["linked"] is False
    eventually(lambda: live().get("state") == "bridge_offline", what="link closed")
    printer.finish()
    eventually(lambda: app.get("/prints").json()["items"][0]["status"] == "success", what="still followed here")
    assert ("deux.gcode", "printing") in prints()
    assert "Traceback" not in cloud.text() + desktop.text(), cloud.text() + desktop.text()
    printer.close()


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_its_library_copied_to_the_workspace(cloud, desktop):  # noqa: F811
    from PIL import Image
    app = desktop.http
    http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
    http.post("/api/auth/signup", json={"email": "ada@example.org", "password": PASSWORD, "name": "Ada"})
    org = http.get("/api/me").json()["organizations"][0]["id"]
    ws = "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"]
    code = http.post(ws + "/cloud/bridges/codes").json()["code"]

    contents = {f"Pièce {n}": f"solid {n}\nendsolid {n}\n".encode() for n in range(6)} | {"Grande": b"solid " + os.urandom(6_000_000).hex().encode()}
    ids = {}
    for name, content in contents.items():
        r = app.post("/models", files={"file": (f"{name}.stl", content)}, data={"name": name})
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]
    done = app.post("/prints", json={"name": "Essai", "status": "success", "model_id": ids["Pièce 1"], "started_at": 1_790_000_000, "duration_s": 60}).json()["id"]
    picture = io.BytesIO()
    Image.new("RGB", (800, 600), (30, 160, 30)).save(picture, "JPEG")
    app.post(f"/prints/{done}/photos", files={"file": ("a.jpg", picture.getvalue())}, data={"caption": "Dessous"}).raise_for_status()
    app.post("/memory", json={"content": "Buse de 0,6 sur la Neptune", "category": "atelier"}).raise_for_status()

    app.post("/bridge/pair", json={"cloud": cloud.url, "code": code, "name": "PC"}).raise_for_status()
    device = http.get(ws + "/cloud/bridges").json()[0]["id"]
    http.post(ws + f"/cloud/bridges/{device}/approve")
    eventually(lambda: app.get("/bridge").json()["state"] == "online", what="associated")
    assert http.post(ws + "/cloud/copies", json={"bridge": device, "what": ["model"]}).status_code == 409             # not allowed there
    # the workshop first: photos go with their prints
    file = app.get("/bridge/transfer").content
    http.post(ws + f"/cloud/import/{hashlib.sha256(file).hexdigest()}", content=file).raise_for_status()
    assert http.get(ws + "/prints").json()["total"] == 1 and http.get(ws + "/models").json()["total"] == 0

    app.put("/bridge/permissions", json={"what": "library", "allowed": True}).raise_for_status()
    eventually(lambda: http.get(ws + "/cloud/copies").json()["bridges"] == [{"id": device, "name": "PC", "allowed": True}], what="permission declared")
    http.post(ws + "/cloud/copies", json={"bridge": device, "what": ["model", "photo", "memory"]}).raise_for_status()

    def copy():
        return http.get(ws + "/cloud/copies").json()["copy"]
    # the computer is switched off in the middle, then the service: it goes on from where it was
    eventually(lambda: copy()["done"] >= 1, what="first model there")
    desktop.stop(signal.SIGKILL)
    assert copy()["status"] == "running"
    desktop.start()
    desktop.ready()
    cloud.stop(signal.SIGKILL)
    cloud.start()
    eventually(lambda: http.get("/api/me").status_code == 200, 30, "service back")
    last = eventually(lambda: (c := copy())["status"] != "running" and c, 60, "copy over")
    assert (last["status"], last["total"], last["done"], last["message"]) == ("done", 9, 9, None), last
    assert last["counts"].get("model.copied", 0) + last["counts"].get("model.known", 0) == 7 and last["counts"]["photo.copied"] == last["counts"]["memory.copied"] == 1
    models = {m["name"]: m for m in http.get(ws + "/models").json()["items"]}
    assert {n: http.get(ws + f"/models/{m['id']}/file").content for n, m in models.items()} == contents
    print_ = http.get(ws + "/prints").json()["items"][0]
    detail = http.get(ws + f"/prints/{print_['id']}").json()
    assert detail["model_id"] == models["Pièce 1"]["id"] and [x["caption"] for x in detail["photos"]] == ["Dessous"]
    assert [m["content"] for m in http.get(ws + "/memory").json()] == ["Buse de 0,6 sur la Neptune"]
    assert app.get("/models").json()["total"] == 7 and app.get("/bridge").json()["library"] == {"running": False, "progress": None}
    assert "Traceback" not in cloud.text() + desktop.text(), cloud.text() + desktop.text()
