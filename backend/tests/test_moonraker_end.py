"""Moonraker end of print: print_stats can go printing -> standby without a visible 'complete'.
The outcome then comes from Moonraker's job history (fake server, httpx MockTransport)."""
import httpx
import pytest


def _status(state, progress, fname="part.gcode"):
    return {"online": True, "state": {"printing": "printing", "standby": "idle", "cancelled": "idle",
                                      "complete": "finished"}[state],
            "state_label": state, "progress": progress, "filename": fname, "task_id": fname, "elapsed_s": 600}


@pytest.mark.parametrize("history,last_progress,end_state,expected", [
    ("completed", 0.97, "standby", "success"),     # end macro reset the file before PRINT OS saw 'complete'
    ("cancelled", 0.40, "standby", "cancelled"),
    ("klippy_shutdown", 0.50, "standby", "failed"),
    (None, 1.0, "standby", "success"),             # no [history] component: end of file reached
    (None, 0.30, "standby", "cancelled"),
    (None, 0.30, "cancelled", "cancelled"),
    (None, 0.97, "complete", "success"),
])
def test_moonraker_outcome(client, history, last_progress, end_state, expected):
    from printos.modules import registry
    from printos.printers.adapters import MoonrakerAdapter
    from printos.printers.monitor import _Worker, monitor

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/server/history/list":
            if history is None:
                return httpx.Response(404, json={"error": {"message": "Not Found"}})
            return httpx.Response(200, json={"result": {"count": 2, "jobs": [
                {"filename": "sub/part.gcode", "status": history},
                {"filename": "other.gcode", "status": "cancelled"}]}})
        return httpx.Response(404)

    p = client.post("/api/printers", json={"name": "Neptune 4", "kind": "fdm"}).json()
    printer = registry.printers.get(p["id"])
    ad = MoonrakerAdapter({**printer, "connection": {"base_url": "http://k"}}, None)
    ad._client = lambda: httpx.Client(base_url="http://k", transport=httpx.MockTransport(handler))  # type: ignore
    w = _Worker(printer, ad)
    monitor._transitions(w, _status("printing", 0.1))
    monitor._transitions(w, _status("printing", last_progress))
    pid = w.current_print_id
    monitor._transitions(w, _status(end_state, 0.0 if end_state != "complete" else 1.0))
    rec = registry.prints.get(pid)
    assert rec["status"] == expected, rec
    assert w.current_print_id is None


@pytest.mark.parametrize("ended,state,expected,why", [
    (("cancelled", 5), "cancelled", "cancelled", "Annulée sur la machine"),
    (("completed", 90), "standby", "success", None),
    (("completed", -4000), "complete", "cancelled", "Jamais vue"),        # the previous copy of the same file, still on screen
    (("completed", None), "complete", "cancelled", "Jamais vue"),         # a history without a date proves nothing
    (None, "standby", "cancelled", "Jamais vue"),
])
def test_started_and_never_seen(client, monkeypatch, ended, state, expected, why):
    """Stopped between two polls, or a start the machine ignored: the queue and the machine are not held for good."""
    import time

    from printos.api.printfiles import _planned
    from printos.core.events import bus
    from printos.modules import autostart, registry, services
    from printos.printers.adapters import MoonrakerAdapter
    from printos.printers.monitor import _Worker, monitor
    begun = time.time() - 200
    jobs = [{"filename": "part.gcode", "status": ended[0], "end_time": ended[1] and begun + ended[1]}] if ended else []
    p = registry.printers.get(client.post("/api/printers", json={"name": "Neptune 4", "kind": "fdm"}).json()["id"])
    ad = MoonrakerAdapter({**p, "connection": {"base_url": "http://k"}}, None)
    ad._client = lambda: httpx.Client(base_url="http://k", transport=httpx.MockTransport(  # type: ignore
        lambda r: httpx.Response(200, json={"result": {"count": 1, "jobs": jobs}})))
    monkeypatch.setattr(monitor, "status", lambda _pid: {"online": True, "state": "idle"})
    w = _Worker(p, ad)
    monitor._transitions(w, _status("standby", 0))
    item = client.post("/api/queue", json={"name": "Part", "kind": "fdm", "quantity": 2, "duration_estimate_s": 60}).json()
    pr = _planned(p["id"], "part.gcode", "Part (1/2)", None, None, None, {"queue_item_id": item["id"], "duration_estimate_s": 60}, source="queue")
    registry.queue_items.update(item["id"], {"status": "printing", "current_print_id": pr["id"]})
    services.starting(pr["id"])
    autostart.set_mode(p["id"], "auto")
    monitor._transitions(w, _status(state, 1.0))
    assert registry.prints.get(pr["id"])["status"] == "planned"           # it may be about to begin
    registry.prints.update(pr["id"], {"params": registry.prints.get(pr["id"])["params"] | {"start_sent": begun}})
    monitor._transitions(w, _status("printing", 0.1, "other.gcode"))      # busy with something else: nothing is concluded yet
    assert registry.prints.get(pr["id"])["status"] == "planned"
    monitor._transitions(w, _status(state, 1.0))
    bus.drain()
    rec, it = registry.prints.get(pr["id"]), registry.queue_items.get(item["id"])
    assert rec["status"] == expected and (rec["failure_reason"] or "").startswith(why or ""), rec
    assert (it["status"], it["done_count"], it["current_print_id"]) == ("queued", int(expected == "success"), None)
    assert autostart.mode_of(p["id"]) == ("off" if why == "Jamais vue" else "auto")       # never on top of an unknown part
    assert autostart.printed_since(p["id"], begun - 1)                                    # a plate confirmed before that is not any more
