"""Cameras of a workshop seen from its workspace, on the service's side (the Bridge is played by the test)."""
import base64
import re
import threading
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.websockets import WebSocketDisconnect

from printos.bridge import protocol as p

from .test_accounts import invite
from .test_link import R, eventually
from .test_prints import opened

ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": False, "cameras": True}


def jpeg(n: int) -> bytes:
    return b"\xff\xd8" + f"picture {n:04d} of the workshop".encode() + b"\xff\xd9"


def pictures(body: bytes) -> list[int]:
    return [int(x) for x in re.findall(rb"\r\n\r\n\xff\xd8picture (\d{4}) of the workshop\xff\xd9\r\n", body)]


class Room:
    """A workshop with one camera, its Bridge and the people of the workspace. The Bridge answers by itself."""

    def __init__(self, w, server, app) -> None:
        self.w, self.server, self.app, self.ada = w, server, app, w.who
        self.links: list[SimpleNamespace] = []
        self.join, self.reply = True, lambda n: jpeg(n)
        self.sent = 0
        w.answer = self._answer
        self.people(w.who)

    def people(self, who):
        who.http.portal = self.server.portal            # the service's own event loop, as in production
        return who

    def _answer(self, cmd):
        if cmd["name"] == "camera.watch" and self.join:
            threading.Thread(target=self._show, args=(cmd["args"]["stream"],), daemon=True).start()
        return {"status": "ok"}

    @contextmanager
    def link(self, stream, bridge=None, key=None, device=None, audience="http://testserver"):
        b = bridge or self.w.b
        s = (key or b.key).sign(p.signed_camera(audience, device or b.id, stream))
        with self.server.websocket_connect(p.CAMERA_PATH.format(stream=stream), headers={
                "X-Bridge": device or b.id, "X-Bridge-Signature": base64.b64encode(s).decode()}) as ws:
            yield ws

    def _show(self, stream) -> None:
        it = SimpleNamespace(stream=stream, asked=[], code=None)
        self.links.append(it)
        try:
            with self.link(stream) as ws:
                while True:
                    m = ws.receive()
                    if m["type"] == "websocket.close":
                        it.code = m["code"]
                        return
                    assert m["text"] == '{"type":"picture"}'
                    it.asked.append(time.monotonic())
                    self.sent += 1
                    r = self.reply(self.sent)
                    if isinstance(r, bytes):
                        ws.send_bytes(r)
                    elif r is not None:
                        ws.send_text(r)
        except WebSocketDisconnect as e:
            it.code = e.code

    @property
    def path(self) -> str:
        return f"/printers/{self.w.printer}/camera"

    def watch(self, who=None):
        """Whole answer, once the stream has ended."""
        return (who or self.ada).call("GET", self.path + "/stream")

    def watching(self, who=None):
        out = SimpleNamespace(r=None)
        out.t = threading.Thread(target=lambda: setattr(out, "r", self.watch(who)), daemon=True)
        out.t.start()
        return out

    def asked(self) -> list[dict]:
        return [c for c in self.w.commands if c["name"] == "camera.watch"]


@pytest.fixture()
def room(person, server, app, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "WATCH_FOR", 1.6)
    monkeypatch.setattr(cameras, "LINGER", 0.5)
    monkeypatch.setattr(cameras, "CHECK_EVERY", 0.3)
    with opened(person("ada"), server, policy=ALLOWED, has_camera=True) as w:
        yield Room(w, server, app)


def nothing_kept(room, *texts: bytes) -> None:
    """No picture in the database nor on the disk."""
    import psycopg

    from .conftest import url_for
    name = room.app.state.service.settings.database_url.rsplit("/", 1)[1].split("?")[0]
    with psycopg.connect(url_for(name)) as c:
        for schema, table in c.execute("SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('cloud','workshop')").fetchall():
            for (row,) in c.execute(f"SELECT t::text FROM {schema}.{table} t").fetchall():
                assert not [x for x in texts if x.decode("latin-1") in row or x.hex() in row], (table, row)
    folder = room.app.state.service.settings.data_dir
    assert not [f for f in folder.rglob("*") if f.is_file() and any(x in f.read_bytes() for x in texts)]


