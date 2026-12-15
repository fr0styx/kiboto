"""App Center's app page (appcv-e): who may read the logs, open a terminal, read the Compose file and
see its passwords (owner 14 Dec, security decisions), each enforced by the server, refusals included.

- Logs: everyone who may look after the app, as before (containers:read in App Center; a person the
  app was shared with to look after reads it through /api/apps/{name}/logs).
- Terminal and Compose: administrators and app managers only (containers:manage).
- "Show passwords": an administrator's password first; the values are never cached nor logged.
"""

import json
import secrets

import pytest
from starlette.websockets import WebSocketDisconnect

from backend.services import compose_synthesizer, docker_stacks, secrets_shown, terminal_gate
from backend.users_db import create_user, users_db_session

GOOD = "GoodPass123!"
COMPOSE = "services:\n  db:\n    image: postgres:16\n    environment:\n      POSTGRES_PASSWORD: s3cret-one\n"
ENV = "TZ=Europe/Berlin\nDB_PASSWORD=hunter2\n"
ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"


@pytest.fixture
def roles():
    """Two roles a household could make: one that only reads apps, one given only the terminal."""
    with users_db_session() as conn:
        for rid, scopes in (("ae_reader", ["containers:read"]), ("ae_shell", ["containers:exec", "system:view"])):
            conn.execute(
                "INSERT OR REPLACE INTO roles (id, name, description, scopes_json, is_system, created_at) "
                "VALUES (?,?,?,?,0,?)",
                (rid, rid, "", json.dumps(scopes), 1_796_400_000.0),
            )
    yield
    with users_db_session() as conn:
        conn.execute("DELETE FROM users WHERE role_id IN ('ae_reader', 'ae_shell')")
        conn.execute("DELETE FROM roles WHERE id IN ('ae_reader', 'ae_shell')")


def _login(client, role_id):
    name = f"ae{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def docker(monkeypatch):
    """A plain app (no host powers) with a password in its environment and a stack with a Compose
    file and .env on disk."""
    from backend import docker_client

    info = {"Config": {"Image": "nginx:1", "Env": ["DB_PASSWORD=hunter2", "TZ=UTC"]}, "HostConfig": {}}
    monkeypatch.setattr(docker_client, "request", lambda method, path, *a, **kw: (200, info))
    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", lambda cid: info)
    monkeypatch.setattr(
        compose_synthesizer,
        "get_container_compose_data",
        lambda cid, allow_unmasked=False: {"compose_yaml": COMPOSE if allow_unmasked else "masked", "masked_yaml": "m"},
    )
    monkeypatch.setattr(
        compose_synthesizer,
        "get_container_full_details",
        lambda cid, allow_unmasked=False: {
            "env": [{"key": "DB_PASSWORD", "value": "hunter2" if allow_unmasked else docker_stacks.MASK}],
            "overview": {"command": "run --password=x" if allow_unmasked else "run --password=••••••••"},
        },
    )
    monkeypatch.setattr(
        docker_stacks,
        "get_stack_details",
        lambda name: {"compose_yaml": COMPOSE, "env_content": ENV, "has_real_file": True, "containers": []},
    )
    monkeypatch.setattr(
        compose_synthesizer,
        "get_container_logs_chunk",
        lambda cid, tail=200: {"lines": [{"stream": "stdout", "ts": "", "msg": "ready"}]},
    )
    return info


def _events(kind):
    with users_db_session(None, readonly=True) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM security_audit_log WHERE event_type = ?", (kind,))]


# --- Logs -----------------------------------------------------------------------------------------


def test_logs_are_for_those_who_look_after_apps_and_no_one_else(client, auth_headers, docker, roles):
    url = "/api/docker/containers/web/logs"
    assert client.get(url, headers=auth_headers).status_code == 200  # an administrator
    assert client.get(url, headers=_login(client, "app_operator")).status_code == 200  # an app manager
    assert client.get(url, headers=_login(client, "ae_reader")).status_code == 200  # reads apps: as before
    assert client.get(url, headers=_login(client, "share_user")).status_code == 403  # an adult
    assert client.get(url, headers=_login(client, "kid")).status_code == 403


def test_a_person_the_app_is_shared_with_to_look_after_reads_only_its_logs(client, monkeypatch):
    from backend.services import app_use

    headers = _login(client, "share_user")
    monkeypatch.setattr(app_use, "logs", lambda user, name, tail=200: {"lines": ["ok"]})
    assert client.get("/api/apps/paperless/logs", headers=headers).status_code == 200

    def not_theirs(user, name, tail=200):
        raise app_use.NotYours(name)

    monkeypatch.setattr(app_use, "logs", not_theirs)
    assert client.get("/api/apps/paperless/logs", headers=headers).status_code == 404


