"""A machine updated in place from before 2.1.2 gets the Docker proxy's ticket marker at the root
service's next start. turn_on wrote it only on a fresh install (the hand-over runs once), so such a
machine kept accepting the bare X-Kiboto-Elevated header from the web process: a privileged
container, and root, for whoever took the web process over. With the marker, Kiboto's own elevated
containers still get their ticket from the root service, without a password."""

import base64
import hashlib
import json
import os

import pytest

from backend import docker_proxy
from backend.services import host_door, web_user


@pytest.fixture
def host(tmp_path):
    managed = tmp_path / "managed"
    drop_in = tmp_path / "web-user.conf"
    mark = tmp_path / "etc" / "require-elevation-ticket"
    managed.write_text("", encoding="utf-8")
    drop_in.write_text("[Service]\nUser=kiboto\n", encoding="utf-8")
    return {"managed": str(managed), "drop_in": str(drop_in), "mark": str(mark)}


def ensure(h):
    return web_user.ensure_elevation_marker(drop_in=h["drop_in"], managed=h["managed"], mark=h["mark"])


def test_an_updated_machine_gets_the_marker_once(host):
    assert ensure(host) is True
    with open(host["mark"], encoding="utf-8") as f:
        assert f.read() == "enabled\n"
    assert ensure(host) is False  # already there: nothing written again


def test_not_on_a_machine_kiboto_does_not_run_or_whose_web_process_is_root(host):
    os.remove(host["managed"])
    assert ensure(host) is False and not os.path.exists(host["mark"])
    with open(host["managed"], "w"):
        pass
    os.remove(host["drop_in"])  # the web process runs as root (kept off): the bare header is root's own
    assert ensure(host) is False and not os.path.exists(host["mark"])


def test_a_link_in_its_place_is_replaced_never_written_through(host, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("keep", encoding="utf-8")
    os.makedirs(os.path.dirname(host["mark"]))
    os.symlink(target, host["mark"])
    assert ensure(host) is True
    assert target.read_text(encoding="utf-8") == "keep" and not os.path.islink(host["mark"])


def test_the_root_service_writes_it_at_every_start(monkeypatch):
    seen = []
    monkeypatch.setattr(web_user, "ensure_ptrace_scope", lambda do=None: seen.append("ptrace"))
    monkeypatch.setattr(web_user, "ensure_elevation_marker", lambda: seen.append("marker") or False)
    monkeypatch.setattr(host_door, "serve", lambda: None)
    monkeypatch.setattr(host_door, "firewall_at_start", lambda: None)
    monkeypatch.setattr(host_door, "fan_watchdog", lambda: None)
    monkeypatch.setattr(host_door, "keep_docker_proxy", lambda: None)
    monkeypatch.setattr(host_door, "settle_at_start", lambda: [])  # never this machine's update or exports
    monkeypatch.setattr(host_door, "watch_unfinished_updates", lambda: None)  # it would watch for ever
    from backend.services import machine_forwarding

    monkeypatch.setattr(machine_forwarding, "watch", lambda: None)  # for ever too
    assert host_door.main() == 0
    assert seen == ["ptrace", "marker"]


@pytest.mark.parametrize(
    "body",
    [
        {
            "Image": "openvino/model_server:latest-gpu",
            "HostConfig": {"Devices": [{"PathOnHost": "/dev/dri", "PathInContainer": "/dev/dri"}]},
        },
    ],
)
def test_with_the_marker_kibotos_own_containers_get_a_ticket_and_pass(body, monkeypatch):
    monkeypatch.setattr(docker_proxy, "_ticket_key", lambda: b"k" * 32)
    raw = json.dumps(body).encode()
    path = "/containers/create"
    got = host_door._docker_elevation_ticket(
        "POST", path, hashlib.sha256(raw).hexdigest(), base64.b64encode(raw).decode("ascii")
    )
    headers = {"x-kiboto-elevated": "1", docker_proxy.ELEVATION_TICKET_HEADER: got["ticket"]}
    allowed, why, _reasons = docker_proxy.check_request("POST", path, headers, raw, require_ticket=True)
    assert allowed is True, why  # no password asked: no grant was made


def test_with_the_marker_the_bare_header_no_longer_makes_a_privileged_container():
    raw = json.dumps({"Image": "alpine:latest", "HostConfig": {"Privileged": True}}).encode()
    headers = {"x-kiboto-elevated": "1"}
    before = docker_proxy.check_request("POST", "/containers/create", headers, raw, require_ticket=False)
    after = docker_proxy.check_request("POST", "/containers/create", headers, raw, require_ticket=True)
    assert before[0] is True  # an updated machine without the marker: the hole
    assert after[0] is False
