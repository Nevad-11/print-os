"""Camera failure watch: local checks on synthetic images, AI verdict parsing, alerts, API."""
import io
import threading
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from .conftest import drain


def jpeg(part_h: int = 0, noise_seed: int = 0, black: bool = False, shift: int = 0) -> bytes:
    """A plate seen from the front; the part (resin: under the plate) is `part_h` px tall."""
    im = Image.new("RGB", (320, 240), (5, 5, 5) if black else (150, 150, 160))
    if not black:
        d = ImageDraw.Draw(im)
        d.rectangle([60 + shift, 40, 260 + shift, 60], fill=(90, 90, 90))           # plate
        if part_h:
            d.rectangle([140, 60, 180, 60 + part_h], fill=(200, 120, 40))   # part
        rng = np.random.default_rng(noise_seed)
        arr = np.asarray(im, dtype=np.int16) + rng.integers(-3, 4, (240, 320, 3))
        im = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture()
def cam(client, monkeypatch):
    """A printer whose camera stream is fed by the test (no real camera, no thread)."""
    from printos.camera import watch as wmod
    from printos.camera.hub import hub
    monkeypatch.setattr(wmod, "FROZEN_WAIT_S", 0.3)
    p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin"}).json()
    cs = client.get(f"/api/printers/{p['id']}/camera").json()["settings"]
    cs["watch"] = {"enabled": True, "local": True, "ai": False, "every_n_layers": 10, "start_layer": 10,
                   "still_checks": 3, "delay_s": 0, "interval_s": 60}
    assert client.put(f"/api/printers/{p['id']}/camera", json=cs).status_code == 200
    stream = hub.get(p["id"])
    monkeypatch.setattr(stream, "acquire", lambda: None)
    monkeypatch.setattr(stream, "release", lambda: None)
    pr = client.post("/api/prints", json={"name": "Figurine", "status": "printing", "printer_id": p["id"]}).json()

    feeders: list[threading.Event] = []

    class _Feeder(threading.Thread):
        def join(self, timeout: float | None = None) -> None:
            self.stop.set()
            super().join(timeout)

    def feed(*frames: bytes, gap: float = 0.05):
        """Publish frames from a thread so that check() sees a second image (noise measurement).
        Like a real camera, the last frame keeps coming until join(): check() may start after the
        first frames were published (slow machine) and must still get a newer one."""
        stop = threading.Event()

        def run():
            for f in frames:
                if stop.wait(gap):
                    return
                stream._publish(f, rotated=True)
            while not stop.wait(gap):
                stream._publish(frames[-1], rotated=True)
        t = _Feeder(target=run, daemon=True)
        t.stop = stop
        feeders.append(stop)
        t.start()
        return t
    yield p, pr, stream, feed
    for stop in feeders:
        stop.set()
    wmod.watch.shutdown()
    hub.stop_all()


def _check(p, stream, feed, frame, seed, layer, ai=False):
    from printos.camera.settings import load
    from printos.camera.watch import watch, _Session
    from printos.modules import registry
    stream._publish(frame, rotated=True)
    t = feed(frame, gap=0.1)
    s = watch._sessions.setdefault(p["id"], _Session(registry.printers.get(p["id"]), watch._current_print(p["id"])))
    cfg = load(registry.printers.get(p["id"])).watch.model_copy(update={"ai": ai})
    res = watch.check(p["id"], s, cfg, {"layer_current": layer, "layer_total": 400, "progress": layer / 400},
                      force_ai=ai)
    t.join()
    return res


def test_metrics_growing_vs_still_vs_black():
    from printos.camera.watch import is_black, is_still, local_metrics
    a, a2 = jpeg(20, 1), jpeg(20, 2)
    grown = jpeg(60, 3)
    m = local_metrics(grown, jpeg(60, 4), a)
    assert not is_still(m) and m["change"] > m["noise"]
    m = local_metrics(jpeg(20, 5), jpeg(20, 6), a2)
    assert is_still(m)
    assert is_black(local_metrics(jpeg(black=True), None, None))
    assert not is_black(local_metrics(a, None, None))


