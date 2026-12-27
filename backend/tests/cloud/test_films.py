"""Timelapses of a workshop kept in its workspace, on the service's side (the Bridge is played by the test)."""
import base64
import hashlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from printos.bridge import protocol as p

from .conftest import HEADERS, accepted_before_429
from .test_accounts import invite
from .test_link import LIVE, R, eventually, printer
from .test_prints import IDLE, Workshop, opened

ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": False, "cameras": False, "timelapses": True}
JPEG = b"\xff\xd8" + b"cover of the film" + b"\xff\xd9"


def mp4(size: int = 5000, seed: str = "a") -> bytes:
    return (b"\0\0\0\x20ftypisom" + seed.encode() * size)[:size]


@pytest.fixture()
def settings(settings, tmp_path):
    """One megabyte of files in the free plan."""
    from printos_cloud import entitlements
    plans = json.loads((entitlements.Path(entitlements.__file__).with_name("plans.json")).read_text(encoding="utf-8"))
    plans["free"]["limits"]["storage_mb"] = 1
    (tmp_path / "plans.json").write_text(json.dumps(plans), encoding="utf-8")
    return settings.model_copy(update={"plans_file": tmp_path / "plans.json"})


class Studio(Workshop):
    """A workshop whose Bridge records timelapses."""

    def tell(self, i: int, status: str, **data) -> str:
        self.event("film", **({"id": R(i), "printer": R(1), "name": "Support — 27/12/2026", "status": status, "started_at": 1000.0} | data))
        return R(i)

    def finished(self, i: int, content: bytes, **data) -> str:
        return self.tell(i, "done", **({"size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "frames": 90, "duration_s": 3.0, "ended_at": 1300.0} | data))

    def ask(self, film: str, step: str, data: bytes = b"", bridge=None, device=None, key=None, audience="http://testserver", signed=None, sha256=None):
        b = bridge or self.b
        sha256 = sha256 if sha256 is not None else hashlib.sha256(data).hexdigest() if data else ""
        s = (key or b.key).sign(p.signed_film(audience, device or b.id, signed or film, step, sha256))
        return b.http.request("POST" if step in ("offer", "end") else "PUT", p.FILM_PATH.format(film=film, step=step), content=data, headers=HEADERS | {
            "X-Bridge": device or b.id, "X-Bridge-Signature": base64.b64encode(s).decode(), "X-Content-SHA256": sha256})

    def bring(self, film: str, content: bytes, step=2000):
        """As the Bridge does; the last answer."""
        r = self.ask(film, "offer")
        while r.status_code == 200 and (have := r.json()["received"]) < len(content):
            r = self.ask(film, f"parts/{have}", content[have:have + step])
        return self.ask(film, "end") if r.status_code == 200 else r

    @property
    def films(self) -> list[dict]:
        return self.who.get("/timelapses")

    def film(self) -> dict:
        one, = self.films
        return one

    def video(self, t: dict, who=None, **kw):
        return (who or self.who).call("GET", f"/timelapses/{t['id']}/video", **kw)


@pytest.fixture()
def studio(person, server):
    with opened(person("ada"), server, policy=ALLOWED, has_camera=True) as w:
        w.__class__ = Studio
        yield w


def incoming(settings) -> list[str]:
    return sorted(f.name for f in (settings.data_dir / "incoming").iterdir()) if (settings.data_dir / "incoming").is_dir() else []


def test_from_the_browser_to_the_film(studio, settings):
    ada, content = studio.who, mp4()
    studio.print_event(7, "printing")
    studio.answer = lambda cmd: {"status": "ok", "film": {"id": R(1), "printer": R(1), "print": R(7), "name": "Support — 27/12/2026", "status": "recording",
                                                          "mode": "layer", "every_n_layers": 2, "fps": 24, "started_at": 1000.0}}
    t = ada.post(f"/printers/{studio.printer}/timelapses", {"mode": "layer", "every_n_layers": 2, "fps": 24})
    # what is asked of the workshop: its printer and how to film, never which camera nor where
    cmd = studio.commands[-1]
    assert (cmd["name"], cmd["by"]) == ("timelapse.start", "Ada")
    assert {k: v for k, v in cmd["args"].items() if v is not None} == {"printer": R(1), "mode": "layer", "every_n_layers": 2, "fps": 24}
    pr, = ada.get("/prints")["items"]
    assert (t["status"], t["printer_id"], t["print_id"], t["mode"], t["fps"]) == ("recording", studio.printer, pr["id"], "layer", 24)
    # the journal says the same: one film, not two
    studio.tell(1, "recording", print=R(7), frames=12)
    assert (studio.film()["id"], studio.film()["frames"], studio.film()["film"]) == (t["id"], 12, None)
    assert [x["id"] for x in ada.get(f"/timelapses?print_id={pr['id']}")] == [t["id"]] and ada.get("/timelapses?print_id=999") == []
    studio.answer = lambda cmd: {"status": "ok"}
    ada.post(f"/timelapses/{t['id']}/stop")
    assert (studio.commands[-1]["name"], studio.commands[-1]["args"]) == ("timelapse.stop", {"film": R(1), "cancel": False})
    studio.tell(1, "encoding", print=R(7), frames=90)
    assert studio.film()["status"] == "encoding" and studio.video(t).status_code == 404
    studio.finished(1, content, print=R(7))
    assert (studio.film()["status"], studio.film()["film"], studio.film()["size"]) == ("done", "awaited", 5000)
    assert studio.video(t).status_code == 404 and ada.get("/notifications")["items"] == []            # not announced before it can be seen
    assert studio.ask(R(1), "offer").json() == {"received": 0, "poster": False}
    assert studio.ask(R(1), "poster", JPEG).status_code == 200
    assert ada.call("GET", f"/timelapses/{t['id']}/poster").content == JPEG and studio.ask(R(1), "offer").json()["poster"] is True
    r = studio.bring(R(1), content)
    assert r.json() == {"kept": True} and incoming(settings) == []
    now = studio.film()
    assert (now["status"], now["film"], now["error"], now["print_id"]) == ("done", None, None, pr["id"])
    r = studio.video(t)
    assert r.content == content and r.headers["content-type"] == "video/mp4" and "private" in r.headers["cache-control"]
    r = studio.video(t, headers={"Range": "bytes=1000-1999"})
    assert (r.status_code, r.content) == (206, content[1000:2000])
    note, = ada.get("/notifications")["items"]
    assert "Timelapse prêt" in note["title"]
    assert ada.get("/cloud")["usage"]["storage_mb"] == pytest.approx((5000 + len(JPEG)) / 1e6, rel=0.1)
    # nothing more is accepted for it, and what the Bridge says again changes nothing
    for step in ("offer", "poster", "parts/0", "end"):
        assert studio.ask(R(1), step, JPEG if step[0] == "p" else b"").status_code == 409
    studio.tell(1, "left", error="supprimé là-bas")
    studio.finished(1, mp4(seed="b"))
    assert studio.film() == now and studio.video(t).content == content


def test_recorded_from_the_workshop(studio):
    """Started there, by a person or automatically: it appears here all the same."""
    studio.tell(1, "recording", mode="interval", interval_s=10, frames=1)
    a = studio.film()
    assert (a["status"], a["interval_s"], a["print_id"]) == ("recording", 10, None)
    studio.answer = lambda cmd: {"status": "error", "message": "Un timelapse est déjà en cours pour cette imprimante."}
    refused = studio.who.call("POST", f"/printers/{studio.printer}/timelapses", json={})
    assert refused.status_code == 409 and "déjà en cours" in refused.json()["detail"] and len(studio.films) == 1
    studio.tell(1, "failed", error="Moins de 2 images capturées", frames=1)
    assert (studio.film()["status"], studio.film()["film"], studio.film()["error"]) == ("failed", None, "Moins de 2 images capturées")
    # one that could not be sent
    studio.tell(2, "done", error="Film trop volumineux", frames=9000)
    b = studio.films[0]
    assert (b["status"], b["film"], b["error"]) == ("done", "kept", "Film trop volumineux") and studio.ask(R(2), "offer").status_code == 409
    # those that stay there: said, unless nothing was known of them
    for i, status in ((3, "recording"), (4, "encoding")):
        studio.tell(i, status)
        studio.tell(i, "left", error="Partage arrêté")
        assert (studio.films[0]["status"], studio.films[0]["film"], studio.films[0]["error"]) == ("cancelled", None, "Partage arrêté")
    studio.finished(5, mp4())
    studio.tell(5, "left", error="Partage arrêté")
    assert (studio.films[0]["status"], studio.films[0]["film"]) == ("done", "kept") and studio.ask(R(5), "offer").status_code == 409
    studio.tell(6, "left", error="Partage arrêté")
    studio.event("film", id=R(7), printer=R(9), name="autre machine", status="recording")            # not one of its printers
    assert len(studio.films) == 5


def test_refusals(studio, person, server, app):
    ada, pid = studio.who, studio.printer
    path = f"/printers/{pid}/timelapses"
    studio.answer = lambda cmd: {"status": "error", "message": "Aucune caméra sur cette imprimante."}
    r = ada.call("POST", path, json={})
    assert r.status_code == 409 and r.json()["detail"] == "Aucune caméra sur cette imprimante." and studio.films == []
    assert ada.call("POST", path, json={"interval_s": 0.01}).status_code == 422
    n = len(studio.commands)
    by_hand = ada.post("/printers", {"name": "Ender", "kind": "fdm"})
    r = ada.call("POST", f"/printers/{by_hand['id']}/timelapses", json={})
    assert r.status_code == 409 and "aucun Bridge" in r.json()["detail"] and ada.call("POST", "/printers/999/timelapses", json={}).status_code == 404
    studio.tell(1, "recording")
    t = studio.film()
    studio.ws.close()
    eventually(lambda: not ada.get("/cloud/bridges")[0]["online"])
    for call in ((path,), (f"/timelapses/{t['id']}/stop",)):
        r = ada.call("POST", *call, json={})
        assert r.status_code == 409, r.text
    assert "hors ligne" in r.json()["detail"] and studio.film()["status"] == "recording"          # it goes on without the Internet
    assert ada.call("DELETE", f"/timelapses/{t['id']}").status_code == 409                         # stopped first
    with studio.b.connect(policy=ALLOWED | {"timelapses": False, "cameras": True}) as ws:          # watching live does not allow it
        ws.send_json({"type": "printers", "items": [printer(**(IDLE | {"has_camera": True}))]})
        live = eventually(lambda: (x := ada.get(f"/printers/{pid}")["live"]) and x.get("timelapse_locked") is not None and x)
        assert live["timelapse_locked"] is True and live["camera_locked"] is False
        for call in ((path,), (f"/timelapses/{t['id']}/stop",)):
            r = ada.call("POST", *call, json={})
            assert r.status_code == 409 and "ne sont pas partagés par « Atelier »" in r.json()["detail"]
    assert len(studio.commands) == n


def test_who_may_do_what(studio, person, app, plan):
    ada, content = studio.who, mp4()
    studio.finished(1, content)
    studio.bring(R(1), content)
    studio.ask(R(1), "poster", JPEG)
    t = studio.film()
    plan(ada.org, "pro")
    people = {role: invite(app, ada, role, role) for role in ("operator", "viewer")}
    eve = person("eve")
    assert studio.video(t, people["operator"]).content == content
    for who in (people["viewer"], eve):
        code = 403 if who is not eve else 404
        for method, path in (("GET", "/timelapses"), ("GET", f"/timelapses/{t['id']}/video"), ("GET", f"/timelapses/{t['id']}/poster"),
                             ("DELETE", f"/timelapses/{t['id']}"), ("POST", f"/timelapses/{t['id']}/stop"), ("POST", f"/printers/{studio.printer}/timelapses")):
            assert who.call(method, path, ada.ws).status_code == code, (method, path)
    # in one's own workspace, the number of another's film leads nowhere
    assert eve.get("/timelapses") == [] and eve.call("GET", f"/timelapses/{t['id']}/video").status_code == 404
    assert eve.call("DELETE", f"/timelapses/{t['id']}").status_code == 404
    assert people["operator"].call("DELETE", f"/timelapses/{t['id']}").status_code == 200
    assert studio.films == [] and ada.get("/cloud")["usage"]["storage_mb"] == 0


def test_only_the_bridge_of_this_printer(studio, person, server, settings, plan):
    """Neither someone else, nor another Bridge, nor the same one for something it did not sign."""
    content = mp4()
    film = studio.finished(1, content)
    wrong = [{"key": Ed25519PrivateKey.generate()}, {"audience": "https://other.example"}, {"signed": R(2)}, {"device": str(uuid.uuid4())}, {"device": "x"}]
    for kw in wrong:
        for step, data in (("offer", b""), ("poster", JPEG), ("parts/0", content), ("end", b"")):
            assert studio.ask(film, step, data, **kw).status_code == 401, (kw, step)
    # signed for one content, sent with another
    assert studio.ask(film, "parts/0", content, sha256=hashlib.sha256(b"other").hexdigest()).status_code == 400
    assert studio.ask(film, "offer", b"", sha256="0" * 64).status_code == 400
    with opened(person("eve"), server, policy=ALLOWED, has_camera=True) as other:
        other.__class__ = Studio
        for step, data in (("offer", b""), ("poster", JPEG), ("parts/0", content), ("end", b"")):
            assert studio.ask(film, step, data, bridge=other.b).status_code == 409, step
        assert other.films == []
    plan(studio.who.org, "pro")                    # another Bridge of the same workspace, for a printer that is not its own
    with opened(studio.who, server, policy=ALLOWED, has_camera=True) as second:
        second.__class__ = Studio
        assert second.ask(film, "offer").status_code == 409
    assert incoming(settings) == [] and studio.film()["film"] == "awaited" and studio.film()["poster_path"] is None
    assert studio.bring(film, content).status_code == 200


def test_pieces(studio, settings):
    content = mp4(5000)
    film = studio.finished(1, content)
    assert studio.ask(film, "parts/0", content[:2000]).json() == {"received": 2000}
    assert studio.ask(film, "parts/0", content[:2000]).json() == {"received": 2000}                 # the answer was lost
    assert studio.ask(film, "parts/3000", content[3000:]).json() == {"received": 2000}              # one is missing
    assert studio.ask(film, "end").status_code == 400 and len(incoming(settings)) == 1
    assert studio.ask(film, "offer").json()["received"] == 2000
    assert studio.ask(film, "parts/2000", content[2000:] + b"more").json() == {"received": 2000}    # past what was announced
    assert studio.ask(film, "parts/2000", b"x" * (p.FILM_PART + 1)).status_code == 413
    assert studio.ask(film, "parts/-1", b"x").json() == {"received": 2000}
    # the same piece twice at the same time
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: studio.ask(film, "parts/2000", content[2000:4000]), range(6)))
    assert {r.status_code for r in got} <= {200, 503} and {r.json()["received"] for r in got if r.status_code == 200} == {4000}
    assert studio.bring(film, content).status_code == 200 and studio.video(studio.film()).content == content
    # not the film announced: thrown away, and expected again
    for damaged in (content[:-1] + b"?", b"<html><script>alert(1)</script>".ljust(5000)):
        film = studio.finished(2, content if damaged[0] == 0 else damaged)
        assert studio.bring(film, damaged).status_code == 422
        assert incoming(settings) == [] and studio.films[0]["film"] == "awaited" and studio.video(studio.films[0]).status_code == 404
    for picture in (b"<svg onload=alert(1)>", JPEG[:-2], b"\xff\xd8" + b"0" * p.MAX_PICTURE + b"\xff\xd9"):
        assert studio.ask(film, "poster", picture).status_code == 422
    assert studio.films[0]["poster_path"] is None


def test_a_request_that_goes_on_after_a_cut(studio, app, monkeypatch):
    """The Bridge asks again while its earlier request, cut on its side, is still being written: never both."""
    from printos_cloud.films import Films
    film, inside, go = studio.finished(1, mp4()), threading.Event(), threading.Event()
    expected = Films._expected

    def slow(self, d, ref):
        r = expected(self, d, ref)
        if not inside.is_set():
            inside.set()
            assert go.wait(10)
        return r
    monkeypatch.setattr(Films, "_expected", slow)
    first = threading.Thread(target=studio.ask, args=(film, "parts/0", mp4()[:2000]))
    first.start()
    assert inside.wait(5)
    try:
        for step, data in (("parts/0", mp4()[:2000]), ("offer", b""), ("poster", JPEG), ("end", b"")):
            r = studio.ask(film, step, data)
            assert r.status_code == 503 and "déjà en cours" in r.json()["detail"], step
    finally:
        go.set()
        first.join(10)
    assert studio.ask(film, "offer").json()["received"] == 2000 and studio.bring(film, mp4()).status_code == 200


def test_one_film_at_a_time(studio, settings):
    """A Bridge cannot fill the disk with beginnings of films."""
    a, b = studio.finished(1, mp4(5000)), studio.finished(2, mp4(5000, "b"))
    studio.ask(a, "parts/0", mp4()[:2000])
    assert studio.ask(b, "offer").json()["received"] == 0
    assert studio.ask(b, "parts/0", mp4(seed="b")[:1000]).status_code == 200 and len(incoming(settings)) == 1
    studio.tell(2, "left", error="Partage arrêté")
    assert studio.ask(b, "parts/1000", mp4(seed="b")[1000:]).status_code == 409 and incoming(settings) == []
    assert studio.bring(a, mp4()).status_code == 200


def test_no_room(studio, plan, settings):
    ada = studio.who
    small, big = mp4(600_000), mp4(700_000, "b")
    assert studio.bring(studio.finished(1, small), small, 600_000).status_code == 200
    film = studio.finished(2, big)
    r = studio.ask(film, "offer")
    assert r.status_code == 402 and "1 Mo de fichiers" in r.json()["detail"]
    t = studio.films[0]
    assert (t["status"], t["film"]) == ("done", "full") and incoming(settings) == []
    # room made here: the next attempt succeeds
    assert ada.call("DELETE", f"/timelapses/{studio.films[1]['id']}").status_code == 200
    assert studio.ask(film, "offer").status_code == 200 and studio.film()["film"] == "awaited"
    studio.ask(film, "parts/0", big)
    # taken by something else during the transfer
    r = ada.call("POST", "/models", files={"file": ("a.stl", b"x" * 500_000)}, data={"name": "a"})
    assert r.status_code == 201, r.text
    assert studio.ask(film, "end").status_code == 402 and studio.film()["film"] == "full" and studio.video(t).status_code == 404
    assert ada.get("/cloud")["usage"]["storage_mb"] < 0.6
    plan(ada.org, "pro")
    assert studio.ask(film, "offer").json()["received"] == len(big)                                   # nothing to send again
    assert studio.ask(film, "end").status_code == 200 and studio.video(t).content == big


def test_deleted_is_deleted(studio, settings):
    """Nothing comes back, and the workshop's own film is not touched: it is never even asked."""
    ada, content = studio.who, mp4()
    film = studio.finished(1, content)
    studio.ask(film, "parts/0", content[:1000])
    assert ada.call("DELETE", f"/timelapses/{studio.film()['id']}").status_code == 200
    n = len(studio.commands)
    assert studio.ask(film, "parts/1000", content[1000:]).status_code == 409 and incoming(settings) == []
    studio.finished(1, content)
    studio.tell(1, "recording")
    assert studio.films == [] and studio.ask(film, "offer").status_code == 409 and len(studio.commands) == n
    # with its printer: the space is given back
    kept = studio.finished(2, content)
    studio.bring(kept, content)
    assert ada.get("/cloud")["usage"]["storage_mb"] > 0
    studio.ws.send_json({"type": "printers", "items": []})
    eventually(lambda: ada.get("/printers")[0]["connection"] == {"type": "none"})
    assert ada.call("DELETE", f"/printers/{studio.printer}").status_code == 200
    assert studio.films == [] and ada.get("/cloud")["usage"]["storage_mb"] == 0


def test_the_bridge_goes_away(studio, settings):
    """What it was recording or bringing will not come: said, and what is already here stays."""
    ada, content = studio.who, mp4()
    studio.bring(studio.finished(1, content), content)
    studio.finished(2, content)
    studio.tell(3, "recording")
    studio.ask(R(2), "parts/0", content[:1000])
    assert ada.call("DELETE", f"/cloud/bridges/{studio.b.id}").status_code == 200
    three, two, one = studio.films
    assert (one["film"], two["film"], three["status"]) == (None, "kept", "cancelled")
    assert "resté dans l'atelier" in two["error"] and "resté dans l'atelier" in three["error"] and one["error"] is None
    assert studio.video(one).content == content
    for step, data in (("offer", b""), ("parts/1000", content[1000:]), ("end", b"")):
        assert studio.ask(R(2), step, data).status_code == 401
    assert ada.call("DELETE", f"/timelapses/{three['id']}").status_code == 200


def test_a_printer_leaves_the_bridge(studio):
    content = mp4()
    studio.finished(1, content)
    studio.ws.send_json({"type": "printers", "items": [printer(2, "Ender", **IDLE)]})
    eventually(lambda: studio.film()["film"] == "kept")
    assert studio.ask(R(1), "offer").status_code == 409


def test_deleted_while_it_arrives(studio, settings):
    """Whoever is first wins; the space counted is always that of the films there."""
    ada, content = studio.who, mp4(50_000)
    for i in range(1, 9):
        film = studio.finished(i, content)
        t = studio.films[0]
        studio.ask(film, "parts/0", content)
        gate, out = threading.Barrier(2), {}

        def go(name, fn):
            gate.wait()
            out[name] = fn().status_code
        two = [threading.Thread(target=go, args=x) for x in (("end", lambda: studio.ask(film, "end")), ("delete", lambda: ada.call("DELETE", f"/timelapses/{t['id']}")))]
        [x.start() for x in two]
        [x.join() for x in two]
        assert out["delete"] == 200 and out["end"] in (200, 409), out
        assert studio.films == [] and ada.get("/cloud")["usage"]["storage_mb"] == 0


def test_what_leaves_with_the_workspace(studio, app, settings):
    """In the export; then gone with the workspace, and what arrives late is refused."""
    import io
    import zipfile
    ada, content = studio.who, mp4()
    studio.bring(studio.finished(1, content), content)
    late = studio.finished(2, content)
    z = zipfile.ZipFile(io.BytesIO(ada.call("GET", "/cloud/export/files").content))
    assert [content] == [z.read(n) for n in z.namelist() if n.endswith("timelapse.mp4")]
    said = ada.call("GET", "/cloud/export").json()
    assert '"films_to_come"' in json.dumps(said) and '"timelapses"' in json.dumps(said)
    ada.post("/cloud/delete", {"name": "Atelier ada"})
    assert studio.ask(late, "offer").status_code in (401, 409)
    app.state.service.files.clean()
    assert not [f for f in (settings.data_dir / "workspaces").rglob("*.mp4")]


def test_limits_on_requests(studio):
    film = studio.finished(1, mp4())
    assert accepted_before_429(lambda: studio.ask(film, "offer", key=Ed25519PrivateKey.generate()), 600) >= 590


def test_nothing_is_received_without_a_signature(studio, app, monkeypatch):
    """The body of a request from a stranger is not even read."""
    from starlette.requests import Request
    read, body = [], Request.body

    async def spy(self):
        read.append(self.url.path)
        return await body(self)
    monkeypatch.setattr(Request, "body", spy)
    film = studio.finished(1, mp4())
    assert studio.ask(film, "parts/0", mp4(), key=Ed25519PrivateKey.generate()).status_code == 401 and read == []
    assert studio.ask(film, "parts/0", mp4()).status_code == 200 and len(read) == 1


def test_old_beginnings_are_removed(studio, app, settings):
    import os

    from printos_cloud.scheduler import Scheduler
    film = studio.finished(1, mp4())
    studio.ask(film, "parts/0", mp4()[:1000])
    part = settings.data_dir / "incoming" / incoming(settings)[0]
    slow = Scheduler(app.state.service).slow
    slow()
    assert part.is_file()
    os.utime(part, (time.time() - 90_000,) * 2)
    slow()
    assert not part.exists() and studio.bring(film, mp4()).status_code == 200
