"""The sample workshop (demo.py): it starts, holds what it says, and leaves nothing behind."""
import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import psycopg
import pytest

from .conftest import URL
from .demo import BACKEND, EMAIL, MACHINES, PARTS, PASSWORD, WORDS


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def databases() -> set[str]:
    with psycopg.connect(URL) as c:
        return {r[0] for r in c.execute("SELECT datname FROM pg_database WHERE datname LIKE 'printos_demo_%' UNION SELECT rolname FROM pg_roles WHERE rolname LIKE 'printos_demo_%'")}


def test_words_in_every_language():
    assert len({frozenset(w) for w in WORDS.values()}) == 1


@pytest.mark.skipif(os.name == "nt", reason="stopped by a signal")
def test_a_sample_workshop(tmp_path):
    port, before = free_port(), databases()
    url = f"http://127.0.0.1:{port}"
    p = subprocess.Popen([sys.executable, "-m", "tests.cloud.demo", "--port", str(port), "--lang", "en"], cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env=os.environ | {"PRINTOS_CLOUD_TEST_URL": URL, "TMPDIR": str(tmp_path)})
    try:
        said = ""
        for line in p.stdout:
            said += line
            if "Ctrl+C" in line:
                break
        assert url in said and EMAIL in said and PASSWORD in said, said
        with httpx.Client(base_url=url, headers={"Origin": url, "X-PrintOS-Request": "web"}, timeout=30) as c:
            assert c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200
            w = "/api/w/" + c.get("/api/me").json()["workspaces"][0]["id"]
            live = {x["name"]: x["live"]["state"] for x in c.get(w + "/printers").json()}
            assert live == {m[0]: "printing" if m[-1] else "idle" for m in MACHINES}
            assert c.get(w + "/models").json()["total"] == len(PARTS)
            d = c.get(w + "/dashboard").json()
            assert sum(d["stats"]["by_status"].values()) > 40 and d["low_stock"], d["stats"]
            assert all(x["cost"] for x in c.get(w + "/prints").json()["items"] if x["status"] == "success")
    finally:
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=40)
    assert p.returncode == 0
    assert databases() == before and not list(tmp_path.iterdir())
