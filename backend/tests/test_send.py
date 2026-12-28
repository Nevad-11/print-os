"""Sending files to printers and starting prints (SDCP fake mainboard per the V3 spec; OctoPrint/Moonraker shapes)."""
import hashlib
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from .conftest import drain


class SpecBoard:
    """SDCP V3 mainboard: WebSocket commands + HTTP chunked upload, enforcing the spec's fields."""

    def __init__(self, reject_offsets: bool = False) -> None:
        from websockets.sync.server import serve
        self.files: dict[str, bytes] = {"/local/old_test.goo": b"x" * 10}
        self.partial: dict[str, bytearray] = {}
        self.upload_meta: dict[str, dict] = {}
        self.checking = False
        self.printing: str | None = None
        self.layer = 0
        self.total = 4
        self.done = False
        self.reject_offsets = reject_offsets
        self.posts: list[dict] = []
        self.start_requests: list[str] = []
        self.ws = serve(self.handler, "127.0.0.1", 0)
        self.ws_port = self.ws.socket.getsockname()[1]
        threading.Thread(target=self.ws.serve_forever, daemon=True).start()
        board = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                board.http_post(self)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http_port = self.http.server_port
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    # ---- HTTP upload (spec §file transfer)
    def http_post(self, req: BaseHTTPRequestHandler) -> None:
        import email.parser
        import email.policy
        assert req.path == "/uploadFile/upload"
        n = int(req.headers["Content-Length"])
        raw = req.rfile.read(n)
        msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            b"Content-Type: " + req.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
        fields, chunk, fname = {}, b"", None
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "File":
                chunk = part.get_payload(decode=True)
                fname = part.get_filename()
            else:
                fields[name] = part.get_content().strip()
        self.posts.append({**fields, "len": len(chunk), "filename": fname})

        def reply(body: dict) -> None:
            data = json.dumps(body).encode()
            req.send_response(200)
            req.send_header("Content-Type", "application/json")
            req.send_header("Content-Length", str(len(data)))
            req.end_headers()
            req.wfile.write(data)

        uid, off, total = fields["Uuid"], int(fields["Offset"]), int(fields["TotalSize"])
        buf = self.partial.setdefault(uid, bytearray())
        if self.reject_offsets or off != len(buf):
            return reply({"code": "111111", "messages": [{"field": "common_field", "message": -2}],
                          "data": None, "success": False})
        assert len(uid) == 32 and fields["Check"] == "1" and len(fields["S-File-MD5"]) == 32
        buf += chunk
        if len(buf) == total:   # last packet: verify MD5, then the file becomes available
            def finish() -> None:
                self.checking = True
                time.sleep(0.5)
                if hashlib.md5(bytes(buf)).hexdigest() == fields["S-File-MD5"]:
                    self.files[f"/local/{fname}"] = bytes(buf)
                self.checking = False
            threading.Thread(target=finish, daemon=True).start()
        reply({"code": "000000", "messages": None, "data": {}, "success": True})

    # ---- WebSocket SDCP
    def status(self) -> dict:
        printing = self.printing is not None and not self.done
        codes = [1] if printing else ([2] if self.checking else [0])
        return {"Status": {"CurrentStatus": codes, "PrintInfo": {
            "Status": 3 if printing else (9 if self.done else 0), "CurrentLayer": self.layer, "TotalLayer": self.total,
            "CurrentTicks": self.layer * 1000, "TotalTicks": self.total * 1000,
            "Filename": self.printing or "", "TaskId": f"task-{self.printing}" if self.printing else "",
            "ErrorNumber": 0}}, "MainboardID": "mb", "Topic": "sdcp/status/mb"}

    def reply(self, ws, msg, data) -> None:
        ws.send(json.dumps({"Id": "x", "Data": {"Cmd": msg["Data"]["Cmd"], "RequestID": msg["Data"]["RequestID"],
                                                "MainboardID": "mb", "Data": data}, "Topic": "sdcp/response/mb"}))

    def handler(self, ws) -> None:
        for raw in ws:
            if raw == "ping":
                ws.send("pong")
                continue
            msg = json.loads(raw)
            cmd, d = msg["Data"]["Cmd"], msg["Data"]["Data"]
            if cmd == 1:
                ws.send(json.dumps({"Attributes": {"MachineName": "Saturn 4 Ultra", "MainboardID": "mb",
                                                   "Capabilities": ["FILE_TRANSFER", "PRINT_CONTROL"],
                                                   "SupportFileType": "GOO", "UsbDiskStatus": 0},
                                    "MainboardID": "mb", "Topic": "sdcp/attributes/mb"}))
            elif cmd == 0:
                if self.printing and not self.done:
                    self.layer += 1
                    if self.layer >= self.total:
                        self.done = True
                ws.send(json.dumps(self.status()))
            elif cmd == 258:
                self.reply(ws, msg, {"Ack": 0, "FileList": [
                    {"name": n, "usedSize": 1, "totalSize": 2, "storageType": 0, "type": 1}
                    for n in self.files if n.startswith(d["Url"])]})
            elif cmd == 259:
                for f in d["FileList"]:
                    self.files.pop(f, None)
                self.reply(ws, msg, {"Ack": 0})
            elif cmd == 128:
                fn = d["Filename"]
                self.start_requests.append(fn)
                path = fn if fn.startswith("/") else f"/local/{fn}"
                if path not in self.files:
                    self.reply(ws, msg, {"Ack": 2})
                elif self.printing and not self.done:
                    self.reply(ws, msg, {"Ack": 1})
                else:
                    self.printing, self.layer, self.done = path.rsplit("/", 1)[1], 0, False
                    self.reply(ws, msg, {"Ack": 0})
            elif cmd == 255:
                self.reply(ws, msg, {"Ack": 0})

    def close(self) -> None:
        self.ws.shutdown()
        self.http.shutdown()


