"""APPSVM-1 step 2: the sign-in cookie alone reads nothing either (ADR 0025).

A program at another port of the same address receives Kiboto's cookie with every request the
person's browser makes to it. Step 1 stopped it changing anything; these tests stand in for it
reading: an /api read, a file download, a live stream and a picture. Kiboto's own page sends the page
key in a header, or, for what the browser loads by itself, signs the address with it (kv=)."""

import hashlib
import secrets
import time
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.requests import Request

from backend import auth, page_key

pytestmark = pytest.mark.real_page_key
HOME = {"Origin": "http://testserver"}
NOW = 1_800_000_000  # the signing clock, frozen: an address signed here expires an hour after it


@pytest.fixture(autouse=True)
def _frozen_signing_clock(monkeypatch):
    monkeypatch.setattr(page_key, "time", SimpleNamespace(time=lambda: NOW))


def _login(client) -> dict:
    res = client.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    assert res.status_code == 200, res.text
    return res.json()


def _signed(token: str, address: str, expires: int | None = None) -> str:
    """The address as Kiboto's page signs it (frontend/src/api.js signedUrl)."""
    path, _, query = address.partition("?")
    at = NOW + 3600 if expires is None else expires
    mac = page_key.url_mac(page_key.for_session(token), at, urllib.parse.unquote(path) + (f"?{query}" if query else ""))
    return f"{address}{'&' if query else '?'}{page_key.URL_PARAM}={at}.{mac}"


def _refused(res) -> bool:
    return (
        res.status_code == 403
        and res.json().get("error") == page_key.REFUSED
        and res.headers.get(page_key.REFUSED_HEADER) == "missing"
    )


def _request(method: str, address: str, headers: dict | None = None) -> Request:
    path, _, query = address.partition("?")
    hdrs = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": method, "path": path, "query_string": query.encode(), "headers": hdrs}
    return Request(scope)


# --- the rules --------------------------------------------------------------------------------
def test_reads_need_the_key_or_a_signed_address():
    token = page_key.new_token()
    key = page_key.for_session(token)
    assert page_key.read_refused("GET", "/api/auth/me", "", token, {})
    assert page_key.read_refused("HEAD", "/api/fs/download", "path=%2Fa", token, {page_key.HEADER: "f" * 64})
    assert not page_key.read_refused("GET", "/api/auth/me", "", token, {page_key.HEADER: key})
    signed = _signed(token, "/api/fs/download?path=%2Fa").partition("?")[2]
    assert not page_key.read_refused("GET", "/api/fs/download", signed, token, {})
    assert not page_key.read_refused("GET", "/api/x", "", "zat_" + "a" * 40, {})  # an API token
    assert not page_key.read_refused("GET", "/api/x", "", "plainOldToken", {})  # a session from before
    assert not page_key.read_refused("POST", "/api/x", "", token, {})  # changes are write_refused's


def test_a_signed_address_opens_only_itself_for_its_session_until_it_expires():
    token = page_key.new_token()
    now = 1_800_000_000
    good = _signed(token, "/api/fs/download?path=%2Fmnt%2Fa.txt", now + 600).partition("?")[2]
    assert page_key.url_signed(token, "/api/fs/download", good, now=now)
    # another path, another query, another session
    assert not page_key.url_signed(token, "/api/fs/preview/image", good, now=now)
    assert not page_key.url_signed(token, "/api/fs/download", good.replace("a.txt", "b.txt"), now=now)
    assert not page_key.url_signed(page_key.new_token(), "/api/fs/download", good, now=now)
    # expired, or further ahead than the page ever signs
    assert not page_key.url_signed(token, "/api/fs/download", good, now=now + 601)
    far = _signed(token, "/api/fs/download?path=%2Fmnt%2Fa.txt", now + page_key.URL_MAX_SECS + 5)
    assert not page_key.url_signed(token, "/api/fs/download", far.partition("?")[2], now=now)
    # a broken value
    for kv in ("", "kv=", "kv=abc.def", f"kv={now + 60}", f"kv={now + 60}.{'0' * 32}", f"kv=x{now}.{'0' * 32}"):
        assert not page_key.url_signed(token, "/api/fs/download", f"path=%2Fmnt%2Fa.txt&{kv}", now=now)
    # a session from before page keys signs nothing
    assert not page_key.url_signed("plainOldToken", "/api/fs/download", good, now=now)


