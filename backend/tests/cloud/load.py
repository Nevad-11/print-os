"""How much one service holds: Bridges whose printers all print (one state per second each), pages open on them, requests.

    PRINTOS_CLOUD_TEST_URL=postgresql://postgres@127.0.0.1:5432/postgres python -m tests.cloud.load --workspaces 50 --printers 4 --pages 2

The service, its database and this program share the computer: what counts is the processor time of the service, the time its
answers take and how late the live pages are. Nothing is kept: the database is created for the run and dropped afterwards.
"""
import argparse
import asyncio
import base64
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import psycopg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect

from printos.bridge import protocol as p
from printos_cloud.database import migrate

from .conftest import APP, HEADERS, OWNER, URL, url_for

PAGES = ("/printers", "/prints?limit=50", "/dashboard", "/queue", "/materials", "/notifications", "/cloud")       # what the interface asks for as one goes round it
LIVE = {"online": True, "state": "printing", "state_label": "printing", "filename": "support.gcode", "commands": ["pause", "stop"],
        "temperatures": {"extruder": 210.4, "extruder_target": 210, "bed": 60.1, "bed_target": 60}, "layer_current": 120, "layer_total": 400, "remaining_s": 3600}


def sample(pid: int) -> tuple[float, float]:
    """(processor seconds, memory in MB) of the service."""
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    rss = next(int(x.split()[1]) for x in Path(f"/proc/{pid}/status").read_text().splitlines() if x.startswith("VmRSS"))
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK"), rss / 1024


class Workshop:
    def __init__(self, n: int, url: str, a: argparse.Namespace, out: dict) -> None:
        self.n, self.url, self.a, self.out = n, url, a, out
        self.http = httpx.AsyncClient(base_url=url, headers=HEADERS, timeout=30, limits=httpx.Limits(max_connections=50))
        self.key = Ed25519PrivateKey.generate()

    async def call(self, method: str, path: str, **kw):
        r = await self.http.request(method, "/api" + path, **kw)
        r.raise_for_status()
        return r.json()

    async def prepare(self) -> None:
        await self.call("POST", "/auth/signup", json={"email": f"load{self.n}@example.org", "password": "a long enough password", "name": f"P{self.n}"})
        org = (await self.call("GET", "/me"))["organizations"][0]["id"]
        with psycopg.connect(self.a.owner) as c:
            c.execute("INSERT INTO cloud.subscriptions(organization_id, plan, status) VALUES (%s, 'business', 'active') ON CONFLICT (organization_id) DO UPDATE SET plan = 'business'", (org,))
            c.execute("DELETE FROM cloud.rate_limits")
        self.ws = "/w/" + (await self.call("POST", "/workspaces", json={"organization_id": org, "name": f"Atelier {self.n}"}))["id"]
        code = (await self.call("POST", self.ws + "/cloud/bridges/codes"))["code"]
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.device = (await self.call("POST", "/bridge/pair", json={"code": code, "public_key": public, "name": "b", "app_version": "t", "platform": "t"}))["device_id"]
        await self.call("POST", f"{self.ws}/cloud/bridges/{self.device}/approve")

    async def bridge(self, until: float, ready: asyncio.Event) -> None:
        async with connect(self.url.replace("http", "ws", 1) + p.LINK_PATH, max_size=p.MAX_MESSAGE) as ws:
            await ws.send(json.dumps({"type": "hello", "v": p.VERSION, "device_id": self.device, "app_version": "t", "platform": "t"}))
            nonce = json.loads(await ws.recv())["nonce"]
            signature = base64.b64encode(self.key.sign(p.signed_text(self.url, self.device, nonce))).decode()
            await ws.send(json.dumps({"type": "proof", "signature": signature, "epoch": uuid.uuid4().hex, "policy": {"discovery": True, "machine_control": False}}))
            assert json.loads(await ws.recv())["type"] == "welcome"
            ids = [f"{i + 1}-1700000000000" for i in range(self.a.printers)]
            await ws.send(json.dumps({"type": "printers", "items": [
                {"id": i, "name": f"P {i}", "kind": "fdm", "build": [220, 220, 250], "live": LIVE | {"progress": 0}} for i in ids]}))

            async def listen() -> None:
                async for _ in ws:
                    pass
            listening = asyncio.create_task(listen())
            await ready.wait()
            await asyncio.sleep(random.random())
            seq = 0
            while (t := time.time()) < until:
                for i in ids:
                    # the time it left, read back by the pages
                    await ws.send(json.dumps({"type": "status", "printer": i, "live": LIVE | {"progress": time.time() % 100 / 100}}))
                    self.out["states"] += 1
                if random.random() < 1 / 30:
                    seq += 1
                    await ws.send(json.dumps({"type": "events", "items": [{"seq": seq, "ts": t, "type": "print", "data": {
                        "id": f"{seq}-1700000000000", "printer": ids[0], "name": "Support", "status": "success", "started_at": t - 60, "ended_at": t, "duration_s": 60}}]}))
                await asyncio.sleep(max(0, t + 1 - time.time()))
            listening.cancel()

    async def page(self, until: float, ready: asyncio.Event) -> None:
        async def live() -> None:
            async with self.http.stream("GET", f"/api{self.ws}/events", timeout=None) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if line.startswith("data:") and '"progress"' in line:
                        found = json.loads(line[5:]).get("status") or {}
                        if isinstance(found, dict) and found.get("progress"):
                            self.out["late"].append((time.time() - found["progress"] * 100) % 100)
        await ready.wait()
        stream = asyncio.create_task(live())
        await asyncio.sleep(random.random() * 5)
        while time.time() < until:
            for path in random.sample(PAGES, 3):                    # a page shown
                t = time.perf_counter()
                r = await self.http.get(f"/api{self.ws}{path}")
                self.out["answers"].append(time.perf_counter() - t)
                self.out["bad"] += r.status_code != 200
            await asyncio.sleep(random.uniform(3, 7))
        stream.cancel()


