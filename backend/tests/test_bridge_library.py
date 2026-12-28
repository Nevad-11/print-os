"""The library of this computer copied to the workspace, on the Bridge's side (the cloud is played by the test)."""
import base64
import hashlib
import io
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

STL = b"solid support\nendsolid support\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"thumbnail"


class Cloud:
    """Takes what it is offered, and checks each signature."""

    def __init__(self) -> None:
        self.key, self.device = None, ""
        self.asked, self.offers, self.kept, self.ended, self.say = [], [], [], [], {}
        self.known: set[str] = set()
        self.parts: dict[str, bytes] = {}
        self.now: dict = {}
        me = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                job, step = re.fullmatch(r"/api/bridge/copies/([0-9a-f-]{36})/(offer|parts/\d+|keep|end)", self.path).groups()
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                sha256 = hashlib.sha256(data).hexdigest() if data else ""
                me.key.verify(base64.b64decode(self.headers["X-Bridge-Signature"]), "\n".join(("printos-bridge-copy-v1", me.url, me.device, job, step, sha256)).encode())
                me.asked.append(step)
                for pattern, say in me.say.items():
                    if re.fullmatch(pattern, step) and (code := say() if callable(say) else say):
                        if code == "cut":
                            self.close_connection = True
                            return None
                        return self.reply(code, {"detail": "no"})
                if step == "end":
                    me.ended.append(json.loads(data))
                    return self.reply(200, {"received": True})
                if step == "offer":
                    body = json.loads(data)
                    me.offers.append(body)
                    me.now = x = body["item"]
                    if x["kind"] in ("left", "memory") or x["ref"] in me.known:
                        return self.reply(200, {"state": "known" if x.get("ref") in me.known else "copied"})
                    return self.reply(200, {"state": "send", "received": len(me.parts.get(x["sha256"], b""))})
                x = me.now
                have = me.parts.get(x["sha256"], b"")
                if step == "keep":
                    assert hashlib.sha256(have).hexdigest() == x["sha256"] and len(have) == x["size"]
                    me.known.add(x["ref"])
                    me.kept.append((x["kind"], x["ref"], have, data))
                    return self.reply(200, {"state": "copied"})
                if int(step.split("/")[1]) == len(have):
                    have = me.parts[x["sha256"]] = have + data
                return self.reply(200, {"received": len(have)})

            def reply(self, code: int, body: dict) -> None:
                out = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            do_POST = do_PUT = answer  # noqa: N815

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def items(self) -> list[dict]:
        return [o["item"] for o in self.offers]


