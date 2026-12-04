"""The desktop's lock screen holds on the server: a locked session gets only the lock screen's own
requests, its websockets and live streams are refused, and only the password unlocks it."""

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from backend import session_lock, users_db
from backend.api import auth as auth_api
from backend.auth import SessionLockGuard

ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"


@pytest.fixture(autouse=True)
def _no_second_step():
    users_db.disable_user_mfa(ADMIN_ID)
    yield
    users_db.disable_user_mfa(ADMIN_ID)


def _sign_in(client) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"password": "admin"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _lock(client, headers) -> None:
    r = client.post("/api/auth/lock", headers=headers)
    assert r.status_code == 200 and r.json()["locked"] is True, r.text


def _is_locked_answer(r) -> None:
    assert r.status_code == 423, r.text
    assert r.json()["error"] == session_lock.LOCKED_ERROR
    assert r.headers.get(session_lock.LOCKED_HEADER) == "1"


def test_a_locked_session_is_refused_on_an_ordinary_route_and_the_live_stream(client):
    headers = _sign_in(client)
    assert client.get("/api/fans", headers=headers).status_code == 200
    _lock(client, headers)
    _is_locked_answer(client.get("/api/fans", headers=headers))
    _is_locked_answer(client.get("/api/v1/fans", headers=headers))
    _is_locked_answer(client.get("/api/stats/stream", headers=headers))
    _is_locked_answer(client.post("/api/auth/ticket", headers=headers))  # no ticket for a stream either


def test_what_the_lock_screen_needs_still_answers(client):
    headers = _sign_in(client)
    _lock(client, headers)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["session_locked"] is True and me.json()["role_id"] == "superadmin"
    # only what the lock card shows: the rest of the account waits for the unlock
    assert me.json()["username"] == "admin" and me.json()["display_name"]
    assert me.json()["preferences"] == {} and me.json()["scopes"] == [] and me.json()["email"] == ""
    assert client.post("/api/auth/lock", headers=headers).status_code == 200  # locking again is harmless
    assert client.options("/api/fans", headers=headers).status_code != 423
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/fans", headers=headers).status_code == 401  # signed out: gone, not locked


def test_unlock_takes_the_right_password_only(client):
    headers = _sign_in(client)
    _lock(client, headers)
    bad = client.post("/api/auth/unlock", json={"password": "nope"}, headers=headers)
    assert bad.status_code == 401 and bad.json()["error"] == "invalid_credentials"
    _is_locked_answer(client.get("/api/fans", headers=headers))
    # a wrong password counts like a failed sign-in
    assert auth_api._failures["user:admin@testclient"]["count"] == 1
    assert auth_api._failures["account:admin"]["count"] == 1

    ok = client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers)
    assert ok.status_code == 200 and ok.json() == {"status": "ok", "locked": False}
    assert client.get("/api/fans", headers=headers).status_code == 200
    assert client.get("/api/auth/me", headers=headers).json()["session_locked"] is False
    assert "user:admin@testclient" not in auth_api._failures


def test_wrong_unlocks_run_into_the_sign_in_limit(client):
    headers = _sign_in(client)
    _lock(client, headers)
    for _ in range(auth_api._FREE_ATTEMPTS_USER):
        client.post("/api/auth/unlock", json={"password": "nope"}, headers=headers)
    r = client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers)
    assert r.status_code == 429 and r.headers["Retry-After"]
    _is_locked_answer(client.get("/api/fans", headers=headers))


def test_another_session_of_the_same_person_is_not_locked(client):
    first, second = _sign_in(client), _sign_in(client)
    _lock(client, first)
    _is_locked_answer(client.get("/api/fans", headers=first))
    assert client.get("/api/fans", headers=second).status_code == 200


def test_the_lock_survives_a_reload_of_the_session_store(client):
    headers = _sign_in(client)
    _lock(client, headers)
    with users_db._SESSION_CACHE_LOCK:
        users_db._SESSION_CACHE.clear()  # as after a restart: the sessions are read from the database again
    _is_locked_answer(client.get("/api/fans", headers=headers))
    token = headers["Authorization"].split()[1]
    assert users_db.session_locked(token) is True
    assert client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers).status_code == 200
    with users_db._SESSION_CACHE_LOCK:
        users_db._SESSION_CACHE.clear()
    assert client.get("/api/fans", headers=headers).status_code == 200


