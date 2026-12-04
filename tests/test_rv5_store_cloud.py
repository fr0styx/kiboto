"""R5-SECSTORE-7 (option a): a non-admin's own cloud account may not point at an app or VM on this
machine (a container bridge, a Docker network) or at the host Kiboto runs in a container on, and the
check runs again before each mount. R5-SECSTORE-8: an abandoned cloud sign-in does not block others."""

import ipaddress
import json
import types

import pytest

from backend.services import remote_guard, remote_mounts, ssrf_guard


@pytest.fixture
def here(monkeypatch):
    table = {"apps.example.org": ["172.18.0.5"], "dav.example.org": ["93.184.216.34"], "nas.lan": ["192.168.1.20"]}
    monkeypatch.setattr(
        ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address(a) for a in table.get(host, [])]
    )
    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda run=None: {"192.168.1.10"})
    links = [
        {"ifname": "br0", "addr_info": [{"local": "192.168.1.10", "prefixlen": 24}]},  # the home network
        {"ifname": "docker0", "addr_info": [{"local": "172.17.0.1", "prefixlen": 16}]},
        {"ifname": "br-0123456789ab", "addr_info": [{"local": "172.18.0.1", "prefixlen": 16}]},
        {"ifname": "virbr0", "addr_info": [{"local": "192.168.122.1", "prefixlen": 24}]},
    ]
    monkeypatch.setattr(ssrf_guard, "_ip_links", lambda run=None: links)
    monkeypatch.setattr(ssrf_guard, "_docker_networks", lambda: [ipaddress.ip_network("10.89.0.0/24")])
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda run=None: {"192.168.1.2"})
    return table


@pytest.mark.parametrize(
    "host",
    ["172.18.0.5", "apps.example.org", "172.17.0.1", "192.168.122.40", "10.89.0.7", "192.168.1.2", "192.168.1.10"],
)
def test_apps_vms_and_the_host_are_refused(here, host):
    assert ssrf_guard.this_machine(host)


@pytest.mark.parametrize("host", ["192.168.1.20", "nas.lan", "dav.example.org", "8.8.8.8"])
def test_the_home_network_and_the_internet_stay_allowed(here, host):
    assert ssrf_guard.this_machine(host) == ""


def test_bridges_and_docker_networks_are_read_from_ip_and_docker(monkeypatch):
    out = json.dumps(
        [
            {"ifname": "br0", "addr_info": [{"local": "192.168.1.10", "prefixlen": 24}]},
            {"ifname": "docker0", "addr_info": [{"local": "172.17.0.1", "prefixlen": 16}, {"local": "x"}]},
        ]
    )
    links = ssrf_guard._ip_links(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=out))
    assert ssrf_guard._bridge_networks(links) == [ipaddress.ip_network("172.17.0.0/16")]
    from backend import docker_client

    nets = [
        {"Driver": "bridge", "IPAM": {"Config": [{"Subnet": "172.20.0.0/16", "Gateway": "172.20.0.1"}]}},
        {"Driver": "macvlan", "IPAM": {"Config": [{"Subnet": "192.168.1.0/24"}]}},  # the home network
        {"Driver": "bridge", "IPAM": {"Config": [{}]}},
    ]
    monkeypatch.setattr(docker_client, "request", lambda m, p, **k: (200, nets))
    assert ssrf_guard._docker_networks() == [ipaddress.ip_network("172.20.0.0/16")]

    def away(*a, **k):
        raise docker_client.DockerUnavailable(0, "no socket")

    monkeypatch.setattr(docker_client, "request", away)
    assert ssrf_guard._docker_networks() == []


def test_in_a_container_the_gateway_and_the_hosts_own_addresses_count(monkeypatch):
    monkeypatch.setattr("backend.runtime.in_container", lambda: True)
    routes = json.dumps([{"dst": "default", "gateway": "172.17.0.1", "dev": "eth0"}])
    monkeypatch.setattr(
        "backend.hardware.net.unraid_cfg._parse_unraid_network_cfg", lambda: {"IPADDR[0]": "192.168.1.2"}
    )
    got = ssrf_guard._host_addresses(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=routes))
    assert got == {"172.17.0.1", "192.168.1.2"}
    monkeypatch.setattr("backend.runtime.in_container", lambda: False)
    assert ssrf_guard._host_addresses() == set()