async def run(a: argparse.Namespace, url: str, pid: int) -> dict:
    out = {"answers": [], "late": [], "states": 0, "bad": 0}
    shops = [Workshop(i, url, a, out) for i in range(a.workspaces)]
    for i in range(0, len(shops), 4):
        await asyncio.gather(*(s.prepare() for s in shops[i:i + 4]))
    ready = asyncio.Event()
    until = time.time() + 3 + a.seconds + 5
    tasks = [asyncio.create_task(t) for s in shops for t in (s.bridge(until, ready), *(s.page(until, ready) for _ in range(a.pages)))]
    await asyncio.sleep(3)
    ready.set()
    await asyncio.sleep(5)
    for k in ("answers", "late"):
        out[k].clear()
    out["states"], (cpu, _), t = 0, sample(pid), time.time()
    await asyncio.sleep(a.seconds)
    out["states"] /= time.time() - t
    cpu2, out["memory"] = sample(pid)
    out["cpu"] = (cpu2 - cpu) / (time.time() - t)
    late, answers = list(out["late"]), list(out["answers"])
    failed = [r for r in await asyncio.gather(*tasks, return_exceptions=True) if isinstance(r, Exception)]
    if failed:
        print("failed:", len(failed), repr(failed[0])[:300], file=sys.stderr)
    return out | {"late": late, "answers": answers, "failed": len(failed)}


def ms(values: list[float]) -> str:
    q = statistics.quantiles(values, n=100) if len(values) > 1 else [0] * 99
    return f"median {q[49] * 1000:.0f} ms, 95 % under {q[94] * 1000:.0f} ms, 99 % under {q[98] * 1000:.0f} ms ({len(values)})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspaces", type=int, default=20, help="120 at most: from one address, no more than that many Bridges connect in a minute")
    ap.add_argument("--printers", type=int, default=4, help="per workspace, all printing")
    ap.add_argument("--pages", type=int, default=2, help="open per workspace")
    ap.add_argument("--seconds", type=int, default=20)
    a = ap.parse_args()
    name = f"printos_load_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        for role in (OWNER, APP):
            if not c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                c.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'test'")
        c.execute(f"CREATE DATABASE {name} OWNER {OWNER}")
    a.owner = url_for(name, OWNER)
    try:
        migrate(a.owner, APP)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with tempfile.TemporaryDirectory() as folder, open(Path(folder) / "log", "w+") as log:
            service = subprocess.Popen([sys.executable, "-m", "printos_cloud", "serve"], cwd=Path(__file__).resolve().parents[2], stdout=log, stderr=log, env=os.environ | {
                "PRINTOS_CLOUD_ENV": "development", "PRINTOS_CLOUD_DATABASE_URL": url_for(name, APP), "PRINTOS_CLOUD_PUBLIC_URL": url,
                "PRINTOS_CLOUD_PORT": str(port), "PRINTOS_CLOUD_DATA_DIR": folder + "/data", "PRINTOS_CLOUD_SIGNUP": "open"})
            try:
                for _ in range(100):
                    try:
                        if httpx.get(url + "/api/health").status_code == 200:
                            break
                    except httpx.HTTPError:
                        time.sleep(0.2)
                r = asyncio.run(run(a, url, service.pid))
            finally:
                service.terminate()
                service.wait(30)
            log.seek(0)
            said = [x for x in log if " ERROR " in x or " WARNING " in x]
            said = [x for x in said if "e-mail not sent" not in x]
            errors = len(said)
        print(f"{a.workspaces} workspaces, {a.workspaces * a.printers} printers printing, {a.workspaces * a.pages} pages open: "
              f"{r['states']:.0f} states/s, processor {r['cpu'] * 100:.0f} % of one core, {r['memory']:.0f} MB")
        print(f"  answers: {ms(r['answers'])}, refused {r['bad']}\n  live pages behind by: {ms(r['late'])}\n  failures {r['failed']}, warnings and errors in its log {errors}")
        for x in said[:5]:
            print("  " + x.strip()[:300], file=sys.stderr)
        return 1 if r["failed"] or r["bad"] or errors else 0
    finally:
        with psycopg.connect(URL, autocommit=True) as c:
            c.execute(f"DROP DATABASE {name} WITH (FORCE)")


if __name__ == "__main__":
    sys.exit(main())
