"""Cameras shown to the cloud, on the Bridge's side: only if allowed here, only while asked, and only the picture.
The cloud is played by the test; both real programs together: tests/cloud/test_bridge_process.py."""
import base64
import io
import re
import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from tests.fake_webcam import CORNERS, SECRET, FakeWebcam


def eventually(check, seconds=10.0, what=""):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if r := check():
            return r
        time.sleep(0.02)
    raise AssertionError(f"did not happen in time: {what}")


class Cloud:
    """Accepts the camera links of one Bridge, and asks for pictures as long as `asking`."""

    def __init__(self) -> None:
        from websockets.sync.server import serve
        self.key, self.device = None, ""
        self.asking, self.closing, self.say = True, False, '{"type":"picture"}'
        self.pictures: list[tuple[float, bytes]] = []
        self.notes: list[dict] = []
        self.streams: list[str] = []
        self.open = 0

        def link(ws) -> None:
            from printos.bridge.protocol import NoPicture
            stream = re.fullmatch(r"/api/bridge/cameras/([0-9a-f-]{36})", ws.request.path)[1]
            h = ws.request.headers
            assert h["X-Bridge"] == self.device
            self.key.verify(base64.b64decode(h["X-Bridge-Signature"]), "\n".join(("printos-bridge-camera-v1", self.url, self.device, stream)).encode())
            self.streams.append(stream)
            self.open += 1
            try:
                while not self.closing:
                    if not self.asking:
                        time.sleep(0.02)
                        ws.ping()
                        continue
                    ws.send(self.say)
                    m = ws.recv(timeout=15)
                    if isinstance(m, bytes):
                        self.pictures.append((time.monotonic(), m))
                    else:
                        self.notes.append(NoPicture.model_validate_json(m).model_dump())
            finally:
                self.open -= 1
        self.server = serve(link, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.socket.getsockname()[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def last(self):
        from PIL import Image
        im = Image.open(io.BytesIO(self.pictures[-1][1]))
        im.load()
        return im


@pytest.fixture()
def shop(client, data_dir):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge.ai import Models
    from printos.bridge.cameras import Cameras
    from printos.bridge.commands import CommandRunner
    from printos.bridge.films import Films
    from printos.bridge.library import LibraryCopy
    from printos.bridge.prints import PrintJobs
    from printos.bridge.protocol import Command, ref
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.bridge.works import Works
    from printos.camera.hub import hub
    from printos.core.secrets import secrets_store
    cloud, webcam, key = Cloud(), FakeWebcam(), Ed25519PrivateKey.generate()
    cloud.key, cloud.device = key.public_key(), str(uuid.uuid4())
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": cloud.device})
    store.allow("cameras", True)
    s = SimpleNamespace(cloud=cloud, webcam=webcam, store=store, client=client, cameras=Cameras(store), hub=hub)
    runner = CommandRunner(store, PrintJobs(store), s.cameras, Films(store, lambda: False), Works(store, lambda: False), LibraryCopy(store, lambda: False), Models(store))

    def printer(name="Neptune", **camera):
        p = client.post("/api/printers", json={"name": name, "kind": "fdm", "connection": {"type": "none"}}).json()
        if camera:
            client.put(f"/api/printers/{p['id']}/camera", json={"source": "url", **camera}).raise_for_status()
        return client.get(f"/api/printers/{p['id']}").json()

    def watch(p=None, expect="ok", **args):
        r = runner.run(Command(id=str(uuid.uuid4()), name="camera.watch", by="Ada", expires_in=15,
                               args={"printer": ref(p or s.printer), "stream": str(uuid.uuid4())} | args), time.monotonic())
        assert r.status == expect, r
        return r.message
    s.new, s.watch = printer, watch
    s.printer = printer(url=webcam.url)
    yield s
    s.cameras.stop()
    cloud.closing = True
    hub.stop_all()
    webcam.close()
    cloud.server.shutdown()


def quiet(s) -> bool:
    """Nothing goes out any more, and the camera itself was let go."""
    return s.cloud.open == 0 and not s.cameras.watched() and all(x.holders == 0 for x in s.hub._streams.values())


def test_only_the_picture_leaves(shop):
    shop.watch()
    eventually(lambda: len(shop.cloud.pictures) >= 4, what="pictures")
    assert shop.cameras.watched() == ["Neptune"] and shop.webcam.watching == 1
    data = shop.cloud.pictures[-1][1]
    im = shop.cloud.last()
    assert im.format == "JPEG" and im.size == (960, 540) and len(data) < 200_000
    # what the camera wrote beside the picture stays here
    assert SECRET.encode() in shop.webcam.images[0] and b"CAM-0042" not in data and b"192.168" not in data
    assert not im.getexif() and not im.info.get("comment")
    assert all(abs(a - b) < 40 for a, b in zip(im.convert("RGB").getpixel((40, 40)), CORNERS[0]))
    # not faster than agreed, whatever the camera gives and the cloud asks
    times = [t for t, _ in shop.cloud.pictures]
    assert min(b - a for a, b in zip(times, times[1:])) > 0.4
    assert len({p for _, p in shop.cloud.pictures}) == len(times)                 # each one is a new picture
    # nobody watches any more: the cloud closes the link, the camera is free
    shop.cloud.closing = True
    eventually(lambda: quiet(shop), what="camera let go")
    log = [e for e in shop.client.get("/api/audit").json() if e["action"] == "bridge.camera.watch"]
    assert [e["actor"] for e in log] == ["cloud:Ada"]


def test_upright(shop):
    p = shop.new("Penchée", url=shop.webcam.url, rotate=90)
    shop.watch(p)
    eventually(lambda: shop.cloud.pictures, what="picture")
    im = shop.cloud.last().convert("RGB")
    assert im.size == (540, 960)                                     # turned clockwise: what was bottom left is now top left
    assert all(abs(a - b) < 40 for a, b in zip(im.getpixel((40, 40)), CORNERS[2]))


def test_the_workshop_decides(shop):
    shop.store.allow("cameras", False)
    assert "Non autorisé" in shop.watch(expect="refused")
    assert not shop.cloud.streams and not shop.webcam.asked
    shop.store.allow("cameras", True)
    shop.watch()
    eventually(lambda: shop.cloud.pictures, what="picture")
    shop.store.allow("cameras", False)                               # while it is being watched
    eventually(lambda: quiet(shop), 3, "stopped")
    n = len(shop.cloud.pictures)
    time.sleep(0.8)
    assert len(shop.cloud.pictures) == n
    # dissociated: same
    shop.store.allow("cameras", True)
    shop.watch()
    eventually(lambda: len(shop.cloud.pictures) > n, what="picture")
    shop.store.forget()
    eventually(lambda: quiet(shop), 3, "stopped")
    assert shop.watch(expect="refused") == "Non associé"


def test_withdrawn_while_a_picture_was_being_prepared(shop, monkeypatch):
    from printos.bridge import cameras
    real = cameras.light

    def light(data, rotate):
        shop.store.allow("cameras", False)
        return real(data, rotate)
    monkeypatch.setattr(cameras, "light", light)
    shop.watch()
    eventually(lambda: shop.cloud.streams and quiet(shop), what="stopped")
    assert not shop.cloud.pictures and not shop.cloud.notes


def test_no_address_in_what_is_said(shop, monkeypatch):
    """An unreachable camera: what the network, FFmpeg or the camera say quotes its address and password."""
    from printos.bridge import cameras
    monkeypatch.setattr(cameras, "PATIENCE", 1)
    gone = shop.new("Partie", url="http://admin:s3cret@127.0.0.1:9/stream")
    shop.watch(gone)
    note = eventually(lambda: next((n for n in shop.cloud.notes if n["message"]), None), 15, "reason")
    assert note["message"] == "La caméra ne répond pas : vérifiez-la dans l'atelier." and not note["over"]
    odd = shop.new("Bizarre", url="192.168.1.80/stream")              # the engine's own message would quote it
    shop.cloud.notes.clear()
    shop.watch(odd)
    eventually(lambda: any(n["message"] for n in shop.cloud.notes), 15, "reason")
    assert "192.168.1.80" in shop.client.get(f"/api/printers/{odd['id']}/camera").json()["stream"]["error"]
    shop.webcam.status = 503
    shop.watch()
    eventually(lambda: any(n["message"] == "La caméra a répondu HTTP 503" for n in shop.cloud.notes), 15, "reason")
    none = shop.new("Sans caméra")
    shop.watch(none)
    eventually(lambda: any("Aucune caméra" in (n["message"] or "") for n in shop.cloud.notes), 15, "reason")
    assert not [n for n in shop.cloud.notes if re.search(r"127\.0|192\.168|s3cret|admin|stream", n["message"] or "")], shop.cloud.notes


def test_an_old_picture_is_not_shown_as_now(shop, monkeypatch):
    from printos.bridge import cameras
    monkeypatch.setattr(cameras, "PATIENCE", 1)
    shop.watch()
    eventually(lambda: shop.cloud.pictures, what="picture")
    shop.webcam.frozen = True
    time.sleep(2.3)
    shop.cloud.pictures.clear()
    shop.watch()                                                     # the link was lost and asked again: replaces the first
    eventually(lambda: len(shop.cloud.streams) == 2 and shop.cloud.open == 1, what="new link")
    shop.cloud.notes.clear()
    note = eventually(lambda: shop.cloud.notes, what="answer")[0]
    assert note == {"type": "no_picture", "message": None, "over": False} and not shop.cloud.pictures
    assert shop.webcam.asked == 1                                    # one connection to the camera, whatever happens
    shop.webcam.frozen = False
    eventually(lambda: shop.cloud.pictures, what="picture")
    assert shop.cloud.open == 1


def test_limits(shop, monkeypatch):
    from printos.bridge import cameras
    others = [shop.new(f"P{i}", url=shop.webcam.url) for i in range(4)]
    for p in others:
        shop.watch(p)
    assert "Trop de caméras" in shop.watch(expect="refused")
    assert shop.cameras.watched() == ["P0", "P1", "P2", "P3"]
    shop.watch(others[0])                                             # the same one again takes no more room
    eventually(lambda: shop.cloud.open == 4 and len(shop.cloud.streams) == 5, what="links")
    # the cloud keeps the link but asks nothing: the camera is not kept for it
    monkeypatch.setattr(cameras, "SILENT", 1.0)
    shop.cloud.asking = False
    eventually(lambda: quiet(shop), 12, "let go")
    # and what is not a request for a picture ends the link
    shop.cloud.asking, shop.cloud.say = True, '{"type":"picture","url":"http://192.0.2.1"}'
    n = len(shop.cloud.pictures)
    shop.watch()
    eventually(lambda: len(shop.cloud.streams) == 6 and quiet(shop), what="closed")
    assert len(shop.cloud.pictures) == n


def test_the_print_under_way_is_known(shop):
    """Associated in the middle of a print: it is on the machine's screen, so it is in the workspace too. What ended before is not."""
    from printos.bridge.link import BridgeLink
    from printos.core.db import transaction
    from printos.modules import registry
    for name, status in (("avant", "success"), ("en cours", "printing")):
        r = registry.prints.create({"name": name, "status": status, "printer_id": shop.printer["id"], "external_task_id": name})
        with transaction() as c:
            c.execute("UPDATE prints SET updated_at = updated_at - 5000 WHERE id = ?", (r["id"],))
    link = BridgeLink(shop.store, alone=False)
    assert link.collect_prints() == 1 and [x["data"]["name"] for x in shop.store.waiting()] == ["en cours"]
    assert link.collect_prints() == 0                                  # once
    registry.prints.update(r["id"], {"status": "success"})
    assert link.collect_prints() == 1 and [x["data"]["status"] for x in shop.store.waiting()] == ["success"]


def test_what_the_cloud_is_told(shop):
    """Whether there is a camera, never which one."""
    from printos.bridge.link import BridgeLink
    from printos.printers.monitor import monitor
    none = shop.new("Sans caméra")
    link = BridgeLink(shop.store, alone=False)
    told = {x["name"]: x for x in link._describe()}
    assert told["Neptune"]["live"]["has_camera"] is True and told["Sans caméra"]["live"]["has_camera"] is False
    assert str(shop.webcam.url) not in str(told) and "url" not in str(told)
    assert link._printers_changed() and not link._printers_changed()
    shop.client.put(f"/api/printers/{none['id']}/camera", json={"source": "url", "url": shop.webcam.url}).raise_for_status()
    assert link._printers_changed()                                   # chosen meanwhile: described again
    assert monitor.status(none["id"])["state"] == "unmonitored"