def test_a_persons_own_account_is_checked_again_before_each_mount(here, monkeypatch):
    settings = {"type": "webdav", "url": "https://dav.example.org/dav"}
    monkeypatch.setattr(remote_guard, "settings_of", lambda owner, name: settings)
    mounted = []
    monkeypatch.setattr(remote_mounts, "_mount", lambda owner, name: mounted.append(name) or {"status": "mounted"})
    monkeypatch.setattr(remote_mounts, "_remember_mounted", lambda *a, **k: None)
    monkeypatch.setattr(remote_guard, "touch", lambda path: None)
    assert remote_mounts.open_remote("sam", "dav", may_reach_here=False)["status"] == "mounted"
    here["dav.example.org"] = ["172.18.0.5"]  # the name points at an app now
    with pytest.raises(ValueError):
        remote_mounts.open_remote("sam", "dav", may_reach_here=False)
    assert mounted == ["dav"] and remote_guard.last_error("sam", "dav")
    remote_mounts.open_remote("root", "dav", may_reach_here=True)  # an admin's own account may
    assert mounted == ["dav", "dav"]


# ---- R5-SECSTORE-8: an abandoned sign-in ----


@pytest.fixture
def sign_ins(monkeypatch):
    import time

    from backend.api import remotes as api

    class Proc:
        def __init__(self):
            self.killed = False

        def poll(self):
            return 0 if self.killed else None

        def kill(self):
            self.killed = True

    async def no_wait(s):
        return None

    monkeypatch.setattr(api.asyncio, "sleep", no_wait)
    monkeypatch.setattr(api.subprocess, "run", lambda *a, **k: None)
    started = []

    async def start(req, owner, admin=None):
        await api._free_auth_port(owner, not owner if admin is None else admin)
        api._ACTIVE_OAUTH_SESSIONS[f"zos_{len(started)}"] = {
            "proc": Proc(),
            "started_at": time.time(),
            "admin": not owner if admin is None else admin,
            **({"owner": owner} if owner else {}),
        }
        started.append(owner)
        return {"session_id": f"zos_{len(started) - 1}"}

    monkeypatch.setattr(api, "_start_session", start)
    api._ACTIVE_OAUTH_SESSIONS.clear()
    yield types.SimpleNamespace(api=api, started=started, Proc=Proc, time=time)
    api._ACTIVE_OAUTH_SESSIONS.clear()


def _start(api, owner, admin=None):
    import asyncio

    return asyncio.run(api.start_session_for(api.OAuthStartRequest(provider_type="drive"), owner, admin))


def test_an_unfinished_sign_in_ends_after_three_minutes(sign_ins):
    api = sign_ins.api
    _start(api, "kid")
    kid = api._ACTIVE_OAUTH_SESSIONS["zos_0"]
    kid["started_at"] -= api.UNFINISHED_SECS + 1
    _start(api, "bea")  # the abandoned one no longer holds the port
    assert kid["proc"].killed and sign_ins.started == ["kid", "bea"]


def test_a_finished_sign_in_still_waits_ten_minutes_for_its_save(sign_ins):
    api = sign_ins.api
    done = sign_ins.Proc()
    done.killed = True  # rclone has ended: the token is there
    api._ACTIVE_OAUTH_SESSIONS["zos_done"] = {
        "proc": done,
        "owner": "alex",
        "completed": True,
        "token": "T",
        "started_at": sign_ins.time.time() - api.UNFINISHED_SECS - 60,
    }
    api._cleanup_old_oauth_sessions()
    assert "zos_done" in api._ACTIVE_OAUTH_SESSIONS


def test_an_administrators_start_ends_a_non_administrators_unfinished_sign_in(sign_ins):
    api = sign_ins.api
    _start(api, "kid", False)
    kid = api._ACTIVE_OAUTH_SESSIONS["zos_0"]
    _start(api, "")  # the admins' Cloud drives page
    assert kid["proc"].killed and sign_ins.started == ["kid", ""]


def test_an_administrators_sign_in_is_never_ended_by_another_start(sign_ins):
    from fastapi import HTTPException

    api = sign_ins.api
    _start(api, "")
    with pytest.raises(HTTPException) as e:
        _start(api, "root", True)
    assert e.value.status_code == 409 and e.value.headers["Retry-After"]
    with pytest.raises(HTTPException):
        _start(api, "kid", False)
    assert not api._ACTIVE_OAUTH_SESSIONS["zos_0"]["proc"].killed
