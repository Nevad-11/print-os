"""The library of a workshop's computer copied to its workspace, on the service's side (the Bridge is played by the test)."""
import base64
import hashlib
import json
from dataclasses import replace

import pytest

from printos.bridge import protocol as p

from .conftest import HEADERS
from .test_assistant import join
from .test_library import PNG, on_disk, send, usage
from .test_link import R, eventually
from .test_prints import Workshop, opened

ALLOWED = {"discovery": True, "library": True}
JPEG = b"\xff\xd8" + b"a photo of the print" + b"\xff\xd9"
STL = b"solid support\nendsolid\n"
ALL = ["model", "photo", "memory"]


@pytest.fixture()
def settings(settings, tmp_path):
    """One megabyte of files in the free plan."""
    from printos_cloud import entitlements
    plans = json.loads((entitlements.Path(entitlements.__file__).with_name("plans.json")).read_text(encoding="utf-8"))
    plans["free"]["limits"]["storage_mb"] = 1
    (tmp_path / "plans.json").write_text(json.dumps(plans), encoding="utf-8")
    return settings.model_copy(update={"plans_file": tmp_path / "plans.json"})


class Computer(Workshop):
    """A workshop whose computer has a library."""
    total = 0

    def start(self, what=ALL, total=9) -> str:
        self.answer = lambda cmd: {"status": "ok", "total": total}
        self.job = self.who.post("/cloud/copies", {"bridge": self.b.id, "what": what})["copy"]["id"]
        self.n = 0
        return self.job

    def ask(self, step: str, data: bytes = b"", bridge=None, device=None, key=None, audience="http://testserver", signed=None, sha256=None, job=None):
        b, job = bridge or self.b, job or self.job
        sha256 = sha256 if sha256 is not None else hashlib.sha256(data).hexdigest() if data else ""
        s = (key or b.key).sign(p.signed_copy(audience, device or b.id, job, signed or step, sha256))
        return b.http.request("POST" if step in ("offer", "end") else "PUT", p.COPY_PATH.format(job=job, step=step), content=data, headers=HEADERS | {
            "X-Bridge": device or b.id, "X-Bridge-Signature": base64.b64encode(s).decode(), "X-Content-SHA256": sha256})

    def offer(self, number: int, **item):
        return self.ask("offer", json.dumps({"number": number, "item": item}).encode())

    def bring(self, content: bytes, extra: bytes = b"", number=None, step=10, **item) -> str:
        """As the Bridge does: what became of it."""
        self.n = number or self.n + 1
        r = self.offer(self.n, size=len(content), sha256=hashlib.sha256(content).hexdigest(), created_at=1000.0, **item)
        assert r.status_code == 200, r.text
        if r.json()["state"] != "send":
            return r.json()["state"]
        have = r.json()["received"]
        while have < len(content):
            r = self.ask(f"parts/{have}", content[have:have + step])
            assert r.status_code == 200, r.text
            have = r.json()["received"]
        r = self.ask("keep", extra)
        assert r.status_code == 200, r.text
        return r.json()["state"]

    def model(self, i=1, content=STL, extra=PNG, **more) -> str:
        return self.bring(content, extra, **({"kind": "model", "ref": R(i), "name": f"Support {i}", "file_name": "support.stl", "format": "stl", "prints": []} | more))

    def photo(self, i=1, of=7, content=JPEG, **more) -> str:
        return self.bring(content, **({"kind": "photo", "ref": R(i), "print": R(of), "caption": "Dessous"} | more))

    def note(self, i=1, content="La buse de 0,6 est sur la Neptune", number=None, **more):
        self.n = number or self.n + 1
        return self.offer(self.n, **({"kind": "memory", "ref": R(i), "content": content, "category": "atelier", "source": "user", "pinned": True, "created_at": 1000.0} | more))

    @property
    def copy(self) -> dict:
        return self.who.get("/cloud/copies")["copy"]


@pytest.fixture()
def shop(person, server):
    with opened(person("ada"), server, policy=ALLOWED) as w:
        w.__class__ = Computer
        yield w


