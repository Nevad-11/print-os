"""How the workshop's cameras film and watch, set from the workspace, and the alerts of the failure watch, on the
service's side (the Bridge is played by the test)."""
import base64
import time

import pytest

from .conftest import kept
from .test_accounts import invite
from .test_link import R, eventually, printer
from .test_prints import IDLE, Workshop, opened

ALLOWED = {"discovery": True, "machine_control": False, "remote_prints": False, "cameras": False, "timelapses": True, "failure_watch": True}
FILMS = {"auto": True, "mode": "layer", "interval_s": 10, "every_n_layers": 2, "delay_s": 1, "fps": 24, "keep_frames": False}
WATCH = {"enabled": True, "local": True, "ai": False, "every_n_layers": 20, "interval_s": 300, "delay_s": 3, "start_layer": 10, "still_checks": 4,
         "ai_min_confidence": 0.7}


def jpeg(seed: str = "plate") -> bytes:
    return b"\xff\xd8" + seed.encode() * 20 + b"\xff\xd9"


class Watched(Workshop):
    def describe(self, use, **live) -> None:
        self.ws.send_json({"type": "printers", "items": [printer(**(IDLE | {"has_camera": True, "tells_layers": True} | live)) | {"camera": use}]})
        self.event("printer_log", printer=R(1), kind="printer.online", message="Connectée")          # and it is applied

    def check(self, i: int, verdict="ok", ago=0.0, **data) -> str:
        self.seq += 1
        self.ws.send_json({"type": "events", "items": [{"seq": self.seq, "ts": time.time() - ago, "type": "watch", "data": {
            "id": R(i), "printer": R(1), "method": "local", "verdict": verdict, "reason": "L'image évolue.", "layer": 10 * i} | data}]})
        with self._acks:
            assert self._acks.wait_for(lambda: self.acked >= self.seq, 10)
        return R(i)

    def alert(self, i: int, kind="black", picture=jpeg(), **data) -> str:
        return self.check(i, "suspect", kind=kind, reason="Image noire", **({"picture": base64.b64encode(picture).decode()} if picture else {}), **data)

    @property
    def seen(self) -> dict:
        return self.who.get(f"/printers/{self.printer}/watch")

    def notes(self) -> list[dict]:
        return [n for n in self.who.get("/notifications")["items"] if n["source"] == "watch"]


@pytest.fixture()
def shop(person, server):
    with opened(person("ada"), server, policy=ALLOWED, has_camera=True) as w:
        w.__class__ = Watched
        w.describe({"timelapse": FILMS, "watch": WATCH})
        yield w


def test_settings(shop):
    ada, path = shop.who, f"/printers/{shop.printer}/camera"
    known = ada.get(path)
    assert (known["settings"]["timelapse"], known["settings"]["watch"], known["layers"]) == (FILMS, WATCH, True)
    assert known["settings"]["url"] is None                       # which camera it is never comes here
    r = ada.call("PUT", path, json={"timelapse": FILMS | {"auto": False}, "watch": WATCH | {"start_layer": 50}})
    assert r.status_code == 200, r.text
    asked = [(c["name"], c["args"], c["by"]) for c in shop.commands]
    assert asked == [("timelapse.setup", {"printer": R(1), "settings": FILMS | {"auto": False}}, "Ada"), ("watch.setup", {"printer": R(1), "settings": WATCH | {"start_layer": 50}}, "Ada")]
    assert (r.json()["settings"]["timelapse"]["auto"], r.json()["settings"]["watch"]["start_layer"]) == (False, 50) and ada.get(path) == r.json()
    # one part alone, and what the workshop says wins
    ada.call("PUT", path, json={"watch": WATCH}).raise_for_status()
    assert (ada.get(path)["settings"]["timelapse"]["auto"], ada.get(path)["settings"]["watch"]["start_layer"]) == (False, 10)
    shop.describe({"watch": WATCH | {"enabled": False}})
    now = ada.get(path)["settings"]
    assert now["watch"]["enabled"] is False and now["timelapse"]["mode"] == "interval"            # not shared any more: as if unset
    # refused there: nothing changes here
    shop.answer = lambda cmd: {"status": "refused", "message": "L'avis de l'IA s'active dans l'atelier"}
    r = ada.call("PUT", path, json={"watch": WATCH | {"ai": True}})
    assert r.status_code == 409 and "IA" in r.json()["detail"] and ada.get(path)["settings"] == now