def test_watching(room):
    ada, first = room.ada, room.watching()
    eventually(lambda: ada.get(room.path)["stream"]["last_frame_at"])
    second = room.watch()                                          # someone else looks at the same camera
    first.t.join(10)
    assert first.r.status_code == second.status_code == 200
    assert first.r.headers["content-type"].startswith("multipart/x-mixed-replace") and "no-store" in first.r.headers["cache-control"]
    a, b = pictures(first.r.content), pictures(second.content)
    assert len(a) >= 3 and a == sorted(set(a)) and set(a) & set(b)
    # one camera, one link; the Bridge is told which printer and nothing else, and who asks
    assert len(room.links) == 1 and len(room.asked()) == 1
    cmd = room.asked()[0]
    assert cmd["args"] == {"printer": R(1), "stream": room.links[0].stream} and cmd["by"] == "Ada"
    gaps = [y - x for x, y in zip(room.links[0].asked, room.links[0].asked[1:])]
    assert min(gaps) > 0.4
    # the last person left: the camera is closed shortly after, and nothing is asked of it meanwhile
    n = room.sent
    eventually(lambda: room.links[0].code == 1000, 3)
    assert room.sent == n and room.app.state.service.cameras._relays[room.w.printer].picture is None
    info = ada.get(room.path)
    assert info["stream"]["running"] is False and info["stream"]["viewers"] == 0 and info["stream"]["error"] is None
    assert info["settings"]["url"] is None and info["timelapse"] is None
    nothing_kept(room, b"of the workshop")
    # asked again: a new link, under another name
    assert pictures(room.watch().content) and len({x.stream for x in room.links}) == 2


def test_who_may_see(room, person, app, plan, monkeypatch):
    ada = room.ada
    plan(ada.org, "pro")
    vic, olga, eve = room.people(invite(app, ada, "vic", "viewer")), room.people(invite(app, ada, "olga", "operator")), room.people(person("eve"))
    for who, code in ((vic, 403), (eve, 404)):
        for method, path in (("GET", ""), ("GET", "/stream"), ("GET", "/snapshot"), ("POST", "/snapshot/save")):
            assert who.call(method, room.path + path, ada.ws).status_code == code, (who.name, path)
    for path in ("", "/stream", "/snapshot"):
        assert eve.call("GET", room.path + path).status_code == 404                   # the same printer, asked through their own workspace
    assert not room.asked()
    # what they may see of the printer says that there is a camera, not what it shows
    assert vic.get("/printers", ada.ws)[0]["live"]["has_camera"] is True
    assert pictures(olga.call("GET", room.path + "/stream", ada.ws).content)
    assert room.asked()[0]["by"] == "Olga"
    # every door of the camera asks for that right, even the one that writes in a print
    from printos_cloud import access
    monkeypatch.setitem(access.ROLES, "operator", access.ROLES["operator"] - {access.CAMERAS})
    olga.post("/prints", {"name": "Dé", "status": "printing", "printer_id": room.w.printer}, ada.ws)
    assert olga.call("POST", room.path + "/snapshot/save", ada.ws).status_code == 403


def test_the_workshop_decides(room, person, server):
    ada = room.ada
    assert ada.get("/printers")[0]["live"]["camera_locked"] is False
    room.w.state(has_camera=False)
    eventually(lambda: not ada.get("/printers")[0]["live"]["has_camera"])
    r = room.watch()
    assert r.status_code == 409 and "pas de caméra" in r.json()["detail"]
    # a Bridge that does not share them (the default), then one that is away
    bob = room.people(person("bob"))
    with opened(bob, server, policy={"discovery": True, "machine_control": False}, has_camera=True) as w:
        pid = w.printer
        assert bob.get("/printers")[0]["live"]["camera_locked"] is True
        for path in ("stream", "snapshot"):
            r = bob.call("GET", f"/printers/{pid}/camera/{path}")
            assert r.status_code in (409, 503) and "à autoriser dans l'atelier" in r.json()["detail"], r.text
        assert "à autoriser dans l'atelier" in bob.get(f"/printers/{pid}/camera")["stream"]["error"]
        assert not [c for c in w.commands if c["name"] == "camera.watch"]
    eventually(lambda: bob.call("GET", f"/printers/{pid}/camera/stream").json()["detail"] == "Bridge hors ligne")


