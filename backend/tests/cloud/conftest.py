"""Tests of PRINT OS Cloud on a real PostgreSQL (nothing is replaced by SQLite or a fake).

PRINTOS_CLOUD_TEST_URL: a superuser connection to a throw-away server, for example
    postgresql://postgres@127.0.0.1:54329/postgres
Each test gets a database of its own, created from a migrated template and dropped afterwards.
Without it these tests are skipped, except when PRINTOS_CLOUD_TEST_REQUIRED=1 (continuous integration).

PRINTOS_CLOUD_TEST_S3: an S3-compatible server where the files go instead of a folder, as JSON: url (https://host/bucket),
region, key_id, secret. Each test has a folder of its own there, emptied afterwards. The same tests must pass both ways.
"""
import json
import os
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest

URL = os.environ.get("PRINTOS_CLOUD_TEST_URL")
if not URL and os.environ.get("PRINTOS_CLOUD_TEST_REQUIRED") == "1":
    raise RuntimeError("PRINTOS_CLOUD_TEST_URL is required")

if URL:
    import psycopg
else:
    collect_ignore_glob = ["test_*.py"]

S3 = json.loads(os.environ.get("PRINTOS_CLOUD_TEST_S3") or "{}")
OWNER, APP = "printos_test_owner", "printos_test_app"
PASSWORD = "correct horse battery"


def url_for(database: str, user: str | None = None) -> str:
    u = urlsplit(URL)
    host = u.netloc.rsplit("@", 1)[-1]
    return urlunsplit((u.scheme, f"{user}:test@{host}" if user else u.netloc, "/" + database, "", ""))


@pytest.fixture(scope="session")
def template():
    from printos_cloud.database import migrate
    name = f"printos_tpl_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        for role in (OWNER, APP):
            try:
                c.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'test'")
            except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
                pass                    # already there, or created this instant by another run of the tests
        c.execute(f"CREATE DATABASE {name} OWNER {OWNER}")
    assert migrate(url_for(name, OWNER), APP)
    yield name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture()
def database(template):
    name = f"printos_t_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name} TEMPLATE {template} OWNER {OWNER}")
    yield name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture()
def bucket(database, tmp_path):
    """The settings of the files: none for a folder, or the place of this test in the bucket."""
    if not S3:
        yield {}
        return
    from printos_cloud.buckets import Bucket
    place = {"s3_url": f"{S3['url']}/{database}", "s3_region": S3["region"], "s3_key_id": S3["key_id"], "s3_secret": S3["secret"]}
    yield place
    b = Bucket(*place.values(), tmp_path / "last")
    for x in list(b.all()):
        b.delete(x["key"])


def kept(settings, ws: str | None = None) -> dict[str, int]:
    """What is really stored, in the folder or in the bucket: name -> size. Of a workspace, or of all."""
    from printos_cloud.storage import contents
    start = f"{ws}/" if ws else ""
    return {x["key"].removeprefix(start): x["size"] for x in contents(settings).all(start)}


@pytest.fixture()
def settings(database, bucket, tmp_path):
    from printos_cloud.config import CloudSettings
    return CloudSettings(**bucket, env="development", database_url=url_for(database, APP), public_url="http://testserver",
                         data_dir=tmp_path / "cloud", signup="open", web_dir=tmp_path / "no-web",
                         secret_key="dGhpcyBrZXkgaXMgb25seSBmb3IgdGhlIHRlc3RzISE=")          # not a secret: tests only


@pytest.fixture()
def app(settings):
    from printos.core.events import bus
    from printos_cloud.app import create_app
    bus._subs.clear()
    return create_app(settings)


@pytest.fixture()
def server(app):
    """The running service; `person("ada")` returns a signed-in browser."""
    from fastapi.testclient import TestClient
    with TestClient(app, headers=HEADERS) as c:
        yield c


HEADERS = {"X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr"}


def accepted_before_429(call, limit: int) -> int:
    """How many requests pass before one is refused. The limits count by fixed windows of time: when one ends during
    the test, up to twice as many pass."""
    for n in range(2 * limit + 1):
        if call().status_code == 429:
            return n
    raise AssertionError("never refused")


class Person:
    """A browser signed in as someone, with a workspace of their own."""

    def __init__(self, app, name: str, workspace: str | None = "Atelier") -> None:
        from fastapi.testclient import TestClient
        self.http = TestClient(app, headers=HEADERS)       # own cookies; the service is started by `server`
        self.name, self.email = name, f"{name}@example.org"
        r = self.http.post("/api/auth/signup", json={"email": self.email, "password": PASSWORD, "name": name.title()})
        assert r.status_code == 201, r.text
        self.org = self.me()["organizations"][0]["id"]
        self.ws = self.create_workspace(f"{workspace} {name}") if workspace else ""

    def me(self) -> dict:
        return self.http.get("/api/me").json()

    def create_workspace(self, name: str) -> str:
        r = self.http.post("/api/workspaces", json={"organization_id": self.org, "name": name})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def call(self, method: str, path: str, ws: str | None = None, **kw):
        return self.http.request(method, f"/api/w/{ws or self.ws}{path}", **kw)

    def get(self, path: str, ws: str | None = None):
        r = self.call("GET", path, ws)
        assert r.status_code == 200, r.text
        return r.json()

    def post(self, path: str, body: dict | None = None, ws: str | None = None):
        r = self.call("POST", path, ws, json=body or {})
        assert r.status_code < 300, r.text
        return r.json()


@pytest.fixture()
def person(app, server):
    return lambda name, **kw: Person(app, name, **kw)


@pytest.fixture()
def plan(app):
    """Gives a plan to an organisation, as the operator does (a paid one: test_billing.py)."""
    def set_plan(org: str, key: str) -> None:
        with app.state.service.db.tx() as c:
            c.execute("UPDATE cloud.subscriptions SET plan = %s WHERE organization_id = %s", (key, org))
    return set_plan
