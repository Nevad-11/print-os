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