# --- Terminal -------------------------------------------------------------------------------------


def test_the_terminal_is_for_administrators_and_app_managers(client, auth_headers, docker, roles, monkeypatch):
    ran = []
    monkeypatch.setattr(compose_synthesizer, "execute_in_container", lambda cid, cmd, **_kw: ran.append(cmd) or {})
    permit = "/api/docker/containers/web/terminal/permit"
    assert client.post(permit, headers=auth_headers, json={}).status_code == 200
    # an app manager: an administrator's password first, since a shell shows the app's passwords (A11-QA-5)
    asked = client.post(permit, headers=_login(client, "app_operator"), json={})
    assert asked.status_code == 409 and asked.json()["admin_name_needed"] is True
    shell = _login(client, "ae_shell")  # a role given only "containers:exec" is refused now
    assert client.post(permit, headers=shell, json={}).status_code == 403
    assert client.post("/api/docker/containers/web/exec", headers=shell, json={"cmd": "id"}).status_code == 403
    for role in ("ae_reader", "share_user"):
        assert client.post(permit, headers=_login(client, role), json={}).status_code == 403
    assert ran == []
    terminal_gate.clear()


def test_the_terminal_socket_refuses_a_role_that_only_holds_the_terminal_right(client, docker, roles, monkeypatch):
    from backend.services import docker_terminal

    async def stream(ws, cid, shell="/bin/sh"):
        await ws.send_text("ready")
        await ws.close()

    monkeypatch.setattr(docker_terminal, "stream_container_terminal", stream)
    url = "/api/docker/containers/web/terminal/ws"
    shell = _login(client, "ae_shell")
    ticket = client.post("/api/auth/ticket", headers=shell).json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"{url}?ticket={ticket}") as ws:
            ws.receive_text()
    assert closed.value.code == 1008
    manager = _login(client, "app_operator")
    ticket = client.post("/api/auth/ticket", headers=manager).json()["ticket"]
    me = client.get("/api/auth/me", headers=manager).json()
    permit = terminal_gate.issue(me.get("id") or me.get("user_id"), "web")  # the admin password's permit (A11-QA-5)
    with client.websocket_connect(f"{url}?ticket={ticket}&permit={permit}") as ws:
        assert ws.receive_text() == "ready"


# --- Compose --------------------------------------------------------------------------------------


def test_the_compose_file_is_for_administrators_and_app_managers(client, auth_headers, docker, roles):
    url = "/api/docker/containers/web/compose"
    assert client.get(url, headers=auth_headers).json()["compose_yaml"] == "masked"
    assert client.get(url, headers=_login(client, "app_operator")).status_code == 200
    assert client.get(url, headers=_login(client, "ae_reader")).status_code == 403  # was allowed before


def test_a_stack_is_read_without_its_files_by_someone_who_only_reads_apps(client, auth_headers, docker, roles):
    reader = client.get("/api/docker/stacks/paperless", headers=_login(client, "ae_reader")).json()
    assert "compose_yaml" not in reader and "env_content" not in reader and reader["compose_hidden"] is True
    manager = client.get("/api/docker/stacks/paperless", headers=_login(client, "app_operator")).json()
    assert "s3cret-one" not in manager["compose_yaml"] and "hunter2" not in manager["env_content"]
    assert docker_stacks.MASK in manager["env_content"] and manager["secrets_shown"] is False


# --- Show passwords -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,secret",
    [
        ("/api/docker/stacks/paperless/shown", "hunter2"),
        ("/api/docker/containers/web/compose/shown", "s3cret-one"),
        ("/api/docker/containers/web/details/shown", "hunter2"),
    ],
)
def test_show_passwords_asks_an_administrators_password_first(client, auth_headers, docker, path, secret):
    asked = client.post(path, headers=auth_headers, json={})
    assert asked.status_code == 409 and secret not in asked.text
    body = asked.json()
    assert body["error"] == "elevation_needs_password" and body["admin_name_needed"] is False
    wrong = client.post(path, headers=auth_headers, json={"current_password": "nope"})
    assert wrong.status_code == 403 and wrong.json()["error"] == "reauth_failed" and secret not in wrong.text
    ok = client.post(path, headers=auth_headers, json={"current_password": "admin"})
    assert ok.status_code == 200 and secret in ok.text
    assert ok.headers["cache-control"] == "no-store"  # for that view only: never cached


