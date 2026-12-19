"""Browser regression test against the built UI and a temporary workshop.
Run explicitly after building frontend, with Playwright and Chrome installed.
"""

import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from tests.conftest import TOKEN
from tests.test_autostart import _connected, _setup


@pytest.fixture
def browser_page(client):
    with socket.socket() as sock, sync_playwright() as pw:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        # The TestClient already owns startup and shutdown of this app.
        server = uvicorn.Server(uvicorn.Config(client.app, lifespan="off", log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(locale="fr-FR")
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            try:
                yield page, f"{url}/?token={TOKEN}#"
                assert not errors
            finally:
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)


def test_queue_history_and_restore(client, launchable, browser_page):
    from printos.modules import autostart, backup

    page, base = browser_page
    printer, item = _setup(client)
    _connected(client, printer)
    file_url = f"/api/queue/{item['id']}/file"
    assert client.post(file_url, files={"file": ("part.gcode", b"; part")}).is_success
    autostart.set_mode(printer["id"], "confirm")
    autostart.program(printer["id"], item["id"], time.time() + 3600, plate_confirmed=True)
    backup.create_backup()
    page.goto(base + "/queue")
    page.get_by_role("link", name="Départ programmé · Voir le plan").click()
    page.get_by_role("button", name="Annuler", exact=True).click()
    expect(page.get_by_text("Lancements programmés", exact=True)).to_have_count(0)
    assert not autostart.schedule()
    assert client.post(file_url, files={"file": ("new.gcode", b"; replacement")}).is_success

    mat = client.post("/api/materials", json={"name": "PLA", "kind": "filament", "quantity": 1000}).json()
    job = client.post(
        "/api/prints",
        json={
            "name": "Essai",
            "printer_id": printer["id"],
            "status": "success",
            "duration_s": 7200,
            "material_id": mat["id"],
            "material_used": 40,
        },
    ).json()
    page.goto(base + f"/prints/{job['id']}")
    page.get_by_role("button", name="Modifier", exact=True).click()
    dialog = page.get_by_role("dialog", name="Modifier la fiche")
    expect(dialog.get_by_text("Toute correction", exact=False)).to_be_visible()
    dialog.get_by_label("Matériau consommé", exact=False).fill("60")
    dialog.get_by_role("combobox", name="Statut", exact=True).select_option("failed")
    dialog.get_by_role("button", name="Enregistrer").click()
    expect(dialog).to_have_count(0)
    assert client.get(f"/api/materials/{mat['id']}").json()["quantity"] == 940
    assert client.get(f"/api/printers/{printer['id']}").json()["hours_used"] == 2

    page.goto(base + "/settings/backups")
    page.get_by_role("button", name="Restaurer", exact=True).click()
    dialog = page.get_by_role("dialog", name="Restaurer la sauvegarde")
    expect(dialog.get_by_text("Tous les départs programmés", exact=False)).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith("/restore")) as response:
        dialog.get_by_role("button", name="Restaurer", exact=True).click()
    assert response.value.ok
    assert not autostart.schedule() and not autostart.modes()
    assert not launchable["launched"]
