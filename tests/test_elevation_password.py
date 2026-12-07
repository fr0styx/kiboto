"""Kiboto OS: a person's own app that asks for full control of the machine (privileged, the Docker
socket, the host's processes…) is allowed only with an admin's password, which the root service
checks itself; it then signs exactly those requests, once each. Kiboto's own containers need none,
and on the Companion nothing changes."""

import base64
import hashlib
import json
import logging

import pytest

from backend import docker_proxy
from backend.services import elevation_grants, elevation_password, host_door, ssh_admin

PRIVILEGED = {"Image": "homeassistant/home-assistant:stable", "HostConfig": {"Privileged": True}}
SOCKET = {"Image": "portainer/portainer-ce:2", "HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}}
TAILSCALE = {"Image": "tailscale/tailscale:latest", "HostConfig": {"NetworkMode": "host", "CapAdd": ["NET_ADMIN"]}}
GPU = {"Image": "openvino/model_server:latest-gpu", "HostConfig": {"Devices": [{"PathOnHost": "/dev/dri"}]}}
SECRET = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh():
    elevation_grants.clear()
    yield
    elevation_grants.clear()


@pytest.fixture
def kiboto_os(monkeypatch):
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)


@pytest.fixture
def root_service(monkeypatch):
    """door.call answered by the root service's own functions, the password checked by _reauth."""
    monkeypatch.setattr(ssh_admin, "_reauth", lambda user, pw, code: user == "u1" and pw == SECRET)

    def call(op, **kw):
        assert op == "docker.elevation_grant"
        try:
            return host_door.OPERATIONS[op].run(**kw)
        except PermissionError as e:
            raise elevation_password.door.DoorError(str(e), "permission") from None

    monkeypatch.setattr(elevation_password.door, "call", call)


def ticket(body):
    raw = json.dumps(body).encode()
    return host_door._docker_elevation_ticket(
        "POST", "/containers/create", hashlib.sha256(raw).hexdigest(), base64.b64encode(raw).decode()
    )["ticket"]


def test_refused_without_a_password(kiboto_os, root_service):
    with pytest.raises(elevation_password.PasswordNeeded) as e:
        elevation_password.allow([GPU, PRIVILEGED, SOCKET], None)
    assert e.value.reasons == ["privileged", "bind /var/run/docker.sock"]
    with pytest.raises(ValueError, match="admin's password is needed"):
        ticket(PRIVILEGED)  # nor can the web process get a ticket for it by itself


def test_refused_with_a_wrong_password(kiboto_os, root_service):
    with pytest.raises(elevation_password.PasswordRefused):
        elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", "wrong"))
    with pytest.raises(ValueError, match="admin's password is needed"):
        ticket(PRIVILEGED)


def test_signed_with_the_right_password_for_exactly_that_request_once(kiboto_os, root_service):
    elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", SECRET))
    t = ticket(PRIVILEGED)
    raw = json.dumps(PRIVILEGED).encode()
    assert docker_proxy.verify_elevation_ticket(t, "POST", "/containers/create", raw)
    assert not docker_proxy.verify_elevation_ticket(t, "POST", "/containers/create", raw)  # one use
    with pytest.raises(ValueError, match="admin's password"):
        ticket(PRIVILEGED)  # the grant is used up too
    with pytest.raises(ValueError, match="admin's password"):
        ticket(SOCKET)  # never granted: another request is not allowed by the same password
    changed = {**PRIVILEGED, "Cmd": ["sh"]}
    elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", SECRET))
    with pytest.raises(ValueError, match="admin's password"):
        ticket(changed)  # one byte different is another request


def test_a_grant_runs_out(kiboto_os, root_service, monkeypatch):
    elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", SECRET))
    now = elevation_grants.time.time()
    monkeypatch.setattr(elevation_grants.time, "time", lambda: now + elevation_grants.GRANT_SECONDS + 1)
    with pytest.raises(ValueError, match="admin's password"):
        ticket(PRIVILEGED)


