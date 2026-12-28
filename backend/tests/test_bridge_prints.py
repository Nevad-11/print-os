"""Prints asked from the cloud, on the Bridge's side: what makes a machine start, and everything that must prevent it.
The cloud and the machine are played by the test; both real programs together: tests/cloud/test_bridge_process.py."""
import base64
import hashlib
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

GCODE = b"G28\n" + b"G1 X10 Y10 E1\n" * 40_000


def eventually(check, seconds=10.0, what=""):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if r := check():
            return r
        time.sleep(0.02)
    raise AssertionError(f"did not happen in time: {what}")


class Cloud:
    """Gives the file and the start, and can cut the transfer, send something else, say no or not answer."""

    def __init__(self) -> None:
        self.content, self.key = GCODE, None
        self.files: list[int] = []                # first byte of each answer
        self.starts = 0
        self.cut_after = 0                        # bytes, for the next answer only
        self.file_status = self.start_status = 200
        self.on_start = lambda: None
        me = self

        class Handler(BaseHTTPRequestHandler):
            def _known(self) -> str:
                job, step = re.fullmatch(r"/api/bridge/prints/([0-9a-f-]{36})/(file|start)", self.path).groups()
                me.key.verify(base64.b64decode(self.headers["X-Bridge-Signature"]),
                              "\n".join(("printos-bridge-print-v1", me.url, self.headers["X-Bridge"], job, step)).encode())
                assert self.headers["X-PrintOS-Request"] == "bridge"
                return step

            def _json(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                assert self._known() == "file"
                if me.file_status != 200:
                    return self._json(me.file_status, {"detail": "non"})
                at = int(self.headers["Range"].removeprefix("bytes=").rstrip("-")) if self.headers.get("Range") else 0
                me.files.append(at)
                part, me.cut_after = me.content[at:], (cut := me.cut_after) and 0
                self.send_response(206 if at else 200)
                self.send_header("Content-Length", str(len(part)))
                if at:
                    self.send_header("Content-Range", f"bytes {at}-{len(me.content) - 1}/{len(me.content)}")
                self.end_headers()
                self.wfile.write(part[:cut] if cut else part)
                self.close_connection = True

            def do_POST(self) -> None:  # noqa: N802
                assert self._known() == "start"
                me.starts += 1
                me.on_start()
                self._json(me.start_status, {"start": True} if me.start_status == 200 else {"detail": "Cette impression a été annulée."})

            def log_message(self, *a: object) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class Machine:
    """A connected printer: records what it receives and what makes it start."""
    can_upload = can_start = True
    formats = ["gcode"]

    def __init__(self) -> None:
        self.state, self.received, self.started, self.on_upload, self.on_start = "idle", [], [], lambda: None, lambda: None

    def status(self, _pid: int) -> dict:
        return {"online": True, "state": self.state, "state_label": self.state}

    def upload(self, path, name, progress, cancelled) -> dict:
        self.received.append((name, path.read_bytes()))
        self.on_upload()
        progress(1.0, "")
        return {"path": name, "name": name}

    def start(self, path: str) -> dict:
        self.on_start()
        self.started.append(path)
        return {"ok": True}


@pytest.fixture()
def shop(client, data_dir, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from printos.bridge import prints
    from printos.bridge.ai import Models
    from printos.bridge.cameras import Cameras
    from printos.bridge.commands import CommandRunner
    from printos.bridge.films import Films
    from printos.bridge.library import LibraryCopy
    from printos.bridge.protocol import Command, ref
    from printos.bridge.store import KEY_SECRET, BridgeStore
    from printos.bridge.works import Works
    from printos.core.secrets import secrets_store
    from printos.printers.monitor import monitor
    cloud, machine, key = Cloud(), Machine(), Ed25519PrivateKey.generate()
    cloud.key = key.public_key()
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    monkeypatch.setattr(monitor, "status", machine.status)
    monkeypatch.setattr(monitor, "file_ops", lambda pid: machine)
    store = BridgeStore()
    store.associate({"cloud": cloud.url, "device_id": str(uuid.uuid4())})
    store.allow("remote_prints", True)
    s = SimpleNamespace(cloud=cloud, machine=machine, store=store, client=client, dir=data_dir, monkeypatch=monkeypatch)
    s.jobs = prints.PrintJobs(store)
    s.runner = CommandRunner(store, s.jobs, Cameras(store), Films(store, lambda: False), Works(store, lambda: False), LibraryCopy(store, lambda: False), Models(store))
    s.printer = client.post("/api/printers", json={"name": "Neptune", "kind": "fdm", "connection": {
        "type": "moonraker", "base_url": "http://192.0.2.77:7125"}}).json()

    def send(job=None, expect="ok", **changes):
        job = job or str(uuid.uuid4())
        args = {"printer": ref(s.printer), "job": job, "name": "Support (1/2)", "file": "support.gcode", "size": len(GCODE),
                "sha256": hashlib.sha256(GCODE).hexdigest()} | changes
        s.answer = s.runner.run(Command(id=str(uuid.uuid4()), name="print.send", args=args, by="Ada", expires_in=15), time.monotonic())
        assert s.answer.status == expect, s.answer
        return job

    def cancel(job):
        s.runner.run(Command(id=str(uuid.uuid4()), name="print.cancel", args={"job": job}, by="Ada", expires_in=15), time.monotonic())

    def ended(job):
        """The outcome written in the journal: exactly one."""
        def look():
            return [e["data"] for e in store.waiting() if e["type"] == "print_job" and e["data"]["job"] == job]
        out = eventually(look, what="outcome")
        assert len(out) == 1
        return out[0]["status"], out[0].get("message")
    s.send, s.cancel, s.ended = send, cancel, ended
    yield s
    s.jobs.stop()
    store.close()
    cloud.server.shutdown()
    cloud.server.server_close()


def planned():
    from printos.modules import registry
    return registry.prints.list(where={"status": "planned"})


def test_sent_checked_and_started(shop):
    from printos.bridge.prints import job_of
    from printos.core import db
    job = shop.send()
    assert shop.ended(job) == ("started", None)
    assert shop.machine.received == [("support.gcode", GCODE)] and shop.machine.started == ["support.gcode"]
    assert shop.cloud.files == [0] and shop.cloud.starts == 1
    # the print is announced here: the monitor recognises it when the machine starts, and the cloud gets its own number back
    pr, = planned()
    assert (pr["name"], pr["source"], job_of(pr)) == ("Support (1/2)", "cloud", job)
    from printos.modules import services
    print_id, params = services.announced_print(shop.printer["id"], "support.gcode")
    assert print_id == pr["id"] and params["cloud_job"] == job
    with db.connect() as c:
        assert ("cloud:Ada", "bridge.print.send") in [tuple(r) for r in c.execute("SELECT actor, action FROM audit_log")]
    # the next copy does not need the connection again
    from printos.modules import registry
    registry.prints.delete(pr["id"])
    time.sleep(0.01)
    assert shop.ended(shop.send(file="copie.gcode"))[0] == "started" and shop.cloud.files == [0] and shop.cloud.starts == 2
    assert shop.machine.received[1] == ("copie.gcode", GCODE)


def test_refused_at_once(shop):
    from printos.modules import registry, services
    machine, job = shop.machine, str(uuid.uuid4())
    shop.store.allow("remote_prints", False)
    shop.send(expect="refused")
    assert "Non autorisé" in shop.answer.message
    shop.store.allow("remote_prints", True)
    shop.store.allow("machine_control", True)
    for state in ("printing", "paused", "offline", "error", "preparing"):
        machine.state = state
        shop.send(expect="refused")
        assert "n'est pas libre" in shop.answer.message
    machine.state = "idle"
    shop.send(expect="refused", file="piece.ctb")
    assert ".ctb" in shop.answer.message
    machine.can_start = False
    shop.send(expect="refused")
    machine.can_start = True
    for bad in ({"file": "../../evil.gcode"}, {"file": "C:\\evil.gcode"}, {"size": 0}, {"size": 5 << 30}, {"sha256": "x"}, {"job": "1"},
                {"url": "http://evil.example/x.gcode"}, {"gcode": "M112"}):
        shop.send(expect="error", **bad)
    # another machine that got the same number since
    shop.send(expect="error", printer=f"{shop.printer['id']}-1600000000000")
    # the workshop's own queue is using the machine
    item = shop.client.post("/api/queue", json={"name": "Ici", "printer_id": shop.printer["id"]}).json()
    pr = services.create_print({"name": "Ici", "printer_id": shop.printer["id"], "status": "planned"})
    registry.queue_items.update(item["id"], {"status": "launching", "current_print_id": pr["id"]})
    shop.send(expect="refused", job=job)
    assert "Ici" in shop.answer.message
    assert not machine.received and not shop.cloud.files and shop.store.print_jobs() == [] and [p["id"] for p in planned()] == [pr["id"]]


def test_one_at_a_time_on_a_machine(shop):
    """While a file is on its way, neither the cloud nor the workshop's scheduler takes the machine."""
    from printos.modules import autostart
    go = threading.Event()
    shop.machine.on_upload = lambda: go.wait(10)
    first = shop.send()
    shop.send(expect="refused")
    assert "Support" in shop.answer.message
    assert autostart.printer_free(shop.printer["id"]) == (False, "« Support (1/2) » est déjà en cours")
    go.set()
    assert shop.ended(first)[0] == "started" and shop.machine.started == ["support.gcode"]


def test_stopped_before_it_was_seen(shop):
    """Cancelled on the machine at once: the machine is free again after a while, and the cloud is told which print it was."""
    from printos.bridge.link import BridgeLink
    from printos.modules import autostart, registry
    from printos.printers.adapters import BaseAdapter
    from printos.printers.monitor import _Worker, monitor
    printer = registry.printers.get(shop.printer["id"])
    link, seen, idle = BridgeLink(shop.store), _Worker(printer, BaseAdapter(printer, None)), {"online": True, "state": "idle"}
    monitor._transitions(seen, idle)
    job = shop.send()
    assert shop.ended(job)[0] == "started"
    pr, = planned()
    assert pr["params"]["start_sent"] >= pr["created_at"]
    registry.prints.update(pr["id"], {"params": pr["params"] | {"start_sent": time.time() - 200}})
    assert not autostart.printer_free(shop.printer["id"])[0]
    monitor._transitions(seen, idle)
    assert registry.prints.get(pr["id"])["status"] == "cancelled" and autostart.printer_free(printer["id"])[0]
    link.collect_prints()
    said, = [e["data"] for e in shop.store.waiting() if e["type"] == "print"]
    assert (said["job"], said["status"]) == (job, "cancelled") and said["failure_reason"].startswith("Jamais vue")


def test_the_transfer_goes_on_after_a_cut(shop):
    shop.cloud.cut_after = 300_000
    job = shop.send()
    assert shop.ended(job)[0] == "started"
    first, second = shop.cloud.files
    assert first == 0 and 0 < second <= 300_000 and shop.machine.received == [("support.gcode", GCODE)]


@pytest.mark.parametrize("content", [GCODE[:-1] + b"X", GCODE + b"M112\n"], ids=["changed", "longer"])
def test_another_file_never_reaches_the_machine(shop, content):
    shop.cloud.content = content
    status, message = shop.ended(shop.send())
    assert status == "failed" and "n'est pas celui" in message
    assert not shop.machine.received and not shop.machine.started and planned() == []
    assert list((shop.dir / "bridge-files").iterdir()) == []


def test_a_kept_file_is_checked_again(shop):
    shop.ended(shop.send())
    kept, = (shop.dir / "bridge-files").iterdir()
    kept.write_bytes(GCODE[:-1] + b"X")
    from printos.modules import registry
    registry.prints.delete(planned()[0]["id"])
    assert shop.ended(shop.send())[0] == "started"
    assert shop.cloud.files == [0, 0] and shop.machine.received[1] == ("support.gcode", GCODE)


def test_no_start_without_the_cloud(shop):
    """Cancelled there, or no answer: the file may be on the machine, nothing starts."""
    from printos.bridge import protocol
    shop.cloud.start_status = 409
    assert shop.ended(shop.send()) == ("failed", "Cette impression a été annulée.")
    assert shop.machine.received and not shop.machine.started
    shop.cloud.start_status = 503
    shop.monkeypatch.setattr(protocol, "START_WITHIN", 2.5)
    status, message = shop.ended(shop.send())
    assert status == "failed" and "Sans réponse" in message and shop.cloud.starts >= 3
    assert not shop.machine.started and planned() == []


def test_what_changed_during_the_transfer(shop):
    """The rules of the workshop are read again right before the start, not only when the print was asked."""
    from printos.modules import services

    def refused(change, text):
        shop.machine.on_upload = change
        status, message = shop.ended(shop.send())
        assert status == "failed" and text in message, message
        assert not shop.machine.started and planned() == []
        shop.machine.on_upload, shop.machine.state = lambda: None, "idle"
    refused(lambda: setattr(shop.machine, "state", "printing"), "n'est pas libre")
    refused(lambda: shop.store.allow("remote_prints", False), "Non autorisé")
    assert shop.cloud.starts == 0                                   # not even asked
    shop.store.allow("remote_prints", True)
    # printed and finished meanwhile: its part is on the plate
    done = {"name": "Autre", "printer_id": shop.printer["id"], "status": "success"}
    refused(lambda: services.create_print(done | {"started_at": time.time(), "ended_at": time.time()}), "sur le plateau")

    def at_the_same_instant():                                      # as far as a coarse clock can tell
        x, = shop.jobs._active.values()
        services.create_print(done | {"started_at": x.since, "ended_at": x.since})
    refused(at_the_same_instant, "sur le plateau")
    # at the very last moment, while the cloud was answering
    shop.cloud.on_start = lambda: setattr(shop.machine, "state", "printing")
    refused(lambda: None, "n'est pas libre")
    assert shop.cloud.starts == 1
    shop.cloud.on_start = lambda: shop.store.forget()
    shop.machine.on_upload = lambda: None
    shop.send()
    eventually(lambda: not shop.jobs._active, what="given up")
    assert not shop.machine.started and planned() == [] and shop.store.count() == 0


def test_cancelled(shop):
    go = threading.Event()
    shop.machine.on_upload = lambda: go.wait(10)
    job = shop.send()
    eventually(lambda: shop.machine.received, what="sending")
    shop.cancel(str(uuid.uuid4()))                    # another one: no effect
    shop.cancel(job)
    go.set()
    assert shop.ended(job)[0] == "cancelled" and not shop.machine.started and shop.cloud.starts == 0 and planned() == []


def test_the_machine_refuses(shop):
    from printos.printers.adapters import AdapterError

    def no():
        raise AdapterError("192.0.2.77 : couvercle ouvert")
    shop.machine.on_start = no
    status, message = shop.ended(shop.send())
    assert status == "failed" and message == "… : couvercle ouvert"          # the address stays here
    assert planned() == []


def test_closed_in_the_middle(shop):
    """Before the start: nothing was launched. During the start: only the machine knows, and nothing is tried again."""
    from printos.bridge.prints import PrintJobs
    go = threading.Event()
    shop.machine.on_upload = lambda: go.wait(10)
    job = shop.send()
    eventually(lambda: shop.machine.received, what="sending")
    threading.Timer(0.2, go.set).start()
    shop.jobs.stop()
    status, message = shop.ended(job)
    assert status == "failed" and "fermé" in message and not shop.machine.started
    # killed: what remains is what was written down
    for state, expected in (("preparing", "failed"), ("starting", "unknown")):
        job, print_id = str(uuid.uuid4()), shop.client.post("/api/prints", json={"name": state, "status": "planned"}).json()["id"]
        shop.store.add_print_job(job, print_id)
        if state == "starting":
            assert shop.store.print_starts(job)
        PrintJobs(shop.store).recover()
        assert shop.ended(job)[0] == expected
        assert [p["name"] for p in planned()] == (["starting"] if state == "starting" else [])       # it may be adopted
    assert shop.store.print_jobs() == [] and not shop.machine.started


def test_written_down_before_the_machine_is_told(shop):
    states = []
    shop.machine.on_start = lambda: states.append([s for _, _, s in shop.store.print_jobs()])
    shop.ended(shop.send())
    assert states == [["starting"]]


def test_progress_and_old_files(shop):
    from printos.bridge import prints
    go = threading.Event()
    shop.machine.on_upload = lambda: go.wait(10)
    job = shop.send()
    eventually(lambda: shop.machine.received, what="sending")
    first = shop.jobs.progress()
    assert [(m.job, m.step) for m in first] == [(job, "send")] and shop.jobs.progress() == [] and len(shop.jobs.progress(again=True)) == 1
    go.set()
    shop.ended(job)
    eventually(lambda: not shop.jobs._active)
    assert shop.jobs.progress(again=True) == []
    folder = shop.dir / "bridge-files"
    for n in range(5):
        (folder / f"{n:064x}").write_bytes(b"x")
    (folder / f"{9:064x}.part").write_bytes(b"x")
    shop.jobs._prune()
    assert len(list(folder.iterdir())) == prints.KEEP_FILES and not list(folder.glob("*.part"))
    shop.store.forget()
    shop.jobs._prune()
    assert list(folder.iterdir()) == []
