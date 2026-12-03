"""Kiboto OS: the root service signs a Docker elevation ticket only for a request it has read
itself, and never, without an admin's password, for one that is the host's root (privileged, the
host's processes, the Docker socket, "/" or system folders, SYS_ADMIN…) or its whole network (the
host's network, NET_ADMIN: decision 16), whatever the image, Kiboto's own included, except the one
helper Kiboto still runs as a container there (the tier mover). A GPU still gets one; SYS_MODULE
never does (the WireGuard app's module is loaded by the root service instead). The Companion
stays as it was."""

import base64
import hashlib
import json

import pytest

from backend import docker_proxy
from backend.services import host_door, tiering

KIBOTO = "ghcr.io/fr0styx/kiboto:2.1.2"


def ok(body, path="/containers/create"):
    return docker_proxy.validate_elevation_payload("POST", path, json.dumps(body).encode())


@pytest.mark.parametrize(
    "body",
    [
        {"Image": "alpine:latest", "HostConfig": {"Privileged": True}},
        {"Image": "alpine:latest", "HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}},
        {"Image": "alpine:latest", "HostConfig": {"PidMode": "host", "CapAdd": ["SYS_ADMIN"]}},
        {"Image": "alpine:latest", "HostConfig": {"Binds": ["/:/host"]}},
        {"Image": "alpine:latest", "HostConfig": {"Binds": ["/etc:/x"]}},
        {"Image": "alpine:latest", "HostConfig": {"CapAdd": ["SYS_PTRACE"]}},
        {"Image": "alpine:latest", "HostConfig": {"SecurityOpt": ["seccomp=unconfined"]}},
        {"Image": "alpine:latest", "HostConfig": {"Devices": [{"PathOnHost": "/dev/sda"}]}},
        {"Image": "alpine:latest", "HostConfig": {"NetworkMode": "container:kiboto"}},
        {"Image": "alpine:latest", "HostConfig": {"VolumesFrom": ["kiboto"]}},
        {"Image": KIBOTO, "Cmd": ["sh", "-c", "id"], "HostConfig": {"Binds": ["/:/host"], "Privileged": True}},
        {"Image": KIBOTO, "HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}},
    ],
)
def test_never_a_ticket_for_the_hosts_root(body):
    allowed, why = ok(body)
    assert allowed is False and "host's root" in why


@pytest.mark.parametrize(
    "body",
    [
        {
            "Image": "openvino/model_server:latest-gpu",
            "HostConfig": {"Devices": [{"PathOnHost": "/dev/dri"}, {"PathOnHost": "/dev/accel/accel0"}]},
        },
        {"Image": "ollama/ollama:rocm", "HostConfig": {"Devices": [{"PathOnHost": "/dev/kfd"}]}},
    ],
)
def test_a_gpu_still_gets_one(body):
    assert ok(body) == (True, "")


@pytest.mark.parametrize(
    "body, needs",
    [
        (
            {"Image": "tailscale/tailscale:latest", "HostConfig": {"NetworkMode": "host", "CapAdd": ["NET_ADMIN"]}},
            ["NetworkMode=host", "cap NET_ADMIN"],
        ),
        ({"Image": "ghcr.io/wg-easy/wg-easy:15", "HostConfig": {"CapAdd": ["NET_ADMIN"]}}, ["cap NET_ADMIN"]),
        ({"Image": "pihole/pihole:latest", "HostConfig": {"NetworkMode": "host"}}, ["NetworkMode=host"]),
        ({"Image": "x/vpn:1", "HostConfig": {"CapAdd": ["CAP_NET_ADMIN"]}}, ["cap NET_ADMIN"]),
    ],
)
def test_the_hosts_network_and_net_admin_need_an_admins_password(body, needs):
    allowed, why = ok(body)
    assert allowed is False and "whole network" in why
    assert docker_proxy.password_reasons("/containers/create", body) == needs


def test_the_proxy_refuses_net_admin_without_a_ticket_on_kiboto_os_only():
    body = json.dumps({"Image": "ghcr.io/wg-easy/wg-easy:15", "HostConfig": {"CapAdd": ["NET_ADMIN"]}}).encode()
    elevated = {"x-kiboto-elevated": "1"}
    assert docker_proxy.check_request("POST", "/containers/create", elevated, body, require_ticket=True)[0] is False
    assert docker_proxy.check_request("POST", "/containers/create", {}, body, require_ticket=False)[0] is True
    # a built-in image on the host's network no longer passes on the header alone
    ts = {"Image": "tailscale/tailscale:stable", "HostConfig": {"NetworkMode": "host"}}
    raw = json.dumps(ts).encode()
    assert docker_proxy.check_request("POST", "/containers/create", elevated, raw, require_ticket=True)[0] is False
    assert docker_proxy.check_request("POST", "/containers/create", elevated, raw, require_ticket=False)[0] is True


def mover(**changes):
    body = {
        "Image": KIBOTO,
        "Entrypoint": ["python3"],
        "Cmd": [tiering.MOVER, "/job/job.json"],
        "HostConfig": {
            "NetworkMode": "none",
            "CapDrop": ["ALL"],
            "CapAdd": list(tiering.MOVER_MAY),
            "Binds": ["/mnt/fast/films:/fast", "/mnt/slow/films:/slow", "/var/lib/kiboto/tiering/job:/job"],
        },
    }
    for key, value in changes.items():
        body["HostConfig" if key in ("Binds", "Privileged", "NetworkMode") else key] = (
            {**body["HostConfig"], key: value} if key in ("Binds", "Privileged", "NetworkMode") else value
        )
    return body


def test_the_tier_mover_is_kibotos_one_helper_with_a_ticket(monkeypatch):
    monkeypatch.setattr(docker_proxy, "_app_folders", lambda: ["/var/lib/kiboto"])
    assert ok(mover()) == (True, "")
    assert ok(mover(Cmd=["sh", "-c", "cat /etc/shadow"]))[0] is False
    assert ok(mover(Binds=["/etc:/fast", "/mnt/slow:/slow", "/var/lib/kiboto/tiering/job:/job"]))[0] is False
    assert ok(mover(Privileged=True))[0] is False
    assert ok(mover(NetworkMode="host"))[0] is False
    assert ok({**mover(), "Image": "alpine:latest"})[0] is False


def test_only_a_create_or_an_exec_and_never_a_privileged_exec():
    assert docker_proxy.validate_elevation_payload("GET", "/containers/json", b"{}")[0] is False
    assert docker_proxy.validate_elevation_payload("POST", "/containers/x/start", b"{}")[0] is False
    assert ok({"Cmd": ["ls"]}, "/containers/abc/exec") == (True, "")
    assert ok({"Cmd": ["sh"], "Privileged": True}, "/containers/abc/exec")[0] is False


def _ticket(body: bytes, b64: bool = True):
    return host_door._docker_elevation_ticket(
        "POST", "/containers/create", hashlib.sha256(body).hexdigest(), base64.b64encode(body).decode() if b64 else ""
    )


def test_the_door_reads_the_body_itself():
    privileged = json.dumps({"Image": "alpine:latest", "HostConfig": {"Privileged": True}}).encode()
    with pytest.raises(ValueError, match="body is needed"):
        _ticket(privileged, b64=False)  # a hash alone is never signed
    with pytest.raises(ValueError, match="host's root"):
        _ticket(privileged)
    plain = json.dumps(
        {"Image": "ollama/ollama:rocm", "HostConfig": {"Devices": [{"PathOnHost": "/dev/kfd"}]}}
    ).encode()
    ticket = _ticket(plain)["ticket"]
    assert docker_proxy.verify_elevation_ticket(ticket, "POST", "/containers/create", plain)
    assert not docker_proxy.verify_elevation_ticket(ticket, "POST", "/containers/create", plain)  # once