def test_a_library_copied(shop, settings):
    ada = shop.who
    assert ada.get("/cloud/copies") == {"bridges": [{"id": shop.b.id, "name": ada.get("/cloud/bridges")[0]["name"], "allowed": True}], "copy": None}
    shop.print_event(7, "success")
    job = shop.start(["memory", "photo", "model"], total=4)
    cmd = shop.commands[-1]
    assert (cmd["name"], cmd["args"], cmd["by"]) == ("library.copy", {"job": job, "what": ALL}, "Ada")
    assert (shop.copy["status"], shop.copy["total"], shop.copy["done"], shop.copy["online"]) == ("running", 4, 0, True)
    assert shop.model(prints=[R(7), R(8)], category="Outils", tags=["atelier"], description="Tient la bobine", source="maison", source_url="https://example.org/x", license="CC0",
                      stats={"dimensions_mm": [10, 20, 30], "volume_cm3": 1.5, "triangles": 12, "score": 90, "printable": True}) == "copied"
    m, = ada.get("/models")["items"]
    assert {k: m[k] for k in ("name", "category", "tags", "description", "source", "source_url", "license", "file_name", "file_format", "file_size", "created_at")} == {
        "name": "Support 1", "category": "Outils", "tags": ["atelier"], "description": "Tient la bobine", "source": "maison", "source_url": "https://example.org/x", "license": "CC0",
        "file_name": "support.stl", "file_format": "stl", "file_size": len(STL), "created_at": 1000.0}
    assert m["stats"] == {"dimensions_mm": [10, 20, 30], "volume_cm3": 1.5, "triangles": 12, "score": 90, "printable": True}
    assert ada.call("GET", f"/models/{m['id']}/file").content == STL and ada.call("GET", f"/models/{m['id']}/thumbnail").content == PNG
    assert ada.get("/search?q=bobine")                                          # found as any other
    pr, = ada.get("/prints")["items"]
    assert pr["model_id"] == m["id"]
    assert shop.photo() == "copied" and shop.photo(2, of=99) == "no_print"
    photo, = ada.get(f"/prints/{pr['id']}")["photos"]
    assert (photo["caption"], photo["created_at"]) == ("Dessous", 1000.0) and ada.call("GET", f"/photos/{photo['id']}").content == JPEG
    assert shop.note().json() == {"state": "copied"}
    note, = ada.get("/memory")
    assert {k: note[k] for k in ("category", "content", "source", "pinned", "created_at")} == {
        "category": "atelier", "content": "La buse de 0,6 est sur la Neptune", "source": "user", "pinned": 1, "created_at": 1000.0}
    assert usage(ada) == pytest.approx(len(STL) + len(PNG) + len(JPEG))
    assert shop.ask("end", b"{}").json() == {"received": True}
    c = shop.copy
    assert (c["status"], c["done"], c["counts"], c["message"]) == ("done", 4, {"model.copied": 1, "photo.copied": 1, "photo.no_print": 1, "memory.copied": 1}, None)
    assert list((settings.data_dir / "incoming").iterdir()) == []
    # nothing of it is accepted any more
    assert shop.offer(5, kind="left", of="model", why="large").status_code == shop.ask("end", b"{}").status_code == shop.ask("keep").status_code == 409


def test_asked_again_it_brings_only_what_is_new(shop, settings):
    ada = shop.who
    shop.print_event(7, "success")
    mine = send(ada, STL, name="déjà.stl").json()                    # added here by hand, with the content of the first one
    shop.start()
    assert shop.model(1, prints=[R(7)]) == "known"
    assert ada.get("/models")["total"] == 1 and ada.get("/prints")["items"][0]["model_id"] == mine["id"]
    assert shop.model(2) == "copied" and shop.model(3, b"another one") == "copied"         # the same content under another name: an entry of its own
    assert len(on_disk(settings)) == 2 + 2                                                 # two contents and two thumbnails
    shop.photo()
    shop.note()
    shop.ask("end", b"{}")
    ada.call("DELETE", f"/models/{ada.get('/models?q=Support')['items'][0]['id']}")
    ada.call("DELETE", f"/memory/{ada.get('/memory')[0]['id']}")
    shop.start()
    assert [shop.model(1), shop.model(2), shop.model(3, b"changed since"), shop.photo(), shop.note().json()["state"]] == ["known"] * 5
    assert ada.get("/models")["total"] == 2 and ada.get("/memory") == [] and shop.copy["counts"] == {"model.known": 3, "photo.known": 1, "memory.known": 1}
    assert shop.model(4, b"new") == "copied"
    # a print that arrives later finds its model again
    shop.print_event(8, "success")
    shop.ask("end", b"{}")
    shop.start()
    assert shop.model(4, b"new", prints=[R(8)]) == "known"
    assert next(x for x in ada.get("/prints")["items"] if x["name"] and x["model_id"] != mine["id"])["model_id"]


