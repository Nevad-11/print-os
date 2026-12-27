"""The desktop application's side of PRINT OS Cloud: nothing without an association, nothing from a phone.
The link itself is tested with the real service in tests/cloud (needs PostgreSQL)."""
import gzip
import json

import httpx
import pytest

from tests.test_remote import phone  # noqa: F401 - fixture


@pytest.fixture()
def fresh():
    from printos.bridge.service import bridge
    bridge.stop()
    yield bridge
    bridge.stop()


def test_nothing_before_an_association(client, data_dir, fresh, monkeypatch):
    monkeypatch.setenv("PRINTOS_BRIDGE_CLOUD", "https://cloud.example")
    st = client.get("/api/bridge").json()
    assert st["linked"] is False and st["cloud"] == "https://cloud.example" and st["name"]
    # asking to allow or to dissociate without an association changes nothing
    assert client.put("/api/bridge/permissions", json={"what": "machine_control", "allowed": True}).json()["linked"] is False
    assert client.request("DELETE", "/api/bridge").json()["linked"] is False
    assert client.put("/api/bridge/permissions", json={"what": "shell", "allowed": True}).status_code == 422
    assert not list(data_dir.glob("bridge*"))


def test_the_code_only_goes_to_a_safe_address(client, data_dir, fresh, monkeypatch):
    called = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: called.append(a))
    monkeypatch.setattr(httpx, "request", lambda *a, **k: called.append(a))
    for address in ("http://cloud.example", "ftp://cloud.example", "https://user:pw@cloud.example", "https://cloud.example/path", "https://cloud.example:port", "https://[::1"):
        for path, more in (("check", {}), ("pair", {"name": "PC"})):
            r = client.post(f"/api/bridge/{path}", json={"cloud": address, "code": "ABCDE-FGHJK", **more})
            assert r.status_code == 400 and "Adresse du cloud invalide" in r.json()["detail"], (address, r.text)
    assert not called

    # a web site that is not the service: said so, nothing kept
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(200, text="<html>", request=httpx.Request("POST", url)))
    for path, more in (("check", {}), ("pair", {"name": "PC"})):
        r = client.post(f"/api/bridge/{path}", json={"cloud": "site.example", "code": "ABCDE-FGHJK", **more})
        assert r.status_code == 400 and "PRINT OS Cloud" in r.json()["detail"], r.text
    assert client.get("/api/bridge").json()["linked"] is False


def test_the_file_for_a_workspace(client, fresh):
    """What it brings, and what must never be in it. How the service reads it is tested in tests/cloud/test_import.py."""
    p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin", "serial": "SERIAL-1", "notes": "gauche",
                                           "connection": {"type": "sdcp", "host": "192.0.2.44"}}).json()
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grise", "quantity": 500}).json()
    client.post("/api/prints", json={"name": "Dé", "status": "success", "printer_id": p["id"], "material_id": m["id"], "material_used": 20,
                                     "params": {"layers_printed": 80, "sent_file": "C:\\Users\\moi\\de.ctb"}}).raise_for_status()
    client.post("/api/prints", json={"name": "En cours", "status": "printing", "printer_id": p["id"]}).raise_for_status()
    before = {t: client.get(f"/api/{t}").json() for t in ("printers", "materials", "prints")}
    r = client.get("/api/bridge/transfer")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment") and ".json.gz" in r.headers["content-disposition"]
    text = gzip.decompress(r.content).decode()
    assert not [s for s in ("SERIAL-1", "192.0.2.44", "sdcp", "Users") if s in text]
    data = json.loads(text)
    rows = {t: [dict(zip(x["columns"], row)) for row in x["rows"]] for t, x in data["tables"].items()}
    assert [x["name"] for x in rows["prints"]] == ["Dé"] and json.loads(rows["prints"][0]["params"]) == {"layers_printed": 80}
    assert next(x for x in rows["materials"] if x["id"] == m["id"])["quantity"] == 480 and data["left"]["prints_running"] == 1
    assert {t: client.get(f"/api/{t}").json() for t in before} == before and client.get("/api/bridge").json()["linked"] is False


def test_managed_from_the_computer_only(phone, fresh):  # noqa: F811
    client, port = phone
    assert client.put("/api/remote", json={"enabled": True, "port": port}).json()["running"]
    from printos.core.remote import remote
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5, headers={"Authorization": f"Bearer {remote.key()}"}) as h:
        assert h.get("/api/printers").status_code == 200
        for method, path in (("GET", ""), ("DELETE", ""), ("POST", "/check"), ("POST", "/pair"), ("PUT", "/permissions"), ("GET", "/"), ("GET", "/../bridge"), ("GET", "/transfer")):
            assert h.request(method, f"/api/bridge{path}", json={}).status_code == 403, (method, path)


def test_a_bridge_beside_the_application_keeps_its_own_secrets(client, tmp_path, monkeypatch):
    """Both number their printers from 1, in the same keyring of the same person."""
    import keyring
    from printos.bridge import __main__ as program
    from printos.core.config import get_settings, set_settings
    from printos.core.secrets import secrets_store
    kept = {}
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: kept.__setitem__((service, name), value))
    monkeypatch.setattr(keyring, "get_password", lambda service, name: kept.get((service, name)))
    monkeypatch.setattr(secrets_store, "_use_keyring", True)
    application = get_settings()
    secrets_store.set("printer:1", "application")
    try:
        monkeypatch.setattr("sys.argv", ["bridge", "--data-dir", str(tmp_path / "bridge"), "status"])
        program.main()
        assert secrets_store.get("printer:1") is None
        secrets_store.set("printer:1", "bridge")
    finally:
        set_settings(application)
    assert secrets_store.get("printer:1") == "application" and len(kept) == 2
