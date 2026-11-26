"""Live camera relay and timelapses, against real HTTP MJPEG / snapshot / RTSP sources."""
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from .conftest import TOKEN
from .test_sdcp_and_mesh import FakeMainboard

RTSP_SERVER = r'''
import sys, gi
gi.require_version("Gst", "1.0"); gi.require_version("GstRtspServer", "1.0")
from gi.repository import Gst, GstRtspServer, GLib
Gst.init(None)
s = GstRtspServer.RTSPServer(); s.set_service(sys.argv[1])
f = GstRtspServer.RTSPMediaFactory()
f.set_launch("( videotestsrc is-live=true pattern=ball ! video/x-raw,width=640,height=480,framerate=15/1 "
             "! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=15 ! rtph264pay name=pay0 pt=96 )")
f.set_shared(True)
s.get_mount_points().add_factory("/live", f)
s.attach(None)
print("ready", flush=True)
GLib.MainLoop().run()
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def jpeg_frames(tmp_path_factory):
    from printos.camera.ffmpeg import ffmpeg_exe
    exe = ffmpeg_exe()
    if not exe:
        pytest.skip("FFmpeg indisponible")
    d = tmp_path_factory.mktemp("frames")
    subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                    "-frames:v", "20", str(d / "f%02d.jpg")], check=True)
    return [p.read_bytes() for p in sorted(d.glob("*.jpg"))]


@pytest.fixture(scope="module")
def mjpeg_server(jpeg_frames):
    frames = jpeg_frames

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            if self.path == "/stream":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=b0undary")
                self.end_headers()
                i = 0
                try:
                    while True:
                        f = frames[i % len(frames)]
                        self.wfile.write(b"--b0undary\r\nContent-Type: image/jpeg\r\n\r\n" + f + b"\r\n")
                        i += 1
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError):
                    return
            elif self.path == "/snap.jpg":
                f = frames[int(time.time() * 10) % len(frames)]
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(f)))
                self.end_headers()
                self.wfile.write(f)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>login</html>")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture()
def live(data_dir):
    """Real HTTP server (streaming responses need a real socket)."""
    import uvicorn
    from printos.camera.hub import hub
    from printos.camera.timelapse import timelapses
    from printos.core.events import bus
    from printos.main import create_app
    from printos.modules.automation import engine
    from printos.printers.monitor import monitor
    bus._subs.clear()
    bus.subscribe("*", engine.on_event)
    timelapses._active.clear()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    bus.start()
    timelapses.start_listening()
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}/api", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30)
    yield c
    c.close()
    timelapses.shutdown()
    hub.stop_all()
    monitor.stop_all()
    monitor.enabled = False
    bus.stop()
    server.should_exit = True
    t.join(5)


def _printer(c, camera=None, connection=None):
    p = c.post("/printers", json={"name": "Cam", "kind": "resin", "connection": connection or {"type": "none"}}).json()
    if camera:
        r = c.put(f"/printers/{p['id']}/camera", json=camera)
        assert r.status_code == 200, r.text
    return p


def _read_multipart(c, url, n_frames, timeout=20):
    """Read n JPEG frames from a multipart/x-mixed-replace response."""
    from printos.camera.hub import extract_jpegs
    got, buf = [], bytearray()
    with c.stream("GET", url, timeout=timeout) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("multipart/x-mixed-replace")
        for chunk in r.iter_bytes():
            buf += chunk
            got += extract_jpegs(buf)
            if len(got) >= n_frames:
                break
    return got


def _wait(fn, timeout=30, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("timeout")


# ------------------------------------------------------------------ unit

def test_extract_jpegs_chunked_and_exif(jpeg_frames):
    from printos.camera.hub import extract_jpegs
    # a JPEG whose APP1 segment embeds a full thumbnail (FFD8 ... FFD9) must not be split
    thumb = jpeg_frames[1]
    app1 = b"Exif\x00\x00" + thumb
    exif_jpeg = jpeg_frames[0][:2] + b"\xff\xe1" + (len(app1) + 2).to_bytes(2, "big") + app1 + jpeg_frames[0][2:]
    stream = b"garbage" + b"".join([jpeg_frames[0], exif_jpeg, jpeg_frames[2]]) + jpeg_frames[3][:500]
    buf, out = bytearray(), []
    for i in range(0, len(stream), 777):           # feed in odd-sized chunks
        buf += stream[i:i + 777]
        out += extract_jpegs(buf)
    assert out == [jpeg_frames[0], exif_jpeg, jpeg_frames[2]]
    buf += jpeg_frames[3][500:]
    assert extract_jpegs(buf) == [jpeg_frames[3]]


# ------------------------------------------------------------------ live sources

def test_mjpeg_stream_relay_and_snapshot(live, mjpeg_server, jpeg_frames):
    p = _printer(live, {"source": "url", "url": f"{mjpeg_server}/stream", "max_fps": 10})
    frames = _read_multipart(live, f"/printers/{p['id']}/camera/stream", 5)
    assert len(frames) >= 5 and all(f in jpeg_frames for f in frames)   # passed through untouched
    snap = live.get(f"/printers/{p['id']}/camera/snapshot")
    assert snap.status_code == 200 and snap.content in jpeg_frames
    info = live.get(f"/printers/{p['id']}/camera").json()
    assert info["stream"]["source_kind"] == "mjpeg"
    # two simultaneous viewers share one camera connection
    out = []
    ths = [threading.Thread(target=lambda: out.append(_read_multipart(live, f"/printers/{p['id']}/camera/stream", 3)))
           for _ in range(2)]
    [t.start() for t in ths]
    [t.join(20) for t in ths]
    assert len(out) == 2 and all(len(x) >= 3 for x in out)
    # viewers that disconnect release the camera (no ghost connection kept open)
    _wait(lambda: live.get(f"/printers/{p['id']}/camera").json()["stream"]["viewers"] == 0, 10)


def test_snapshot_url_and_bad_url(live, mjpeg_server, jpeg_frames):
    p = _printer(live, {"source": "url", "url": f"{mjpeg_server}/snap.jpg"})
    snap = live.get(f"/printers/{p['id']}/camera/snapshot")
    assert snap.status_code == 200 and snap.content in jpeg_frames
    assert live.get(f"/printers/{p['id']}/camera").json()["stream"]["source_kind"] == "snapshot"
    bad = _printer(live, {"source": "url", "url": f"{mjpeg_server}/login"})
    r = live.get(f"/printers/{bad['id']}/camera/snapshot")
    assert r.status_code == 503 and "Contenu non reconnu" in r.json()["detail"]
    none = _printer(live)
    r = live.get(f"/printers/{none['id']}/camera/snapshot")
    assert r.status_code == 503 and "Aucune caméra" in r.json()["detail"]


def test_rtsp_stream_via_ffmpeg(live):
    gi_python = shutil.which("python3.12")
    if not gi_python or subprocess.run([gi_python, "-c", "import gi"], capture_output=True).returncode:
        pytest.skip("GStreamer RTSP server indisponible")
    port = free_port()
    srv = subprocess.Popen([gi_python, "-c", RTSP_SERVER, str(port)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert srv.stdout.readline().strip() == b"ready"
        p = _printer(live, {"source": "url", "url": f"rtsp://127.0.0.1:{port}/live", "max_fps": 5,
                            "max_height": 240, "rotate": 180})
        frames = _read_multipart(live, f"/printers/{p['id']}/camera/stream", 4, timeout=40)
        assert len(frames) >= 4
        info = live.get(f"/printers/{p['id']}/camera").json()["stream"]
        assert info["source_kind"] == "ffmpeg" and info["error"] is None
        # scaled to 240 px high (JPEG SOF0 height field)
        sof = frames[-1].find(b"\xff\xc0")
        assert int.from_bytes(frames[-1][sof + 5:sof + 7], "big") == 240
    finally:
        srv.kill()


# ------------------------------------------------------------------ timelapses

def test_interval_timelapse_end_to_end(live, mjpeg_server):
    p = _printer(live, {"source": "url", "url": f"{mjpeg_server}/stream"})
    tl = live.post(f"/printers/{p['id']}/timelapses", json={"mode": "interval", "interval_s": 1, "fps": 10}).json()
    assert tl["status"] == "recording"
    assert live.post(f"/printers/{p['id']}/timelapses", json={}).status_code == 409   # one at a time
    _wait(lambda: live.get(f"/printers/{p['id']}/camera").json()["timelapse"]["frames"] >= 4, 20)
    assert live.get(f"/timelapses/{tl['id']}/frame").status_code == 200
    live.post(f"/timelapses/{tl['id']}/stop")
    row = _wait(lambda: next((t for t in live.get(f"/timelapses?printer_id={p['id']}").json()
                              if t["id"] == tl["id"] and t["status"] in ("done", "failed")), None), 60)
    assert row["status"] == "done", row
    assert row["frames"] >= 4 and row["duration_s"] == pytest.approx(row["frames"] / 10)
    v = live.get(f"/timelapses/{tl['id']}/video")
    assert v.status_code == 200 and v.headers["content-type"] == "video/mp4" and v.content[4:8] == b"ftyp"
    part = live.get(f"/timelapses/{tl['id']}/video", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100     # seekable in the player
    assert live.get(f"/timelapses/{tl['id']}/poster").status_code == 200
    assert live.delete(f"/timelapses/{tl['id']}").json() == {"deleted": tl["id"]}
    assert live.get(f"/timelapses/{tl['id']}/video").status_code == 404


def test_layer_timelapse_follows_sdcp_print(live, mjpeg_server):
    """Auto-start on print start, one frame per layer, auto-stop and encode at the end."""
    from printos.printers import adapters
    from printos.printers.monitor import monitor
    board = FakeMainboard()
    board.total = 6
    adapters.SdcpAdapter.refresh_interval = 0.6
    try:
        p = live.post("/printers", json={"name": "Saturn", "kind": "resin"}).json()
        live.put(f"/printers/{p['id']}/camera", json={
            "source": "url", "url": f"{mjpeg_server}/stream",
            "timelapse": {"auto": True, "mode": "layer", "every_n_layers": 1, "fps": 24}})
        monitor.enabled = True
        live.patch(f"/printers/{p['id']}", json={"connection": {"type": "sdcp", "host": "127.0.0.1", "port": board.port}})
        try:
            row = _wait(lambda: next((t for t in live.get(f"/timelapses?printer_id={p['id']}").json()
                                      if t["status"] in ("done", "failed")), None), 60)
        except AssertionError:
            print("TL", live.get(f"/timelapses?printer_id={p['id']}").json())
            print("PRINTS", live.get(f"/prints?printer_id={p['id']}").json())
            print("NOTIF", live.get("/notifications").json()["items"][:5])
            print("CAM", live.get(f"/printers/{p['id']}/camera").json())
            print("LIVE", live.get(f"/printers/{p['id']}").json()["live"])
            raise
        assert row["status"] == "done", row
        assert row["mode"] == "layer" and row["print_id"] is not None
        assert 3 <= row["frames"] <= 6                  # one per observed layer change
        pr = live.get(f"/prints/{row['print_id']}").json()
        assert pr["status"] == "success"
    finally:
        monitor.stop_all()
        board.close()


def test_recovery_after_crash(data_dir, jpeg_frames):
    from printos.camera.timelapse import timelapses, tl_dir
    from printos.core.db import init_db
    from printos.modules import registry
    init_db()
    p = registry.printers.create({"name": "X", "kind": "fdm"})
    row = registry.timelapses.create({"printer_id": p["id"], "name": "crash", "status": "recording", "mode": "interval",
                                      "interval_s": 5, "fps": 10, "frames": 0, "started_at": time.time()})
    d = tl_dir(row["id"]) / "frames"
    d.mkdir(parents=True)
    for i, f in enumerate(jpeg_frames[:5], start=1):
        (d / f"{i:06d}.jpg").write_bytes(f)
    from printos.core.jobs import jobs
    timelapses.recover()
    _wait(lambda: registry.timelapses.get(row["id"])["status"] in ("done", "failed"), 60)
    done = registry.timelapses.get(row["id"])
    assert done["status"] == "done" and done["frames"] == 5
    assert (tl_dir(row["id"]) / "timelapse.mp4").stat().st_size > 1000
    assert not d.exists()           # frames removed after encoding (keep_frames off)
    _ = jobs


def test_deleting_a_printer_closes_its_camera(live, mjpeg_server):
    """A viewer open on a printer that gets deleted: the stream ends and the camera connection is closed."""
    from printos.camera.hub import hub
    p = _printer(live, {"source": "url", "url": f"{mjpeg_server}/stream", "max_fps": 10})
    state = {"frames": 0, "ended": False}

    def view():
        with live.stream("GET", f"/printers/{p['id']}/camera/stream", timeout=60) as r:
            for _ in r.iter_bytes():
                state["frames"] += 1
        state["ended"] = True

    t = threading.Thread(target=view, daemon=True)
    t.start()
    _wait(lambda: state["frames"] > 3, 15)
    stream = hub.get(p["id"])
    assert live.delete(f"/printers/{p['id']}").status_code == 200
    _wait(lambda: state["ended"], 15)
    _wait(lambda: not (stream.thread and stream.thread.is_alive()), 15)