def test_never_which_camera(shop):
    path = f"/printers/{shop.printer}/camera"
    for body in ({"source": "url", "url": "http://192.168.1.1/"}, {"watch": WATCH | {"url": "http://x"}}, {"timelapse": FILMS | {"fps": 1000}}, {"rotate": 90}):
        assert shop.who.call("PUT", path, json=body).status_code == 422, body
    for route in ("/camera/ffmpeg", "/camera/devices"):
        assert shop.who.call("GET", route).status_code == 404 and shop.who.call("PUT", route, json={}).status_code in (404, 405)
    assert shop.commands == []


def test_an_alert(shop):
    ada = shop.who
    shop.print_event(7, "printing")
    shop.describe({"watch": WATCH}, state="printing")
    shop.check(1, print=R(7))
    shop.check(2, print=R(7), still=1)
    assert shop.seen["active"]["still_count"] == 1 and shop.notes() == []
    shop.alert(3, kind="still", print=R(7), still=4)
    alert, *others = shop.seen["checks"]
    pr, = ada.get("/prints")["items"]
    assert (alert["alerted"], alert["dismissed"], alert["verdict"], alert["print_id"], alert["layer"]) == (1, 0, "suspect", pr["id"], 30)
    assert [c["alerted"] for c in others] == [0, 0] and shop.seen["active"] == {"print_id": pr["id"], "last_check_at": alert["ts"], "still_count": 4}
    r = ada.call("GET", f"/watch/checks/{alert['id']}/image")
    assert r.content == jpeg() and r.headers["content-type"] == "image/jpeg" and "private" in r.headers["cache-control"]
    assert ada.call("GET", f"/watch/checks/{others[0]['id']}/image").status_code == 404
    note, = shop.notes()
    assert note["level"] == "warning" and "Image noire" in note["body"] and "pas en pause" in note["body"]
    # everyone reads the prints: what the camera saw is not there
    assert ada.get(f"/prints/{pr['id']}")["photos"] == []
    # said again: one alert, not two
    shop.alert(3, kind="still", print=R(7), still=4)
    assert len(shop.seen["checks"]) == 3 and len(shop.notes()) == 1
    # a false alarm, from here
    assert ada.post(f"/watch/checks/{alert['id']}/dismiss")["dismissed"] == 1
    assert (shop.commands[-1]["name"], shop.commands[-1]["args"]) == ("watch.dismiss", {"check": R(3)})
    assert shop.seen["checks"][0]["dismissed"] == 1
    # and from there
    shop.alert(4, kind="ai_failed", method="ai", confidence=0.9, print=R(7))
    assert shop.notes()[0]["level"] == "error" and shop.notes()[0]["body"].startswith("IA : ")
    shop.check(4, "suspect", dismissed=True)
    assert [c["dismissed"] for c in shop.seen["checks"] if c["alerted"]] == [1, 1] and len(shop.seen["checks"]) == 4
    # what is not watched says so
    shop.state(state="idle", has_camera=True)
    eventually(lambda: shop.seen["active"] is None)


def test_an_alert_that_comes_late(shop):
    shop.alert(1, ago=3600)
    shop.alert(2, dismissed=True)
    shop.check(3, "suspect", dismissed=True)                       # of an alert that was never told
    shop.alert(4, printer=R(9))                                    # a printer this workspace does not follow
    assert [(c["alerted"], c["dismissed"]) for c in shop.seen["checks"]] == [(1, 1), (1, 0)] and shop.notes() == []


def test_what_is_not_a_picture(shop):
    shop.alert(1, picture=b"<html>")
    shop.alert(2, picture=b"\xff\xd8 cut")
    shop.check(3, "suspect", kind="black", picture="not base64!")
    assert len(shop.notes()) == 3 and [c["image"] for c in shop.seen["checks"]] == [None] * 3
    assert shop.who.get("/cloud")["usage"]["storage_mb"] == 0


def test_no_room(shop, monkeypatch):
    from printos_cloud import storage
    from printos_cloud.entitlements import LimitReached

    def full(*a):
        raise LimitReached("storage_mb", 1, "plein")
    monkeypatch.setattr(storage, "require_room", full)
    shop.alert(1)
    c, = shop.seen["checks"]
    assert (c["alerted"], c["image"]) == (1, None) and len(shop.notes()) == 1


def test_only_the_last_ones_are_kept(shop, monkeypatch):
    from printos_cloud import watch
    monkeypatch.setattr(watch, "KEEP", 3)
    shop.alert(1)
    for i in range(2, 9):
        shop.check(i)
    assert [c["layer"] for c in shop.seen["checks"]] == [80, 70, 60, 10]