def test_wrong_passwords_are_counted_by_the_root_service_too(kiboto_os, root_service):
    for _ in range(elevation_grants.TRIES):
        with pytest.raises(elevation_password.PasswordRefused):
            elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", "guess"))
    with pytest.raises(elevation_password.PasswordRefused, match="Too many"):
        elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", SECRET))


def test_kibotos_own_gpu_containers_need_no_password(kiboto_os, monkeypatch):
    monkeypatch.setattr(elevation_password.door, "call", lambda *a, **k: pytest.fail("the root service was asked"))
    elevation_password.allow([GPU], None)
    assert ticket(GPU)


def test_the_hosts_network_and_net_admin_need_a_password(kiboto_os, root_service):
    """Decision 16: a VPN or DNS app (the host's network, NET_ADMIN) asks like a privileged one."""
    with pytest.raises(elevation_password.PasswordNeeded) as e:
        elevation_password.allow([TAILSCALE], None)
    assert e.value.reasons == ["NetworkMode=host", "cap NET_ADMIN"]
    with pytest.raises(ValueError, match="admin's password is needed"):
        ticket(TAILSCALE)
    elevation_password.allow([TAILSCALE], elevation_password.Reauth("u1", SECRET))
    assert ticket(TAILSCALE)


def test_nothing_changes_on_the_companion(monkeypatch):
    monkeypatch.setattr(elevation_password.runtime, "managed_host", lambda: False)
    monkeypatch.setattr(elevation_password.door, "call", lambda *a, **k: pytest.fail("the root service was asked"))
    elevation_password.allow([PRIVILEGED], None)
    assert elevation_password.needs([PRIVILEGED]) == []


