"""OS9-UI-2: a websocket already open when its session locks, or signs out, is closed at its next
frame and nothing more passes either way. OS9-UI-1: a person's push devices are the person's own,
not an API token's."""

import asyncio

import pytest

from backend import auth, session_lock, users_db
from backend.auth import SessionLockGuard

ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"


@pytest.fixture(autouse=True)
def _no_second_step():
    users_db.disable_user_mfa(ADMIN_ID)
    yield
    users_db.disable_user_mfa(ADMIN_ID)


def _session(client) -> str:
    r = client.post("/api/auth/login", json={"password": "admin"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    users_db.validate_user_session(token)  # held in memory, as for any signed-in request
    return token


def _socket_scope(token: str) -> dict:
    return {
        "type": "websocket",
        "path": "/api/docker/containers/web/terminal/ws",
        "headers": [(b"cookie", f"kiboto_session={token}".encode())],
    }


def _terminal(after_open):
    """A route that accepts, sends one frame, lets `after_open` change the session, then sends and
    reads once more; what it was given back is kept."""
    got = []

    async def app(scope, receive, send):
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.send", "text": "prompt$ "})
        after_open()
        got.append(await receive())
        await send({"type": "websocket.send", "text": "secret output"})
        await send({"type": "websocket.close", "code": 1000})

    return app, got


def _run(app, scope, frames):
    sent = []
    inbox = list(frames)

    async def receive():
        return inbox.pop(0) if inbox else {"type": "websocket.disconnect", "code": 1000}

    async def send(message):
        sent.append(message)

    asyncio.run(SessionLockGuard(app)(scope, receive, send))
    return sent


def test_an_open_terminal_is_closed_when_its_session_locks(client):
    token = _session(client)
    app, got = _terminal(lambda: users_db.set_session_locked(token, True))
    sent = _run(app, _socket_scope(token), [{"type": "websocket.receive", "text": "rm -rf /data\n"}])
    assert [m["type"] for m in sent] == ["websocket.accept", "websocket.send", "websocket.close"]
    assert sent[-1]["code"] == session_lock.WS_LOCKED_CODE and sent[-1]["reason"] == session_lock.LOCKED_ERROR
    assert got == [{"type": "websocket.disconnect", "code": 1000}]  # the typed line never reached it


def test_an_open_console_is_closed_when_its_session_signs_out(client, monkeypatch):
    monkeypatch.setattr(auth._SocketWatch, "RECHECK_S", 0.0)
    token = _session(client)
    app, _got = _terminal(lambda: users_db.revoke_user_session(token))
    sent = _run(app, _socket_scope(token), [])  # the route's own next frame finds it signed out
    assert sent[-1] == {
        "type": "websocket.close",
        "code": session_lock.WS_SIGNED_OUT_CODE,
        "reason": session_lock.SIGNED_OUT_ERROR,
    }
    assert not any(m.get("text") == "secret output" for m in sent)


def test_an_open_socket_of_an_open_session_carries_on(client):
    token = _session(client)
    app, got = _terminal(lambda: None)
    sent = _run(app, _socket_scope(token), [{"type": "websocket.receive", "text": "ls\n"}])
    assert [m.get("text") for m in sent if m["type"] == "websocket.send"] == ["prompt$ ", "secret output"]
    assert got == [{"type": "websocket.receive", "text": "ls\n"}]
    assert sent[-1] == {"type": "websocket.close", "code": 1000}


def test_a_session_not_in_memory_is_read_again_only_now_and_then(client, monkeypatch):
    token = _session(client)
    reads = []
    monkeypatch.setattr(users_db, "cached_session_state", lambda t: "")
    monkeypatch.setattr(auth, "validate_user_session", lambda t: reads.append(t) or {"locked": False})
    app, _got = _terminal(lambda: None)
    sent = _run(app, _socket_scope(token), [{"type": "websocket.receive", "text": "x"}])
    assert sent[-1] == {"type": "websocket.close", "code": 1000}
    assert reads == [token]  # at the open; frames within RECHECK_S don't read it again
    assert users_db.cached_session_state("") == ""


# ---- OS9-UI-1: push devices ----


@pytest.fixture
def push_store(tmp_path, monkeypatch):
    from backend.services import web_push as wp

    monkeypatch.setattr(wp, "KEY_FILE", str(tmp_path / "vapid.json"))
    monkeypatch.setattr(wp, "SUBS_FILE", str(tmp_path / "subs.json"))
    monkeypatch.setattr(wp, "valid_endpoint", lambda e: e.startswith("https://"))
    return wp


def test_an_api_token_cannot_reach_its_owners_push_devices(client, push_store):
    token, _ = users_db.create_scoped_api_token(ADMIN_ID, "os9 dashboard", ["*"])
    bearer = {"Authorization": f"Bearer {token}"}
    sub = {"endpoint": "https://push.example.com/send/abc", "keys": {"p256dh": "AAAA", "auth": "AAAA"}}
    calls = [
        client.post("/api/push/subscribe", json=sub, headers=bearer),
        client.post("/api/push/unsubscribe", json={"endpoint": sub["endpoint"]}, headers=bearer),
        client.get("/api/push/devices", headers=bearer),
        client.delete("/api/push/devices/0123456789abcdef", headers=bearer),
        client.post("/api/push/test", headers=bearer),
    ]
    for r in calls:
        assert r.status_code == 403 and r.json()["error"] == "session_required", r.text
    assert push_store.subscriptions("admin") == []
    person = {"Authorization": f"Bearer {_session(client)}"}
    assert client.get("/api/push/devices", headers=person).json() == []