def test_who_may_do_what(shop, app, person):
    ada, pid = shop.who, shop.printer
    shop.alert(1)
    cid = shop.seen["checks"][0]["id"]
    routes = [("GET", f"/printers/{pid}/watch"), ("GET", f"/watch/checks/{cid}/image"), ("POST", f"/printers/{pid}/watch/test"),
              ("POST", f"/watch/checks/{cid}/dismiss"), ("PUT", f"/printers/{pid}/camera")]

    def tried(who) -> list[int]:
        return [who.call(m, path, ada.ws, **({"json": {"watch": WATCH}} if m == "PUT" else {})).status_code for m, path in routes]
    viewer, stranger = invite(app, ada, "bob", "viewer"), person("eve")
    assert tried(viewer) == [403] * 5 and tried(stranger) == [404] * 5
    before = len(shop.commands)
    ada.http.delete(f"/api/w/{ada.ws}/cloud/members/{viewer.me()['user']['id']}")
    operator = invite(app, ada, "cyd", "operator")
    assert tried(operator) == [200, 200, 200, 200, 403] and len(shop.commands) == before + 2
    # someone else's workspace, with the same numbers
    for m, path in routes[:4]:
        assert stranger.call(m, path).status_code == 404, path
    assert stranger.call("PUT", routes[4][1], json={"watch": WATCH}).status_code == 404 and len(shop.commands) == before + 2


def test_the_workshop_decides(person, server):
    with opened(person("ada"), server, policy=ALLOWED | {"failure_watch": False, "timelapses": False}, has_camera=True) as w:
        w.__class__ = Watched
        ada, pid = w.who, w.printer
        live = ada.get("/printers")[0]["live"]
        assert (live["watch_locked"], live["timelapse_locked"]) == (True, True)
        for m, path, body in (("POST", f"/printers/{pid}/watch/test", None), ("PUT", f"/printers/{pid}/camera", {"watch": WATCH}), ("PUT", f"/printers/{pid}/camera", {"timelapse": FILMS})):
            r = ada.call(m, path, json=body)
            assert r.status_code == 409 and "« Atelier »" in r.json()["detail"], r.text
        assert w.commands == [] and ada.get(f"/printers/{pid}/watch")["active"] is None
    r = ada.call("POST", f"/printers/{pid}/watch/test")
    assert r.status_code == 409 and "hors ligne" in r.json()["detail"]


def test_asked_from_here(shop):
    ada, pid = shop.who, shop.printer
    assert ada.post(f"/printers/{pid}/watch/test") == [] and shop.commands[-1]["name"] == "watch.test" and shop.commands[-1]["args"] == {"printer": R(1)}
    r = ada.call("POST", f"/printers/{pid}/watch/test?ai=true")             # paid by the workshop, and shown to a third party
    assert r.status_code == 409 and len(shop.commands) == 1
    shop.answer = lambda cmd: {"status": "error", "message": "La caméra ne répond pas"}
    assert "ne répond pas" in ada.call("POST", f"/printers/{pid}/watch/test").json()["detail"]
    shop.check(1)
    r = ada.call("POST", f"/watch/checks/{shop.seen['checks'][0]['id']}/dismiss")
    assert (r.status_code, r.json()["detail"]) == (400, "Ce contrôle n'a pas donné d'alerte.")


def test_what_leaves_with_the_printer(shop, settings):
    shop.alert(1)
    ada, pid = shop.who, shop.printer
    pictures = lambda: [k for k in kept(settings, ada.ws) if k.startswith("watch/")]  # noqa: E731
    assert len(pictures()) == 1 and ada.get("/cloud")["usage"]["storage_mb"] > 0
    shop.ws.send_json({"type": "printers", "items": []})
    eventually(lambda: ada.get("/printers")[0]["live"]["connection"] == "none")
    assert ada.get(f"/printers/{pid}/camera")["settings"]["watch"]["enabled"] is False and len(ada.get(f"/printers/{pid}/watch")["checks"]) == 1
    assert ada.call("DELETE", f"/printers/{pid}").status_code == 200
    assert pictures() == [] and ada.get("/cloud")["usage"]["storage_mb"] == 0


def test_an_automation_can_follow(shop):
    ada = shop.who
    ada.post("/automations", {"name": "Prévenir", "trigger": {"type": "event", "event": "print.watch_alert"}, "actions": [{"type": "notify", "title": "Regardez", "body": "{reason}"}]})
    shop.alert(1)
    eventually(lambda: any(n["title"] == "Regardez" for n in ada.get("/notifications")["items"]))