def _wait(fn, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    raise AssertionError("timeout")


@pytest.fixture()
def board(client):
    from printos.printers import adapters
    from printos.printers.monitor import monitor
    b = SpecBoard()
    adapters.SdcpAdapter.refresh_interval = 0.4
    monitor.enabled = True
    yield b
    monitor.stop_all()
    monitor.enabled = False
    b.close()


def _saturn(client, board):
    p = client.post("/api/printers", json={"name": "Saturn", "kind": "resin", "connection": {
        "type": "sdcp", "host": "127.0.0.1", "port": board.ws_port, "http_port": board.http_port}}).json()
    _wait(lambda: client.get(f"/api/printers/{p['id']}/files/capabilities").json()["upload"], 15)
    return p


def _job(client, jid, timeout=60):
    return _wait(lambda: (j := client.get(f"/api/jobs/{jid}").json())["status"] in ("done", "error") and j, timeout)


def test_send_and_start_print_end_to_end(client, board):
    p = _saturn(client, board)
    caps = client.get(f"/api/printers/{p['id']}/files/capabilities").json()
    assert caps["formats"] == ["goo"] and caps["start"]
    m = client.post("/api/materials", json={"kind": "resin", "name": "Grey", "quantity": 500}).json()
    payload = os.urandom(2 * 1024 * 1024 + 12345)            # 3 packets of 1 MiB
    r = client.post(f"/api/printers/{p['id']}/files",
                    files={"file": ("bracket.goo", payload, "application/octet-stream")},
                    data={"start": "true", "material_id": str(m["id"]), "material_used": "12.5"})
    assert r.status_code == 202, r.text
    planned_id = r.json()["print_id"]
    job = _job(client, r.json()["id"])
    assert job["status"] == "done", job
    # spec fields: byte offsets 0, 1 MiB, 2 MiB; same Uuid; TotalSize in bytes
    assert [int(x["Offset"]) for x in board.posts] == [0, 1048576, 2097152]
    assert len({x["Uuid"] for x in board.posts}) == 1 and {x["TotalSize"] for x in board.posts} == {str(len(payload))}
    assert board.files["/local/bracket.goo"] == payload
    assert board.start_requests[0] == "bracket.goo"          # bare name, as in the spec example
    # the planned record is adopted by the monitor (no duplicate), then closed at the end of the print
    pr = _wait(lambda: (x := client.get(f"/api/prints/{planned_id}").json())["status"] == "success" and x, 30)
    assert pr["external_task_id"] == "task-bracket.goo" and pr["material_id"] == m["id"]
    assert len(client.get(f"/api/prints?printer_id={p['id']}").json()["items"]) == 1
    # stock is deducted right after the status change (same thread): poll instead of reading once
    qty = _wait(lambda: (q := client.get(f"/api/materials/{m['id']}").json()["quantity"]) != 500 and q, 10)
    assert qty == pytest.approx(487.5)


def test_list_delete_and_errors(client, board):
    p = _saturn(client, board)
    files = client.get(f"/api/printers/{p['id']}/files").json()
    assert [f["name"] for f in files] == ["old_test.goo"]
    assert client.post(f"/api/printers/{p['id']}/files/delete", json={"paths": ["/local/old_test.goo"]}).json() == \
        {"deleted": ["/local/old_test.goo"], "failed": []}
    assert client.get(f"/api/printers/{p['id']}/files").json() == []
    # wrong format is refused before anything is sent
    r = client.post(f"/api/printers/{p['id']}/files", files={"file": ("model.stl", b"solid", "text/plain")})
    assert r.status_code == 400 and "Tranchez" in r.json()["detail"]
    # unknown file: both name forms tried, clear error, no orphan planned record
    r = client.post(f"/api/printers/{p['id']}/print", json={"path": "/local/missing.goo"})
    assert r.status_code == 409 and "introuvable" in r.json()["detail"]
    assert board.start_requests[-2:] == ["missing.goo", "/local/missing.goo"]
    assert client.get(f"/api/prints?printer_id={p['id']}").json()["items"] == []
    # printer rejects packets -> job error with the spec's error text, planned record removed
    board.reject_offsets = True
    r = client.post(f"/api/printers/{p['id']}/files", files={"file": ("a.goo", b"abc", "application/octet-stream")},
                    data={"start": "true"})
    job = _job(client, r.json()["id"])
    assert job["status"] == "error" and "décalage" in job["error"]
    assert client.get(f"/api/prints?printer_id={p['id']}").json()["items"] == []
    drain()


def test_unconnected_printer(client):
    p = client.post("/api/printers", json={"name": "Manual", "kind": "fdm"}).json()
    caps = client.get(f"/api/printers/{p['id']}/files/capabilities").json()
    assert caps["available"] is False and "connexion" in caps["reason"]


def test_klipper_answers_after_its_macro(monkeypatch):
    """A real Neptune 4 started its print but answered after the 8 seconds it was given: PRINT OS announced a failure and
    put the part back in the queue, ready to be printed a second time."""
    import printos.printers.files as files
    from printos.printers.adapters import AdapterError, MoonrakerAdapter
    from tests.cloud.fake_moonraker import FakeMoonraker
    printer = FakeMoonraker()
    try:
        a = MoonrakerAdapter({"connection": {"type": "moonraker", "base_url": printer.url}}, None)
        real, waits = a.order, []

        def hurried(path, taken, answer, within, **params):        # the same, in tenths of a second
            waits.append((answer, within))
            return real(path, taken, 0.2, 1.0, **params)
        monkeypatch.setattr(a, "order", hurried)
        ops = files.MoonrakerFiles(a, {"online": True})
        printer.files["part.gcode"], printer.late = b"G28\n", 1.5
        assert ops.start("part.gcode") == {"ok": True, "filename": "part.gcode"} and printer.state == "printing"
        for name, state in (("pause", "paused"), ("resume", "printing"), ("stop", "cancelled")):
            assert a.command(name) == {"ok": True} and a.poll()["raw"]["status"]["print_stats"]["state"] in (state, "standby")
        assert waits == [(20, files.SLOW_START)] + [(8, 12)] * 3
        # an order that changes nothing is not announced as done
        monkeypatch.setattr(printer, "post", lambda path: "ok")
        t = time.monotonic()
        with pytest.raises(AdapterError, match="ne l'a pas encore confirmé"):
            a.command("pause")
        assert time.monotonic() - t < 4
        # one that never left is a failure at once
        printer.close()
        with pytest.raises(httpx.ConnectError):
            ops.start("part.gcode")
    finally:
        printer.server.server_close()


def test_moonraker_and_octoprint_request_shapes(tmp_path):
    from printos.printers.adapters import MoonrakerAdapter, OctoPrintAdapter
    from printos.printers.files import MoonrakerFiles, OctoPrintFiles
    f = tmp_path / "part.gcode"
    f.write_bytes(b"G28\n" * 5000)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.url.params.get("filename"), req.read()[:0]))
        if req.url.path == "/server/files/list":
            return httpx.Response(200, json={"result": [{"path": "sub/part.gcode", "size": 20000, "modified": 1.0}]})
        if req.url.path == "/api/files/local" and req.method == "GET":
            return httpx.Response(200, json={"files": [{"type": "folder", "children": [
                {"type": "machinecode", "path": "sub/part.gcode", "name": "part.gcode", "size": 1}]}]})
        return httpx.Response(201, json={})

    def client_for(base, headers=None):
        return lambda: httpx.Client(base_url=base, transport=httpx.MockTransport(handler), headers=headers or {})

    mr = MoonrakerAdapter({"connection": {"base_url": "http://k"}}, None)
    mr._client = client_for("http://k")  # type: ignore[method-assign]
    ops = MoonrakerFiles(mr, {"online": True})
    prog = []
    ops.upload(f, "part.gcode", lambda p, m: prog.append(p), lambda: False)
    ops.start("part.gcode")
    assert [x["path"] for x in ops.list()] == ["sub/part.gcode"]
    assert ("POST", "/server/files/upload", None, b"") in seen and ("POST", "/printer/print/start", "part.gcode", b"") in seen
    assert prog and prog[-1] == 1.0
    op = OctoPrintAdapter({"connection": {"base_url": "http://o"}}, "key")
    op._client = client_for("http://o", {"X-Api-Key": "key"})  # type: ignore[method-assign]
    ops2 = OctoPrintFiles(op, {"online": True})
    ops2.upload(f, "part.gcode", lambda p, m: None, lambda: False)
    ops2.start("sub/part.gcode")
    assert [x["path"] for x in ops2.list()] == ["sub/part.gcode"]
    assert ("POST", "/api/files/local/sub/part.gcode", None, b"") in seen