def test_the_password_is_never_logged_nor_shown(kiboto_os, root_service, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(elevation_password.PasswordRefused):
        elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", "wrong-" + SECRET))
    elevation_password.allow([PRIVILEGED], elevation_password.Reauth("u1", SECRET))
    assert SECRET not in caplog.text
    assert SECRET not in repr(elevation_password.Reauth("u1", SECRET, "123456"))


def test_the_grant_operation_checks_what_it_is_given(monkeypatch):
    monkeypatch.setattr(ssh_admin, "_reauth", lambda *a: True)
    with pytest.raises(ValueError):
        elevation_grants.grant_here("u1", SECRET, digests=["not-a-digest"])
    with pytest.raises(ValueError):
        elevation_grants.grant_here("u1", SECRET, digests=["a" * 64] * 21)
    with pytest.raises(ValueError):
        elevation_grants.grant_here("", SECRET, digests=["a" * 64])
    assert set(host_door.OPERATIONS["docker.elevation_grant"].args) == {"user_id", "password", "code", "digests"}


# --- the routes -------------------------------------------------------------------------------


def test_a_recreate_asks_for_the_password_then_passes_it(client, auth_headers, monkeypatch):
    from backend.services import container_mutator

    seen = []

    def recreate(**kw):
        seen.append(kw.get("reauth"))
        if kw.get("reauth") is None:
            raise elevation_password.PasswordNeeded(["privileged"])
        return {"status": "success", "target_name": "ha"}

    monkeypatch.setattr(container_mutator, "recreate_container", recreate)
    r = client.post("/api/docker/containers/ha/recreate", json={"name": "ha"}, headers=auth_headers)
    body = r.json()
    assert r.status_code == 409 and body["error"] == "elevation_needs_password"
    assert body["reasons"] == ["privileged"] and body["text"]["msg_key"] == "srv.elevation_needs_password"
    r = client.post(
        "/api/docker/containers/ha/recreate", json={"name": "ha", "current_password": "nope"}, headers=auth_headers
    )
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed" and len(seen) == 1
    r = client.post(
        "/api/docker/containers/ha/recreate", json={"name": "ha", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 200 and seen[-1].password == "admin"


def test_a_password_the_root_service_refuses_is_said(client, auth_headers, monkeypatch):
    from backend.services import container_mutator

    def recreate(**kw):
        raise elevation_password.PasswordRefused("The password or the code is not right.")

    monkeypatch.setattr(container_mutator, "recreate_container", recreate)
    r = client.post(
        "/api/docker/containers/ha/recreate", json={"name": "ha", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"


def test_a_stack_apply_asks_for_the_password_then_passes_it(client, auth_headers, monkeypatch):
    from backend.services import docker_stacks

    monkeypatch.setattr(docker_stacks, "preview_stack_apply", lambda *a: {"elevated": [], "steps": []})
    seen = []

    def start(name, yaml, env, elevated, owner=None, reauth=None, **_kw):
        seen.append(reauth)
        if reauth is None:
            raise elevation_password.PasswordNeeded(["bind /var/run/docker.sock"])
        return {"status": "started", "job": "j1", "steps": []}

    monkeypatch.setattr(docker_stacks, "start_stack_apply", start)
    body = {"compose_yaml": "services: {}"}
    r = client.post("/api/docker/stacks/portainer/apply", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["reasons"] == ["bind /var/run/docker.sock"]
    r = client.post(
        "/api/docker/stacks/portainer/apply", json={**body, "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["job"] == "j1" and seen[-1].user_id


def test_a_recreate_without_the_password_changes_nothing(kiboto_os, monkeypatch):
    from backend.services import container_mutator

    inspect = {
        "Id": "abc123",
        "Name": "/ha",
        "Config": {"Image": "homeassistant/home-assistant:stable", "Env": []},
        "HostConfig": {"Privileged": True},
        "State": {"Running": True},
    }
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: inspect)
    monkeypatch.setattr(container_mutator, "_docker_request", lambda *a, **k: pytest.fail("the container was touched"))
    monkeypatch.setattr(container_mutator.runtime, "own_container_hostname", lambda: "")
    with pytest.raises(elevation_password.PasswordNeeded) as e:
        container_mutator.recreate_container(cid="ha", env=["TZ=UTC"])
    assert "privileged" in e.value.reasons


def _signed_for(target, body):
    raw = json.dumps(body).encode()
    sha = hashlib.sha256(raw).hexdigest()
    return host_door._docker_elevation_ticket("POST", target, sha, base64.b64encode(raw).decode())["ticket"], raw


@pytest.mark.parametrize(
    "target", ["/containers/create?name=a6vpn", "/v1.43/containers/create?name=a6vpn", "/containers/create"]
)
def test_a_ticket_signed_for_a_named_create_lets_that_create_through_the_proxy(kiboto_os, root_service, target):
    """The root service signs what the app asked for (with ?name=) and the proxy checks the same text:
    a password-approved app is created, not refused as needing confirmation."""
    elevation_password.allow([TAILSCALE], elevation_password.Reauth("u1", SECRET))
    t, raw = _signed_for(target, TAILSCALE)
    ok, why, reasons = docker_proxy.check_request(
        "POST", target, {docker_proxy.ELEVATION_TICKET_HEADER: t}, raw, require_ticket=True
    )
    assert ok, why
    assert reasons == ["NetworkMode=host", "cap NET_ADMIN"]


@pytest.mark.parametrize(
    "used",
    [
        "/containers/create?name=other",
        "/containers/create",
        "/containers/create?name=a6vpn&name=other",
        "/containers/create?name=a6vpnx",
    ],
)
def test_a_ticket_for_one_name_never_creates_another(kiboto_os, root_service, used):
    elevation_password.allow([TAILSCALE], elevation_password.Reauth("u1", SECRET))
    t, raw = _signed_for("/containers/create?name=a6vpn", TAILSCALE)
    ok, why, _ = docker_proxy.check_request(
        "POST", used, {docker_proxy.ELEVATION_TICKET_HEADER: t}, raw, require_ticket=True
    )
    assert not ok
    assert "need confirmation" in why


def test_what_a_ticket_is_bound_to():
    assert docker_proxy.ticket_target("/v1.43/containers/create?name=a") == "/containers/create?name=a"
    assert docker_proxy.ticket_target("/containers/abc/exec") == "/containers/abc/exec"
    assert docker_proxy.ticket_target("/containers/../create?name=a") == ""
    assert docker_proxy.ticket_target("relative") == ""
