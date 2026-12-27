"""The failure watch shared with the cloud, on the Bridge's side: only if allowed here, only the picture of an alert, and
nothing about which camera it is. Both real programs together: tests/cloud/test_bridge_process.py."""
import base64
import io
import json
import time
import uuid
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.fake_webcam import CORNERS, SECRET, FakeWebcam

WATCH = {"enabled": True, "local": True, "ai": False, "every_n_layers": 20, "interval_s": 300, "delay_s": 0, "start_layer": 10, "still_checks": 4,
         "ai_min_confidence": 0.7}
FILMS = {"auto": True, "mode": "layer", "interval_s": 10, "every_n_layers": 2, "delay_s": 1, "fps": 24, "keep_frames": False}


@pytest.fixture()
def shop(client, data_dir, monkeypatch):
    from printos.bridge import protocol as p
    from printos.bridge.link import BridgeLink
    from printos.bridge.store import BridgeStore
    from printos.camera.hub import hub
    from printos.camera.watch import watch
    from printos.core.events import bus
    from printos.modules import registry
    webcam = FakeWebcam()
    store = BridgeStore()
    store.associate({"cloud": "http://127.0.0.1:9", "device_id": str(uuid.uuid4())})
    store.allow("failure_watch", True)
    link = BridgeLink(store)                       # not started: the test reads what it would send
    bus.open_stream(link)
    printer = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm", "connection": {"type": "none"}}).json()
    client.put(f"/api/printers/{printer['id']}/camera", json={"source": "url", "url": webcam.url, "rotate": 90, "watch": WATCH}).raise_for_status()
    s = SimpleNamespace(client=client, store=store, link=link, webcam=webcam, printer=printer, watch=watch, ref=p.ref)

    def command(name, expect="ok", **args):
        r = link.runner.run(p.Command(id=str(uuid.uuid4()), name=name, by="Ada", expires_in=40, args=args), time.monotonic())
        assert r.status == expect, r
        return r.message

    def check(verdict="ok", kind=None, reason="L'image évolue.", image=None, method="local", **more):
        """A check of the engine, without waiting for a print."""
        from printos.camera.watch import _Session
        session = watch._sessions.setdefault(printer["id"], _Session(registry.printers.get(printer["id"]), more.pop("print_id", None)))
        return watch._record(printer["id"], session, {"layer_current": 30}, method, verdict, None, reason, {"still": 2}, image, kind)

    def journal(ack=True):
        events = store.waiting()
        if ack and events:
            store.acknowledged(events[-1]["seq"])
        assert all(p.Events.model_validate({"items": events}) for _ in events[:1])
        return [e["data"] for e in events if e["type"] == "watch"]
    s.command, s.check, s.journal = command, check, journal
    yield s
    bus.close_stream(link)
    watch.shutdown()
    hub.stop_all()
    webcam.close()


def test_from_the_camera_to_the_journal(shop):
    shop.command("watch.test", printer=shop.ref(shop.printer))
    said, = shop.journal()
    assert (said["printer"], said["method"], said["verdict"], said["dismissed"]) == (shop.ref(shop.printer), "local", "ok", False)
    assert "picture" not in said and "kind" not in said                    # nothing to see: the picture stays here
    # with an alert, its picture: upright, small, and nothing the camera wrote beside it
    row = shop.check("suspect", "black", "Image noire", image=shop.webcam.images[0])
    said, = shop.journal()
    data = base64.b64decode(said["picture"])
    im = Image.open(io.BytesIO(data))
    assert (said["kind"], said["reason"], said["still"], said["layer"]) == ("black", "Image noire", 2, 30) and max(im.size) == 640
    assert SECRET.encode() not in data and "127.0.0.1" not in json.dumps(said)
    # one alert of a kind for each print
    shop.check("suspect", "black", "Image noire", image=shop.webcam.images[0])
    assert ["kind" in x for x in shop.journal()] == [False]
    # a false alarm, said from the cloud, then what is not one
    shop.command("watch.dismiss", check=said["id"])
    assert shop.client.get(f"/api/printers/{shop.printer['id']}/watch").json()["checks"][1]["dismissed"] == 1
    again, = shop.journal()
    assert (again["id"], again["dismissed"]) == (said["id"], True) and "picture" not in again
    for wrong in (f"{row['id']}-1", "999-1700000000000", shop.ref({"id": row["id"] + 1, "created_at": row["ts"]})):
        shop.command("watch.dismiss", "error", check=wrong)
    log = {(e["actor"], e["action"]) for e in shop.client.get("/api/audit").json() if e["action"].startswith("bridge.watch")}
    assert log == {("cloud:Ada", "bridge.watch.test"), ("cloud:Ada", "bridge.watch.dismiss")}


def test_the_picture_is_upright(shop):
    """What the watch keeps, and shows to an AI provider, is what a person would look at."""
    from printos.camera.hub import Frame, upright_jpeg
    from printos.camera.settings import CameraSettings
    raw = shop.webcam.images[0]
    turned = Image.open(io.BytesIO(upright_jpeg(Frame(raw, 0, 1, False), CameraSettings(rotate=90))))
    assert turned.size == (900, 1600) and all(abs(a - b) < 40 for a, b in zip(turned.getpixel((800, 100)), CORNERS[0]))
    for f, s in ((Frame(raw, 0, 1, True), CameraSettings(rotate=90)), (Frame(raw, 0, 1, False), CameraSettings()), (Frame(b"cut", 0, 1, False), CameraSettings(rotate=90))):
        assert upright_jpeg(f, s) is f.data
    shop.command("watch.test", printer=shop.ref(shop.printer))
    kept = shop.client.get(f"/api/printers/{shop.printer['id']}/watch").json()["checks"][0]
    im = Image.open(io.BytesIO(shop.client.get(f"/api/watch/checks/{kept['id']}/image").content))
    assert im.size[0] < im.size[1]