def test_part_stops_growing_raises_one_alert(client, cam):
    p, pr, stream, feed = cam
    # the part grows for a while: no alert
    for i, h in enumerate([10, 30, 50, 70]):
        r = _check(p, stream, feed, jpeg(h, i), i * 10, 10 + i * 10)
        assert r[0]["verdict"] == "ok"
    # then nothing changes any more (part fell off: plate image frozen in the same state)
    verdicts = [_check(p, stream, feed, jpeg(70, 100 + i), 100 + i * 10, 60 + i * 10)[0]["verdict"] for i in range(5)]
    assert verdicts[:2] == ["ok", "ok"] and verdicts[2:] == ["suspect"] * 3
    drain()
    notes = [n for n in client.get("/api/notifications?limit=50").json()["items"] if n["source"] == "watch"]
    assert len(notes) == 1 and "décollée" in notes[0]["body"] and "pas en pause" in notes[0]["body"]
    photos = client.get(f"/api/prints/{pr['id']}").json()["photos"]
    assert len(photos) == 1 and photos[0]["caption"].startswith("Surveillance")
    info = client.get(f"/api/printers/{p['id']}/watch").json()
    alerted = [c for c in info["checks"] if c["alerted"]]
    assert len(alerted) == 1 and client.get(f"/api/watch/checks/{alerted[0]['id']}/image").status_code == 200
    # false alarm: dismissed, counter reset
    assert client.post(f"/api/watch/checks/{alerted[0]['id']}/dismiss").json()["dismissed"] == 1
    assert info["active"]["still_count"] >= 3
    assert client.get(f"/api/printers/{p['id']}/watch").json()["active"]["still_count"] == 0


def test_black_and_frozen(client, cam):
    p, pr, stream, feed = cam
    r = _check(p, stream, feed, jpeg(black=True), 1, 10)
    assert r[0]["verdict"] == "suspect" and "noire" in r[0]["reason"]
    from printos.camera.settings import load
    from printos.camera.watch import watch
    from printos.modules import registry
    stream._publish(jpeg(30, 9), rotated=True)
    s = watch._sessions[p["id"]]
    r = watch.check(p["id"], s, load(registry.printers.get(p["id"])).watch, {"layer_current": 20})  # no 2nd frame
    assert r[0]["verdict"] == "suspect" and "figé" in r[0]["reason"]
    drain()
    titles = [n["body"] for n in client.get("/api/notifications?limit=50").json()["items"] if n["source"] == "watch"]
    assert len(titles) == 2


def test_ai_verdicts(client, cam, monkeypatch):
    from printos.assistant import providers
    from printos.camera.watch import parse_ai
    assert parse_ai('```json\n{"verdict": "failed", "confidence": 0.92, "reason": "plateau vide"}\n```') == \
        {"verdict": "failed", "confidence": 0.92, "reason": "plateau vide"}
    assert parse_ai("je ne sais pas")["verdict"] == "unclear"
    assert parse_ai('{"verdict": "boom", "confidence": "x"}') == {"verdict": "unclear", "confidence": None, "reason": ""}
    p, pr, stream, feed = cam
    answers = iter(['{"verdict":"ok","confidence":0.9,"reason":"pièce visible"}',
                    '{"verdict":"failed","confidence":0.5,"reason":"incertain"}',
                    '{"verdict":"failed","confidence":0.95,"reason":"plateau vide, pièce dans la cuve"}'])
    seen = []
    monkeypatch.setattr(providers, "get_provider", lambda *a: object())
    monkeypatch.setattr(providers, "ask_images", lambda prov, prompt, images: (seen.append((prompt, len(images))), next(answers))[1])
    r1 = _check(p, stream, feed, jpeg(20, 1), 1, 10, ai=True)
    r2 = _check(p, stream, feed, jpeg(40, 2), 2, 20, ai=True)
    r3 = _check(p, stream, feed, jpeg(40, 3), 3, 30, ai=True)
    assert [r[-1]["verdict"] for r in (r1, r2, r3)] == ["ok", "failed", "failed"]
    assert "résine" in seen[0][0] and "couche 10 / 400" in seen[0][0] and seen[0][1] == 1 and seen[1][1] == 2
    drain()
    notes = [n for n in client.get("/api/notifications?limit=50").json()["items"] if n["source"] == "watch"]
    assert len(notes) == 1 and notes[0]["level"] == "error" and "cuve" in notes[0]["body"]   # 0.5 < min confidence


def test_scheduling_and_test_endpoint(client, cam, monkeypatch):
    from printos.camera.watch import watch
    p, pr, stream, feed = cam
    calls = []
    monkeypatch.setattr(watch, "_run_check", lambda pid, s, cfg, st: calls.append(st["layer_current"]))
    for layer in range(1, 45):
        watch.on_status(p["id"], {"state": "printing", "layer_current": layer, "layer_total": 400})
    deadline = time.time() + 2
    while len(calls) < 4 and time.time() < deadline:
        time.sleep(0.05)
    assert calls == [10, 20, 30, 40]                    # from start_layer, every 10 layers
    watch.on_status(p["id"], {"state": "finished"})
    assert watch.active(p["id"]) is None
    stream._publish(jpeg(30, 1), rotated=True)
    feed(jpeg(30, 2), gap=0.2)
    r = client.post(f"/api/printers/{p['id']}/watch/test").json()
    assert r[0]["method"] == "local" and r[0]["verdict"] == "ok"
