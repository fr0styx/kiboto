"""Decision 16 (Kiboto OS): an app on the host's network or with NET_ADMIN (a VPN, a DNS filter, a
media server found by multicast) is installed only with an admin's password, asked once at the
install as for a privileged app: from the catalog, Tailscale and NetBird. Its updates then wait
for an administrator (told, never installed by themselves). The Companion asks nothing."""

import pytest

from backend.hardware.net import tailscale, tailscale_setup
from backend.services import app_catalog, elevation_password, netbird, remote_access


@pytest.fixture
def kiboto_os(monkeypatch):
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)


def test_the_catalog_says_which_apps_ask(kiboto_os):
    assert app_catalog.password_reasons_for("wg-easy")[1] == ["cap NET_ADMIN"]
    assert app_catalog.password_reasons_for("minidlna")[1] == ["NetworkMode=host"]
    assert app_catalog.password_reasons_for("vaultwarden")[1] == []


def test_the_companion_asks_nothing(monkeypatch):
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    assert app_catalog.password_reasons_for("wg-easy")[1] == []


def test_a_catalog_install_asks_before_it_starts_then_passes_the_password_on(
    kiboto_os, monkeypatch, client, auth_headers
):
    from backend.api import elevation_auth

    seen = []

    def deploy(app_id, **kw):
        seen.append(kw.get("reauth"))
        yield {"step": "done", "percent": 100, "message": "ok", "done": True}

    monkeypatch.setattr(app_catalog, "stream_deploy_catalog_app", deploy)
    r = client.post("/api/docker/catalog/wg-easy/deploy", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == elevation_password.ERROR
    assert r.json()["reasons"] == ["cap NET_ADMIN"] and seen == []
    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code, **_kw: elevation_password.Reauth("u1", pw))
    r = client.post("/api/docker/catalog/wg-easy/deploy", json={"current_password": "pw"}, headers=auth_headers)
    assert r.status_code == 200 and seen and seen[0].user_id == "u1"


def test_without_the_password_nothing_is_created(kiboto_os, monkeypatch):
    calls = []
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: calls.append(a) or (500, {}))
    body = {"Image": "ghcr.io/wg-easy/wg-easy:15", "HostConfig": {"CapAdd": ["NET_ADMIN"]}}
    events = list(app_catalog._swap_in("wg-easy", body, True, None, None))
    assert events and events[-1]["step"] == "error" and "admin's password" in events[-1]["message"]
    assert calls == []


def test_tailscale_asks_before_its_container_is_made(kiboto_os, monkeypatch):
    made = []
    monkeypatch.setattr(tailscale, "installed", lambda: False)
    monkeypatch.setattr(tailscale, "set_login_server", lambda s: None)

    def deploy(**kw):
        made.append(kw)

    monkeypatch.setattr(tailscale_setup, "deploy_tailscale_container", deploy)
    with pytest.raises(elevation_password.PasswordNeeded) as e:
        remote_access.connect()
    assert e.value.reasons == ["NetworkMode=host", "cap NET_ADMIN"] and made == []


def test_the_tailscale_route_asks_then_passes_the_password_on(kiboto_os, monkeypatch, client, auth_headers):
    from backend.api import elevation_auth

    seen = []

    def connect(login_server="", auth_key="", reauth=None):
        seen.append(reauth)
        if reauth is None:
            raise elevation_password.PasswordNeeded(["NetworkMode=host", "cap NET_ADMIN"])
        return {"state": "running"}

    monkeypatch.setattr("backend.confirmations.consume", lambda *a, **k: True)
    monkeypatch.setattr(remote_access, "connect", connect)
    r = client.post("/api/network/remote-access/connect", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["app"] == "Tailscale"
    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code, **_kw: elevation_password.Reauth("u1", pw))
    r = client.post("/api/network/remote-access/connect", json={"current_password": "pw"}, headers=auth_headers)
    assert r.status_code == 200 and seen[-1].user_id == "u1"


def test_netbird_asks_before_its_container_is_made(kiboto_os, monkeypatch):
    monkeypatch.setattr(netbird, "_pull", lambda: pytest.fail("downloaded before the password"))
    with pytest.raises(elevation_password.PasswordNeeded):
        netbird._create("Setup-Key-Dummy-77", "", None)


def test_an_update_of_such_an_app_waits_for_an_administrator(kiboto_os, monkeypatch):
    """The same check as a privileged app's: no password, no new container (app_updates tells)."""
    monkeypatch.setattr(elevation_password.door, "call", lambda *a, **k: pytest.fail("the root service was asked"))
    body = {"Image": "homebridge/homebridge:latest", "HostConfig": {"NetworkMode": "host"}}
    with pytest.raises(elevation_password.PasswordNeeded):
        elevation_password.allow([body], None)
    from backend.services.container_mutator import admin_needed_errors

    assert elevation_password.PasswordNeeded in admin_needed_errors()


def test_a_net_admin_app_carries_the_elevated_header_on_kiboto_os_only(monkeypatch):
    """So its create asks the root service for a ticket (which the admin's grant allows)."""
    from backend import docker_proxy

    body = {"Image": "ghcr.io/wg-easy/wg-easy:15", "HostConfig": {"CapAdd": ["NET_ADMIN"]}}
    monkeypatch.setattr(docker_proxy, "_enforced", lambda require_ticket: True)
    assert docker_proxy.reasons_here("/containers/create", body) == ["cap NET_ADMIN"]
    from backend.services import docker_stacks

    assert docker_stacks.elevated_reasons_for(body) == ["cap NET_ADMIN"]  # a stack lists it as host access
    monkeypatch.setattr(docker_proxy, "_enforced", lambda require_ticket: False)
    assert docker_proxy.reasons_here("/containers/create", body) == []  # the Companion as before
