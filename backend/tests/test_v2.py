from printos.modules import backup, workshop_health
from printos.assistant.tools import execute


def test_workshop_demand(client):
    material = client.post("/api/materials", json={"name": "PLA", "kind": "filament", "quantity": 100}).json()
    client.post(
        "/api/queue",
        json={
            "name": "A",
            "kind": "fdm",
            "quantity": 3,
            "material_id": material["id"],
            "material_estimate": 50,
        },
    ).raise_for_status()
    client.post("/api/queue", json={"name": "B", "kind": "fdm"}).raise_for_status()
    insights = client.get("/api/insights").json()
    assert insights["stock"][0]["demand"] == 150
    assert insights["unassigned"] == 1
    assert execute("workshop_insights", {})[0] == insights


def test_release_check_and_startup(client, monkeypatch):
    assert client.get("/api/diagnostics").json()["database"]

    class Release:
        def raise_for_status(self):
            pass

        def json(self):
            return {"tag_name": "v2.1.0"}

    monkeypatch.setattr(workshop_health.httpx, "get", lambda *a, **kw: Release())
    assert client.get("/api/updates/latest").json() == {"available": True, "latest": "2.1.0"}


def test_auto_backup_verification_before_retention(client, monkeypatch):
    import pytest

    previous = backup.create_backup("auto")

    def invalid(path):
        raise ValueError("invalid")

    monkeypatch.setattr(backup, "verify", invalid)
    with pytest.raises(ValueError):
        backup.create_backup("auto")
    assert [b["name"] for b in backup.list_backups()] == [previous["name"]]


def test_supplies_and_mismatched_material(client):
    resin = client.post("/api/materials", json={"name": "Grey", "kind": "resin"}).json()
    client.post(
        "/api/consumables", json={"name": "Tape", "unit": "cm", "per_print_fdm": 4, "quantity": 6}
    ).raise_for_status()
    client.post(
        "/api/queue", json={"name": "X", "kind": "fdm", "quantity": 2, "material_id": resin["id"]}
    ).raise_for_status()
    result = client.get("/api/insights").json()
    assert result["supplies"][0]["demand"] == 8
    assert result["conflicts"][0]["name"] == "X"
