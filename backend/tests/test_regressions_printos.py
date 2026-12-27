"""Regression tests for the PRINT OS 1.9.0 workshop review."""

import time

import pytest

from tests.test_autostart import _setup, _connected, MON_18H


def _impression(client):
    machine = client.post("/api/printers", json={"name": "Test", "kind": "resin"}).json()
    mat = client.post(
        "/api/materials",
        json={"name": "Test", "kind": "resin", "quantity": 1000, "price": 40, "package_size": 1000},
    ).json()
    job = client.post(
        "/api/prints",
        json={"name": "Pièce", "printer_id": machine["id"], "material_id": mat["id"], "status": "printing"},
    ).json()
    return tuple(
        f"/api/{table}/{obj['id']}" for table, obj in [("prints", job), ("printers", machine), ("materials", mat)]
    )


def test_heures_apres_correction_du_resultat(client):
    job, machine, _ = _impression(client)
    assert client.patch(job, json={"status": "success", "duration_s": 7200}).is_success
    assert client.get(machine).json()["hours_used"] == 2
    assert client.patch(job, json={"status": "failed"}).is_success
    assert client.get(machine).json()["hours_used"] == 2


def test_correction_consommation(client):
    job, _, mat = _impression(client)
    assert client.patch(job, json={"status": "success", "material_used": 40}).is_success
    assert client.get(mat).json()["quantity"] == 960
    assert client.patch(job, json={"material_used": 60}).is_success
    assert client.get(job).json()["material_used"] == 60
    assert client.get(mat).json()["quantity"] == 940


def test_stock_apres_erreur_ecriture(client, monkeypatch):
    from printos.modules import services

    job, _, mat = _impression(client)

    def panne(*args, **kwargs):
        raise OSError("Panne simulée avant écriture")

    with monkeypatch.context() as m:
        m.setattr(services, "adjust_stock", panne)
        assert client.patch(job, json={"status": "success", "material_used": 40}).status_code == 503
        assert client.get(job).json()["status"] == "printing"
        assert not client.get(job).json()["stock_deducted"]
    assert client.patch(job, json={"status": "success", "material_used": 40}).is_success
    assert client.get(mat).json()["quantity"] == 960


def test_estimation_apres_remplacement(client):
    it = client.post("/api/queue", json={"name": "Test", "kind": "fdm"}).json()
    url = f"/api/queue/{it['id']}/file"
    a = client.post(url, files={"file": ("a.gcode", b";TIME:7200\n")}).json()
    assert a["duration_estimate_s"] == 7200
    b = client.post(url, files={"file": ("b.gcode", b"; sans estimation\n")}).json()
    assert b["duration_estimate_s"] is None


def _programmer(client):
    from printos.modules import autostart

    p, it = _setup(client)
    _connected(client, p)
    url = f"/api/queue/{it['id']}/file"
    assert client.post(url, files={"file": ("a.gcode", b"; A\n")}).is_success
    autostart.set_mode(p["id"], "confirm")
    entry = autostart.program(p["id"], it["id"], MON_18H + 3600, plate_confirmed=True, now=MON_18H)
    return entry, url


def test_remplacement_apres_confirmation(client, launchable):
    from printos.modules import autostart, registry

    entry, url = _programmer(client)
    rep = client.post(url, files={"file": ("b.gcode", b"; B\n")})
    assert rep.status_code == 409
    assert client.delete(url).status_code == 409
    assert client.patch(url[:-5], json={"printer_id": None}).status_code == 409
    assert registry.queue_items.get(entry["item_id"])["file_name"] == "a.gcode"
    assert autostart.cancel(entry["id"])
    assert client.post(url, files={"file": ("a.gcode", b"; B")}).is_success
    autostart.Starter().tick(now=entry["start_at"])
    assert not launchable["launched"]


def test_restauration_ne_rearme_pas_un_depart_annule(client, launchable):
    from printos.modules import autostart, backup
    from printos.core.config import get_settings

    entry, _ = _programmer(client)
    archive = get_settings().backups_dir / backup.create_backup()["name"]
    assert autostart.cancel(entry["id"])
    assert not autostart.schedule()
    backup.restore(archive)
    autostart.Starter().tick(now=entry["start_at"])
    assert launchable["launched"] == []


def test_same_name_and_size_but_changed_contents(client, launchable):
    from printos.modules import autostart, printqueue, registry

    entry, _ = _programmer(client)
    path = printqueue.stored_file(registry.queue_items.get(entry["item_id"]))
    path.write_bytes(b"; B\n")
    assert autostart.Starter().tick(now=entry["start_at"])["dropped"] == 1
    assert not launchable["launched"] and not autostart.schedule()