def test_an_app_manager_needs_an_administrators_name_and_password(client, docker):
    headers = _login(client, "app_operator")
    url = "/api/docker/stacks/paperless/shown"
    own = client.post(url, headers=headers, json={"current_password": GOOD})  # their own is not an admin's
    assert own.status_code == 409 and own.json()["admin_name_needed"] is True and "hunter2" not in own.text
    ok = client.post(url, headers=headers, json={"current_password": "admin", "admin_name": "admin"})
    assert ok.status_code == 200 and ok.json()["env_content"] == ENV


def test_show_passwords_is_refused_to_anyone_else_even_with_the_password(client, docker, roles):
    for role in ("ae_reader", "ae_shell", "share_user"):
        res = client.post(
            "/api/docker/stacks/paperless/shown",
            headers=_login(client, role),
            json={"current_password": "admin", "admin_name": "admin"},
        )
        assert res.status_code == 403 and "hunter2" not in res.text


def test_the_security_log_says_who_saw_which_apps_passwords_never_what_they_are(client, auth_headers, docker):
    before = len(_events(secrets_shown.EVENT))
    client.post("/api/docker/stacks/paperless/shown", headers=auth_headers, json={"current_password": "admin"})
    rows = _events(secrets_shown.EVENT)
    assert len(rows) == before + 1
    last = rows[-1]
    assert json.loads(last["details_json"] if "details_json" in last else last["details"]) == {
        "app": "paperless",
        "allowed_by": ADMIN_ID,
    }
    assert "hunter2" not in json.dumps(last) and "s3cret" not in json.dumps(last)


def test_a_bad_name_is_refused_before_any_password_is_checked(client, auth_headers):
    for path in ("/api/docker/stacks/a;b/shown", "/api/docker/containers/a;b/compose/shown"):
        assert client.post(path, headers=auth_headers, json={"current_password": "admin"}).status_code == 400


def test_a_stack_that_is_not_there_answers_404_after_the_password(client, auth_headers, monkeypatch):
    monkeypatch.setattr(docker_stacks, "get_stack_details", lambda name: {"containers": [], "has_real_file": False})
    res = client.post("/api/docker/stacks/gone/shown", headers=auth_headers, json={"current_password": "admin"})
    assert res.status_code == 404
    monkeypatch.setattr(compose_synthesizer, "get_container_compose_data", lambda cid, **_kw: {"error": "gone"})
    monkeypatch.setattr(compose_synthesizer, "get_container_full_details", lambda cid, **_kw: {"error": "gone"})
    for path in ("compose", "details"):
        res = client.post(
            f"/api/docker/containers/gone/{path}/shown", headers=auth_headers, json={"current_password": "admin"}
        )
        assert res.status_code == 404


# --- the Edit form saves without ever seeing the passwords ----------------------------------------


def test_a_hidden_value_left_as_shown_is_put_back_by_its_name():
    old = ["DB_PASSWORD=hunter2", "URL=postgres://sam:pw@db/x", "TZ=UTC"]
    sent = [
        "DB_PASSWORD=" + docker_stacks.MASK,
        "URL=postgres://sam:" + docker_stacks.MASK + "@db/x",
        "TZ=Europe/Berlin",
    ]
    assert secrets_shown.restore_env(sent, old) == [
        "DB_PASSWORD=hunter2",
        "URL=postgres://sam:pw@db/x",
        "TZ=Europe/Berlin",
    ]
    assert secrets_shown.restore_env(None, old) is None
    with pytest.raises(ValueError, match="DB_PASS2"):
        secrets_shown.restore_env(["DB_PASS2=" + docker_stacks.MASK], old)  # renamed: nothing to put back


def test_recreate_puts_the_hidden_values_back_and_refuses_lost_ones(client, auth_headers, docker, monkeypatch):
    from backend.services import container_mutator

    seen = {}
    monkeypatch.setattr(container_mutator, "recreate_container", lambda **kw: seen.update(kw) or {"status": "ok"})
    url = "/api/docker/containers/web/recreate"
    res = client.post(url, headers=auth_headers, json={"env": ["DB_PASSWORD=" + docker_stacks.MASK, "TZ=UTC"]})
    assert res.status_code == 200 and seen["env"] == ["DB_PASSWORD=hunter2", "TZ=UTC"]
    res = client.post(url, headers=auth_headers, json={"env": ["NEW_SECRET=" + docker_stacks.MASK]})
    assert res.status_code == 400 and "hidden text" in res.json()["detail"]
