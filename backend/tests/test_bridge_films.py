"""Timelapses shared with the cloud, on the Bridge's side: only if allowed here, only from then on, and only the finished
film. The cloud is played by the test; both real programs together: tests/cloud/test_bridge_process.py."""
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

from tests.fake_webcam import CORNERS, FakeWebcam
from tests.test_bridge_cameras import eventually


class Cloud:
    """Receives the films of one Bridge as the real one does. `say`: a step -> an answer that is not the usual one."""

    def __init__(self) -> None:
        self.key, self.device = None, ""
        self.parts, self.posters, self.whole = {}, {}, {}
        self.asked: list[tuple[str, str]] = []
        self.say = {}
        me = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                film, step = re.fullmatch(r"/api/bridge/films/(\d+-\d+)/(offer|poster|parts/\d+|end)", self.path).groups()
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                sha256 = hashlib.sha256(data).hexdigest() if data else ""
                assert self.headers["X-Bridge"] == me.device and self.headers["X-Content-SHA256"] == sha256
                me.key.verify(base64.b64decode(self.headers["X-Bridge-Signature"]),
                              "\n".join(("printos-bridge-film-v1", me.url, me.device, film, step, sha256)).encode())
                me.asked.append((film, step))
                me.parts.setdefault(film, b"")
                for pattern, say in me.say.items():
                    if re.fullmatch(pattern, step) and (code := say() if callable(say) else say):
                        if code == "cut":
                            return self.close_connection
                        return self.reply(code, {"detail": "no"})
                if step == "poster":
                    me.posters[film] = data
                elif step == "end":
                    me.whole[film] = me.parts.pop(film)
                    return self.reply(200, {"kept": True})
                elif step.startswith("parts/") and int(step[6:]) == len(me.parts[film]):
                    me.parts[film] += data
                self.reply(200, {"received": len(me.parts[film]), "poster": film in me.posters})

            def reply(self, code: int, body: dict) -> None:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())
            do_POST = do_PUT = answer

            def log_message(self, *a) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def steps(self) -> list[str]:
        out, self.asked = [s for _, s in self.asked], []
        return out