def test_restore_disables_fully_automatic_mode(client, launchable):
    from printos.modules import autostart, backup
    from printos.core.config import get_settings

    entry, _ = _programmer(client)
    pid = entry["printer_id"]
    autostart.set_mode(pid, "auto")
    auto = autostart.program(pid, entry["item_id"], entry["start_at"], now=MON_18H)
    archive = get_settings().backups_dir / backup.create_backup()["name"]
    assert autostart.cancel(auto["id"])
    assert autostart.mode_of(pid) == "off"
    backup.restore(archive)
    assert autostart.mode_of(pid) == "off"
    autostart.Starter().tick(now=entry["start_at"])
    assert not launchable["launched"] and not autostart.schedule()


def test_cost_stock_printer_changes_and_reopening(client):
    job, machine, mat = _impression(client)
    other = client.post("/api/printers", json={"name": "Other", "kind": "resin", "hours_used": 12}).json()
    other_mat = client.post("/api/materials", json={"name": "Other", "kind": "resin", "quantity": 100}).json()
    assert client.patch(job, json={"status": "success", "duration_s": 7200, "material_used": 40}).is_success
    done = client.patch(job, json={"duration_s": 3600, "material_used": 60}).json()
    assert done["cost"]["total_cost"] == pytest.approx(2.4)
    assert client.get(machine).json()["hours_used"] == 1
    assert client.post(job + "/cost", json={"electricity_price_kwh": 0.2}).is_success
    change = {"printer_id": other["id"], "material_id": other_mat["id"]}
    for _ in range(2):
        assert client.patch(job, json=change).json()["cost"]["stale"]
    assert client.get("/api/stats?days=7").json()["recorded_cost"] == 0
    assert client.get(machine).json()["hours_used"] == 0
    assert client.get(mat).json()["quantity"] == 1000
    assert client.get(f"/api/printers/{other['id']}").json()["hours_used"] == 13
    assert client.get(f"/api/materials/{other_mat['id']}").json()["quantity"] == 40
    assert client.patch(job, json={"status": "printing"}).is_success
    assert client.get(f"/api/printers/{other['id']}").json()["hours_used"] == 12
    assert client.get(f"/api/materials/{other_mat['id']}").json()["quantity"] == 100


def test_manual_estimate_survives_replacement_and_removal(client):
    it = client.post("/api/queue", json={"name": "Part", "kind": "fdm", "duration_estimate_s": 123}).json()
    url = f"/api/queue/{it['id']}/file"
    for data in (b";TIME:7200\n", b"; no estimate"):
        assert client.post(url, files={"file": ("part.gcode", data)}).json()["duration_estimate_s"] == 123
    assert client.delete(url).json()["duration_estimate_s"] == 123


@pytest.mark.parametrize("event", ["ok", "modified", "disabled", "offline"])
def test_async_transfer_requires_confirmation_from_monitor(client, monkeypatch, event):
    """Run the actual transfer job with fake printer operations including the final start."""
    from printos.modules import autostart, registry, services
    from printos.core.jobs import jobs
    from printos.printers.monitor import monitor
    from tests.conftest import drain

    p, it = _setup(client)
    _connected(client, p)
    pid = p["id"]
    starts = []
    state = {"online": True, "state": "idle"}

    class Ops:
        can_start = can_upload = True
        formats = ["gcode"]

        def upload(self, path, target, progress, cancelled):
            if event == "modified":
                path.write_bytes(b"; different")
            elif event == "disabled":
                autostart.set_mode(pid, "off")
            elif event == "offline":
                state["online"] = False
            return {"path": target}

        def start(self, path):
            starts.append(path)
            return True

    monkeypatch.setattr(monitor, "status", lambda _: state)
    monkeypatch.setattr(monitor, "file_ops", lambda _: Ops())
    assert client.post(f"/api/queue/{it['id']}/file", files={"file": ("a.gcode", b"; test")}).is_success
    autostart.set_mode(pid, "confirm")
    now = time.time()
    autostart.program(pid, it["id"], now, plate_confirmed=True, now=now)
    assert autostart.Starter().tick(now=now)["started"] == 1
    job = next(j for j in jobs.list() if j.kind == "send" and j.created_at >= now)
    deadline = time.monotonic() + 10
    while job.status in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.02)

    def titles():
        return [n["title"] for n in client.get("/api/notifications").json()["items"]]

    assert not any("lancée automatiquement" in t for t in titles())
    current = registry.queue_items.get(it["id"])
    if event == "ok":
        assert job.status == "done" and starts == ["a.gcode"]
        assert current["status"] == "launching"
        services.update_print(current["current_print_id"], {"status": "printing"}, actor="monitor")
        drain()
        assert registry.queue_items.get(it["id"])["status"] == "printing"
        assert any("lancée automatiquement" in t for t in titles())
    else:
        assert job.status == "error" and not starts and current["status"] == "queued"
        assert any("Échec du lancement" in t for t in titles())


def test_remote_path_alone_cannot_be_armed(client, launchable):
    from printos.modules import autostart, registry

    p, it = _setup(client)
    _connected(client, p)
    registry.queue_items.update(it["id"], {"printer_file": "old.gcode", "printer_file_printer_id": p["id"]})
    autostart.set_mode(p["id"], "confirm")
    with pytest.raises(autostart.AutostartError, match="fichier"):
        autostart.program(p["id"], it["id"], MON_18H + 3600, plate_confirmed=True, now=MON_18H)
    assert not autostart.schedule()


