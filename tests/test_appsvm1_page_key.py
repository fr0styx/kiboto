"""APPSVM-1: the sign-in cookie alone changes nothing; Kiboto's own page also sends its page key (ADR 0025).

A program at another port of the same address receives the cookie with every request the person's
browser makes to it and could send it back from its own server, as the cookie or copied into an
Authorization header. These tests stand in for that program: they hold the session token and send
any header but the page key."""

import hashlib
import secrets
import time
from types import SimpleNamespace

import pytest

from backend import config, page_key
from backend.api import oidc as oidc_api
from backend.api import vms as vms_api

pytestmark = pytest.mark.real_page_key
HOME = {"Origin": "http://testserver"}  # what a program replaying the cookie also sends


def _login(client) -> dict:
    res = client.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    assert res.status_code == 200, res.text
    return res.json()


# --- the key ----------------------------------------------------------------------------------
def test_new_sessions_are_keyed_and_each_has_its_own_key():
    a, b = page_key.new_token(), page_key.new_token()
    assert page_key.keyed(a) and page_key.keyed(b) and a != b
    assert len(page_key.for_session(a)) == 64 and page_key.for_session(a) != page_key.for_session(b)
    assert page_key.for_session(a) == page_key.for_session(a)  # worked out again, never stored


def test_the_key_depends_on_kibotos_secret(monkeypatch):
    token = page_key.new_token()
    before = page_key.for_session(token)
    monkeypatch.setattr(config, "SECRET_KEY", "another-secret")
    assert page_key.for_session(token) != before


def test_a_session_from_before_page_keys_has_none():
    assert page_key.for_session("plainOldToken") == "" and page_key.holds("plainOldToken", "")
    assert not page_key.websocket_refused("plainOldToken", True)


def test_the_rules():
    token = page_key.new_token()
    key = page_key.for_session(token)
    headers = {page_key.HEADER: key}
    assert page_key.write_refused("POST", "/api/x", token, {})
    assert page_key.write_refused("delete", "/api/x", token, {page_key.HEADER: "0" * 64})
    assert not page_key.write_refused("POST", "/api/x", token, headers)
    assert not page_key.write_refused("POST", "/api/x", "zat_" + "a" * 40, {})  # an API token: no key
    assert not page_key.write_refused("POST", "/api/x", "plainOldToken", {})  # a session from before
    assert not page_key.write_refused("GET", "/api/x", token, {})  # reads: read_refused (step 2)
    assert not page_key.write_refused("POST", "/api/auth/logout", token, {})
    assert page_key.websocket_refused(token, True) and not page_key.websocket_refused(token, False)


# --- sign-in hands the key to the page --------------------------------------------------------
def test_sign_in_gives_the_page_its_key(client):
    data = _login(client)
    assert data["token"].startswith(page_key.PREFIX)
    assert data["page_key"] == page_key.for_session(data["token"])


def test_the_cookie_alone_is_refused_a_change(client):
    _login(client)
    res = client.post("/api/auth/ticket", headers=HOME)
    assert res.status_code == 403 and res.json()["error"] == page_key.REFUSED
    assert res.headers[page_key.REFUSED_HEADER] == "missing"  # what the service worker reads
    wrong = client.post("/api/auth/ticket", headers={**HOME, page_key.HEADER: "f" * 64})
    assert wrong.status_code == 403


def test_with_the_page_key_it_works(client):
    data = _login(client)
    res = client.post("/api/auth/ticket", headers={**HOME, page_key.HEADER: data["page_key"]})
    assert res.status_code == 200 and res.json()["ticket"].startswith("zst_")


def test_another_sessions_key_does_not_fit(client):
    other = _login(client)["page_key"]
    _login(client)  # a new session: its cookie replaces the first
    res = client.post("/api/auth/ticket", headers={**HOME, page_key.HEADER: other})
    assert res.status_code == 403


# --- a session token in an Authorization header is still a session token ------------------------
def _bearer_session(client) -> tuple[dict, dict]:
    """A program that copied the cookie's value into a header, with no cookie and any Origin."""
    data = _login(client)
    client.cookies.clear()
    return data, {"Authorization": f"Bearer {data['token']}", "Origin": "http://elsewhere.example:8443"}


def test_a_session_token_as_bearer_without_the_key_is_refused_a_ticket(client):
    _data, bearer = _bearer_session(client)
    res = client.post("/api/auth/ticket", headers=bearer)
    assert res.status_code == 403 and res.json()["error"] == page_key.REFUSED
    assert res.headers[page_key.REFUSED_HEADER] == "missing"


def test_a_session_token_as_bearer_without_the_key_changes_nothing(client):
    _data, bearer = _bearer_session(client)
    prefs = client.put("/api/auth/me/preferences", json={"timezone": "auto"}, headers=bearer)
    assert prefs.status_code == 403 and prefs.json()["error"] == page_key.REFUSED
    confirm = client.post("/api/confirmations", json={"action": "users.delete", "target": "x"}, headers=bearer)
    assert confirm.status_code == 403 and confirm.json()["error"] == page_key.REFUSED
    gone = client.delete("/api/auth/sessions/others", headers=bearer)
    assert gone.status_code == 403 and gone.json()["error"] == page_key.REFUSED
    assert client.get("/api/auth/me", headers=bearer).status_code == 403  # nor reads (step 2)


