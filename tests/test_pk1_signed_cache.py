"""PK-1: an answer to a signed address (kv=) is kept by the browser no longer than the signature
lives. A signed picture went out "private, max-age=31536000, immutable", so the browser could show
it from its cache for a year, long after the address stopped opening it."""

import asyncio
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.requests import Request
from starlette.responses import Response

from backend import page_key
from backend.asgi_middleware import http_function

pytestmark = pytest.mark.real_page_key
NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def _frozen_signing_clock(monkeypatch):
    monkeypatch.setattr(page_key, "time", SimpleNamespace(time=lambda: NOW))


def _signed(token: str, address: str, expires: int) -> str:
    path, _, query = address.partition("?")
    mac = page_key.url_mac(
        page_key.for_session(token), expires, urllib.parse.unquote(path) + (f"?{query}" if query else "")
    )
    return f"{address}{'&' if query else '?'}{page_key.URL_PARAM}={expires}.{mac}"


def test_the_seconds_a_signature_has_left():
    token = page_key.new_token()
    query = _signed(token, "/api/fs/preview/image?path=%2Fa.jpg&v=9", NOW + 600).partition("?")[2]
    assert page_key.signed_secs_left(token, "/api/fs/preview/image", query, now=NOW) == 600
    assert page_key.signed_secs_left(token, "/api/fs/preview/image", query, now=NOW + 599.5) == 1
    assert page_key.signed_secs_left(token, "/api/fs/preview/image", "path=%2Fa.jpg&v=9", now=NOW) is None
    assert page_key.signed_secs_left(page_key.new_token(), "/api/fs/preview/image", query, now=NOW) is None
    assert page_key.signed_secs_left(token, "/api/fs/download", query, now=NOW) is None  # signed for another path


@pytest.mark.parametrize(
    ("given", "secs", "want"),
    [
        ("private, max-age=31536000, immutable", 600, "private, max-age=600"),
        ("public, max-age=31536000, immutable", 600, "private, max-age=600"),
        ("private, max-age=60", 600, "private, max-age=60"),  # already shorter: kept
        (
            "private, max-age=86400, stale-while-revalidate=3600",
            600,
            "private, max-age=600, stale-while-revalidate=3600",
        ),
        ("max-age=900, s-maxage=100, must-revalidate", 600, "private, max-age=100, must-revalidate"),
        ("no-store", 600, "no-store"),
        ("private, no-cache", 600, "private, no-cache"),
        ("", 600, "private, no-cache"),  # said nothing: no lifetime for the browser to guess
        ("private, max-age=3600", -5, "private, max-age=0"),
    ],
)
def test_a_signed_answers_cache_lifetime(given, secs, want):
    assert page_key.cache_for_signed(given, secs) == want


def _run(app, scope: dict) -> dict:
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return {k.decode().lower(): v.decode() for k, v in start["headers"]}


def test_the_middleware_caps_what_the_route_said():
    async def route(scope, receive, send):
        await Response(b"pic", headers={"Cache-Control": "private, max-age=31536000, immutable"})(scope, receive, send)

    async def capped(_request: Request, call_next):
        response = await call_next(_request)
        response.cache_secs = 300
        return response

    async def untouched(_request: Request, call_next):
        return await call_next(_request)

    scope = {"type": "http", "method": "GET", "path": "/x", "query_string": b"", "headers": []}
    assert _run(http_function(capped)(route), dict(scope))["cache-control"] == "private, max-age=300"
    plain = _run(http_function(untouched)(route), dict(scope))["cache-control"]
    assert plain == "private, max-age=31536000, immutable"


def _login(client) -> dict:
    res = client.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    assert res.status_code == 200, res.text
    return res.json()


def test_a_signed_thumbnail_through_the_app(client, tmp_path, monkeypatch):
    from backend.api.files import preview

    monkeypatch.setattr(preview.thumbs, "kind", lambda _p: "image")
    monkeypatch.setattr(preview.thumbs, "get", lambda _p, _limit: b"webp-bytes")
    data = _login(client)
    root = tmp_path / "user"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"jpg")
    q = urllib.parse.quote(str(root / "a.jpg"), safe="")
    address = f"/api/fs/preview/image?path={q}&thumb=1&v=9"
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        signed = client.get(_signed(data["token"], address, NOW + 1800))
        keyed = client.get(address, headers={page_key.HEADER: data["page_key"]})
    assert signed.status_code == 200 and signed.content == b"webp-bytes"
    assert signed.headers["cache-control"] == "private, max-age=1800"
    # the page's own call, with the key in the header, keeps what the route says
    assert keyed.headers["cache-control"] == "private, max-age=31536000, immutable"


def test_a_signed_download_through_the_app(client, tmp_path):
    data = _login(client)
    root = tmp_path / "user"
    root.mkdir()
    (root / "a.txt").write_bytes(b"hello")
    q = urllib.parse.quote(str(root / "a.txt"), safe="")
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        signed = client.get(_signed(data["token"], f"/api/fs/download?path={q}", NOW + 1800))
        keyed = client.get(f"/api/fs/download?path={q}", headers={page_key.HEADER: data["page_key"]})
    assert signed.status_code == 200 and signed.content == b"hello"
    assert signed.headers["cache-control"] == "private, no-cache"  # the route said nothing
    assert keyed.status_code == 200 and "cache-control" not in keyed.headers