def test_refund_never_exceeds_actual_debit(client):
    job, _, mat = _impression(client)
    assert client.patch(job, json={"status": "success", "material_used": 1100}).is_success
    assert client.get(mat).json()["quantity"] == 0
    assert client.patch(job, json={"material_used": 0}).is_success
    assert client.get(mat).json()["quantity"] == 1000


def test_odd_layer_counts_do_not_reach_the_counters(client):
    """The maintenance counters add these numbers up: a person is told, a machine's print is recorded without them."""
    from printos.modules import maintenance, services
    p = client.post("/api/printers", json={"name": "Couches", "kind": "resin"}).json()
    for bad in ("beaucoup", -3, 1e300, [1]):
        r = client.post("/api/prints", json={"name": "x", "status": "success", "printer_id": p["id"], "params": {"layers_printed": bad}})
        assert r.status_code == 400 and "layers_printed" in r.json()["detail"], (bad, r.text)
        rec = services.create_print({"name": "x", "status": "success", "printer_id": p["id"], "params": {"auto": True, "layer_total": bad, "layers_printed": 12}}, actor="monitor")
        assert rec["params"] == {"auto": True, "layers_printed": 12}
    assert maintenance.counters(p["id"])["layers"] == 48
    r = client.post("/api/materials", content='{"kind": "resin", "name": "infinie", "quantity": 1e400}', headers={"Content-Type": "application/json"})
    assert r.status_code in (400, 422) and client.get("/api/materials").status_code == 200


def test_two_files_of_the_same_name_sent_together(client):
    """Both used one temporary file named after the file name: each could end up with the other's content."""
    import hashlib
    from concurrent.futures import ThreadPoolExecutor
    contents = [bytes([i]) * 3_000_000 for i in range(6)]
    with ThreadPoolExecutor(6) as pool:
        made = list(pool.map(lambda b: client.post("/api/models", files={"file": ("piece.stl", b)}).json(), contents))
    for m, b in zip(made, contents):
        assert m["sha256"] == hashlib.sha256(b).hexdigest()
        assert client.get(f"/api/models/{m['id']}/file").content == b


def test_files_follow_their_records(client):
    from printos.core.config import get_settings
    s = get_settings()

    def kept(folder):
        return sorted(p.name for p in folder.rglob("*") if p.is_file())
    one, two = (client.post("/api/models", files={"file": (n, b"solid x\nendsolid x\n")}).json() for n in ("a.stl", "b.stl"))
    client.put(f"/api/models/{one['id']}/thumbnail", content=b"\x89PNG\r\n\x1a\n")
    assert len(kept(s.files_dir)) == 1 and kept(s.thumbs_dir) == [f"model-{one['id']}.png"]
    client.delete(f"/api/models/{one['id']}")               # the other entry still needs the file
    assert client.get(f"/api/models/{two['id']}/file").status_code == 200 and kept(s.thumbs_dir) == []
    client.delete(f"/api/models/{two['id']}")
    assert kept(s.files_dir) == []
    p = client.post("/api/prints", json={"name": "Pièce", "status": "success"}).json()
    photos = [client.post(f"/api/prints/{p['id']}/photos", files={"file": ("p.jpg", b"\xff\xd8")}).json() for _ in range(2)]
    assert client.post("/api/prints/999/photos", files={"file": ("p.jpg", b"\xff\xd8")}).status_code == 404
    assert len(kept(s.photos_dir)) == 2
    client.delete(f"/api/photos/{photos[0]['id']}")
    (s.photos_dir / photos[1]["path"]).rename(s.photos_dir / "ailleurs.jpg")
    assert client.get(f"/api/photos/{photos[1]['id']}").status_code == 404      # said plainly, not an error 500
    (s.photos_dir / "ailleurs.jpg").rename(s.photos_dir / photos[1]["path"])
    client.delete(f"/api/prints/{p['id']}")
    assert kept(s.photos_dir) == []


def test_open_screens_hear_about_the_library(client):
    """A model added from the 3D Studio, or its picture, did not show in a library already open."""
    from printos.core.events import bus
    q = bus.open_stream()
    try:
        def heard():
            return [m["payload"]["model_id"] for m in iter(lambda: q.get_nowait() if q.qsize() else None, None) if m.get("name") == "library.changed"]
        mid = client.post("/api/models", files={"file": ("a.stl", b"solid x\nendsolid x\n")}).json()["id"]
        assert heard() == [mid]
        client.put(f"/api/models/{mid}/thumbnail", content=b"\x89PNG\r\n\x1a\n")
        assert heard() == [mid]
        client.delete(f"/api/models/{mid}")
        assert heard() == [mid]
        assert client.post("/api/models", files={"file": ("a.exe", b"x")}).status_code == 400 and heard() == []
    finally:
        bus.close_stream(q)
