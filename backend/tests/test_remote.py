"""Phone access: a second listener on the local network with its own access key."""
import socket

import httpx
import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def phone(client):
    from printos.core.remote import remote
    remote._key = None
    port = _free_port()
    yield client, port
    remote.stop()


def test_off_by_default(phone):
    client, _ = phone
    st = client.get("/api/remote").json()
    assert st["enabled"] is False and st["running"] is False and st["pair_url"] is None


def test_phone_listener_and_access_key(phone):
    client, port = phone
    st = client.put("/api/remote", json={"enabled": True, "port": port}).json()
    assert st["running"] and st["error"] is None and st["port"] == port
    from printos.core.remote import remote
    key = remote.key()
    assert len(key) >= 40 and all(f"?k={key}" in u for u in st["pair_urls"])
    base = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=base, timeout=5) as h:
        assert h.get("/api/health").status_code == 200
        # the access key opens the API through this listener
        r = h.get("/api/printers", headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 200
        # the desktop's per-launch token does not, nor a wrong key, nor nothing
        from tests.conftest import TOKEN
        assert h.get("/api/printers", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 401
        assert h.get("/api/printers", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert h.get("/api/printers").status_code == 401
        # phone access is managed from the computer only; no API docs on the network
        assert h.get("/api/remote", headers={"Authorization": f"Bearer {key}"}).status_code == 403
        assert h.put("/api/remote", json={"enabled": False}, headers={"Authorization": f"Bearer {key}"}).status_code == 403
        assert h.get("/api/docs").status_code == 404
    # and the key does not open the desktop listener
    assert client.get("/api/printers", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    # revoking: the old key stops working at once
    client.post("/api/remote/revoke")
    with httpx.Client(base_url=base, timeout=5) as h:
        assert h.get("/api/printers", headers={"Authorization": f"Bearer {key}"}).status_code == 401
        assert h.get("/api/printers", headers={"Authorization": f"Bearer {remote.key()}"}).status_code == 200
    # turning it off closes the port
    st = client.put("/api/remote", json={"enabled": False, "port": port}).json()
    assert not st["running"]
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"{base}/api/health", timeout=2)


def test_port_in_use_is_reported(phone):
    client, _ = phone
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        port = busy.getsockname()[1]
        st = client.put("/api/remote", json={"enabled": True, "port": port}).json()
    assert not st["running"] and str(port) in st["error"]


def test_lan_addresses_exclude_loopback():
    from printos.core.remote import lan_addresses
    assert all(not a.startswith("127.") and not a.startswith("169.254.") for a in lan_addresses())


def test_manifest_echoes_only_a_valid_key(phone):
    client, _ = phone
    from printos.core.remote import remote
    key = remote.key()
    m = client.get(f"/manifest.webmanifest?k={key}").json()
    assert m["start_url"] == f"/?k={key}" and m["display"] == "standalone"
    assert client.get("/manifest.webmanifest?k=nope").json()["start_url"] == "/"