def test_the_signature_may_sit_anywhere_in_the_query():
    token = page_key.new_token()
    query = _signed(token, "/api/x?a=1&b=2").partition("?")[2]
    kv = query.rsplit("&", 1)[1]
    assert page_key.url_signed(token, "/api/x", f"{kv}&a=1&b=2")
    assert page_key.url_signed(token, "/api/x", f"a=1&{kv}&b=2")
    assert not page_key.url_signed(token, "/api/x", f"b=2&a=1&{kv}")  # the order is part of the address


def test_the_page_and_the_server_sign_alike():
    """The same vectors are checked in frontend/src/__tests__/api_page_key_urls.test.js."""
    key = "a1" * 32
    assert page_key.url_mac(key, 1767225600, "/api/fs/download?path=%2Fmnt%2Fuser%2FFilm%20(1999).mkv") == (
        "a01f74a02133dd2759a7a7070061351b"
    )
    assert page_key.url_mac(key, 1767268800, "/api/wallpapers/mine/Strand Café.jpg") == (
        "3f9768f81b0b26829b65aa834f7b611e"
    )


def test_the_server_signs_for_keyed_sessions_only():
    token = page_key.new_token()
    value = page_key.signature(token, "/api/fs/hls/s1/0.ts", now=1_800_000_000)
    assert page_key.url_signed(token, "/api/fs/hls/s1/0.ts", f"kv={value}", now=1_800_000_000 + 60)
    assert page_key.signature("plainOldToken", "/api/fs/hls/s1/0.ts") == ""


# --- through the app --------------------------------------------------------------------------
def test_the_cookie_alone_reads_nothing(client):
    _login(client)
    assert _refused(client.get("/api/auth/me"))
    assert _refused(client.get("/api/users"))
    assert _refused(client.get("/api/fs/transfers/stream"))  # a live stream
    assert _refused(client.get("/api/stats/stream"))
    assert _refused(client.get("/api/auth/me", headers={page_key.HEADER: "f" * 64}))


def test_with_the_key_in_the_header_reads_work(client):
    data = _login(client)
    res = client.get("/api/auth/me", headers={page_key.HEADER: data["page_key"]})
    assert res.status_code == 200 and res.json()["username"] == "admin"


def test_a_signed_address_reads_without_the_header(client):
    data = _login(client)
    assert client.get(_signed(data["token"], "/api/auth/me")).status_code == 200
    # signed for another address, or by another session
    assert _refused(client.get(_signed(data["token"], "/api/users").replace("/api/users", "/api/auth/me")))
    assert _refused(client.get(_signed(page_key.new_token(), "/api/auth/me")))


def test_a_signed_address_changes_nothing(client):
    data = _login(client)
    res = client.post(_signed(data["token"], "/api/auth/ticket"), headers=HOME)
    assert _refused(res)


def test_a_session_token_as_bearer_reads_only_with_the_key(client):
    data = _login(client)
    client.cookies.clear()
    bearer = {"Authorization": f"Bearer {data['token']}"}
    assert _refused(client.get("/api/auth/me", headers=bearer))
    assert client.get("/api/auth/me", headers={**bearer, page_key.HEADER: data["page_key"]}).status_code == 200


def test_signing_out_needs_no_key(client):
    _login(client)
    assert client.post("/api/auth/logout", headers=HOME).status_code == 200


def test_a_real_api_token_reads_without_a_key(client):
    from backend.users_db import create_scoped_api_token, get_user_by_username

    raw, _meta = create_scoped_api_token(get_user_by_username("admin")["id"], "a script", scopes=["*"])
    client.cookies.clear()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {raw}"}).status_code == 200


def _legacy_session() -> str:
    """A session token made before page keys: stored the same way, without the prefix."""
    from backend import users_db

    plain = "legacy" + secrets.token_urlsafe(32).replace("_", "x").replace("-", "y")
    with users_db.users_db_session() as conn:
        row = conn.execute("SELECT user_id, username FROM sessions LIMIT 1").fetchone()
        now = time.time()
        conn.execute(
            "INSERT INTO sessions (session_id_hash, user_id, username, created_at, expires_at, last_active_at,"
            " ip_address, user_agent, is_remembered) VALUES (?, ?, ?, ?, ?, ?, '', '', 0)",
            (hashlib.sha256(plain.encode()).hexdigest(), row[0], row[1], now, now + 3600, now),
        )
    return plain


