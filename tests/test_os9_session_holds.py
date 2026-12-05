"""OS9-SECURITY-4, -9, -10: what holds a session back under /api holds it everywhere. A locked
desktop's cookie no longer opens the WebDAV page; the container terminal and VM consoles ask for
the password change and the two-step sign-in set-up first; a ticket an API token asked for is
still an API token's."""

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from backend import auth, config, mfa_policy, session_lock, users_db
from backend.auth import WS_HELD_CODE, AuthenticatedPrincipal

ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _no_second_step():
    users_db.disable_user_mfa(ADMIN_ID)
    yield
    users_db.disable_user_mfa(ADMIN_ID)


def _sign_in(client) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"password": "admin"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def webdav_on(monkeypatch):
    from backend.api import webdav as webdav_api

    engine = type("E", (), {"load_config": lambda self: {"enabled": True}})()
    monkeypatch.setattr(webdav_api, "get_webdav_engine", lambda: engine)
    return webdav_api


@pytest.fixture
def mfa_pending(monkeypatch):
    """The admin's role requires two-step sign-in, and they haven't set it up."""
    monkeypatch.setattr(mfa_policy, "required_roles", lambda: {"superadmin"})
    monkeypatch.setattr(mfa_policy, "setup_pending", lambda sess, lookup: bool(sess.get("user_id")))


# ---- OS9-4: the WebDAV page ----


def test_a_locked_desktop_cookie_does_not_open_the_webdav_page(client, webdav_on):
    headers = _sign_in(client)
    assert client.get("/webdav/", headers=headers).status_code != 423
    assert client.post("/api/auth/lock", headers=headers).json()["locked"] is True
    for path in ("/webdav/", "/webdav/some/file.txt?raw=1"):
        r = client.get(path, headers=headers)
        assert r.status_code == 423 and r.json()["error"] == session_lock.LOCKED_ERROR
        assert r.headers.get(session_lock.LOCKED_HEADER) == "1"
    assert client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers).status_code == 200
    assert client.get("/webdav/", headers=headers).status_code != 423


def test_the_webdav_page_waits_for_the_password_change_and_two_step_setup(client, webdav_on, monkeypatch):
    headers = _sign_in(client)
    monkeypatch.setattr(config, "ENFORCE_PASSWORD_CHANGE", True)
    monkeypatch.setattr(auth, "password_change_pending", lambda sess: True)
    r = client.get("/webdav/", headers=headers)
    assert r.status_code == 403 and r.json()["error"] == "password_change_required"
    monkeypatch.setattr(auth, "password_change_pending", lambda sess: False)
    monkeypatch.setattr(mfa_policy, "required_roles", lambda: {"superadmin"})
    monkeypatch.setattr(mfa_policy, "setup_pending", lambda sess, lookup: True)
    r = client.get("/webdav/", headers=headers)
    assert r.status_code == 403 and r.json()["error"] == "mfa_setup_required"


# ---- OS9-9: websockets ----


@pytest.mark.parametrize(
    "path",
    ["/api/docker/containers/web/terminal/ws", "/api/vms/vm-1/console/ws", "/api/vms/vm-1/serial/ws"],
)
def test_a_websocket_waits_for_two_step_setup_like_http(client, mfa_pending, path):
    headers = _sign_in(client)  # the browser keeps the cookie too
    assert client.get("/api/fans", headers=headers).json()["error"] == "mfa_setup_required"
    with pytest.raises(WebSocketDisconnect) as held:
        with client.websocket_connect(path, headers=ORIGIN):
            pass
    assert held.value.code == WS_HELD_CODE and held.value.reason == "mfa_setup_required"


def test_a_ticket_got_while_two_step_setup_waits_does_not_open_the_terminal(client, mfa_pending):
    headers = _sign_in(client)
    ticket = client.post("/api/auth/ticket", headers=headers).json()["ticket"]  # allowed while pending
    with pytest.raises(WebSocketDisconnect) as held:
        with client.websocket_connect(f"/api/docker/containers/web/terminal/ws?ticket={ticket}"):
            pass
    assert held.value.code == WS_HELD_CODE


@pytest.mark.parametrize("path", ["/api/docker/containers/web/terminal/ws", "/api/vms/vm-1/console/ws"])
def test_a_websocket_waits_for_the_password_change(client, monkeypatch, path):
    _sign_in(client)
    monkeypatch.setattr(config, "ENFORCE_PASSWORD_CHANGE", True)
    monkeypatch.setattr(auth, "password_change_pending", lambda sess: True)
    with pytest.raises(WebSocketDisconnect) as held:
        with client.websocket_connect(path, headers=ORIGIN):
            pass
    assert held.value.code == WS_HELD_CODE and held.value.reason == "password_change_required"


def test_websocket_held_back_lets_a_session_without_holds_through(monkeypatch):
    sock = type("S", (), {"url": type("U", (), {"path": "/api/vms/vm-1/console/ws"})()})()
    sess = {"user_id": "u1", "role_id": "share_user", "scopes": ["vms:console"]}
    assert asyncio.run(auth.websocket_held_back(sock, sess)) is None
    assert asyncio.run(auth.websocket_held_back(sock, None)) is None
    locked = {**sess, "locked": True}
    assert asyncio.run(auth.websocket_held_back(sock, locked)) == (
        session_lock.WS_LOCKED_CODE,
        session_lock.LOCKED_ERROR,
    )


# ---- OS9-10: tickets made from an API token ----


def test_a_ticket_from_an_api_token_is_still_an_api_tokens(client):
    from backend.api import app_use, passkeys, watch_together
    from backend.errors import ApiError
    from backend.services import app_access
    from backend.tickets import validate_and_consume_stream_ticket

    token, _ = users_db.create_scoped_api_token(ADMIN_ID, "os9 ticket", ["files:read"])
    bearer = {"Authorization": f"Bearer {token}"}
    tickets = [client.post("/api/auth/ticket", headers=bearer).json()["ticket"] for _ in range(2)]
    entry = validate_and_consume_stream_ticket(tickets[0])
    assert entry and entry["is_api_token"] is True and entry["is_stream_ticket"] is True
    who = AuthenticatedPrincipal(entry)
    assert who.is_api_token and not auth.is_person_session(who)
    assert passkeys._me(who) is None
    with pytest.raises(ApiError):
        app_use._person(who)
    with pytest.raises(ApiError) as refused:
        watch_together.start_watch_session(watch_together.WatchStart(path="/films/a.mkv"), who)
    assert refused.value.status_code == 403
    assert app_access._session_user(tickets[1]) is None

    person = client.post("/api/auth/ticket", headers=_sign_in(client)).json()["ticket"]
    mine = validate_and_consume_stream_ticket(person)
    assert mine and "is_api_token" not in mine
