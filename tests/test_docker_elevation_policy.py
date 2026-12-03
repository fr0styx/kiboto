"""Kiboto OS: the root service signs a Docker elevation ticket only for a request it has read
itself, and never for one that is the host's root (privileged, the host's processes, the Docker
socket, "/" or system folders, SYS_ADMIN…), whatever the image, Kiboto's own included, except the
one helper Kiboto still runs as a container there (the tier mover). What Kiboto's apps really ask
for (the host's network, a GPU, NET_ADMIN for a VPN) still gets one; SYS_MODULE never does (the
WireGuard app's module is loaded by the root service instead)."""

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
        {"Image": "tailscale/tailscale:latest", "HostConfig": {"NetworkMode": "host", "CapAdd": ["NET_ADMIN"]}},
        {
            "Image": "openvino/model_server:latest-gpu",
            "HostConfig": {"Devices": [{"PathOnHost": "/dev/dri"}, {"PathOnHost": "/dev/accel/accel0"}]},
        },
        {"Image": "ollama/ollama:rocm", "HostConfig": {"Devices": [{"PathOnHost": "/dev/kfd"}]}},
        {"Image": "ghcr.io/wg-easy/wg-easy:15", "HostConfig": {"CapAdd": ["NET_ADMIN"]}},
    ],
)
def test_what_kibotos_apps_ask_for_still_gets_one(body):
    assert ok(body) == (True, "")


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
    plain = json.dumps({"Image": "tailscale/tailscale:latest", "HostConfig": {"NetworkMode": "host"}}).encode()
    ticket = _ticket(plain)["ticket"]
    assert docker_proxy.verify_elevation_ticket(ticket, "POST", "/containers/create", plain)
    assert not docker_proxy.verify_elevation_ticket(ticket, "POST", "/containers/create", plain)  # once