def test_only_the_bridge_that_was_asked(room, person, server):
    room.join = False
    looking = room.watching()
    stream = eventually(room.asked)[0]["args"]["stream"]
    bob = person("bob")
    with opened(bob, server, policy=ALLOWED, has_camera=True) as other:
        for wrong in ({"bridge": other.b}, {"key": Ed25519PrivateKey.generate()}, {"audience": "https://other.example"}, {"device": str(uuid.uuid4())},
                      {"device": "x"}, {"device": other.b.id}):
            with pytest.raises(WebSocketDisconnect):
                with room.link(stream, **wrong):
                    pass
        with pytest.raises(WebSocketDisconnect):
            with room.link(str(uuid.uuid4())):                      # nobody asked for that one
                pass
    with room.link(stream) as ws:
        assert ws.receive_json() == {"type": "picture"}
        with pytest.raises(WebSocketDisconnect):                    # once
            with room.link(stream):
                pass
        ws.send_bytes(jpeg(1))
        while ws.receive()["type"] == "websocket.send":
            ws.send_bytes(jpeg(2))
    looking.t.join(10)
    assert pictures(looking.r.content)[0] == 1
    # even two at the very same moment
    service = room.app.state.service.cameras
    old = service._relays[room.w.printer]
    old.over.clear()
    service._expected["twice"] = old
    assert [service.join("twice", room.w.b.id) is old for _ in range(2)] == [True, False]
    old.over.set()
    # refused from the moment it is revoked
    room.app.state.service.cameras._expected[stream] = room.app.state.service.cameras._relays[room.w.printer]
    room.ada.call("DELETE", f"/cloud/bridges/{room.w.b.id}")
    with pytest.raises(WebSocketDisconnect):
        with room.link(stream):
            pass


@pytest.mark.parametrize("what", [b"<html>not a picture</html>", b"\xff\xd8" + b"x" * p.MAX_PICTURE + b"\xff\xd9", '{"type":"no_picture","url":"http://x"}', "hello"])
def test_what_is_not_a_picture(room, what):
    room.reply = lambda n: jpeg(n) if n == 1 else what
    r = room.watch()
    assert pictures(r.content) == [1] and len(r.content) < 500      # nothing of it reaches the person
    eventually(lambda: room.links[0].code == p.CLOSE_BAD)
    assert room.ada.get(room.path)["stream"]["error"] == "La liaison avec la caméra a été coupée."


def test_why_there_is_nothing(room, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "FIRST", 1.2)
    note = '{"type":"no_picture","message":"Caméra disponible à partir de la couche 3","over":%s}'
    room.reply = lambda n: note % "false"
    looking = room.watching()
    eventually(lambda: "couche 3" in (room.ada.get(room.path)["stream"]["error"] or ""))        # said while waiting
    looking.t.join(10)
    assert looking.r.status_code == 409 and "couche 3" in looking.r.json()["detail"]
    room.reply = lambda n: note % "true"                            # the camera has given up: no need to wait
    eventually(lambda: room.links[0].code)
    t = time.monotonic()
    r = room.ada.call("GET", room.path + "/snapshot")
    assert r.status_code == 503 and "couche 3" in r.json()["detail"] and time.monotonic() - t < 1
    # the Bridge refuses, or says yes and never comes
    room.w.answer = lambda cmd: {"status": "refused", "message": "Non autorisé sur ce Bridge"}
    r = room.watch()
    assert (r.status_code, r.json()["detail"]) == (409, "Non autorisé sur ce Bridge")
    monkeypatch.setattr(cameras, "ANSWER", 0.3)
    room.w.answer = lambda cmd: {"status": "ok"}
    r = room.watch()
    assert (r.status_code, r.json()["detail"]) == (409, "Le Bridge n'a pas envoyé d'image.")