@pytest.fixture()
def shop(client, data_dir, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge import protocol as p
    from printos.bridge import worker
    from printos.bridge.ai import Models
    from printos.bridge.cameras import Cameras
    from printos.bridge.commands import CommandRunner
    from printos.bridge.films import Films
    from printos.bridge.library import LibraryCopy
    from printos.bridge.prints import PrintJobs
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.bridge.works import Works
    from printos.core.secrets import secrets_store
    monkeypatch.setattr(worker, "WAIT", 0.0)
    cloud, key = Cloud(), Ed25519PrivateKey.generate()
    cloud.key, cloud.device = key.public_key(), str(uuid.uuid4())
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": cloud.device})
    s = SimpleNamespace(cloud=cloud, store=store, client=client, dir=data_dir, online=True, ref=p.ref, p=p)

    def open_copy():
        s.library = LibraryCopy(store, lambda: s.online)
        s.runner = CommandRunner(store, PrintJobs(store), Cameras(store), Films(store, lambda: False), Works(store, lambda: False), s.library, Models(store))

    def run(name, expect="ok", **args):
        r = s.runner.run(p.Command(id=str(uuid.uuid4()), name=name, by="Ada", expires_in=15, args=args), time.monotonic())
        assert r.status == expect, r
        return r

    def start(*what):
        s.job = str(uuid.uuid4())
        return run("library.copy", job=s.job, what=list(what or ("model", "photo", "memory")))

    def finish(most=100):
        for n in range(most):
            if not s.library.step():
                return n
        raise AssertionError("goes on without end")

    def model(name="Support", content=STL, file="support.stl", thumbnail=False, **more):
        m = client.post("/api/models", files={"file": (file, content)}, data={"name": name}).json()
        if more:
            m = client.patch(f"/api/models/{m['id']}", json=more).json()
        if thumbnail:
            assert client.put(f"/api/models/{m['id']}/thumbnail", content=PNG).status_code == 200
        return m
    open_copy()
    s.open_copy, s.run, s.start, s.finish, s.model = open_copy, run, start, finish, model
    yield s
    store.close()
    cloud.server.shutdown()
    cloud.server.server_close()


def photo_of(shop, print_id, size=(3000, 1500), caption="Dessous", exif=True):
    from PIL import Image
    im, out = Image.new("RGB", size, (200, 30, 30)), io.BytesIO()
    im.paste((20, 20, 220), (0, 0, size[0] // 4, size[1]))                   # its left side is blue
    e = Image.Exif()
    if exif:
        e[0x0112] = 6                                                        # held upright: to be turned a quarter clockwise
        e[0x010F] = "A phone"
        e.get_ifd(0x8825)[1] = "N"                                           # where it was taken
    im.save(out, "JPEG", exif=e, comment=b"192.168.1.80")
    r = shop.client.post(f"/api/prints/{print_id}/photos", files={"file": ("IMG_1.jpg", out.getvalue())}, data={"caption": caption})
    assert r.status_code < 300, r.text
    return r.json()


def test_everything_once(shop):
    c = shop.client
    shop.store.allow("library", True)
    m = shop.model(thumbnail=True, category="Outils", tags=["atelier"], description="Tient la bobine")
    other = shop.model("Autre", b"solid x\nendsolid\n")
    pr = c.post("/api/prints", json={"name": "Essai", "status": "success", "model_id": m["id"]}).json()
    ph = photo_of(shop, pr["id"])
    note = c.post("/api/memory", json={"content": "La buse de 0,6 est sur la Neptune", "category": "atelier", "pinned": True}).json()
    before = {t: c.get(f"/api/{t}").json() for t in ("models", "prints", "memory")}
    assert shop.start().total == 4 and shop.library.status() == {"running": True, "progress": 0.0}
    shop.finish()
    a, b, x, n = shop.cloud.items
    assert [o["number"] for o in shop.cloud.offers] == [1, 2, 3, 4]
    assert (a["kind"], a["ref"], a["name"], a["category"], a["tags"], a["description"], a["file_name"], a["format"], a["size"], a["sha256"], a["prints"]) == (
        "model", shop.ref(m), "Support", "Outils", ["atelier"], "Tient la bobine", "support.stl", "stl", len(STL), hashlib.sha256(STL).hexdigest(), [shop.ref(pr)])
    assert b["ref"] == shop.ref(other) and b["prints"] == []
    assert (x["kind"], x["ref"], x["print"], x["caption"]) == ("photo", shop.ref(ph), shop.ref(pr), "Dessous")
    assert (n["kind"], n["ref"], n["content"], n["category"], n["pinned"], n["source"]) == ("memory", shop.ref(note), "La buse de 0,6 est sur la Neptune", "atelier", True, "user")
    (_, _, content, thumb), (_, _, _, none), (_, _, picture, _) = shop.cloud.kept
    assert (content, thumb, none) == (STL, PNG, b"")
    # upright, smaller, and nothing of what came with it
    from PIL import Image
    im = Image.open(io.BytesIO(picture))
    assert im.size == (1280, 2560) and not im.getexif() and "comment" not in im.info and b"192.168" not in picture and b"phone" not in picture
    assert im.getpixel((600, 100))[2] > 180 and im.getpixel((600, 2400))[0] > 160            # the blue side is on top
    assert shop.cloud.ended == [{}] and shop.library.status() == {"running": False, "progress": None} and shop.store.copy() is None
    assert {t: c.get(f"/api/{t}").json() for t in before} == before                          # nothing changes here
    assert not list((shop.dir / "files").glob(".upload-*"))
    # asked again: told what there is, sent nothing
    shop.cloud.asked.clear()
    shop.start("model")
    shop.finish()
    assert shop.cloud.asked == ["offer", "offer", "end"]


def test_only_when_it_was_allowed_here(shop):
    shop.model()
    assert "Non autorisé" in shop.run("library.copy", "refused", job=str(uuid.uuid4()), what=["model"]).message and not shop.library.step()
    shop.store.allow("library", True)
    shop.start()
    shop.store.allow("library", False)                                                       # withdrawn before it is over
    shop.finish()
    assert shop.cloud.asked == ["end"] and "arrêtée dans l'atelier" in shop.cloud.ended[0]["error"] and shop.store.copy() is None


def test_what_stays_here_and_why(shop, monkeypatch):
    shop.store.allow("library", True)
    gone, large, pr = shop.model("Parti", b"solid a"), shop.model("Grand", b"solid " + b"x" * 500), shop.client.post("/api/prints", json={"name": "Essai", "status": "success"}).json()
    bad, lost, deleted = photo_of(shop, pr["id"]), photo_of(shop, pr["id"], exif=False), shop.model("Supprimé", b"solid d")
    from printos.modules import registry
    (shop.dir / "files" / registry.models.get(gone["id"])["file_path"]).unlink()
    (shop.dir / "photos" / registry.photos.get(bad["id"])["path"]).write_bytes(b"\xff\xd8 not a picture")
    (shop.dir / "photos" / registry.photos.get(lost["id"])["path"]).unlink()
    monkeypatch.setattr(shop.p, "MAX_COPIED", 100)
    shop.start()
    shop.client.delete(f"/api/models/{deleted['id']}")
    shop.finish()
    assert shop.cloud.items == [{"kind": "left", "of": "model", "why": "missing"}, {"kind": "left", "of": "model", "why": "large"},
                                {"kind": "left", "of": "photo", "why": "unreadable"}, {"kind": "left", "of": "photo", "why": "missing"}]
    assert [o["number"] for o in shop.cloud.offers] == [1, 2, 4, 5] and large and shop.cloud.ended == [{}]


def test_taken_up_where_it_stopped(shop, monkeypatch):
    monkeypatch.setattr(shop.p, "FILM_PART", 1000)
    shop.store.allow("library", True)
    big = b"solid " + b"x" * 4000
    shop.model("Un"), shop.model("Grand", big), shop.model("Trois", b"solid c")
    shop.start("model")
    assert shop.library.step()
    shop.cloud.say = {"parts/2000": "cut"}
    assert not shop.library.step()
    shop.cloud.say, shop.online = {}, False
    assert not shop.library.step() and shop.library.status() == {"running": True, "progress": 0.333}
    shop.cloud.asked.clear()
    shop.open_copy()                                                                         # PRINT OS was closed and opened again
    shop.online = True
    shop.finish()
    assert shop.cloud.asked == ["offer", "parts/2000", "parts/3000", "parts/4000", "keep", "offer", "parts/0", "keep", "end"]
    assert [k[2] for k in shop.cloud.kept] == [STL, big, b"solid c"]


def test_waits_longer_and_longer(shop, monkeypatch):
    from printos.bridge import worker
    monkeypatch.setattr(worker, "WAIT", 30.0)
    shop.store.allow("library", True)
    shop.model()
    shop.start("model")
    shop.cloud.say = {"offer": 503}
    now = time.monotonic()
    waits = []
    for _ in range(7):
        assert not shop.library.step() and not shop.library.step()                           # not asked again before the time
        waits.append(round(shop.library._not_before - time.monotonic()))
        shop.library._not_before = 0.0
    assert waits == [30, 60, 120, 240, 480, 600, 600] and len(shop.cloud.asked) == 7 and time.monotonic() - now < 5
    shop.cloud.say = {}
    shop.finish()
    assert len(shop.cloud.kept) == 1 and shop.library._waited == 0


@pytest.mark.parametrize("say", [{"offer": 402}, {"offer": 409}, {"keep": 402}, {"keep": 409}, {"parts/0": 409}])
def test_not_waited_for_any_more(shop, say):
    shop.store.allow("library", True)
    shop.model(), shop.model("Deux", b"solid 2")
    shop.start("model")
    shop.cloud.say = say
    shop.finish()
    assert shop.store.copy() is None and shop.cloud.kept == [] and "end" not in shop.cloud.asked


def test_refused_three_times_it_stays_here(shop):
    shop.store.allow("library", True)
    shop.model(), shop.model("Deux", b"solid 2")
    shop.start("model")
    times = iter([422, 422, 422])
    shop.cloud.say = {"keep": lambda: next(times, None)}
    shop.finish()
    assert [x.get("why") or x["name"] for x in shop.cloud.items] == ["Support"] * 3 + ["damaged", "Deux"] and len(shop.cloud.kept) == 1
    # and what refuses everything does not make it go round in circles
    shop.cloud.known.clear()
    shop.cloud.say = {"offer": 422}
    shop.start("model")
    shop.finish()
    assert shop.store.copy() is None


def test_stopped_from_the_cloud_and_replaced(shop):
    shop.store.allow("library", True)
    shop.model()
    shop.start("model")
    shop.run("library.stop", job=str(uuid.uuid4()))                                          # another one: not this one
    assert shop.store.copy()
    shop.run("library.stop", job=shop.job)
    assert shop.store.copy() is None and not shop.library.step() and shop.cloud.asked == []
    shop.start("model", "memory")
    first = shop.job
    shop.start("memory")
    assert shop.store.copy()["job"] == shop.job != first and shop.store.copy()["total"] == 0
    shop.finish()
    assert shop.cloud.ended == [{}]
    # nothing of it goes to another workspace
    shop.start("model")
    shop.store.associate({"cloud": shop.cloud.url, "device_id": str(uuid.uuid4())})
    assert shop.store.copy() is None


def test_its_own_thread(shop):
    shop.store.allow("library", True)
    shop.model()
    shop.library.start()
    try:
        shop.start("model")
        end = time.monotonic() + 5
        while not shop.cloud.ended and time.monotonic() < end:
            time.sleep(0.02)
        assert shop.cloud.ended == [{}] and len(shop.cloud.kept) == 1
    finally:
        shop.library.stop()
    assert not shop.library._thread.is_alive()