@pytest.fixture()
def shop(client, data_dir, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge import protocol as p
    from printos.bridge.ai import Models
    from printos.bridge.cameras import Cameras
    from printos.bridge.commands import CommandRunner
    from printos.bridge.films import Films
    from printos.bridge.library import LibraryCopy
    from printos.bridge.prints import PrintJobs
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.bridge.works import Works
    from printos.camera.hub import hub
    from printos.camera.timelapse import timelapses
    from printos.core.secrets import secrets_store
    monkeypatch.setattr(p, "FILM_PART", 1000)
    cloud, key = Cloud(), Ed25519PrivateKey.generate()
    cloud.key, cloud.device = key.public_key(), str(uuid.uuid4())
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": cloud.device})
    store.allow("timelapses", True)
    films = Films(store, lambda: True)
    s = SimpleNamespace(cloud=cloud, store=store, client=client, films=films, manager=timelapses)
    runner = CommandRunner(store, PrintJobs(store), Cameras(store), films, Works(store, lambda: False), LibraryCopy(store, lambda: False), Models(store))
    s.printer = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm", "connection": {"type": "none"}}).json()
    s.ref = p.ref

    def command(name, expect="ok", **args):
        r = runner.run(p.Command(id=str(uuid.uuid4()), name=name, by="Ada", expires_in=15, args=args), time.monotonic())
        assert r.status == expect, r
        return r.film if expect == "ok" else r.message

    def film(status="done", content=b"\0\0\0\x20ftypisom" + b"film" * 1200, **more):
        """A timelapse of the workshop, without waiting for a camera."""
        from printos.camera.timelapse import tl_dir
        from printos.modules import registry
        row = registry.timelapses.create({"printer_id": s.printer["id"], "name": "Support — 27/12/2026", "status": "encoding" if status == "done" else status, "mode": "interval", "interval_s": 10,
                                          "every_n_layers": 1, "fps": 30, "frames": 90, "started_at": time.time(), "duration_s": 3.0} | more)
        if status == "done":
            from PIL import Image
            tl_dir(row["id"]).mkdir(parents=True)
            (tl_dir(row["id"]) / "timelapse.mp4").write_bytes(content)
            Image.new("RGB", (1600, 900), (30, 160, 30)).save(tl_dir(row["id"]) / "poster.jpg", comment=b"at 192.168.1.80")
            row = registry.timelapses.update(row["id"], {"status": "done", "video_path": f"{row['id']}/timelapse.mp4", "poster_path": f"{row['id']}/poster.jpg", "size": len(content)})
        return SimpleNamespace(id=row["id"], ref=p.ref(row), content=content)

    def journal(ack=True):
        """What goes to the cloud, which then expects it."""
        films.collect()
        events = store.waiting()
        if ack and events:
            store.acknowledged(events[-1]["seq"])
        assert all(p.FilmRecord.model_validate(e["data"]) for e in events)
        return [e["data"] for e in events]
    s.command, s.film, s.journal = command, film, journal
    yield s
    timelapses.shutdown()
    hub.stop_all()
    cloud.server.shutdown()


def test_from_the_camera_to_the_cloud(shop):
    from PIL import Image
    webcam = FakeWebcam()
    try:
        shop.client.put(f"/api/printers/{shop.printer['id']}/camera", json={"source": "url", "url": webcam.url, "rotate": 90}).raise_for_status()
        pr = shop.client.post("/api/prints", json={"name": "Support", "printer_id": shop.printer["id"], "status": "printing"}).json()
        said = shop.command("timelapse.start", printer=shop.ref(shop.printer), interval_s=1, fps=10)
        assert (said.status, said.printer, said.print, said.mode, said.interval_s, said.fps) == ("recording", shop.ref(shop.printer), shop.ref(pr), "interval", 1, 10)
        assert shop.command("timelapse.start", "error", printer=shop.ref(shop.printer)).startswith("Un timelapse est déjà en cours")
        eventually(lambda: shop.manager.active(shop.printer["id"])["frames"] >= 3, what="pictures")
        assert [x["status"] for x in shop.journal()] == ["recording"] and shop.journal() == []
        shop.command("timelapse.stop", film=said.id)
    finally:
        eventually(lambda: shop.client.get("/api/timelapses").json()[0]["status"] not in ("recording", "encoding"), 30, "encoded")
        webcam.close()
    row = shop.client.get("/api/timelapses").json()[0]
    assert row["status"] == "done", row
    video = shop.client.get(f"/api/timelapses/{row['id']}/video").content
    done = shop.journal()[-1]
    assert (done["id"], done["status"], done["size"], done["sha256"]) == (said.id, "done", len(video), hashlib.sha256(video).hexdigest())
    assert "127.0.0.1" not in json.dumps(done) and "/" not in done["name"].split("—")[0]
    assert shop.films.bring_one() and shop.cloud.whole == {said.id: video}
    # its cover: upright as the film, small, and without what the camera wrote beside it
    cover = Image.open(io.BytesIO(shop.cloud.posters[said.id]))
    assert cover.size == (540, 960) and all(abs(a - b) < 40 for a, b in zip(cover.convert("RGB").getpixel((500, 40)), CORNERS[0]))
    assert b"CAM-0042" not in shop.cloud.posters[said.id]
    poster = Image.open(io.BytesIO(shop.client.get(f"/api/timelapses/{row['id']}/poster").content))
    assert poster.size[0] < poster.size[1]
    # once, and the one of the workshop stays
    assert not shop.films.bring_one() and shop.journal() == [] and shop.client.get(f"/api/timelapses/{row['id']}/video").status_code == 200
    log = [(e["actor"], e["action"]) for e in shop.client.get("/api/audit").json() if e["action"].startswith("bridge.timelapse")]
    assert sorted(set(log)) == [("cloud:Ada", "bridge.timelapse.start"), ("cloud:Ada", "bridge.timelapse.stop")]


def test_the_workshop_decides(shop):
    from printos.bridge.store import DEFAULT_POLICY
    assert DEFAULT_POLICY["timelapses"] is False
    shop.store.allow("timelapses", False)
    before = shop.film()
    assert shop.command("timelapse.start", "refused", printer=shop.ref(shop.printer)).startswith("Non autorisé")
    assert shop.command("timelapse.stop", "refused", film=before.ref).startswith("Non autorisé")
    assert shop.journal() == [] and not shop.films.bring_one()
    shop.store.allow("timelapses", True)
    # what was filmed before stays here, and the cloud cannot even name it
    assert shop.journal() == [] and shop.command("timelapse.stop", "error", film=before.ref) == "Timelapse introuvable dans l'atelier"
    after = shop.film()
    assert [x["id"] for x in shop.journal()] == [after.ref]
    shop.store.allow("timelapses", True)                              # said again: nothing changes
    assert shop.films.bring_one() and list(shop.cloud.whole) == [after.ref]


def test_a_clock_that_moves_by_steps(shop, monkeypatch):
    """As on Windows: what was filmed at the very moment of the permission, or of the association, stays here."""
    clock = [time.time() + 1]                        # moves only when one waits for it
    monkeypatch.setattr("printos.bridge.store.time", SimpleNamespace(time=lambda: clock[0], sleep=lambda s: clock.append(clock.pop() + 0.016)))
    shop.store.allow("timelapses", False)
    shop.film(created_at=clock[0])
    shop.store.allow("timelapses", True)
    assert shop.journal() == []
    shop.film(created_at=clock[0])
    shop.store.associate({"cloud": shop.cloud.url, "device_id": shop.cloud.device})
    assert shop.journal() == []
    after = shop.film(created_at=clock[0])
    assert [x["id"] for x in shop.journal()] == [after.ref]


def test_another_association(shop):
    old, going = shop.film(), shop.film("recording")
    assert len(shop.journal(ack=False)) == 2
    shop.store.associate({"cloud": shop.cloud.url, "device_id": shop.cloud.device})
    assert shop.journal() == [] and not shop.films.bring_one()
    new = shop.film()
    assert [x["id"] for x in shop.journal()] == [new.ref] and old.ref != new.ref != going.ref


def test_withdrawn_during_the_transfer(shop):
    f, waiting, going = shop.film(), shop.film(), shop.film("recording")
    assert len(shop.journal()) == 3

    def withdraw():
        if len(shop.cloud.parts[f.ref]) >= 2000:
            shop.store.allow("timelapses", False)
    shop.cloud.say = {r"parts/\d+": withdraw}
    assert shop.films.bring_one()
    assert not shop.cloud.whole and len(shop.cloud.parts[f.ref]) == 3000          # not one piece more
    left = shop.journal()
    # only that nothing more will come
    assert {x["id"] for x in left} == {f.ref, waiting.ref, going.ref} and all(x.keys() == {"id", "printer", "status", "error"} and x["status"] == "left" for x in left)
    assert not shop.films.bring_one() and shop.journal() == []
    shop.store.allow("timelapses", True)
    assert shop.journal() == [] and not shop.films.bring_one()


def test_taken_up_where_it_stopped(shop, monkeypatch):
    from printos.bridge import films
    f = shop.film()
    assert not shop.films.bring_one() and shop.cloud.asked == []                  # unknown there until the journal has gone
    shop.journal(ack=False)
    assert not shop.films.bring_one()
    shop.journal()
    shop.cloud.say = {r"parts/3000": "cut"}
    assert shop.films.bring_one()
    assert shop.cloud.steps() == ["offer", "poster", "parts/0", "parts/1000", "parts/2000", "parts/3000"]
    assert not shop.films.bring_one() and shop.cloud.asked == []                  # a moment later, not at once
    monkeypatch.setattr(films, "WAIT", 0.0)
    shop.films._later.clear()
    shop.cloud.say = {r"parts/4000": lambda: shop.cloud.parts.update({f.ref: f.content[:2500]})}      # the cloud lost a part
    assert shop.films.bring_one()
    assert shop.cloud.steps() == ["offer", "parts/3000", "parts/4000", "parts/2500", "parts/3500", "parts/4500", "end"]
    assert shop.cloud.whole == {f.ref: f.content} and shop.films.status() == {"waiting": 0, "sending": None, "progress": None, "full": False}


def test_no_answer_makes_it_wait_longer(shop, monkeypatch):
    shop.film()
    shop.journal()
    waits, now = [], [1000.0]
    monkeypatch.setattr("printos.bridge.films.time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))
    shop.cloud.say = {"offer": 503}
    for _ in range(9):
        assert shop.films.bring_one()
        at = now[0]
        while not shop.films.store.films_to_bring() or min(x for x, _ in shop.films._later.values()) > now[0]:
            now[0] += 1
        waits.append(now[0] - at)
    assert waits == [5, 10, 20, 40, 80, 160, 320, 600, 600]


def test_no_room_in_the_workspace(shop, monkeypatch):
    big, small = shop.film(content=b"\0\0\0\x20ftyp" + b"x" * 5000), shop.film()
    shop.journal()
    offers = []
    shop.cloud.say = {"offer": lambda: offers.append(1) or (402 if shop.cloud.asked[-1][0] == big.ref else None)}
    assert shop.films.bring_one() and shop.films.bring_one() and not shop.films.bring_one()
    assert list(shop.cloud.whole) == [small.ref]                                  # the other one does not wait behind it
    assert shop.films.status() == {"waiting": 1, "sending": None, "progress": None, "full": True} and len(offers) == 2
    not_before, _ = shop.films._later[big.ref]
    assert 800 < not_before - time.monotonic() <= 900
    shop.cloud.say = {}
    shop.films._later.clear()
    assert shop.films.bring_one() and shop.cloud.whole[big.ref] == big.content and not shop.films.status()["full"]


def test_not_wanted_any_more(shop):
    """Deleted in the workspace: not proposed again. Deleted in the workshop: the workspace is told."""
    a, b, c = shop.film(), shop.film(), shop.film("recording")
    shop.journal()
    shop.cloud.say = {"offer": 409}
    assert shop.films.bring_one() and shop.cloud.steps() == ["offer"]
    shop.cloud.say = {}
    assert shop.client.delete(f"/api/timelapses/{b.id}").status_code == 200
    assert shop.films.bring_one() and not shop.films.bring_one() and shop.cloud.steps() == []
    from printos.modules import registry
    registry.timelapses.delete(c.id)
    assert [(x["id"], x["status"], x["error"]) for x in shop.journal()] == [(r, "left", "Supprimé dans l'atelier avant d'être envoyé.") for r in (b.ref, c.ref)]
    assert shop.journal() == [] and shop.client.get(f"/api/timelapses/{a.id}/video").status_code == 200


def test_damaged_on_the_way(shop, monkeypatch):
    monkeypatch.setattr("printos.bridge.films.WAIT", 0.0)
    f = shop.film()
    shop.journal()
    shop.cloud.say = {"end": lambda: shop.cloud.parts.update({f.ref: b""}) or 422}
    n = 0
    while shop.films.bring_one():
        n += 1
        assert n < 10
    assert n == 3 and [(x["status"], x["error"]) for x in shop.journal()] == [("left", "Le film n'a pas pu être envoyé : il reste dans l'atelier.")]


def test_what_is_said_of_a_failure(shop, monkeypatch):
    """What FFmpeg or the system say names folders of the computer, and with them the person who uses it."""
    from printos.bridge import protocol as p
    shop.film("failed", error=r"FFmpeg : C:\Users\ada\AppData\Local\PrintOS\timelapses\4\frames: No space left")
    shop.film("failed", error="Moins de 2 images capturées (caméra indisponible ?)")
    monkeypatch.setattr(p, "MAX_FILM", 4000)
    shop.film()
    gone = shop.film()
    from printos.camera.timelapse import tl_dir
    (tl_dir(gone.id) / "timelapse.mp4").unlink()
    said = shop.journal()
    assert [(x["status"], x["error"]) for x in said] == [
        ("failed", "L'encodage a échoué : voir ce timelapse dans l'atelier."), ("failed", "Moins de 2 images capturées (caméra indisponible ?)"),
        ("done", "Film trop volumineux pour être envoyé (0 Mo au maximum) : il reste dans l'atelier."), ("done", "Le film n'est plus dans l'atelier.")]
    assert not any("sha256" in x or "size" in x for x in said) and not shop.films.bring_one()


def test_pictures_are_counted_now_and_then(shop, monkeypatch):
    from printos.modules import registry
    now = [1000.0]
    monkeypatch.setattr("printos.bridge.films.time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))
    f = shop.film("recording", frames=0)
    told = []
    for n in range(1, 61):                                                          # one picture per second for a minute
        now[0] += 1
        registry.timelapses.update(f.id, {"frames": n})
        told += [x["frames"] for x in shop.journal()]
    assert told == [1, 31]
    registry.timelapses.update(f.id, {"frames": 61, "status": "encoding"})
    assert [(x["status"], x["frames"]) for x in shop.journal()] == [("encoding", 61)]      # a change is told at once


def test_inside_the_running_link(shop, monkeypatch):
    """The thread of the application: nothing to call, and it stops with it."""
    from printos.bridge.link import BridgeLink
    link = BridgeLink(shop.store, alone=False)
    link.state = "online"

    def told(f):
        return next((e["seq"] for e in shop.store.waiting() if e["data"]["id"] == f.ref and e["data"]["status"] == "done"), None)
    link.films.start()
    try:
        f = shop.film()
        link.put_nowait({"type": "timelapse", "timelapse": {"id": f.id}})
        seq = eventually(lambda: told(f), what="told")
        assert not shop.cloud.asked
        shop.store.acknowledged(seq)
        link.films.changed()
        eventually(lambda: shop.cloud.whole == {f.ref: f.content}, what="film")
        link.state = "offline"
        g = shop.film()
        link.films.changed()
        shop.store.acknowledged(eventually(lambda: told(g), what="told"))
        link.films.changed()
        time.sleep(0.3)
        assert g.ref not in shop.cloud.parts                                          # not while the link is down
    finally:
        link.films.stop()
    assert not link.films._thread.is_alive()