def test_it_stops_with_the_right_to_see(room, app, plan, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "WATCH_FOR", 30.0)
    plan(room.ada.org, "pro")
    olga, ivan = (room.people(invite(app, room.ada, x, "operator")) for x in ("olga", "ivan"))
    looking = {who.name: room.watching(who) for who in (room.ada, olga, ivan)}
    eventually(lambda: room.ada.get(room.path)["stream"]["viewers"] == 3)
    ids = {m["email"]: m["id"] for m in room.ada.get("/cloud/members")["members"]}
    r = room.ada.call("PATCH", f"/cloud/members/{ids[olga.email]}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    looking["olga"].t.join(5)
    ivan.http.post("/api/auth/logout")
    looking["ivan"].t.join(5)
    assert looking["olga"].r is not None and looking["ivan"].r is not None and looking["ada"].t.is_alive()
    n = room.sent
    eventually(lambda: room.sent > n + 1)                           # goes on for the others
    # revoked: at once, for everyone
    room.ada.call("DELETE", f"/cloud/bridges/{room.w.b.id}")
    looking["ada"].t.join(5)
    assert not looking["ada"].t.is_alive() and pictures(looking["ada"].r.content)
    eventually(lambda: room.links[0].code)


def test_the_owner_withdraws_the_cameras(room, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "WATCH_FOR", 30.0)
    looking = room.watching()
    eventually(lambda: room.sent)
    with room.w.b.connect(policy=ALLOWED | {"cameras": False}) as ws:       # the Bridge greets again after a change
        assert ws.first["type"] == "welcome"
        looking.t.join(5)
        assert not looking.t.is_alive() and room.watch().status_code == 409


def test_the_computer_of_the_workshop_leaves(person, server, app, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "WATCH_FOR", 30.0)
    with opened(person("ada"), server, policy=ALLOWED, has_camera=True) as w:
        room = Room(w, server, app)
        looking = room.watching()
        eventually(lambda: room.sent)
    looking.t.join(5)
    assert not looking.t.is_alive() and pictures(looking.r.content)
    assert room.ada.get(room.path)["stream"]["error"] == "Bridge hors ligne"


def test_someone_who_no_longer_takes_the_pictures(room, monkeypatch):
    """A connection that hangs must not keep the camera of the workshop on."""
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "STALLED", 0.8)
    service = room.app.state.service.cameras
    pid = room.w.printer
    e = room.app.state.service.hub._entries[room.ada.ws][pid]

    async def stuck():
        async def allowed():
            return True
        g = service.watch(room.ada.ws, pid, e, None, allowed)
        await anext(g)
        return g                                                    # never asked for the next one
    kept = room.server.portal.call(stuck)
    eventually(lambda: room.links[0].code == 1000, 4)
    room.server.portal.call(kept.aclose)


def test_too_many(room, monkeypatch):
    from printos_cloud import cameras
    monkeypatch.setattr(cameras, "WATCHERS", 2)
    a, b = room.watching(), room.watching()
    eventually(lambda: room.ada.get(room.path)["stream"]["viewers"] == 2)
    r = room.watch()
    assert r.status_code == 409 and "Trop de personnes" in r.json()["detail"]
    for x in (a, b):
        x.t.join(10)
    assert room.watch().status_code == 200                          # places given back
    codes = [room.ada.call("GET", f"/printers/{room.w.printer + 1000}/camera/stream").status_code for _ in range(70)]
    assert codes[0] == 404 and codes[-1] == 429


def test_a_photo_only_on_purpose(room, person):
    from tests.fake_webcam import image
    photo = image(3, (320, 180))
    room.reply = lambda n: photo
    ada = room.ada
    r = ada.call("GET", room.path + "/snapshot")
    assert r.status_code == 200 and r.content == photo and r.headers["content-type"] == "image/jpeg" and "no-store" in r.headers["cache-control"]
    nothing_kept(room, photo[200:400])
    assert ada.call("POST", room.path + "/snapshot/save").status_code == 409             # nothing is being printed
    print_ = ada.post("/prints", {"name": "Dé", "status": "printing", "printer_id": room.w.printer})
    saved = ada.post(room.path + "/snapshot/save")
    assert ada.call("GET", f"/photos/{saved['id']}").content == photo
    assert [x["id"] for x in ada.get(f"/prints/{print_['id']}")["photos"]] == [saved["id"]]
    # into a print of someone else: not found
    bob = room.people(person("bob"))
    theirs = bob.post("/prints", {"name": "À Bob", "status": "success"})
    assert ada.call("POST", room.path + f"/snapshot/save?print_id={theirs['id']}").status_code == 404
