"""The first path of PRINT OS Cloud, in Chromium, against the real service, the real Bridge and a simulated printer
that the Bridge finds by itself on the network (browser_path.cjs). Skipped without Node, Playwright or the built interface."""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from PIL import Image

from tests.fake_webcam import FakeWebcam
from tests.test_slicing import cube

from .fake_moonraker import FakeMoonraker
from .test_assistant import Model
from .test_bridge_process import CALCULIX, BACKEND, cloud, eventually, orca  # noqa: F401 - fixture
from .fake_stripe import KEY, SECRET, FakeStripe, sign
from .test_desktop_bridge import desktop  # noqa: F401 - fixture


SCRIPT = Path(__file__).with_name("browser_path.cjs")


def _ready() -> bool:
    node = shutil.which("node")
    return bool(node and (BACKEND.parent / "frontend" / "dist-cloud" / "cloud.html").exists()
                and subprocess.run([node, "-e", "require('playwright')"], cwd=SCRIPT.parent, capture_output=True).returncode == 0)


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_first_path_in_a_browser(cloud, tmp_path):  # noqa: F811
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))                        # nothing is sent: only tells which address the network uses
        address = s.getsockname()[0]
    try:
        printer = FakeMoonraker(address, 7125, seconds=7200)
    except OSError:
        pytest.skip("port 7125 is in use on this computer")
    printer.print("support_etagere.gcode")
    r = subprocess.run(["node", str(SCRIPT)], capture_output=True, text=True, timeout=240,
                       env=os.environ | {"URL": cloud.url, "PYTHON": sys.executable, "BRIDGE_DIR": str(tmp_path / "bridge")})
    printer.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert printer.orders == ["pause", "resume"]
    assert address not in r.stdout and "Traceback" not in cloud.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_associating_the_desktop_application(cloud, desktop):  # noqa: F811
    printer = FakeMoonraker(seconds=7200)
    printer.print("support_etagere.gcode")
    desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).raise_for_status()

    def add(path, **body):
        r = desktop.http.post(path, json=body)
        r.raise_for_status()
        return r.json()["id"]
    pla = add("/materials", kind="filament", name="PLA Noir", brand="Prusa", quantity=1000, price=25, package_size=1000)
    model = desktop.http.post("/models", files={"file": ("crochet.stl", cube(20))}, data={"name": "Crochet mural"}).json()["id"]
    for name in ("Boîtier", "Crochet"):
        done = add("/prints", name=name, status="success", printer_id=1, material_id=pla, material_used=120, started_at=1_790_000_000, duration_s=5400, **({"model_id": model} if name == "Crochet" else {}))
    picture = io.BytesIO()
    Image.new("RGB", (1200, 900), (30, 160, 30)).save(picture, "JPEG")
    desktop.http.post(f"/prints/{done}/photos", files={"file": ("a.jpg", picture.getvalue())}, data={"caption": "Dessous"}).raise_for_status()
    add("/memory", content="Buse de 0,6 sur la Neptune", category="atelier")
    add("/maintenance/tasks", printer_id=1, name="Buse", metric="hours", interval=200)
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_desktop.cjs"))], capture_output=True, text=True, timeout=150,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    printer.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_queue_in_a_browser(cloud, desktop, tmp_path):  # noqa: F811
    printer = FakeMoonraker(seconds=7200)
    receive = printer.receive
    printer.receive = lambda *a: (time.sleep(4), receive(*a))[1]           # long enough to be watched
    desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).raise_for_status()
    (tmp_path / "files").mkdir()
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_queue.cjs"))], capture_output=True, text=True, timeout=150,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t", "PRINTER": printer.url, "FILES": str(tmp_path / "files")})
    printer.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_library_in_a_browser(cloud, tmp_path):  # noqa: F811
    (tmp_path / "files").mkdir()
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_library.cjs"))], capture_output=True, text=True, timeout=150,
                       env=os.environ | {"URL": cloud.url, "FILES": str(tmp_path / "files")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_automations_in_a_browser(cloud):  # noqa: F811
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_automations.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"URL": cloud.url, "LOG": str(cloud.log)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_camera_in_a_browser(cloud, desktop):  # noqa: F811
    printer, webcam = FakeMoonraker(seconds=7200), FakeWebcam()
    printer.webcam = webcam.url
    desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).raise_for_status()
    printer.print("support_etagere.gcode")
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_cameras.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    printer.close()
    webcam.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()
    assert webcam.url.split("//")[1] not in cloud.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_timelapses_in_a_browser(cloud, desktop):  # noqa: F811
    printer, webcam = FakeMoonraker(seconds=7200), FakeWebcam()
    printer.webcam = webcam.url
    pr = desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).json()
    desktop.http.put(f"/printers/{pr['id']}/camera", json={"timelapse": {"interval_s": 1, "fps": 10}}).raise_for_status()
    printer.print("support_etagere.gcode")
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_timelapses.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    printer.close()
    webcam.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()
    assert webcam.url.split("//")[1] not in cloud.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_failure_watch_in_a_browser(cloud, desktop):  # noqa: F811
    printer, webcam = FakeMoonraker(seconds=2400, layers=2400), FakeWebcam()       # one layer per second
    printer.webcam = webcam.url
    pr = desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).json()
    desktop.http.put(f"/printers/{pr['id']}/camera", json={"rotate": 90}).raise_for_status()
    printer.print("support_etagere.gcode")
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_watch.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t", "CAMERA": webcam.url.rsplit("/", 1)[0]})
    printer.close()
    webcam.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()
    assert webcam.url.split("//")[1] not in cloud.text()


