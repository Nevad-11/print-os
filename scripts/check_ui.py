"""Run after the frontend build with Playwright and Chromium. Uses an isolated temporary workshop."""

import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(url, token, directory):
    def request(path, **body):
        req = Request(
            url + "/api/" + path,
            json.dumps(body).encode() if body else None,
            {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with urlopen(req, timeout=5) as response:
            return json.load(response)

    for _ in range(100):
        try:
            request("health")
            break
        except OSError:
            time.sleep(0.1)
    printer = request("printers", name="MK4", kind="fdm", build_x=250, build_y=210, build_z=200)
    request("profiles", name="MK4 profile", printer_id=printer["id"], params={})
    request("profiles", name="Generic", params={})
    request("prints", name="MK4 print", printer_id=printer["id"], status="success")
    request("prints", name="Other print", status="success")
    request("queue", name="Fixture", printer_id=printer["id"])
    request("consumables", name="Tape", unit="cm", per_print_fdm=5, quantity=2)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=shutil.which("chromium"), args=["--enable-unsafe-swiftshader"]
        )
        p = browser.new_page(locale="fr-FR", viewport={"width": 1440, "height": 920})
        p.set_default_timeout(12000)
        errors = []
        p.on("pageerror", lambda exc: errors.append(str(exc)))
        p.goto(url + "/?token=" + token)

        def click(text):
            p.get_by_text(text, exact=True).filter(visible=True).first.click()

        click("Personnaliser")
        first = p.locator(".board > section").first.locator(".stat").count()
        assert first == 4
        click("Descendre")
        click("Terminer")
        p.reload()
        p.locator(".board > section").nth(1).locator(".stat").first.wait_for()
        p.goto(url + "/#/settings/general")
        p.get_by_label("HEX", exact=True).fill("#337955")
        click("Mode compact")
        p.reload()
        p.locator("html.dense[data-custom]").wait_for()
        assert p.get_by_label("HEX", exact=True).input_value() == "#337955"
        p.goto(url + "/#/control")
        p.locator(".nav a.active[href='#/printers']").wait_for()
        assert p.locator(".nav a[href='#/control'], .nav a[href='#/notifications']").count() == 0
        p.locator(".fleet .card").wait_for()
        click("Mode ferme")
        assert p.get_by_text("Libres (0)", exact=True).is_visible()
        p.locator(".machine-photo").wait_for()
        p.locator(".fleet input[type=file]").first.set_input_files(str(ROOT / "frontend/public/icon-192.png"))
        p.locator(".machine-photo img").wait_for()
        p.reload()
        p.locator(".machine-photo img").wait_for()
        click("Journal")
        p.locator('[role="tab"][aria-selected="true"]').filter(has_text="Journal").wait_for()
        click("Vue d'ensemble")
        p.locator('a[href="#/prints?printer=1"]').click()
        p.get_by_text("MK4 print", exact=True).wait_for()
        assert not p.get_by_text("Other print", exact=True).is_visible()
        filters = p.locator(".page-slot:not([hidden]) select")
        filters.first.select_option("success")
        filters.nth(1).select_option("")
        p.get_by_text("Other print", exact=True).wait_for()
        assert filters.first.input_value() == "success"
        p.go_back()
        p.wait_for_url("**/#/prints?printer=1")
        p.go_back()
        p.locator('a[href="#/inventory/profiles?printer=1"]').click()
        p.get_by_text("MK4 profile", exact=True).wait_for()
        assert not p.get_by_text("Generic", exact=True).is_visible()
        p.locator(".page-slot:not([hidden]) select").first.select_option("")
        p.get_by_text("Generic", exact=True).wait_for()
        p.locator(".topbar .inbox").click()
        p.locator(".page-slot:not([hidden]) h1").filter(has_text="Notifications").wait_for()
        p.keyboard.press("g")
        p.keyboard.press("c")
        p.locator(".fleet .card").wait_for()
        p.goto(url + "/#/inventory")
        p.locator("summary").filter(has_text="Besoins de la file").click()
        p.get_by_text("−3 cm", exact=True).wait_for()
        p.goto(url + "/#/assistant")
        click("Démarrer une conversation")
        click("Diagnostic photo")
        assert "photo" in p.locator(".composer textarea").input_value()
        p.goto(url + "/#/settings/backups")
        click("Sauvegarder maintenant")
        click("Vérifier")
        p.goto(url + "/#/studio")
        mesh = b"v 0 0 0\nv 20 0 0\nv 0 20 0\nv 0 0 20\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n"
        p.locator('.studio input[accept*=".stl"]').first.set_input_files(
            [{"name": name + ".obj", "mimeType": "text/plain", "buffer": mesh} for name in ("left", "right")]
        )
        p.locator(".scene-item").nth(1).wait_for()
        p.locator(".studio-panel select").first.select_option(str(printer["id"]))
        click("Placement automatique")
        click("X+")
        click("Annuler")
        click("Rétablir")
        with p.expect_download() as download:
            click("Exporter le plateau STL")
        path = directory / "plate.stl"
        download.value.save_as(path)
        assert path.stat().st_size == 84 + 8 * 50
        p.set_viewport_size({"width": 390, "height": 844})
        for route in ["dashboard", "printers", "control", "queue", "assistant", "settings/general"]:
            p.goto(url + "/#/" + route)
            p.wait_for_timeout(450)
            assert p.locator(".mobile-tabs").is_visible()
            assert p.locator(".content").evaluate("e=>e.scrollWidth<=e.clientWidth+1"), route
        assert not errors, errors
        browser.close()
        print("PrintOS browser checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        token = secrets.token_urlsafe(24)
        python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        proc = subprocess.Popen(
            [
                str(python) if python.exists() else sys.executable,
                "-m",
                "printos.main",
                "--port",
                str(port),
                "--token",
                token,
                "--data-dir",
                tmp,
            ],
            cwd=ROOT / "backend",
            env={**os.environ, "PRINTOS_LANG": "fr", "PRINTOS_DISABLE_KEYRING": "1"},
        )
        try:
            check(f"http://127.0.0.1:{port}", token, Path(tmp))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