def test_cut_and_taken_up_again(shop):
    shop.start()
    big = b"solid " + b"x" * 5000
    about = {"kind": "model", "ref": R(1), "name": "Grand", "file_name": "grand.stl", "format": "stl", "size": len(big), "sha256": hashlib.sha256(big).hexdigest(), "created_at": 1.0}
    assert shop.offer(1, **about).json() == {"state": "send", "received": 0}
    assert shop.ask("parts/0", big[:3000]).json() == {"received": 3000}
    assert shop.ask("parts/0", big[:3000]).json() == {"received": 3000}                  # its answer was lost: not added twice
    assert shop.ask("parts/9000", b"x").json() == {"received": 3000}
    assert shop.ask("parts/3000", b"x" * 3000).json() == {"received": 3000}              # more than announced
    assert shop.offer(1, **about).json() == {"state": "send", "received": 3000}
    assert shop.ask("keep").status_code == 422                                           # not whole, and nothing of it stays
    assert shop.offer(1, **about).json() == {"state": "send", "received": 0}
    shop.ask("parts/0", b"y" * len(big))
    assert shop.ask("keep").status_code == 422 and shop.who.get("/models")["total"] == 0
    assert shop.bring(big, step=2000, **{k: v for k, v in about.items() if k not in ("size", "sha256", "created_at")}) == "copied"
    # the answer to the last one was lost: it is asked again, and counts once
    assert shop.offer(1, **about).json() == {"state": "known"}
    shop.note(number=2)
    shop.note(number=2)
    assert (shop.copy["done"], shop.copy["counts"]) == (2, {"model.copied": 1, "memory.copied": 1})
    # another one is offered before the first is whole: only one is waited for
    shop.offer(3, **about | {"ref": R(3), "sha256": "a" * 64})
    shop.ask("parts/0", b"half")
    assert shop.model(4, b"other", number=4) == "copied"


def test_what_stays_there_is_counted(shop):
    shop.start(["model"])
    assert shop.offer(1, kind="left", of="model", why="large").json() == {"state": "large"}
    assert shop.offer(2, kind="left", of="model", why="missing").json() == {"state": "missing"}
    assert shop.copy["counts"] == {"model.large": 1, "model.missing": 1} and shop.copy["done"] == 2
    # not asked for, or not in the list
    assert shop.offer(3, kind="left", of="photo", why="large").status_code == 422 and shop.note(number=3).status_code == 422
    assert shop.offer(3, kind="left", of="model", why="because").status_code == 422


@pytest.mark.parametrize("change", [{"format": "gcode"}, {"size": p.MAX_COPIED + 1}, {"size": 0}, {"sha256": "../../x"}, {"ref": "1"}, {"file_path": "x"}, {"name": "x" * 501}, {"stats": {"path": "/home"}}])
def test_only_what_is_expected(shop, change):
    shop.start()
    about = {"kind": "model", "ref": R(1), "name": "A", "file_name": "a.stl", "format": "stl", "size": 3, "sha256": "a" * 64, "created_at": 1.0}
    assert shop.offer(1, **about | change).status_code == 422
    assert shop.ask("parts/0", b"abc").status_code == shop.ask("keep").status_code == 422         # nothing was offered


def test_a_photo_is_a_picture_and_a_name_is_only_a_name(shop, settings):
    shop.print_event(7, "success")
    shop.start()
    bad = b"<html><script>alert(1)</script></html>"
    assert shop.offer(1, kind="photo", ref=R(1), print=R(7), size=len(bad), sha256=hashlib.sha256(bad).hexdigest(), created_at=1.0).json()["state"] == "send"
    shop.ask("parts/0", bad)
    assert shop.ask("keep").status_code == 422 and on_disk(settings) == []
    assert shop.model(1, extra=b"<svg onload=alert(1)>", file_name="../../etc/passwd.stl", name="a\0b") == "copied"
    m, = shop.who.get("/models")["items"]
    assert (m["file_name"], m["name"], m["thumbnail_path"]) == ("passwd.stl", "a\ufffdb", None) and len(on_disk(settings)) == 1


