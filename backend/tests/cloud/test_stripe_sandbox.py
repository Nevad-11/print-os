"""A whole subscription against the real Stripe, in a sandbox: never run by itself, never with a live key.

    PRINTOS_CLOUD_TEST_STRIPE=pro=price_…,pro=price_…,business=price_…,business=price_…   (month then year, for each plan)
    STRIPE_KEY=sk_test_…
"""
import json
import os
import subprocess
import threading
import time

import httpx
import pytest

from printos_cloud.billing import VERSION

from .fake_stripe import SECRET, sign
from .test_bridge_process import cloud, eventually  # noqa: F401
from .test_browser import SCRIPT, _ready

PRICES = os.environ.get("PRINTOS_CLOUD_TEST_STRIPE")


@pytest.mark.skipif(not PRICES or not _ready(), reason="needs PRINTOS_CLOUD_TEST_STRIPE, STRIPE_KEY, Node, Playwright and `npm run build:cloud`")
def test_subscription_with_the_real_stripe(cloud):  # noqa: F811
    key = os.environ["STRIPE_KEY"]
    assert key.startswith(("sk_test_", "rk_test_"))
    stripe = httpx.Client(base_url="https://api.stripe.com", headers={"Authorization": f"Bearer {key}", "Stripe-Version": VERSION}, timeout=20)
    assert stripe.get("/v1/balance").raise_for_status().json()["livemode"] is False
    cloud.stop()
    cloud.env |= {"PRINTOS_CLOUD_STRIPE_SECRET_KEY": key, "PRINTOS_CLOUD_STRIPE_WEBHOOK_SECRET": SECRET, "PRINTOS_CLOUD_STRIPE_PRICES": PRICES}
    cloud.start()
    eventually(lambda: httpx.get(cloud.url + "/api/health").status_code == 200, what="service started")

    # Stripe cannot reach this computer: its real events are fetched, then signed here with the secret of the test
    since, seen, answers, over = int(time.time()) - 5, set(), [], threading.Event()

    def deliver():
        while not over.wait(1.5):
            for e in reversed(stripe.get("/v1/events", params={"limit": 100, "created[gte]": since}).json().get("data", [])):
                if e["id"] not in seen:
                    seen.add(e["id"])
                    body = json.dumps(e).encode()
                    answers.append((e["type"], httpx.post(cloud.url + "/api/billing/webhook", content=body, headers={"stripe-signature": sign(body)}).status_code))
    t = threading.Thread(target=deliver, daemon=True)
    t.start()
    try:
        r = subprocess.run(["node", str(SCRIPT.with_name("browser_stripe.cjs"))], capture_output=True, text=True, timeout=110,
                           env=os.environ | {"CLOUD": cloud.url, "PRICES": PRICES})
    finally:
        over.set()
        t.join()
        for c in stripe.get("/v1/customers", params={"limit": 100, "created[gte]": since}).json()["data"]:
            if list(c["metadata"]) == ["organization_id"]:                       # made by this test; its subscription ends with it
                stripe.delete(f"/v1/customers/{c['id']}").raise_for_status()
    print(r.stdout, r.stderr, answers)
    assert r.returncode == 0, r.stdout + r.stderr
    assert answers and {status for _, status in answers} == {200}
    assert "Traceback" not in cloud.text() and SECRET not in cloud.text()
