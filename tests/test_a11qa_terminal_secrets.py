"""A11-QA-5: a terminal shows an app's passwords (`env`), so someone who is not an administrator (an
app manager) opens any app's terminal, or runs a command in it, only with an administrator's
password, as "Show passwords" asks; the security log then has the secrets row. Administrators are
unchanged: a plain app's terminal opens for them as before."""

import pytest

from backend.services import secrets_shown, terminal_gate
from tests.test_dec5a_host_powers import PLAIN, _container, _login


def _rows(event, seen):
    return [e for e in seen if e[0] == event]


def test_an_app_manager_needs_an_administrators_password_for_a_plain_apps_terminal(client, monkeypatch):
    from backend import users_db

    seen = []
    real = users_db.log_security_event
    monkeypatch.setattr(
        users_db, "log_security_event", lambda ev, *a, **kw: seen.append((ev, kw)) or real(ev, *a, **kw)
    )
    _container(monkeypatch, PLAIN)
    _name, headers = _login(client)
    url = "/api/docker/containers/web/terminal/permit"
    asked = client.post(url, headers=headers, json={})
    assert asked.status_code == 409
    body = asked.json()
    assert body["error"] == "elevation_needs_password" and body["admin_name_needed"] is True
    assert body["reasons"] == [] and body["text"]["msg_key"] == "srv.terminal_shows_secrets"
    ok = client.post(url, headers=headers, json={"current_password": "admin", "admin_name": "admin"})
    assert ok.status_code == 200 and ok.json()["permit"]
    (row,) = _rows(secrets_shown.EVENT, seen)  # logged as a passwords view
    assert row[1]["details"]["app"] == "web"


def test_an_app_managers_command_asks_too(client, monkeypatch):
    from backend.services import compose_synthesizer

    ran = []
    monkeypatch.setattr(
        compose_synthesizer, "execute_in_container", lambda cid, cmd, **_kw: ran.append(cmd) or {"success": True}
    )
    _container(monkeypatch, PLAIN)
    _name, headers = _login(client)
    url = "/api/docker/containers/web/exec"
    assert client.post(url, headers=headers, json={"cmd": "env"}).status_code == 409 and ran == []
    res = client.post(url, headers=headers, json={"cmd": "env", "current_password": "admin", "admin_name": "admin"})
    assert res.status_code == 200 and ran == ["env"]


def test_an_app_managers_socket_needs_the_permit(client, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from backend.services import docker_terminal
    from backend.users_db import get_user_by_username

    async def stream(ws, cid, shell="/bin/sh"):
        await ws.send_text("ready")
        await ws.close()

    monkeypatch.setattr(docker_terminal, "stream_container_terminal", stream)
    _container(monkeypatch, PLAIN)
    name, headers = _login(client)

    def ticket():
        return client.post("/api/auth/ticket", headers=headers).json()["ticket"]

    url = "/api/docker/containers/web/terminal/ws"
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"{url}?ticket={ticket()}") as ws:
            ws.receive_text()
    assert closed.value.code == 1008 and "password" in closed.value.reason
    permit = terminal_gate.issue(get_user_by_username(name)["id"], "web")
    with client.websocket_connect(f"{url}?ticket={ticket()}&permit={permit}") as ws:
        assert ws.receive_text() == "ready"


def test_an_administrator_opens_a_plain_apps_terminal_as_before(client, auth_headers, monkeypatch):
    _container(monkeypatch, PLAIN)
    res = client.post("/api/docker/containers/web/terminal/permit", headers=auth_headers, json={})
    assert res.status_code == 200 and res.json()["permit"]