@pytest.mark.skipif(not _ready() or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_machines_in_a_browser(cloud, desktop):  # noqa: F811
    printer = FakeMoonraker(seconds=2400)
    printer.files = {"boite.gcode": b"G28\n", "vieux.gcode": b"G28\n"}
    desktop.http.post("/printers", json={"name": "Neptune 4", "kind": "fdm", "connection": {"type": "moonraker", "base_url": printer.url}}).raise_for_status()
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_machines.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    printer.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert printer.orders == ["delete vieux.gcode", "start boite.gcode"] and "PARK" in printer.scripts and printer.targets["extruder"] == 200
    assert "Traceback" not in cloud.text() + desktop.text() and printer.url.split("//")[1] not in cloud.text()


@pytest.mark.skipif(not _ready() or sys.platform == "win32" or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, `npm run build` and `npm run build:cloud`")
def test_slicing_in_a_browser(cloud, desktop, tmp_path):  # noqa: F811
    printer = FakeMoonraker(seconds=2400)
    desktop.stop()
    desktop.env |= {"PRINTOS_ORCA_PATH": orca(tmp_path), "FAKE_ORCA_DELAY": "1.5"}
    desktop.start()
    desktop.ready()
    desktop.http.post("/printers", json={"name": "Acme One", "kind": "fdm", "manufacturer": "Acme", "model": "One", "build_x": 200, "build_y": 200, "build_z": 180,
                                         "connection": {"type": "moonraker", "base_url": printer.url}}).raise_for_status()
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_slicing.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    printer.close()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()


@pytest.mark.skipif(not _ready() or sys.platform == "win32" or not CALCULIX or not (BACKEND.parent / "frontend" / "dist" / "index.html").exists(),
                    reason="needs Node, Playwright, gmsh, CalculiX, `npm run build` and `npm run build:cloud`")
def test_simulation_in_a_browser(cloud, desktop):  # noqa: F811
    base = str(desktop.http.base_url).split("/api")[0]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_simulation.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "DESKTOP": f"{base}/?token=t"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() + desktop.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_assistant_in_a_browser(cloud):  # noqa: F811
    cloud.stop()
    cloud.env |= {"PRINTOS_CLOUD_PRIVATE_WEBHOOKS": "true",                              # the model is on this computer
                  "OPENAI_ORG_ID": "org-of-the-service", "OPENAI_API_KEY": "sk-of-the-service"}
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service started")
    model = Model()
    model.script = ["ok", [("list_materials", {})], [("update_material_stock", {"material_id": 1, "delta": 1000, "reason": "livraison"})],
                    "Le stock est à jour : **1 120 g** de PETG noir.", "Commandez du PLA : il en reste peu."]
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_assistant.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"URL": cloud.url, "LOG": str(cloud.log), "MODEL": model.url})
    model.server.shutdown()
    assert r.returncode == 0, r.stdout + r.stderr
    assert {(x["key"], x["org"]) for x in model.seen if "model" in x} == {("Bearer sk-cle-tres-secrete-4242", None)}      # the account of the workspace, no other
    assert "Traceback" not in cloud.text() and "sk-cle-tres" not in cloud.text() and "livraison" not in cloud.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_subscription_in_a_browser(cloud):  # noqa: F811
    stripe = FakeStripe()
    cloud.stop()
    cloud.env |= {"PRINTOS_CLOUD_STRIPE_SECRET_KEY": KEY, "PRINTOS_CLOUD_STRIPE_WEBHOOK_SECRET": SECRET, "PRINTOS_CLOUD_STRIPE_API": stripe.url,
                  "PRINTOS_CLOUD_STRIPE_PRICES": "pro=price_pro_month,pro=price_pro_year,business=price_business"}
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service started")

    def becomes(what):
        """The subscription changes at Stripe, which says so."""
        sub = next(iter(stripe.subs.values()))
        sub |= {"cancel_at_period_end": True} if what == "ending" else {"status": what}
        body = json.dumps(stripe.event("customer.subscription.updated", sub)).encode()
        httpx.post(cloud.url + "/api/billing/webhook", content=body, headers={"stripe-signature": sign(body)}).raise_for_status()
    stripe.asked = becomes
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_billing.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "STRIPE": stripe.url, "LOG": str(cloud.log)})
    stripe.stop()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text() and KEY not in cloud.text() and SECRET not in cloud.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_account_protection_in_a_browser(cloud):  # noqa: F811
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_account.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url, "LOG": str(cloud.log)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text()


@pytest.mark.skipif(not _ready(), reason="needs Node, Playwright and `npm run build:cloud`")
def test_notifications_on_a_device_in_a_browser(cloud):  # noqa: F811
    from printos_cloud.webpush import new_key
    cloud.stop()
    cloud.env |= {"PRINTOS_CLOUD_PUSH_KEY": new_key(), "PRINTOS_CLOUD_DEFAULT_PLAN": "business", "PRINTOS_CLOUD_PRIVATE_WEBHOOKS": "true"}      # the push service of the test is on this computer
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service started")
    r = subprocess.run(["node", str(SCRIPT.with_name("browser_push.cjs"))], capture_output=True, text=True, timeout=110,
                       env=os.environ | {"CLOUD": cloud.url})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in cloud.text()
