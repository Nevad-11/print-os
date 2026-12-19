"""Platform helpers: tools found on macOS / Linux, AVFoundation camera list."""
import os
import stat
import sys

import pytest

from printos.camera.ffmpeg import parse_avfoundation
from printos.core import config


def test_avfoundation_device_list():
    text = """[AVFoundation indev @ 0x7f8] AVFoundation video devices:
[AVFoundation indev @ 0x7f8] [0] FaceTime HD Camera
[AVFoundation indev @ 0x7f8] [1] USB Camera C270
[AVFoundation indev @ 0x7f8] [2] Capture screen 0
[AVFoundation indev @ 0x7f8] AVFoundation audio devices:
[AVFoundation indev @ 0x7f8] [0] MacBook Pro Microphone
"""
    assert parse_avfoundation(text) == [{"id": "0", "label": "FaceTime HD Camera"}, {"id": "1", "label": "USB Camera C270"}]


@pytest.mark.skipif(sys.platform == "win32", reason="no effect on Windows")
def test_tool_folders_added_to_a_minimal_path(tmp_path, monkeypatch):
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    config.extend_tool_path()
    parts = os.environ["PATH"].split(os.pathsep)
    assert parts[:2] == ["/usr/bin", "/bin"] and str(tmp_path / ".local" / "bin") in parts
    config.extend_tool_path()   # no duplicates
    assert os.environ["PATH"].split(os.pathsep).count(str(tmp_path / ".local" / "bin")) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="executable bit")
def test_versioned_calculix_found(tmp_path, monkeypatch):
    from printos.simulation import fea
    monkeypatch.setattr(fea, "get_setting", lambda *a, **k: {})
    exe = tmp_path / "ccx_2.23"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "ccx_notes.txt").write_text("")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert fea.ccx_path() == str(exe)


def test_windowed_backend_initializes_uvicorn():
    """Configure logging in a child process so pytest's own streams are untouched."""
    import subprocess
    from pathlib import Path
    script = """
import sys
sys.stdout = sys.stderr = None
from run_backend import ensure_standard_streams
ensure_standard_streams()
import uvicorn
uvicorn.Config("printos.main:create_app", factory=True, access_log=False)
"""
    subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                   check=True, timeout=30)
