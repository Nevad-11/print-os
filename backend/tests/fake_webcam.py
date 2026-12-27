"""A network camera as found in workshops: an endless MJPEG stream over HTTP, whose images say more than the picture
(comment and EXIF with its address and serial number). For tests, and for development without a camera:

    python -m tests.fake_webcam --port 8081
"""
from __future__ import annotations

import argparse
import io
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET = "serial CAM-0042 at 192.168.1.80"
CORNERS = ((200, 30, 30), (30, 160, 30), (30, 60, 200), (220, 200, 40))        # top left, top right, bottom left, bottom right


def image(n: int = 0, size: tuple[int, int] = (1600, 900), dark: bool = False) -> bytes:
    from PIL import Image, ImageDraw
    w, h = size
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for i, colour in enumerate(CORNERS):
        x, y = (i % 2) * w // 2, (i // 2) * h // 2
        d.rectangle((x, y, x + w // 2, y + h // 2), fill=colour)
    x = w // 4 + (n * 40) % (w // 2)                                              # something that moves
    d.ellipse((x, h // 2 - 60, x + 120, h // 2 + 60), fill=(250, 250, 250))
    if dark:
        d.rectangle((0, 0, w, h), fill=(3, 3, 3))
    exif = Image.Exif()
    exif[0x010E] = SECRET
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92, comment=SECRET.encode(), exif=exif)
    return out.getvalue()


class FakeWebcam:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, size: tuple[int, int] = (1600, 900)) -> None:
        self.images = [image(n, size) for n in range(20)]
        self.watching = self.asked = 0             # streams open now, streams asked since the start
        self.status, self.gap = 200, 0.1
        self.frozen = False                        # connected, but nothing comes
        self.dark = False                          # something hides the lens (POST /dark, POST /light)
        me, black = self, image(0, size, dark=True)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                me.asked += 1
                self.send_response(me.status)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=cam")
                self.end_headers()
                if me.status != 200:
                    return
                me.watching += 1
                try:
                    for n in range(10 ** 9):
                        while me.frozen:
                            time.sleep(0.05)
                        self.wfile.write(b"--cam\r\nContent-Type: image/jpeg\r\n\r\n" + (black if me.dark else me.images[n % len(me.images)]) + b"\r\n")
                        time.sleep(me.gap)
                except OSError:
                    pass
                finally:
                    me.watching -= 1

            def do_POST(self) -> None:  # noqa: N802
                me.dark = self.path == "/dark"
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://{host}:{self.server.server_address[1]}/stream"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8081)
    a = ap.parse_args()
    print(f"simulated camera on {FakeWebcam(a.host, a.port).url}", flush=True)
    threading.Event().wait()