def test_no_room_left(shop):
    ada = shop.who
    send(ada, b"x" * 1_000_000, name="gros.stl")
    shop.start()
    big = b"y" * 100_000
    r = shop.offer(1, kind="model", ref=R(1), name="A", file_name="a.stl", format="stl", size=len(big), sha256=hashlib.sha256(big).hexdigest(), created_at=1.0)
    assert r.status_code == 402
    assert shop.copy["status"] == "failed" and "relancez la copie" in shop.copy["message"] and shop.offer(1, kind="left", of="model", why="large").status_code == 409
    # taken meanwhile by something else
    ada.call("DELETE", f"/models/{ada.get('/models')['items'][0]['id']}")
    shop.start()
    r = shop.offer(1, kind="model", ref=R(1), name="A", file_name="a.stl", format="stl", size=len(big), sha256=hashlib.sha256(big).hexdigest(), created_at=1.0)
    assert r.json() == {"state": "send", "received": 0}
    shop.ask("parts/0", big)
    send(ada, b"x" * 1_000_000, name="gros.stl")
    assert shop.ask("keep").status_code == 402 and shop.copy["status"] == "failed" and ada.get("/models")["total"] == 1


def test_who_may_ask(shop, person, server):
    ada, body = shop.who, {"bridge": shop.b.id, "what": ["model"]}
    bob, eve = person("bob"), person("eve")
    join(ada, bob, "operator")
    assert [bob.call(m, u, ada.ws, json=body).status_code for m, u in (("GET", "/cloud/copies"), ("POST", "/cloud/copies"), ("DELETE", "/cloud/copies/x"))] == [403] * 3
    assert eve.call("POST", "/cloud/copies", json=body).status_code == 409 and eve.get("/cloud/copies") == {"bridges": [], "copy": None}        # not her Bridge
    assert eve.call("GET", "/cloud/copies", ada.ws).status_code == 404
    job = shop.start()
    assert ada.call("POST", "/cloud/copies", json=body).status_code == 400                                              # one at a time
    assert eve.call("DELETE", f"/cloud/copies/{job}").status_code == 200 and shop.copy["status"] == "running"           # nothing of hers
    assert ada.call("POST", "/cloud/copies", json={"bridge": shop.b.id, "what": ["printers"]}).status_code == 422
    # stopped here: the workshop is told, and nothing more is taken
    shop.offer(1, kind="model", ref=R(1), name="A", file_name="a.stl", format="stl", size=3, sha256=hashlib.sha256(b"abc").hexdigest(), created_at=1.0)
    shop.ask("parts/0", b"abc")
    ada.call("DELETE", f"/cloud/copies/{job}")
    eventually(lambda: shop.commands[-1]["name"] == "library.stop" and shop.commands[-1]["args"] == {"job": job})
    assert shop.ask("keep").status_code == 409 and shop.copy["status"] == "cancelled" and ada.get("/models")["total"] == 0
    # another Bridge, of someone else, with its own key or the wrong one
    with opened(eve, server, policy=ALLOWED) as other:
        shop.start()
        assert shop.offer(1, kind="left", of="model", why="large").status_code == 200 and shop.ask("keep", bridge=other.b).status_code == 409
        assert shop.ask("offer", b"{}", key=other.b.key).status_code == 401
        assert shop.ask("offer", b"{}", audience="https://elsewhere.example").status_code == shop.ask("end", b"{}", signed="offer").status_code == 401
        assert shop.ask("offer", b"{}", sha256="0" * 64).status_code == 400
        assert shop.copy["status"] == "running"


def test_two_computers_of_one_workshop(shop, server, plan):
    ada = shop.who
    plan(ada.org, "pro")
    with opened(ada, server, policy=ALLOWED) as other:
        other.print_event(7, "success", name="autre.gcode")
        shop.print_event(8, "success")
        shop.start()
        digest = hashlib.sha256(STL).hexdigest()
        assert shop.offer(1, kind="model", ref=R(1), name="A", file_name="a.stl", format="stl", size=len(STL), sha256=digest, created_at=1.0, prints=[R(7), R(8)]).json()["state"] == "send"
        # only the computer that was asked brings it, and its models only go with its own prints
        assert shop.ask("parts/0", STL, bridge=other.b).status_code == shop.ask("keep", bridge=other.b).status_code == shop.ask("end", b"{}", bridge=other.b).status_code == 409
        assert shop.ask("parts/0", STL).status_code == shop.ask("keep").status_code == 200 and shop.copy["status"] == "running"
        model, = ada.get("/models")["items"]
        assert {x["name"]: x["model_id"] for x in ada.get("/prints")["items"]} == {"support.gcode": model["id"], "autre.gcode": None}