def test_a_session_from_before_the_change_keeps_reading_by_its_cookie(client):
    _login(client)
    plain = _legacy_session()
    client.cookies.clear()
    client.cookies.set("kiboto_session", plain)
    assert client.get("/api/auth/me").status_code == 200


def test_a_download_and_a_film_with_seeking_by_signed_address(client, tmp_path):
    data = _login(client)
    root = tmp_path / "user"
    root.mkdir()
    film = root / "Film (1999).mp4"
    body = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 10
    film.write_bytes(body)
    q = urllib.parse.quote(str(film), safe="")
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        assert _refused(client.get(f"/api/fs/download?path={q}"))
        got = client.get(_signed(data["token"], f"/api/fs/download?path={q}"))
        assert got.status_code == 200 and got.content == body
        stream = _signed(data["token"], f"/api/fs/stream?path={q}")
        for start, end in ((10, 25), (200, 359)):  # the video element seeks with Range on the same address
            part = client.get(stream, headers={"Range": f"bytes={start}-{end}"})
            assert part.status_code == 206 and part.content == body[start : end + 1]
        assert _refused(client.get(f"/api/fs/stream?path={q}", headers={"Range": "bytes=0-9"}))


def test_a_live_stream_opens_by_signed_address():
    """What the middleware decides for an EventSource (the stream itself runs forever)."""
    token = page_key.new_token()
    assert auth.page_key_refusal(_request("GET", "/api/fs/transfers/stream"), "/x", token, "test") is not None
    ok = _request("GET", _signed(token, "/api/fs/transfers/stream"))
    assert auth.page_key_refusal(ok, "/api/fs/transfers/stream", token, "test") is None
    keyed = _request("GET", "/api/stats/stream", {page_key.HEADER: page_key.for_session(token)})
    assert auth.page_key_refusal(keyed, "/api/stats/stream", token, "test") is None


def test_a_film_playlist_hands_its_pieces_their_signatures():
    from backend.api.files import media_player

    token = page_key.new_token()
    text = "#EXTM3U\n#EXTINF:6.000,\n0.ts\n#EXTINF:6.000,\n1.ts\n#EXT-X-ENDLIST\n"
    req = SimpleNamespace(state=SimpleNamespace(token=token), scope={"path": "/api/fs/hls/s1/index.m3u8"}, url=None)
    lines = media_player._signed_pieces(text, req).split("\n")
    pieces = [line for line in lines if ".ts" in line]
    assert [p.split("?")[0] for p in pieces] == ["0.ts", "1.ts"]
    for n, piece in enumerate(pieces):
        assert page_key.url_signed(token, f"/api/fs/hls/s1/{n}.ts", piece.split("?", 1)[1])
    assert not page_key.url_signed(token, "/api/fs/hls/s1/1.ts", pieces[0].split("?", 1)[1])
    assert lines[0] == "#EXTM3U" and lines[-2] == "#EXT-X-ENDLIST"
    old = SimpleNamespace(state=SimpleNamespace(token="plainOldToken"), scope={"path": "/api/fs/hls/s1/index.m3u8"})
    assert media_player._signed_pieces(text, old) == text


def test_the_webdav_portal_takes_no_keyed_cookie(monkeypatch):
    from backend.api import webdav

    token = page_key.new_token()
    monkeypatch.setattr(auth, "get_current_session", lambda t: pytest.fail("a keyed cookie was let in"))
    req = _request("GET", "/webdav/")
    req.state.session = None
    monkeypatch.setattr(auth, "extract_token", lambda r: token)
    assert webdav._get_webdav_portal_user(req, {}) is None
    seen = []
    monkeypatch.setattr(auth, "extract_token", lambda r: "plainOldToken")
    monkeypatch.setattr(auth, "get_current_session", lambda t: seen.append(t) or None)
    assert webdav._get_webdav_portal_user(req, {}) is None and seen == ["plainOldToken"]