def test_unlock_asks_for_the_second_step_when_the_account_has_one(client):
    from backend.totp import generate_totp_code, generate_totp_secret

    headers = _sign_in(client)
    _lock(client, headers)
    secret = generate_totp_secret()
    users_db.enable_user_mfa(ADMIN_ID, secret, [])
    step = client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers)
    assert step.status_code == 200 and step.json()["status"] == "mfa_required" and step.json()["code"] is True
    _is_locked_answer(client.get("/api/fans", headers=headers))  # the password alone does not unlock

    wrong = client.post(
        "/api/auth/unlock", json={"mfa_token": step.json()["mfa_token"], "code": "000000"}, headers=headers
    )
    assert wrong.status_code == 401 and wrong.json()["error"] == "invalid_mfa_code"
    forged = client.post("/api/auth/unlock", json={"mfa_token": "mfa_x.y", "code": "1"}, headers=headers)
    assert forged.status_code == 401 and forged.json()["error"] == "invalid_mfa_token"

    code = generate_totp_code(secret)
    ok = client.post("/api/auth/unlock", json={"mfa_token": step.json()["mfa_token"], "code": code}, headers=headers)
    assert ok.status_code == 200 and ok.json()["locked"] is False
    assert client.get("/api/fans", headers=headers).status_code == 200


def test_tokens_without_a_lock_answer_locked_false(client):
    token, _ = users_db.create_scoped_api_token(ADMIN_ID, "lock test", ["*"])
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/auth/lock", headers=headers).json() == {"status": "ok", "locked": False}
    assert client.get("/api/fans", headers=headers).status_code == 200
    unlock = client.post("/api/auth/unlock", json={"password": "admin"}, headers=headers)
    assert unlock.status_code == 400 and unlock.json()["error"] == "no_lock"


def test_a_locked_sessions_websocket_is_refused(client):
    _sign_in(client)  # the cookie the browser keeps
    token = client.cookies.get("kiboto_session")
    assert token
    users_db.set_session_locked(token, True)
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/api/docker/containers/abc/terminal/ws"):
            pass
    assert refused.value.code == session_lock.WS_LOCKED_CODE


# --- the guard on its own: what passes, and a live stream ended at the lock ---


def _run(app, scope, messages_in=()):
    sent = []
    inbox = list(messages_in)

    async def receive():
        return inbox.pop(0) if inbox else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(SessionLockGuard(app)(scope, receive, send))
    return sent


def test_the_guard_lets_an_unlocked_websocket_and_other_traffic_through():
    reached = []

    async def app(scope, receive, send):
        reached.append(scope["type"])

    _run(app, {"type": "websocket", "path": "/api/x/ws", "headers": []})
    _run(app, {"type": "lifespan"})
    _run(app, {"type": "http", "path": "/index.html", "headers": []})
    assert reached == ["websocket", "lifespan", "http"]


def test_a_live_stream_ends_at_its_next_event_once_its_session_is_locked(client):
    headers = _sign_in(client)
    token = headers["Authorization"].split()[1]
    users_db.validate_user_session(token)  # held in memory, as for any signed-in request

    async def stream(scope, receive, send):
        scope.setdefault("state", {})["token"] = token  # what auth_middleware leaves
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        await send({"type": "http.response.body", "body": b"data: 1\n\n", "more_body": True})
        users_db.set_session_locked(token, True)
        await send({"type": "http.response.body", "body": b"data: 2\n\n", "more_body": True})
        await send({"type": "http.response.body", "body": b"data: 3\n\n", "more_body": True})

    sent = _run(stream, {"type": "http", "path": "/api/stats/stream", "headers": []})
    bodies = [m.get("body") for m in sent if m["type"] == "http.response.body"]
    assert bodies == [b"data: 1\n\n", b""]  # ended, and nothing after it
    assert sent[-1]["more_body"] is False


def test_other_responses_of_a_locked_session_are_not_cut(client):
    headers = _sign_in(client)
    token = headers["Authorization"].split()[1]
    users_db.validate_user_session(token)
    users_db.set_session_locked(token, True)

    async def download(scope, receive, send):
        scope.setdefault("state", {})["token"] = token
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/zip")]})
        await send({"type": "http.response.body", "body": b"a", "more_body": True})
        await send({"type": "http.response.body", "body": b"b", "more_body": False})

    sent = _run(download, {"type": "http", "path": "/api/auth/unlock", "headers": []})
    assert [m.get("body") for m in sent[1:]] == [b"a", b"b"]


def test_open_while_locked_is_the_lock_screens_own_list():
    assert session_lock.open_while_locked("GET", "/api/v1/auth/me/")
    assert session_lock.open_while_locked("OPTIONS", "/api/anything")
    assert not session_lock.open_while_locked("GET", "/api/auth/me/preferences")
    assert not session_lock.open_while_locked("POST", "/api/auth/ticket")
    assert not session_lock.refused("GET", "/api/fans", {"locked": False})
    assert session_lock.refused("GET", "/api/fans", {"locked": True})
