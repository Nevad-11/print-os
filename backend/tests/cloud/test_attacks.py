"""Hostile values sent to every route of the service. Whatever comes in is refused or accepted: never an internal error, which
would mean that something the code did not foresee went further than it should."""
import asyncio
import json
import re
import sys
from typing import Any, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from printos_cloud import security
from printos_cloud.held import MOST

from .conftest import HEADERS, PASSWORD
from .test_bridge_process import cloud, eventually, person_at      # noqa: F401

NUMBERS = (0, -1, 2**31, 2**63, 10**30, 1e308, -1e308)
TEXTS = ("", "\x00", "a\x00b", "../../../etc/passwd", "..\\..\\x", "%00", "'; DROP TABLE x; --", "<script>alert(1)</script>", "\U0001f600" * 60, "x" * 5000, "\u202e\ufeff", "2026-13-45T99:99", "=1+1", "NaN", "\udc80")
OTHERS = (None, True, [], {}, [[]], {"a": {"b": []}}, [None], ["\x00"])
IDS = ("0", "-1", str(2**63), str(10**30), "x", "%00", "%2e%2e%2f%2e%2e%2fetc%2fpasswd", "1e3", "%F0%9F%98%80", "00000000-0000-0000-0000-000000000000", "%ff")
# what ends the session, or the account, that the test uses: sent hostile values, but never a good one
SESSION = {"/api/auth/logout"}


def resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        schema = root["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    return next((resolve(x, root) for x in schema.get("anyOf", ()) if x.get("type") != "null"), schema)


def plausible(schema: dict[str, Any], root: dict[str, Any], depth: int = 0) -> Any:
    s = resolve(schema, root)
    if "default" in s and s["default"] is not None:
        return s["default"]
    if s.get("enum"):
        return s["enum"][0]
    if "const" in s:
        return s["const"]
    kind = s.get("type")
    if kind == "object":
        return {k: plausible(v, root, depth + 1) for k, v in s.get("properties", {}).items() if depth < 4 and k in s.get("required", ())}
    if kind == "array":
        return [plausible(s["items"], root, depth + 1)] if s.get("minItems") and "items" in s else []
    if kind in ("integer", "number"):
        return max(s.get("minimum", 1), s.get("exclusiveMinimum", 0) + 1)
    return True if kind == "boolean" else ("a" * max(1, s.get("minLength", 1)) if "pattern" not in s else "a")


def bodies(schema: dict[str, Any], root: dict[str, Any]) -> Iterator[Any]:
    """A plausible body, then the same with one hostile field at a time."""
    yield from ([], None, "x", {"x" * 300: 1})
    s, good = resolve(schema, root), plausible(schema, root)
    yield good
    for name, field in s.get("properties", {}).items() if isinstance(good, dict) else ():
        kind = resolve(field, root).get("type")
        values = {"string": TEXTS, "integer": NUMBERS, "number": NUMBERS, "array": tuple([x] for x in (*TEXTS[:6], *NUMBERS[:5], None, {}))}.get(str(kind), TEXTS[:3])
        for v in (*values, *OTHERS):
            yield good | {name: v}


def send(http: TestClient, method: str, path: str, body: Any = ..., raw: bytes | None = None) -> Any:
    if raw is None and body is not ...:
        raw = json.dumps(body).encode()                       # as escapes: a lone surrogate or a null passes through JSON
    return http.request(method, path, content=raw, headers={"Content-Type": "application/json"} if raw is not None else {})


def operations(app: Any) -> list[tuple[str, str, dict[str, Any]]]:
    paths = app.openapi()["paths"]
    return [(m.upper(), p, op) for p, ops in sorted(paths.items()) for m, op in ops.items() if p != "/api/w/{workspace_id}/events" and not p.endswith("/stream")]       # these last for hours


PARTS = 8


@pytest.mark.parametrize("part", range(PARTS))
def test_no_route_breaks(app, person, plan, monkeypatch, part):
    monkeypatch.setattr(security, "hit", lambda *a, **k: None)        # further than the limits
    ada = person("ada")
    plan(ada.org, "business")
    pid = ada.post("/printers", {"name": "Neptune", "kind": "fdm"})["id"]
    mid = ada.post("/materials", {"name": "PLA", "kind": "filament", "quantity": 500})["id"]
    http = TestClient(app, headers=dict(ada.http.headers), cookies=ada.http.cookies, raise_server_exceptions=False)
    root, broken, sent = app.openapi(), {}, 0

    def check(r: Any, *what: Any) -> None:
        nonlocal sent
        sent += 1
        if r.status_code >= 500 and r.status_code != 503:             # 503: no Bridge, no AI, no store of subscriptions
            broken.setdefault(f"{what[0]} {what[1]}", (r.status_code, str(what[2:])[:160]))
    every = operations(app)
    assert len(every) > 150
    for method, path, op in every[part::PARTS]:
        if path in SESSION:
            continue
        real = path.replace("{workspace}", ada.ws).replace("{workspace_id}", ada.ws)
        names = re.findall(r"\{(\w+)(?::\w+)?\}", real)
        fill = lambda value: re.sub(r"\{[^}]+\}", value, real)        # noqa: E731
        queries = [q for q in op.get("parameters", []) if q["in"] == "query"]
        content = op.get("requestBody", {}).get("content", {})
        schema = content.get("application/json", {}).get("schema")
        good = fill(str(mid if "materials" in path else pid))
        destroys = method == "DELETE" and not names
        for value in IDS if names else ():
            check(send(http, method, fill(value), *([plausible(schema, root)] if schema else [])), method, path, value)
        for q in queries:
            for v in (*map(str, NUMBERS), *TEXTS[:-1], *IDS):
                check(http.request(method, good, params={q["name"]: v}, content=json.dumps(plausible(schema, root)).encode() if schema else None), method, path, q["name"], v)
        if schema and not destroys:
            for body in bodies(schema, root):
                check(send(http, method, good, body), method, path, body)
            for raw in (b"", b"{", b"\xff\xfe", b"[" * 3000, b'{"a":' * 3000, b"1e999", b'{"a": NaN}'):
                check(send(http, method, good, raw=raw), method, path, raw[:20])
        elif content:
            check(http.request(method, good, files={"file": ("../../x\x00.stl", b"\x00" * 200)}), method, path, "file")
            check(send(http, method, good, raw=b"--x\r\n"), method, path, "not a form")
    assert not broken, "\n".join(f"{k}: {v}" for k, v in sorted(broken.items()))
    assert sent > 100 and ada.http.get("/api/me").status_code == 200


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_one_account_does_not_take_every_connection(cloud):             # noqa: F811
    def person(name: str) -> tuple[dict[str, str], str]:
        http = person_at(base_url=cloud.url, headers=HEADERS, timeout=30)
        assert http.post("/api/auth/signup", json={"email": f"{name}@example.org", "password": PASSWORD, "name": name}).status_code == 201
        org = http.get("/api/me").json()["organizations"][0]["id"]
        return dict(http.cookies), "/api/w/" + http.post("/api/workspaces", json={"organization_id": org, "name": "Atelier"}).json()["id"] + "/events"
    ada, bob = person("ada"), person("bob")

    async def opened(who: tuple[dict[str, str], str], times: int) -> list[int]:
        """Opens them all, then closes them all without a word, as a program that is stopped."""
        limits = httpx.Limits(max_connections=times)
        async with httpx.AsyncClient(base_url=cloud.url, headers=HEADERS, cookies=who[0], timeout=30, limits=limits) as http:
            answers = await asyncio.gather(*(http.send(http.build_request("GET", who[1]), stream=True) for _ in range(times)))
            other = httpx.AsyncClient(base_url=cloud.url, headers=HEADERS, cookies=bob[0], timeout=30)
            async with other, other.stream("GET", bob[1]) as r:
                assert r.status_code == 200                               # the others are served meanwhile
            for r in answers:
                await r.aclose()
            return sorted(r.status_code for r in answers)
    assert asyncio.run(opened(ada, MOST + 10)) == [200] * MOST + [429] * 10
    eventually(lambda: asyncio.run(opened(ada, MOST)) == [200] * MOST, what="places given back")
