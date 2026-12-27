"""Files in the cloud: library, photos, storage limit, export, clean-up, and nobody else's."""
import hashlib
import io
import json
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from .conftest import APP, HEADERS, url_for

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
MB = 1 << 20


@pytest.fixture()
def settings(settings, tmp_path):
    """One megabyte of files in the free plan."""
    from printos_cloud import entitlements
    plans = json.loads((entitlements.Path(entitlements.__file__).with_name("plans.json")).read_text(encoding="utf-8"))
    plans["free"]["limits"]["storage_mb"] = 1
    (tmp_path / "plans.json").write_text(json.dumps(plans), encoding="utf-8")
    return settings.model_copy(update={"plans_file": tmp_path / "plans.json"})


def send(who, content, name="pièce.stl", ws=None, **fields):
    return who.call("POST", "/models", ws, files={"file": (name, content)}, data=fields)


def on_disk(settings, ws=None):
    root = settings.data_dir / "workspaces" / (ws or "")
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if root.exists() else []


def usage(who):
    return who.get("/cloud")["usage"]["storage_mb"] * MB


def test_library(person, settings):
    ada = person("ada")
    m = send(ada, b"solid a", category="Pièces", tags="petit, test").json()
    assert m["name"] == "pièce" and m["tags"] == ["petit", "test"] and m["sha256"] == hashlib.sha256(b"solid a").hexdigest()
    f = ada.call("GET", f"/models/{m['id']}/file")
    assert f.content == b"solid a" and "attachment" in f.headers["content-disposition"] and "pi%C3%A8ce.stl" in f.headers["content-disposition"]
    assert "sandbox" in f.headers["content-security-policy"] and f.headers["x-content-type-options"] == "nosniff"
    assert ada.call("GET", f"/models/{m['id']}/thumbnail").status_code == 404
    assert ada.call("PUT", f"/models/{m['id']}/thumbnail", content=b"GIF89a").status_code == 400
    assert ada.call("PUT", f"/models/{m['id']}/thumbnail", content=PNG).status_code == 200
    t = ada.call("GET", f"/models/{m['id']}/thumbnail")
    assert t.content == PNG and t.headers["cache-control"].startswith("private")
    assert ada.call("PATCH", f"/models/{m['id']}", json={"name": "Support"}).json()["name"] == "Support"
    assert [x["id"] for x in ada.get("/models?q=support")["items"]] == [m["id"]] and ada.get("/models/categories") == [{"category": "Pièces", "n": 1}]
    p = ada.post("/prints", {"name": "x", "status": "success", "model_id": m["id"]})
    assert [x["id"] for x in ada.get(f"/models/{m['id']}")["prints"]] == [p["id"]]
    assert send(ada, b"MZ", "x.exe").status_code == 400
    assert usage(ada) == pytest.approx(7 + len(PNG))
    # the same content twice: one file, counted once, kept as long as an entry needs it
    n = send(ada, b"solid a", "copie.stl").json()
    assert n["duplicate_of"] == m["id"] and usage(ada) == pytest.approx(7 + len(PNG))
    assert ada.call("DELETE", f"/models/{m['id']}").status_code == 200
    assert ada.call("GET", f"/models/{n['id']}/file").content == b"solid a" and ada.get(f"/prints/{p['id']}")["model_id"] is None
    assert on_disk(settings, ada.ws) == [f"files/{n['file_path']}"]
    assert ada.call("DELETE", f"/models/{n['id']}").status_code == 200
    assert on_disk(settings) == [] and usage(ada) == 0


def test_photos(person, settings):
    ada = person("ada")
    p = ada.post("/prints", {"name": "x", "status": "success"})
    ph = [ada.call("POST", f"/prints/{p['id']}/photos", files={"file": ("p.jpg", b"\xff\xd8" + bytes([i]))}).json() for i in range(3)]
    assert ada.call("GET", f"/photos/{ph[1]['id']}").content == b"\xff\xd8\x01" and ada.get("/prints")["items"][0]["photo_count"] == 3
    assert ada.call("POST", f"/prints/{p['id']}/photos", files={"file": ("p.svg", b"<svg/>")}).status_code == 400
    assert ada.call("POST", "/prints/999999/photos", files={"file": ("p.jpg", b"x")}).status_code == 404
    ada.call("DELETE", f"/photos/{ph[0]['id']}")
    assert len(on_disk(settings, ada.ws)) == 2 and usage(ada) == pytest.approx(6)
    ada.call("DELETE", f"/prints/{p['id']}")
    assert on_disk(settings) == [] and usage(ada) == 0


