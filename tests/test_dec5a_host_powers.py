"""A terminal or a command into an app with host powers needs an administrator's password (other
apps' terminals open as before), and someone who is not an administrator gives an app another
person's private folder, the virtual machines' disks or a whole pool only with an administrator's
password; the apps' folder and the folders they may write stay free."""

import os
import secrets

import pytest

from backend.services import operator_mounts, terminal_gate
from backend.users_db import create_user

GOOD = "GoodPass123!"
PRIVILEGED = {"Image": "homeassistant/home-assistant:stable", "HostConfig": {"Privileged": True}}
PLAIN = {"Image": "nginx:1", "HostConfig": {}}


def _login(client, role_id="app_operator"):
    name = f"op{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert res.status_code == 200, res.text
    return name, {"Authorization": f"Bearer {res.json()['token']}"}


def _container(monkeypatch, body):
    """The container Docker describes, for every inspect the gate makes."""
    from backend import docker_client

    info = {"Config": {"Image": body["Image"]}, "HostConfig": body["HostConfig"]}
    monkeypatch.setattr(docker_client, "request", lambda method, path, *a, **kw: (200, info))


# --- the gate itself ---------------------------------------------------------------------------


def test_host_powers_are_read_from_the_containers_own_settings(monkeypatch):
    _container(monkeypatch, PRIVILEGED)
    assert terminal_gate.host_powers("web") == ["privileged"]
    _container(monkeypatch, {"Image": "x", "HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}})
    assert terminal_gate.host_powers("web") == ["bind /var/run/docker.sock"]
    _container(monkeypatch, PLAIN)
    assert terminal_gate.host_powers("web") == []


def test_host_powers_of_a_container_docker_cant_describe_are_none(monkeypatch):
    from backend import docker_client

    monkeypatch.setattr(docker_client, "request", lambda *a, **kw: (404, {"message": "no such container"}))
    assert terminal_gate.host_powers("gone") == []

    def down(*a, **kw):
        raise docker_client.DockerUnavailable(503, "no socket")

    monkeypatch.setattr(docker_client, "request", down)
    assert terminal_gate.host_powers("web") == []


def test_a_permit_is_for_one_person_one_app_once_and_runs_out(monkeypatch):
    p = terminal_gate.issue("u1", "web")
    assert not terminal_gate.take(p, "u2", "web")  # another person: used up all the same
    assert not terminal_gate.take(p, "u1", "web")
    p = terminal_gate.issue("u1", "web")
    assert not terminal_gate.take(p, "u1", "db")
    p = terminal_gate.issue("u1", "web")
    assert terminal_gate.take(p, "u1", "web") and not terminal_gate.take(p, "u1", "web")
    p = terminal_gate.issue("u1", "web")
    now = terminal_gate.time.time()
    monkeypatch.setattr(terminal_gate.time, "time", lambda: now + terminal_gate.PERMIT_SECONDS + 1)
    assert not terminal_gate.take(p, "u1", "web")
    assert not terminal_gate.take("", "u1", "web")
    terminal_gate.clear()


# --- the routes ---------------------------------------------------------------------------------


def test_a_plain_apps_terminal_gets_a_permit_without_a_password(client, auth_headers, monkeypatch):
    _container(monkeypatch, PLAIN)
    res = client.post("/api/docker/containers/web/terminal/permit", headers=auth_headers, json={})
    assert res.status_code == 200, res.text
    assert terminal_gate.take(res.json()["permit"], "admin-00000000-0000-0000-0000-000000000001", "web")


def test_an_admin_types_their_own_password_for_a_terminal_into_an_app_with_host_powers(
    client, auth_headers, monkeypatch
):
    _container(monkeypatch, PRIVILEGED)
    res = client.post("/api/docker/containers/web/terminal/permit", headers=auth_headers, json={})
    assert res.status_code == 409
    body = res.json()
    assert body["error"] == "elevation_needs_password" and body["reasons"] == ["privileged"]
    assert body["admin_name_needed"] is False and body["text"]["msg_key"] == "srv.terminal_needs_password"
    wrong = client.post(
        "/api/docker/containers/web/terminal/permit", headers=auth_headers, json={"current_password": "nope"}
    )
    assert wrong.status_code == 403 and wrong.json()["error"] == "reauth_failed"
    ok = client.post(
        "/api/docker/containers/web/terminal/permit", headers=auth_headers, json={"current_password": "admin"}
    )
    assert ok.status_code == 200 and ok.json()["permit"]


def test_an_app_operator_needs_an_administrators_name_and_password(client, monkeypatch):
    _container(monkeypatch, PRIVILEGED)
    _name, headers = _login(client)
    url = "/api/docker/containers/web/terminal/permit"
    asked = client.post(url, headers=headers, json={})
    assert asked.status_code == 409 and asked.json()["admin_name_needed"] is True
    own = client.post(url, headers=headers, json={"current_password": GOOD})  # their own is not an admin's
    assert own.status_code == 409 and own.json()["admin_name_needed"] is True
    stranger = client.post(url, headers=headers, json={"current_password": "admin", "admin_name": "nobody-here"})
    assert stranger.status_code == 403 and stranger.json()["error"] == "reauth_failed"
    ok = client.post(url, headers=headers, json={"current_password": "admin", "admin_name": "admin"})
    assert ok.status_code == 200 and ok.json()["permit"]


def test_a_command_into_an_app_with_host_powers_asks_too(client, auth_headers, monkeypatch):
    from backend.services import compose_synthesizer

    ran = []
    monkeypatch.setattr(
        compose_synthesizer, "execute_in_container", lambda cid, cmd, **_kw: ran.append(cmd) or {"success": True}
    )
    _container(monkeypatch, PRIVILEGED)
    url = "/api/docker/containers/web/exec"
    assert client.post(url, headers=auth_headers, json={"cmd": "id"}).status_code == 409
    assert "id" not in ran  # refused before the command reached the app
    res = client.post(url, headers=auth_headers, json={"cmd": "id", "current_password": "admin"})
    assert res.status_code == 200 and ran == ["id"]
    _container(monkeypatch, PLAIN)
    assert client.post(url, headers=auth_headers, json={"cmd": "ls"}).status_code == 200 and ran[-1] == "ls"


def test_the_terminal_socket_of_an_app_with_host_powers_needs_the_permit(client, auth_headers, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from backend.services import docker_terminal

    async def stream(ws, cid, shell="/bin/sh"):
        await ws.send_text("ready")
        await ws.close()

    monkeypatch.setattr(docker_terminal, "stream_container_terminal", stream)
    _container(monkeypatch, PRIVILEGED)

    def ticket():
        return client.post("/api/auth/ticket", headers=auth_headers).json()["ticket"]

    url = "/api/docker/containers/web/terminal/ws"
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"{url}?ticket={ticket()}") as ws:
            ws.receive_text()
    assert closed.value.code == 1008 and "password" in closed.value.reason
    permit = terminal_gate.issue("admin-00000000-0000-0000-0000-000000000001", "web")
    with client.websocket_connect(f"{url}?ticket={ticket()}&permit={permit}") as ws:
        assert ws.receive_text() == "ready"
    _container(monkeypatch, PLAIN)  # other apps' terminals open as before
    with client.websocket_connect(f"{url}?ticket={ticket()}") as ws:
        assert ws.receive_text() == "ready"


# --- folders an app operator may give an app ----------------------------------------------------


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """A pool with the apps' folder, people's folders and the virtual machines' folder."""
    from backend import config, places
    from backend.services import apps_place, share_access

    pool = tmp_path / "pool"
    for sub in ("appdata/web", "homes/sam", "homes/op", "vms/win", "media", "family"):
        (pool / sub).mkdir(parents=True)
    real = os.path.realpath(pool)
    monkeypatch.setattr(config, "POOL_PATH", real)
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [os.path.join(real, "homes")])
    monkeypatch.setattr(places, "recorded", lambda kind: os.path.join(real, "vms") if kind == "vms" else "")
    monkeypatch.setattr(apps_place, "roots", lambda: [os.path.join(real, "appdata")])
    grants = {os.path.join(real, "family"): "write", os.path.join(real, "media"): "read"}

    def level(username, path):
        if path.startswith(os.path.join(real, "homes", username)):
            return "write"
        return next((lvl for root, lvl in grants.items() if path.startswith(root)), "none")

    monkeypatch.setattr(share_access, "level_for", level)
    return real


class _Who:
    def __init__(self, username, scopes):
        self.username, self.user_id, self.scopes = username, f"id-{username}", scopes

    def has_scope(self, scope):
        return scope in self.scopes or "*" in self.scopes


OPERATOR = _Who("op", ["containers:*", "system:view"])
ADMIN = _Who("boss", ["*"])


def test_what_an_app_operator_may_give_an_app_freely(storage):
    for free in ("appdata/web", "homes/op", "family", "media"):
        assert operator_mounts.path_reason(os.path.join(storage, free), "op") == "", free
    assert operator_mounts.path_reason("named-volume", "op") == ""


def test_what_needs_an_administrators_password(storage):
    said = operator_mounts.path_reason
    assert said(os.path.join(storage, "homes/sam"), "op").startswith("another person's private folder")
    assert said(os.path.join(storage, "homes"), "op").startswith("another person's private folder")
    assert said(os.path.join(storage, "vms/win"), "op").startswith("the virtual machines' disks")
    assert said(storage, "op").startswith("the whole pool")
    assert said("/mnt", "op").startswith("the whole pool")
    os.symlink(os.path.join(storage, "homes/sam"), os.path.join(storage, "appdata/web/peek"))
    assert said(os.path.join(storage, "appdata/web/peek"), "op").startswith("another person's")  # where it leads


def test_bind_mounts_of_a_create_request_are_judged_and_admins_are_never_asked(storage):
    body = {
        "HostConfig": {
            "Binds": [f"{storage}/homes/sam:/data", "conf:/config", f"{storage}/appdata/web:/app"],
            "Mounts": [{"Type": "bind", "Source": f"{storage}/vms"}, {"Type": "volume", "Source": "x"}],
        }
    }
    found = operator_mounts.reasons(OPERATOR, [body])
    assert len(found) == 2 and found[0].startswith("another person's") and found[1].startswith("the virtual")
    assert operator_mounts.reasons(ADMIN, [body]) == []
    with pytest.raises(operator_mounts.AdminNeeded):
        operator_mounts.require(OPERATOR, None, [body])
    operator_mounts.require(OPERATOR, None, [{"HostConfig": {"Binds": [f"{storage}/family:/f"]}}])


def test_an_administrators_password_lets_it_through(storage, monkeypatch):
    from backend.services.elevation_password import Reauth

    body = {"HostConfig": {"Binds": [f"{storage}/homes/sam:/data"]}}
    admin = create_user(f"ad{secrets.token_hex(3)}", "Ad", GOOD, role_id="superadmin")
    operator_mounts.require(OPERATOR, Reauth(admin["id"], GOOD), [body])
    other = create_user(f"op{secrets.token_hex(3)}", "Op", GOOD, role_id="app_operator")
    with pytest.raises(operator_mounts.AdminNeeded):
        operator_mounts.require(OPERATOR, Reauth(other["id"], GOOD), [body])  # not an administrator's


def test_an_app_operators_compose_file_with_a_private_folder_asks_for_an_admin(client, storage, monkeypatch):
    from backend.services import docker_stacks

    made = [{"Image": "alpine:3", "HostConfig": {"Binds": [f"{storage}/homes/sam:/peek"]}}]
    started = []

    def start(stack, compose, env, elevated, owner, reauth, on_done=None, mounts_check=None):
        mounts_check(made)
        started.append(reauth)
        return {"job_id": "j1"}

    monkeypatch.setattr(docker_stacks, "preview_stack_apply", lambda *a, **kw: {"elevated": [], "steps": []})
    monkeypatch.setattr(docker_stacks, "start_stack_apply", start)
    _name, headers = _login(client)
    url = "/api/docker/stacks/peek/apply"
    asked = client.post(url, headers=headers, json={"compose_yaml": "services: {}"})
    assert asked.status_code == 409, asked.text
    body = asked.json()
    assert body["admin_name_needed"] is True and body["text"]["msg_key"] == "srv.operator_mounts_need_admin"
    assert started == []
    ok = client.post(
        url, headers=headers, json={"compose_yaml": "services: {}", "current_password": "admin", "admin_name": "admin"}
    )
    assert ok.status_code == 200, ok.text
    assert started[0].user_id == "admin-00000000-0000-0000-0000-000000000001"


def test_an_app_operators_install_into_a_private_folder_asks_for_an_admin(client, storage):
    _name, headers = _login(client)
    res = client.post(
        "/api/docker/catalog/jellyfin/deploy", headers=headers, json={"storage_root": f"{storage}/homes/sam"}
    )
    assert res.status_code == 409 and res.json()["admin_name_needed"] is True


def test_an_administrators_password_for_someone_else_is_logged_with_the_address(client, monkeypatch):
    from backend.users_db import users_db_session

    _container(monkeypatch, PRIVILEGED)
    name, headers = _login(client)
    url = "/api/docker/containers/web/terminal/permit"
    ok = client.post(url, headers=headers, json={"current_password": "admin", "admin_name": "admin"})
    assert ok.status_code == 200
    with users_db_session() as conn:
        rows = conn.execute(
            "SELECT event_type, actor_username, actor_ip FROM security_audit_log"
            " WHERE event_type IN ('docker.admin_password_for', 'docker.elevation_allowed') ORDER BY id DESC LIMIT 2"
        ).fetchall()
    assert {r[0] for r in rows} == {"docker.admin_password_for", "docker.elevation_allowed"}
    assert all(r[2] for r in rows)  # the request's address, as on every other row
    assert all(r[1] == name for r in rows)  # the person who typed it, not the administrator


def _rows_since(first, kinds):
    from backend.users_db import users_db_session

    marks = ",".join("?" for _ in kinds)
    with users_db_session() as conn:
        return conn.execute(
            "SELECT event_type, status, actor_username, actor_ip, details_json FROM security_audit_log"
            f" WHERE id > ? AND event_type IN ({marks}) ORDER BY id",
            (first, *kinds),
        ).fetchall()


def _last_id():
    from backend.users_db import users_db_session

    with users_db_session() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM security_audit_log").fetchone()[0]


def test_a_wrong_administrators_password_is_logged_under_who_tried(client, monkeypatch):
    import json

    _container(monkeypatch, PRIVILEGED)
    name, headers = _login(client)
    first = _last_id()
    url = "/api/docker/containers/web/terminal/permit"
    wrong = client.post(url, headers=headers, json={"current_password": "nope", "admin_name": "admin"})
    assert wrong.status_code == 403
    rows = _rows_since(first, ("docker.elevation_allowed",))
    assert [(r[0], r[1], r[2]) for r in rows] == [("docker.elevation_allowed", "failure", name)]
    assert json.loads(rows[0][4]) == {"why": "reauth", "admin": "admin"}


def test_a_terminal_opened_with_a_password_is_logged_with_the_address(client, auth_headers, monkeypatch):
    _container(monkeypatch, PRIVILEGED)
    first = _last_id()
    ok = client.post(
        "/api/docker/containers/web/terminal/permit", headers=auth_headers, json={"current_password": "admin"}
    )
    assert ok.status_code == 200
    rows = _rows_since(first, ("container.terminal.allowed",))
    assert len(rows) == 1 and rows[0][2] == "admin" and rows[0][3]  # the request's address
