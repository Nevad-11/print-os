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