def test_files_of_others_do_not_exist(person, settings, database):
    ada, eve = person("ada"), person("eve")
    m = send(ada, b"solid secret").json()
    ada.call("PUT", f"/models/{m['id']}/thumbnail", content=PNG)
    p = ada.post("/prints", {"name": "x", "status": "success"})
    ph = ada.call("POST", f"/prints/{p['id']}/photos", files={"file": ("p.jpg", b"\xff\xd8")}).json()
    before = on_disk(settings, ada.ws)
    for method, path, kw in (("GET", f"/models/{m['id']}", {}), ("GET", f"/models/{m['id']}/file", {}), ("GET", f"/models/{m['id']}/thumbnail", {}),
                             ("PATCH", f"/models/{m['id']}", {"json": {"name": "x"}}), ("PUT", f"/models/{m['id']}/thumbnail", {"content": PNG}),
                             ("DELETE", f"/models/{m['id']}", {}), ("GET", f"/photos/{ph['id']}", {}), ("DELETE", f"/photos/{ph['id']}", {}),
                             ("POST", f"/prints/{p['id']}/photos", {"files": {"file": ("p.jpg", b"x")}})):
        assert eve.call(method, path, **kw).status_code == 404, (method, path)
        assert eve.call(method, path, ada.ws, **kw).status_code == 404, (method, path)
    assert eve.call("POST", "/prints", json={"name": "x", "status": "success", "model_id": m["id"]}).status_code == 400
    assert on_disk(settings, ada.ws) == before and on_disk(settings, eve.ws) == []
    # the same content elsewhere is another file, and nothing tells that someone has it already
    mine = send(eve, b"solid secret").json()
    assert mine["duplicate_of"] is None
    eve.call("DELETE", f"/models/{mine['id']}")
    assert ada.call("GET", f"/models/{m['id']}/file").content == b"solid secret"
    with psycopg.connect(url_for(database, APP), autocommit=True) as c:      # the list of what to remove cannot be written by hand
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO cloud.files_to_delete(workspace_id, key) VALUES (%s, 'x')", (ada.ws,))


def test_the_plan_limits_storage(person, plan, settings):
    ada = person("ada")
    with ThreadPoolExecutor(4) as pool:                 # together they would go past it
        codes = list(pool.map(lambda i: send(ada, bytes([i]) * 400_000).status_code, range(4)))
    assert sorted(codes) == [201, 201, 402, 402] and usage(ada) == 800_000
    assert len(on_disk(settings, ada.ws)) == 2 and not list((settings.data_dir / "incoming").iterdir())
    r = send(ada, b"x" * 300_000)
    assert r.status_code == 402 and "1 Mo de fichiers par espace" in r.json()["detail"]
    p = ada.post("/prints", {"name": "x", "status": "success"})
    assert ada.call("POST", f"/prints/{p['id']}/photos", files={"file": ("p.jpg", b"x" * 300_000)}).status_code == 402
    assert ada.get(f"/prints/{p['id']}")["photos"] == []
    mid = ada.get("/models")["items"][0]["id"]
    assert ada.call("PUT", f"/models/{mid}/thumbnail", content=PNG + b"0" * 150_000).status_code == 200
    assert ada.call("PUT", f"/models/{mid}/thumbnail", content=PNG + b"0" * 199_000).status_code == 200   # replaced, not added
    plan(ada.org, "pro")
    assert send(ada, b"x" * 300_000).status_code == 201
    plan(ada.org, "free")                               # going down never deletes: only additions stop
    assert send(ada, b"y").status_code == 402 and ada.get("/models")["total"] == 3
    assert ada.call("PUT", f"/models/{mid}/thumbnail", content=PNG).status_code == 200                    # smaller: accepted
    ada.call("DELETE", f"/models/{mid}")
    assert usage(ada) == pytest.approx(700_000)