def test_a_session_token_as_bearer_with_its_key_works(client):
    data, bearer = _bearer_session(client)
    keyed = {**bearer, page_key.HEADER: data["page_key"]}
    assert client.put("/api/auth/me/preferences", json={"timezone": "auto"}, headers=keyed).status_code == 200
    res = client.post("/api/auth/ticket", headers=keyed)
    assert res.status_code == 200 and res.json()["ticket"].startswith("zst_")
    wrong = client.post("/api/auth/ticket", headers={**bearer, page_key.HEADER: "f" * 64})
    assert wrong.status_code == 403


def test_a_real_api_token_needs_no_page_key(client):
    from backend.users_db import create_scoped_api_token, get_user_by_username

    raw, _meta = create_scoped_api_token(get_user_by_username("admin")["id"], "a script", scopes=["*"])
    client.cookies.clear()
    bearer = {"Authorization": f"Bearer {raw}"}
    res = client.post("/api/auth/ticket", headers=bearer)
    assert res.status_code == 200 and res.json()["ticket"].startswith("zst_")
    assert (
        client.post("/api/confirmations", json={"action": "users.delete", "target": "x"}, headers=bearer).status_code
        == 200
    )


def _legacy_session(client) -> str:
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


def test_a_session_from_before_the_change_keeps_working_as_bearer_too(client):
    _login(client)
    plain = _legacy_session(client)
    client.cookies.clear()
    assert client.post("/api/auth/ticket", headers={"Authorization": f"Bearer {plain}"}).status_code == 200


def test_signing_out_still_works_with_the_cookie_and_reads_need_the_key(client):
    data = _login(client)
    assert client.get("/api/auth/me").status_code == 403  # step 2: tests/test_appsvm1_page_key_reads.py
    assert client.get("/api/auth/me", headers={page_key.HEADER: data["page_key"]}).status_code == 200
    assert client.post("/api/auth/logout", headers=HOME).status_code == 200


def test_a_session_from_before_the_change_keeps_working_by_its_cookie(client):
    _login(client)
    sess = client.cookies.get("kiboto_session")
    assert sess and page_key.keyed(sess)
    plain = _legacy_session(client)
    client.cookies.clear()
    client.cookies.set("kiboto_session", plain)
    assert client.post("/api/auth/ticket", headers=HOME).status_code == 200


# --- single sign-on: the key comes in the fragment ----------------------------------------------
def test_single_sign_on_passes_the_key_in_the_fragment():
    assert oidc_api._page_key_of(b'{"status": "ok", "page_key": "ab12"}') == "ab12"
    assert oidc_api._page_key_of(b'{"page_key": "a/b"}') == ""
    assert oidc_api._page_key_of(b"not json") == ""
    assert oidc_api._page_key_of(b"[1]") == ""


# --- WebSockets -------------------------------------------------------------------------------
def test_a_console_websocket_takes_no_keyed_cookie():
    token = page_key.new_token()
    ws = SimpleNamespace(query_params={}, cookies={"kiboto_session": token})
    assert vms_api._ws_credential(ws) == (None, True)
    old = SimpleNamespace(query_params={}, cookies={"kiboto_session": "plainOldToken"})
    assert vms_api._ws_credential(old) == ("plainOldToken", True)
    ticket = SimpleNamespace(query_params={"ticket": "zst_abc"}, cookies={"kiboto_session": token})
    assert vms_api._ws_credential(ticket) == ("zst_abc", False)


@pytest.mark.asyncio
async def test_a_terminal_websocket_takes_no_keyed_cookie(monkeypatch):
    from backend import auth
    from backend.api import docker as docker_api

    token = page_key.new_token()
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda *a, **kw: True)
    monkeypatch.setattr(auth, "get_current_session", lambda *a, **kw: pytest.fail("a keyed cookie was let in"))
    ws = SimpleNamespace(query_params={}, cookies={"kiboto_session": token}, headers={})
    assert await docker_api._authenticate_ws(ws) is None


@pytest.mark.asyncio
async def test_the_terminal_opens_only_with_a_ticket_asked_for_with_the_key(client, monkeypatch):
    """The way in to a terminal for a session token in a header: a ticket, which needs the key."""
    from backend import auth
    from backend.api import docker as docker_api

    data, bearer = _bearer_session(client)
    assert client.post("/api/auth/ticket", headers=bearer).status_code == 403
    ticket = client.post("/api/auth/ticket", headers={**bearer, page_key.HEADER: data["page_key"]}).json()["ticket"]
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda *a, **kw: True)
    path = SimpleNamespace(path="/api/docker/containers/c1/terminal/ws")
    ws = SimpleNamespace(query_params={"ticket": ticket}, cookies={}, headers={}, url=path)
    who = await docker_api._authenticate_ws(ws)
    assert who is not None and who.username == "admin"
    # the ticket is single-use
    assert await docker_api._authenticate_ws(SimpleNamespace(**{**vars(ws)})) is None