def test_the_workshop_decides(shop):
    from printos.bridge.store import DEFAULT_POLICY
    assert DEFAULT_POLICY["failure_watch"] is False
    shop.check("suspect", "black", "Image noire")
    shop.store.allow("failure_watch", False)
    assert shop.journal() == []                                            # what was waiting does not leave either
    shop.check()
    assert shop.journal() == [] and shop.link._describe()[0]["camera"] == {"timelapse": None, "watch": None}
    ref = shop.ref(shop.printer)
    for name, args in (("watch.setup", {"printer": ref, "settings": WATCH}), ("watch.test", {"printer": ref}), ("watch.dismiss", {"check": "1-1"}),
                       ("timelapse.setup", {"printer": ref, "settings": FILMS})):
        assert "Non autorisé" in shop.command(name, "refused", **args)
    shop.store.forget()
    shop.check()
    assert shop.journal() == []


def test_settings(shop):
    path, ref = f"/api/printers/{shop.printer['id']}/camera", shop.ref(shop.printer)
    before = shop.client.get(path).json()["settings"]
    assert shop.link._describe()[0]["camera"] == {"timelapse": None, "watch": WATCH}
    assert shop.link._printers_changed() and not shop.link._printers_changed()
    shop.command("watch.setup", printer=ref, settings=WATCH | {"start_layer": 50})
    assert shop.link._printers_changed()                                   # told to the cloud without waiting for anything else
    shop.store.allow("timelapses", True)
    shop.command("timelapse.setup", printer=ref, settings=FILMS)
    after = shop.client.get(path).json()["settings"]
    assert after == before | {"watch": WATCH | {"start_layer": 50}, "timelapse": FILMS}            # the camera itself is as it was
    assert shop.link._describe()[0]["camera"] == {"timelapse": FILMS, "watch": WATCH | {"start_layer": 50}}
    assert shop.webcam.url not in json.dumps(shop.link._describe())
    # an AI provider costs money and sees the workshop: switched on here only, switched off from anywhere
    assert "s'active dans l'atelier" in shop.command("watch.setup", "refused", printer=ref, settings=WATCH | {"ai": True})
    assert shop.client.get(path).json()["settings"] == after
    shop.client.put(path, json=after | {"watch": WATCH | {"ai": True}}).raise_for_status()
    shop.command("watch.setup", printer=ref, settings=WATCH | {"ai": True, "still_checks": 9})
    shop.command("watch.setup", printer=ref, settings=WATCH)
    assert shop.client.get(path).json()["settings"]["watch"] == WATCH
    # another machine that got the same number, and what is not a setting
    shop.command("watch.setup", "error", printer=f"{shop.printer['id']}-1", settings=WATCH)
    shop.command("watch.setup", "error", printer=ref, settings=WATCH | {"url": "http://192.168.1.1"})


def test_no_address_in_what_is_said(shop):
    shop.check("error", reason=f"ffmpeg: {shop.webcam.url}: Connection refused")
    shop.check("error", reason="https://api.example.com: 401 key sk-123", method="ai")
    a, b = shop.journal()
    assert (a["reason"], b["reason"]) == ("La caméra ne répond pas : vérifiez-la dans l'atelier.", "Le fournisseur d'IA n'a pas répondu : voir ce contrôle dans l'atelier.")
    shop.webcam.status = 500
    assert shop.command("watch.test", "error", printer=shop.ref(shop.printer)) == "La caméra ne répond pas : vérifiez-la dans l'atelier."


def test_while_the_cloud_is_away(shop, monkeypatch):
    from printos.bridge import store
    from printos.modules import registry
    monkeypatch.setattr(store, "MAX_CHECKS", 3)
    pr = shop.client.post("/api/prints", json={"name": "Support", "printer_id": shop.printer["id"], "status": "printing"}).json()
    registry.prints.update(pr["id"], {"external_task_id": "t1"})
    assert shop.link.collect_prints() == 1
    big = shop.webcam.images[0]
    alerted = shop.check("suspect", "black", "Image noire", image=big, print_id=pr["id"])
    for _ in range(6):
        shop.check()
    shop.check("suspect", "still", "Rien ne change", image=big)
    # dismissed before it could be told: told once, already dismissed
    shop.watch.dismiss(alerted["id"])
    # the print ends: it is told once more, still before its alerts
    registry.prints.update(pr["id"], {"status": "failed", "ended_at": time.time()})
    assert shop.link.collect_prints() == 1
    events = shop.store.waiting()
    order = [(e["type"], e["data"].get("kind")) for e in events]
    assert order == [("watch", None)] * 3 + [("print", None), ("watch", "still"), ("watch", "black")]
    assert [e["data"]["dismissed"] for e in events if e["data"].get("kind")] == [False, True] and all(e["data"].get("picture") for e in events if e["data"].get("kind"))
    # what does not fit in one message waits for the next
    monkeypatch.setattr(store, "MAX_BATCH", len(events[-1]["data"]["picture"]) + 500)
    sizes, after = [], 0
    while part := shop.store.waiting(after):
        sizes.append(len(part))
        after = part[-1]["seq"]
    assert sizes == [4, 1, 1]


def test_a_picture_that_cannot_leave(shop):
    shop.check("suspect", "frozen", "Flux figé", image=b"not a picture")
    said, = shop.journal()
    assert said["kind"] == "frozen" and "picture" not in said
