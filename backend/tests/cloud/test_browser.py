"""The first path of PRINT OS Cloud, in Chromium, against the real service, the real Bridge and a simulated printer
that the Bridge finds by itself on the network (browser_path.cjs). Skipped without Node, Playwright or the built interface."""
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from .fake_moonraker import FakeMoonraker
from .test_bridge_process import BACKEND, cloud  # noqa: F401 - fixture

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
