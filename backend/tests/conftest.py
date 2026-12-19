import os
import tempfile
from pathlib import Path

import pytest

os.environ["PRINTOS_DISABLE_KEYRING"] = "1"  # tests never touch the developer's OS keyring
os.environ["PRINTOS_LANG"] = "fr"            # messages checked by the tests are the French ones

from printos.core.config import Settings, set_settings  # noqa: E402

TOKEN = "test-token"


@pytest.fixture()
def data_dir():
    # ignore_cleanup_errors: on Windows a file still open by a background thread cannot be deleted
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        s = Settings(token=TOKEN, start_background=False)
        s.data_dir = Path(d)
        set_settings(s)
        from printos.core import i18n, secrets
        i18n.reset_cache()
        secrets.secrets_store._use_keyring = None
        yield Path(d)


@pytest.fixture()
def client(data_dir):
    from fastapi.testclient import TestClient
    from printos.core.events import bus
    from printos.main import create_app
    from printos.modules.automation import engine
    from printos.printers.monitor import monitor
    bus._subs.clear()
    bus.subscribe("*", engine.on_event)
    engine._cool.clear()
    monitor.enabled = False
    app = create_app()
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c
    bus.drain()


def drain():
    from printos.core.events import bus
    bus.drain()


@pytest.fixture()
def launchable(client, monkeypatch):
    """A printer that is online, free and accepts upload + start (the real launch is recorded)."""
    from printos.modules import printqueue
    from printos.printers.monitor import monitor
    state = {"state": "idle"}

    class Ops:
        can_start = can_upload = True
        formats = ["gcode"]
    monkeypatch.setattr(monitor, "status", lambda pid: {"online": state["state"] != "offline", "state": state["state"]})
    monkeypatch.setattr(monitor, "file_ops", lambda pid: Ops())
    launched = []

    def launch(i, p, m, actor="user"):
        from printos.modules import registry
        launched.append((i, p, m, actor))
        pr = registry.prints.create({"name": "x", "printer_id": p, "status": "printing", "started_at": 0})
        registry.queue_items.update(i, {"status": "printing", "current_print_id": pr["id"]})
        return {}
    monkeypatch.setattr(printqueue, "launch", launch)
    sent = []
    from printos.core import notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **k: sent.append(a) or 1)
    return {"state": state, "launched": launched, "notified": sent}