def test_stopped_while_one_thing_is_being_kept(shop, app, settings, monkeypatch):
    from printos_cloud.copies import Copies
    remember, s = Copies._remember, app.state.service

    def stopped(c, x, row_id):
        remember(c, x, row_id)
        with s.db.tx(workspace=shop.who.ws) as other:
            other.execute("UPDATE cloud.copies SET status = 'cancelled'")
    monkeypatch.setattr(Copies, "_remember", staticmethod(stopped))
    shop.start()
    assert shop.note().status_code == 409 and shop.who.get("/memory") == []
    shop.start()
    shop.offer(1, kind="model", ref=R(1), name="A", file_name="a.stl", format="stl", size=len(STL), sha256=hashlib.sha256(STL).hexdigest(), created_at=1.0)
    shop.ask("parts/0", STL)
    assert shop.ask("keep", PNG).status_code == 409 and shop.who.get("/models")["total"] == 0 and on_disk(settings) == [] and usage(shop.who) == 0


def test_refused_or_silent(shop, person, server, monkeypatch):
    ada = shop.who
    shop.answer = lambda cmd: {"status": "refused", "message": "Non autorisé sur ce Bridge : à activer sur le Bridge lui-même."}
    r = ada.call("POST", "/cloud/copies", json={"bridge": shop.b.id, "what": ["model"]})
    assert r.status_code == 409 and "Non autorisé" in r.json()["detail"] and shop.copy["status"] == "failed"
    # no answer at all: given up here, and what it would bring all the same is refused
    from printos_cloud import bridges
    monkeypatch.setattr(bridges.Hub.ask, "__defaults__", (-4.8,))
    shop.answer = lambda cmd: None
    r = ada.call("POST", "/cloud/copies", json={"bridge": shop.b.id, "what": ["model"]})
    assert r.status_code == 409 and shop.copy["message"] == "Le Bridge n'a pas répondu."
    assert shop.ask("offer", b"{}", job=shop.copy["id"]).status_code in (409, 422)
    monkeypatch.undo()
    shop.start()
    # stopped in the workshop: its reason is shown
    assert shop.ask("end", json.dumps({"error": "La copie a été arrêtée dans l'atelier."}).encode()).status_code == 200
    assert (shop.copy["status"], shop.copy["message"]) == ("failed", "La copie a été arrêtée dans l'atelier.")
    with opened(person("bob"), server, policy={"discovery": True}) as w:
        assert w.who.get("/cloud/copies")["bridges"][0]["allowed"] is False
        r = w.who.call("POST", "/cloud/copies", json={"bridge": w.b.id, "what": ["model"]})
        assert r.status_code == 409 and "n'autorise pas" in r.json()["detail"] and w.commands == []


def test_a_bridge_gone_or_without_news(shop, app):
    ada, s, late = shop.who, app.state.service, app.state.scheduler.timers
    shop.start()
    with s.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.copies SET seen_at = now() - interval '6 days'")
    late()
    assert shop.copy["status"] == "running"                     # a computer switched off for a few days
    with s.db.tx(workspace=ada.ws) as c:
        c.execute("UPDATE cloud.copies SET seen_at = now() - interval '8 days'")
    late()
    assert (shop.copy["status"], shop.copy["message"]) == ("failed", "Le Bridge n'a plus donné de nouvelles.")
    shop.start()
    ada.call("DELETE", f"/cloud/bridges/{shop.b.id}")
    assert (shop.copy["status"], shop.copy["message"], shop.copy["online"]) == ("failed", "Le Bridge a été retiré de cet espace.", False)
    assert shop.offer(1, kind="left", of="model", why="large").status_code == 401


def test_modules_of_the_plan(shop, app, plan):
    from printos_cloud.modules import SERVED
    plans = app.state.service.plans
    plans.all["noassistant"] = replace(plans.default, key="noassistant", modules=frozenset(SERVED) - {"assistant"})
    plan(shop.who.org, "noassistant")
    r = shop.who.call("POST", "/cloud/copies", json={"bridge": shop.b.id, "what": ALL})
    assert r.status_code == 402 and shop.commands == []
    shop.start(["model", "photo"])