def test_sizes_and_roles_are_checked_before_receiving(app, person, monkeypatch):
    from printos_cloud import app as service, modules
    ada = person("ada")
    big = {"headers": {"content-length": str(300 << 20)}, "content": b"x"}
    r = ada.call("POST", "/models", **big)
    assert r.status_code == 413 and "256 Mo" in r.json()["detail"]
    assert ada.call("POST", "/materials", json={"kind": "resin", "name": "x" * (2 << 20)}).status_code == 413
    assert ada.http.post("/api/auth/login", content=b"x" * (2 << 20)).status_code == 413

    def endless():                                      # announces nothing: stopped on the way
        for _ in range(40):
            yield b"x" * (1 << 20)
    r = ada.call("PUT", "/models/1/thumbnail", content=endless())
    assert r.status_code == 413, r.text
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="p.jpg"\r\n\r\n'
    r = ada.call("POST", "/prints/1/photos", content=(x for x in (head, *endless())), headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code == 413, r.text
    link = ada.post("/cloud/invitations", {"email": "vue@example.org", "role": "viewer"})["link"]
    vue = person("vue", workspace=None)
    assert vue.http.post("/api/invitations/accept", json={"token": link.split("token=")[1]}).status_code == 200
    received = []
    monkeypatch.setattr(service, "_limited", lambda receive, most: received.append(most) or receive)
    assert send(vue, b"x", ws=ada.ws).status_code == 403 and vue.get("/models", ada.ws)["total"] == 0 and received == [modules.BODY]


def test_few_files_received_at_once():
    from printos_cloud.storage import Uploads
    u = Uploads()
    assert [u.start("a") for _ in range(5)] == [True] * 4 + [False] and u.start("b")
    u.end("a")
    assert u.start("a")
    for ws in "cdefghi":
        [u.start(ws) for _ in range(4)]
    assert sum(u._now.values()) == Uploads.IN_ALL and not u.start("z")


def test_nothing_is_left_behind(app, person, settings, monkeypatch):
    """A cancelled write, a content sent again while it is being removed, a service stopped in between, a deleted workspace."""
    from printos.modules import registry
    ada = person("ada")
    files = app.state.service.files
    create = registry.models.create

    def fails(*a, **kw):
        assert len(on_disk(settings, ada.ws)) == 1      # the content was in place…
        raise ValueError("refusé")
    monkeypatch.setattr(registry.models, "create", fails)
    assert send(ada, b"solid a").status_code == 400
    assert on_disk(settings) == [] and usage(ada) == 0  # …and is gone with the rest
    monkeypatch.setattr(registry.models, "create", create)

    # stopped after the deletion, before the content is removed
    m = send(ada, b"solid a").json()
    monkeypatch.setattr(files, "clean", lambda ws=None: None)
    ada.call("DELETE", f"/models/{m['id']}")
    assert len(on_disk(settings, ada.ws)) == 1
    monkeypatch.undo()
    again = send(ada, b"solid a").json()                # needed again: the clean-up must see it
    files.clean()
    assert ada.call("GET", f"/models/{again['id']}/file").content == b"solid a"
    ada.call("DELETE", f"/models/{again['id']}")
    assert on_disk(settings) == []

    send(ada, b"solid b")
    (settings.data_dir / "workspaces" / ada.ws / "files").rename(settings.data_dir / "aside")
    assert ada.call("GET", f"/models/{ada.get('/models')['items'][0]['id']}/file").status_code == 404
    assert send(ada, b"solid b").status_code == 201     # a content lost by the disk comes back when it is sent again
    assert ada.call("GET", f"/models/{ada.get('/models')['items'][0]['id']}/file").content == b"solid b"

    monkeypatch.setattr("printos_cloud.workspaces.shutil.rmtree", lambda folder: None)      # stopped before removing the folder
    assert ada.call("POST", "/cloud/delete", json={"name": "Atelier ada"}).status_code == 200
    assert len(on_disk(settings)) == 1
    app.state.scheduler.slow()
    assert on_disk(settings) == []
    with app.state.service.db.tx() as c:
        assert c.execute("SELECT count(*) AS n FROM cloud.files_to_delete").fetchone()["n"] == 0


def test_the_same_content_sent_and_deleted_at_once(person, settings):
    ada = person("ada")

    def turn(i):
        m = send(ada, b"solid a", f"{i}.stl").json()
        ok = ada.call("GET", f"/models/{m['id']}/file").content == b"solid a"
        return ok and ada.call("DELETE", f"/models/{m['id']}").status_code == 200
    with ThreadPoolExecutor(4) as pool:
        assert all(pool.map(turn, range(40)))
    assert on_disk(settings) == [] and usage(ada) == 0


def test_a_content_sent_while_it_is_being_removed(app, person, monkeypatch):
    """Between the check that nobody needs a content and its removal, nobody can start to need it."""
    ada = person("ada")
    m = send(ada, b"solid a").json()
    contents = app.state.service.files.contents
    remove, again = contents.delete, []

    def slowly(key):
        t = threading.Thread(target=lambda: again.append(send(ada, b"solid a").json()))
        t.start()
        t.join(1)
        assert t.is_alive(), "the new entry did not wait"
        remove(key)
        waiting.append(t)
    waiting = []
    monkeypatch.setattr(contents, "delete", slowly)
    ada.call("DELETE", f"/models/{m['id']}")
    monkeypatch.undo()
    waiting[0].join(20)
    assert ada.call("GET", f"/models/{again[0]['id']}/file").content == b"solid a"


def test_export_of_the_files(person, settings):
    ada, eve = person("ada"), person("eve")
    a, b = send(ada, b"solid a", "Pièce n° 1.stl").json(), send(ada, b"solid b", "../../b:c.stl").json()
    ada.call("PUT", f"/models/{a['id']}/thumbnail", content=PNG)
    p = ada.post("/prints", {"name": "x", "status": "success"})
    ph = ada.call("POST", f"/prints/{p['id']}/photos", files={"file": ("p.jpg", b"\xff\xd8")}).json()
    (settings.data_dir / "workspaces" / ada.ws / "files" / b["file_path"]).unlink()
    r = ada.call("GET", "/cloud/export/files")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    name = f"models/{a['id']}-Pièce n° 1.stl"
    assert set(z.namelist()) == {name, f"thumbnails/model-{a['id']}.png", f"photos/{ph['path']}", "files.json"}
    assert z.read(name) == b"solid a" and z.read(f"photos/{ph['path']}") == b"\xff\xd8"
    index = {x["name"]: x for x in json.loads(z.read("files.json"))}
    assert index[name]["models"] == [a["id"]] and index[f"models/{b['id']}-b_c.stl"]["missing"] is True     # said, not hidden
    assert zipfile.ZipFile(io.BytesIO(eve.call("GET", "/cloud/export/files").content)).namelist() == ["files.json"]
