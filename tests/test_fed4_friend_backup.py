"""Friends' Kiboto F4 (ADR 0028): friend backups with a quota.

Two boxes live in one test (as in test_fed8_calendars): A gives space, B backs up there. Docker and the
pools are fakes that keep what was asked of them. Proven here: nothing runs while Friends' Kiboto is off
or before an administrator gives space; the space's server only adds (append-only) except in the tidy
window, which needs a snapshot first; the listener holds to pause, block, the end of the space, the
hours and the speed; the friend's backup is kept 30 days after unpairing and locked at once when
blocked; the account's password is never in a command, an environment, a log, the security log, a
notification or an answer of the API (only in the sealed answer to the box it belongs to). Its file is
written by Kiboto into a folder of its own and mounted read only, so it passes Kiboto OS's Docker proxy,
which refuses every write into a container."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import time
from types import SimpleNamespace

import httpx
import pytest

from backend import docker_client
from backend.services import (
    fed_backup,
    fed_backup_guest,
    fed_backup_proxy,
    fed_pairing,
    offsite_backup,
    offsite_reader,
    peer_link,
)
from backend.services import fed_backup_server as server
from backend.services.peer_link import LinkError

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"
ADDR = {A: "100.64.0.1", B: "100.64.0.2"}
NAMES = {A: "attic", B: "cellar"}
GB = 1024**3


# --- fakes ----------------------------------------------------------------------------------------------
class Docker:
    """Docker as far as the servers use it: containers, the network, the image, exec and archives."""

    def __init__(self):
        self.containers: dict[str, dict] = {}
        self.networks: set[str] = set()
        self.images: set[str] = set()
        self.archives: dict[str, bytes] = {}
        self.calls: list[tuple] = []
        self.used_kb: int | None = 0
        self.has_repo = False
        self.wiped = 0
        self.wipe_fails = False
        self.ip = 10
        self.headers: dict[str, dict] = {}  # container name -> the headers its create was sent with

    def request(self, method, path, body=None, headers=None, **_k):
        self.calls.append((method, path, body))
        name = path.split("/")[2].split("?")[0] if path.startswith("/containers/") else ""
        if path.startswith("/networks/create"):
            self.networks.add(body["Name"])
            return 201, {}
        if path.startswith("/networks/"):
            return (200, {}) if path.split("/")[2] in self.networks else (404, {})
        if path.startswith("/images/"):
            return (200, {}) if server.IMAGE in self.images else (404, {})
        if path.startswith("/volumes/"):
            return 204, None
        if path.startswith("/containers/create"):
            cname = path.split("name=")[1]
            self.containers[cname] = {"body": body, "running": False, "ip": ""}
            self.headers[cname] = dict(headers or {})
            return 201, {"Id": cname}
        if path.startswith("/containers/json"):
            rows = []
            for cname, c in self.containers.items():
                labels = c["body"].get("Labels") or {}
                if labels.get("kiboto.part") != server.PART:
                    continue
                nets = {server.NETWORK: {"IPAddress": c["ip"]}} if c["running"] else {}
                rows.append(
                    {
                        "Names": ["/" + cname],
                        "Labels": labels,
                        "State": "running" if c["running"] else "exited",
                        "NetworkSettings": {"Networks": nets},
                    }
                )
            return 200, rows
        c = self.containers.get(name)
        if method == "DELETE":
            self.containers.pop(name, None)
            return (204, None) if c else (404, {})
        if c is None:
            return 404, {"message": "no such container"}
        if path.endswith("/start"):
            self.ip += 1
            c.update(running=not name.endswith("-copy"), ip=f"172.30.0.{self.ip}", exited=True)
            return 204, None
        if "/stop" in path:
            c["running"] = False
            return 204, None
        if path.endswith("/json"):
            state = {"Running": c["running"], "Status": "exited" if c.get("exited") else "created", "ExitCode": 0}
            mounts = [
                {"Type": m["Type"], "Source": m["Source"], "Destination": m["Target"]}
                for m in c["body"]["HostConfig"].get("Mounts") or []
            ]
            return 200, {
                "Config": {"Cmd": c["body"]["Cmd"], "Env": c["body"].get("Env")},
                "State": state,
                "Mounts": mounts,
            }
        return 404, {}

    def raw(self, method, path, body=None, headers=None, **_k):
        self.calls.append((method, path, "<archive>"))
        self.archives[path] = body
        return 200, b""

    def execute(self, cname, argv):
        self.calls.append(("EXEC", cname, argv))
        if cname not in self.containers:
            return {"success": False, "error": "no such container"}
        if argv[0] == "du":
            if self.used_kb is None:
                return {"success": True, "exit_code": 1, "output": ""}
            return {"success": True, "exit_code": 0, "output": f"{self.used_kb}\t{argv[-1]}\n"}
        if argv[0] == "test":
            return {"success": True, "exit_code": 0 if self.has_repo else 1, "output": ""}
        if argv[0] == "rm":
            if self.wipe_fails:
                return {"success": False, "error": "the server is not running"}
            self.wiped += 1
            return {"success": True, "exit_code": 0, "output": ""}
        return {"success": True, "exit_code": 0, "output": ""}


class Pal:
    """The pools: one btrfs pool that keeps snapshots, one ext4 pool that keeps none."""

    def __init__(self, root):
        self.root = root
        self.snaps: list[dict] = []
        self.limits: list[tuple] = []
        self.rolled: list[str] = []

    def list_pools(self):
        mk = lambda i, fs: SimpleNamespace(  # noqa: E731
            id=i,
            name=i,
            fs_type=fs,
            read_only=False,
            locked=False,
            mountpoint=str(self.root / i),
            free_bytes=4 * GB * 1000,
        )
        return [mk("tank", "btrfs"), mk("plain", "ext4")]

    def get_pool_path(self, pool_id):
        return str(self.root / pool_id)

    def make_share_folder(self, path, quota):
        os.makedirs(path, exist_ok=True)
        return {"made": "subvolume", "quota": {"enforced": True, "method": "btrfs"}}

    def set_share_limit(self, path, quota):
        self.limits.append((path, quota))
        return {"enforced": True}

    def create_snapshot(self, pool_id, subvol_name, snapshot_name, readonly=True, worm_mode=None, retention_days=0):
        self.snaps.append(
            {
                "name": snapshot_name,
                "pool": pool_id,
                "of": subvol_name,
                "worm": worm_mode,
                "days": retention_days,
                "created_at": time.time(),
            }
        )
        return {"status": "created"}

    def list_snapshots(self, pool_id):
        return [
            {"name": s["name"], "created_at": s["created_at"], "retention_until": s["created_at"] + s["days"] * 86400}
            for s in self.snaps
            if s["pool"] == pool_id
        ]

    def delete_snapshot(self, pool_id, name):
        self.snaps = [s for s in self.snaps if s["name"] != name]
        return {"status": "deleted"}


class Boxes:
    """Two boxes; `be` switches whose files the code reads; calls go to the box at the address."""

    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.away: set[str] = set()
        self.audit: list[tuple] = []
        self.told: list[tuple] = []
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        for mod, name in ((fed_pairing, "PAIRING_FILE"), (fed_backup, "GIVEN_FILE"), (fed_backup_guest, "TO_FILE")):
            monkeypatch.setattr(mod, name, getattr(mod, name))
        monkeypatch.setattr(offsite_backup, "REPOS_FILE", str(tmp_path / "offsite_repos.json"))
        monkeypatch.setattr(offsite_backup, "KEY_DIR", str(tmp_path / "offsite_keys"))
        monkeypatch.setattr(offsite_backup, "_in_storage", lambda p: True)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.audit.append((e, d, a)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[self.me])
        from backend.services import notifications

        monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: self.told.append((a, k)))
        self.docker = Docker()
        monkeypatch.setattr(docker_client, "docker_request", self.docker.request)
        monkeypatch.setattr(docker_client, "raw_request", self.docker.raw)
        monkeypatch.setattr(docker_client, "execute_in_container", self.docker.execute)
        from backend.services import container_mutator, docker_range

        monkeypatch.setattr(
            container_mutator, "pull_container_image", lambda img, timeout=0: self.docker.images.add(img)
        )
        monkeypatch.setattr(docker_range, "with_range", lambda body, req: body)
        monkeypatch.setattr(server.runtime, "in_container", lambda: False)
        monkeypatch.setattr(server, "_ips", {"at": 0.0, "by": {}})
        self.keys = tmp_path / "data" / "federation" / "backup-keys"  # A's: only A gives space in these tests
        monkeypatch.setattr(server, "KEYS_DIR", str(self.keys))
        self.pal = Pal(tmp_path / "pools")
        monkeypatch.setattr(fed_backup, "_pal", lambda: self.pal)
        monkeypatch.setattr(fed_backup, "_traffic", {})
        monkeypatch.setattr(fed_backup, "_copies", {})
        monkeypatch.setattr(fed_backup_guest, "_busy", set())
        peer_link._last.clear()
        from backend import rate_limit

        rate_limit.reset()
        self.be(A)

    def be(self, who):
        self.me = who
        d = self.dirs[who]
        peer_link.SETTINGS_FILE = str(d / "federation.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")
        peer_link.BLOCKED_FILE = str(d / "federation" / "blocked.json")
        fed_pairing.PAIRING_FILE = str(d / "federation" / "pairing.json")
        fed_backup.GIVEN_FILE = str(d / "federation" / "backups_given.json")
        fed_backup_guest.TO_FILE = str(d / "federation" / "backups_to.json")

    def send(self, url, body):
        target = next(b for b, ip in ADDR.items() if f"//{ip}:" in url)
        if target in self.away:
            raise LinkError("unreachable", "The other box did not answer.")
        caller = self.me
        self.be(target)
        try:
            if url.endswith(fed_pairing.PAIR_PATH):
                return fed_pairing.answer_pair(body, ADDR[caller])
            return peer_link.answer_call(body, ADDR[caller])
        finally:
            self.be(caller)

    def pair(self, grants=("backups",)):
        """A and B paired as friends; A allows B what `grants` says, B allows A nothing more. Ends on A."""
        for b in (A, B):
            self.be(b)
            peer_link.set_switch(True)
        self.be(A)
        text = fed_pairing.make_invite("sam")["invite"]
        self.be(B)
        fed_pairing.join(text, "den")
        self.be(A)
        fed_pairing.confirm(B, True, "sam")
        self.be(B)
        fed_pairing.confirm(A, True, "den")
        self.be(A)
        fed_pairing.set_trust(B, list(grants))

    def password(self):
        """The account's password as A keeps it (sealed): for the checks that it leaks nowhere."""
        here = self.me
        self.be(A)
        try:
            return fed_backup._password(fed_backup.given(B))
        finally:
            self.be(here)


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    for mod in (fed_backup, fed_backup_guest):  # the work runs at once, in the test, never in a thread of its own
        monkeypatch.setattr(mod, "_spawn", lambda target, name, *args: target(*args))
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


def _give(boxes, gb=10, pool="tank", window=None, mbit=0, untidy=False):
    boxes.be(A)
    return fed_backup.give(B, gb, pool, window, mbit, untidy, "sam")


SHORT = B[:8]
USER = "kbf" + B[:8]


# --- the server ----------------------------------------------------------------------------------------
def test_the_server_only_adds_and_names_no_password(monkeypatch):
    monkeypatch.setattr(server.runtime, "in_container", lambda: False)
    body = server.create_body(SHORT, "/mnt/tank/kiboto-friend-x", 10 * GB)
    cmd = body["Cmd"]
    assert "--append-only" in cmd and "--private-repos" in cmd and cmd[cmd.index("--max-size") + 1] == str(10 * GB)
    assert "Env" not in body and body["HostConfig"]["CapDrop"] == ["ALL"] and body["HostConfig"]["ReadonlyRootfs"]
    assert "PortBindings" not in body["HostConfig"] and body["HostConfig"]["NetworkMode"] == server.NETWORK
    assert body["Image"].startswith("restic/rest-server@sha256:")
    tidy = server.create_body(SHORT, "/x", GB, tidy=True)
    assert "--append-only" not in tidy["Cmd"] and tidy["HostConfig"]["RestartPolicy"]["Name"] == "no"
    for made in (body, tidy):  # the password folder: bound read only, never a volume Docker writes into
        keys = made["HostConfig"]["Mounts"][1]
        assert keys == {"Type": "bind", "Source": server.keys_folder(SHORT), "Target": server.SECRETS, "ReadOnly": True}
        assert made["User"] == f"0:{os.getegid()}"  # root without capabilities, in Kiboto's group


def test_the_password_file_holds_only_a_hash():
    line = server.password_line(USER, "s3cret-words")
    digest = base64.b64encode(hashlib.sha1(b"s3cret-words").digest()).decode()  # noqa: S324 (rest-server's own format)
    assert line == f"{USER}:{{SHA}}{digest}\n".encode() and b"s3cret" not in line
    with pytest.raises(ValueError):
        server.password_line("root", "x")
    with pytest.raises(ValueError):
        server.name("../etc")


def test_making_a_server_writes_the_password_into_its_folder_never_a_command(boxes):
    server.ensure(SHORT, "/mnt/tank/f", GB, password="pw-in-a-file")
    assert boxes.docker.archives == {}  # never written into a container (Kiboto OS's proxy refuses it)
    held = boxes.keys / SHORT / server.PASSWORD_FILE
    assert held.read_bytes() == server.password_line(USER, "pw-in-a-file") and b"pw-in-a-file" not in held.read_bytes()
    assert held.stat().st_mode & 0o777 == 0o640 and (boxes.keys / SHORT).stat().st_mode & 0o777 == 0o750
    assert boxes.keys.stat().st_mode & 0o777 == 0o700
    assert boxes.docker.headers[server.name(SHORT)] == server.ELEVATED  # the proxy judges the mount
    assert "pw-in-a-file" not in json.dumps(boxes.docker.calls, default=str)
    assert server.NETWORK in boxes.docker.networks and server.address(SHORT).startswith("172.30.")
    server.ensure(SHORT, "/mnt/tank/f", GB)  # the same: nothing made again
    assert sum(1 for c in boxes.docker.calls if c[1].startswith("/containers/create")) == 1
    server.ensure(SHORT, "/mnt/tank/f", 2 * GB)  # a new size: made anew
    assert sum(1 for c in boxes.docker.calls if c[1].startswith("/containers/create")) == 2
    server.stop(SHORT)
    server.ensure(SHORT, "/mnt/tank/f", 2 * GB)  # stopped: started again
    assert server.address(SHORT)


def test_the_server_refuses_when_docker_says_no(boxes, monkeypatch):
    real = boxes.docker.request

    def no_create(method, path, body=None, **k):
        if path.startswith("/containers/create"):
            return 500, {"message": "disk full"}
        return real(method, path, body)

    monkeypatch.setattr(docker_client, "docker_request", no_create)
    with pytest.raises(LinkError, match="disk full"):
        server.ensure(SHORT, "/x", GB, "pw")

    def gone(*a, **k):
        raise RuntimeError("no socket")

    monkeypatch.setattr(docker_client, "docker_request", gone)
    with pytest.raises(LinkError) as e:
        server.servers()
    assert e.value.key == "no_docker"
    assert server.address(SHORT) == ""
    server.remove(SHORT, volume=True)  # never raises for what is gone


def _made_before(boxes):
    """The server as an earlier version made it: its password in a volume of its own."""
    c = boxes.docker.containers[server.name(SHORT)]
    c["body"]["HostConfig"]["Mounts"][1] = {"Type": "volume", "Source": server.name(SHORT), "Target": server.SECRETS}
    c["running"] = False


def test_a_server_an_earlier_version_made_is_made_anew_with_its_folder(boxes):
    server.ensure(SHORT, "/mnt/tank/f", GB, "pw")
    _made_before(boxes)
    server.ensure(SHORT, "/mnt/tank/f", GB, "pw")
    made = boxes.docker.containers[server.name(SHORT)]
    assert made["running"] and made["body"]["HostConfig"]["Mounts"][1]["Type"] == "bind"
    assert sum(1 for c in boxes.docker.calls if c[1].startswith("/containers/create")) == 2
    server.ensure(SHORT, "/mnt/tank/f", GB, tidy=True)  # the tidy server reads the same file
    assert boxes.docker.containers[server.name(SHORT, tidy=True)]["body"]["HostConfig"]["Mounts"][1]["ReadOnly"]
    server.remove(SHORT, volume=True)
    assert (
        not (boxes.keys / SHORT).exists() and ("DELETE", f"/volumes/{server.name(SHORT)}", None) in boxes.docker.calls
    )
    with pytest.raises(LinkError, match="password is missing"):
        server.ensure(SHORT, "/mnt/tank/f", GB, tidy=True)  # never a server nobody can sign in to


def test_the_password_file_is_never_written_through_a_link(boxes, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / server.PASSWORD_FILE).write_text("theirs\n")
    boxes.keys.mkdir(parents=True)
    os.symlink(outside, boxes.keys / SHORT)  # the account's folder swapped for a link
    with pytest.raises(LinkError, match="could not be written"):
        server.write_password(SHORT, USER, "pw")
    assert (outside / server.PASSWORD_FILE).read_text() == "theirs\n" and not server.has_password(SHORT)
    server.forget_password(SHORT)  # the link goes, never what it leads to
    assert not os.path.lexists(boxes.keys / SHORT) and (outside / server.PASSWORD_FILE).exists()
    (boxes.keys / SHORT).mkdir()
    os.symlink(outside / server.PASSWORD_FILE, boxes.keys / SHORT / server.PASSWORD_FILE)
    server.write_password(SHORT, USER, "pw")  # a link in its place is replaced, not followed
    assert not os.path.islink(boxes.keys / SHORT / server.PASSWORD_FILE) and server.has_password(SHORT)
    assert (outside / server.PASSWORD_FILE).read_text() == "theirs\n"
    assert sorted(os.listdir(boxes.keys / SHORT)) == [server.PASSWORD_FILE]  # no part file left behind


def test_the_password_folder_is_found_on_the_host_on_companion(boxes, monkeypatch, tmp_path):
    monkeypatch.setattr(server.runtime, "in_container", lambda: True)
    monkeypatch.setattr(server.runtime, "own_container_refs", lambda: ("kiboto",))
    real = boxes.docker.request
    mounts = [{"Destination": str(tmp_path / "data"), "Source": "/mnt/user/appdata/kiboto"}]

    def me(method, path, body=None, **k):
        if path == "/containers/kiboto/json":
            return 200, {"Id": "abc", "Mounts": mounts, "NetworkSettings": {"Networks": {server.NETWORK: {}}}}
        return real(method, path, body, **k)

    monkeypatch.setattr(docker_client, "docker_request", me)
    want = f"/mnt/user/appdata/kiboto/federation/backup-keys/{SHORT}"
    assert server.create_body(SHORT, "/mnt/tank/f", GB)["HostConfig"]["Mounts"][1]["Source"] == want
    mounts.clear()
    with pytest.raises(LinkError, match="data folder"):
        server.keys_on_host(SHORT)


def test_the_server_joins_kibotos_container_on_companion(boxes, monkeypatch):
    monkeypatch.setattr(server.runtime, "in_container", lambda: True)
    monkeypatch.setattr(server.runtime, "own_container_refs", lambda: ("kiboto",))
    real = boxes.docker.request

    def me(method, path, body=None, **k):
        if path == "/containers/kiboto/json":
            return 200, {"Id": "abc", "NetworkSettings": {"Networks": {}}}
        if path.endswith("/connect"):
            boxes.docker.calls.append(("CONNECT", path, body))
            return 200, {}
        return real(method, path, body)

    monkeypatch.setattr(docker_client, "docker_request", me)
    server.join_network()
    assert ("CONNECT", f"/networks/{server.NETWORK}/connect", {"Container": "abc"}) in boxes.docker.calls
    monkeypatch.setattr(server.runtime, "own_container_refs", lambda: ())
    with pytest.raises(LinkError):
        server.join_network()


def test_usage_and_copies_inside_the_server(boxes):
    server.ensure(SHORT, "/mnt/tank/f", GB, "pw")
    boxes.docker.used_kb = 2048
    assert server.used_bytes(SHORT) == 2048 * 1024
    boxes.docker.used_kb = None
    assert server.used_bytes(SHORT) == 0  # no account folder yet: nothing written
    assert server.has_repository(SHORT) is False
    boxes.docker.has_repo = True
    assert server.has_repository(SHORT) is True and server.wipe(SHORT)
    with pytest.raises(ValueError):
        server.copy_body("/a", "/b", "../up")
    body = server.copy_body("/a", "/b", "into")
    assert body["HostConfig"]["NetworkMode"] == "none" and body["HostConfig"]["Mounts"][0]["ReadOnly"]
    name = server.start_copy(SHORT, "/a", "/b", "into")
    assert server.copy_state(name) == "done" and name not in boxes.docker.containers
    assert server.copy_state(name) == "failed"  # gone: not a success


# --- giving space ----------------------------------------------------------------------------------------
def test_nothing_is_given_while_off_or_without_trust(tmp_path, monkeypatch):
    b = Boxes(tmp_path, monkeypatch)
    with pytest.raises(LinkError) as e:
        fed_backup.give(B, 10, "tank")
    assert e.value.key == "off"
    b.pair(grants=())
    with pytest.raises(LinkError) as e:
        fed_backup.give(B, 10, "tank")
    assert e.value.key == "no_trust"
    assert fed_backup.hourly() == 0 and fed_backup.status() == []
    assert not b.docker.containers  # nothing made on upgrade or before an administrator gives space


def test_giving_space_makes_a_folder_and_a_server(boxes):
    with pytest.raises(LinkError) as e:
        fed_backup.give(B, 10, "nowhere")
    assert e.value.key == "bad_pool"
    for bad in (0, "x", fed_backup.MAX_GB + 1):
        with pytest.raises(LinkError):
            fed_backup.give(B, bad, "tank")
    with pytest.raises(LinkError):
        fed_backup.give(B, 10, "tank", {"from": 25, "to": 1})
    with pytest.raises(LinkError):
        fed_backup.give(B, 10, "tank", mbit=-1)
    g = _give(boxes, window={"from": 1, "to": 6}, mbit=50)
    assert g["quota"] == 10 * GB and g["window"] == {"from": 1, "to": 6} and g["mbit"] == 50
    assert g["folder"] == f"kiboto-friend-{SHORT}" and g["limit_kept"] and "password" not in g
    assert os.path.isdir(boxes.pal.root / "tank" / f"kiboto-friend-{SHORT}")
    assert server.name(SHORT) in boxes.docker.containers
    assert fed_backup.window_of({"from": 3, "to": 3}) is None and fed_backup.window_of("x") is None
    g = _give(boxes, gb=20, window=None, mbit=0, untidy=True)  # a change: the limit follows
    assert g["quota"] == 20 * GB and g["untidy_ok"] and boxes.pal.limits[-1][1] == 20 * GB
    assert [e for e, *_ in boxes.audit if e.startswith("federation.backup")] == [
        "federation.backup_given",
        "federation.backup_changed",
    ]
    assert [p["id"] for p in fed_backup.pools()] == ["tank", "plain"]


def test_pause_stops_the_server_and_resume_starts_it(boxes):
    _give(boxes)
    fed_backup.pause(B, True, "sam")
    assert not boxes.docker.containers[server.name(SHORT)]["running"]
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "POST")
    assert (e.value.status, e.value.reason) == (503, "paused")
    fed_backup.pause(B, False, "sam")
    assert boxes.docker.containers[server.name(SHORT)]["running"]
    with pytest.raises(LinkError):
        fed_backup.pause("ffffffffffffffff", True)


# --- the listener's rules ------------------------------------------------------------------------------
def test_the_listener_holds_to_the_hours_trust_and_end(boxes, monkeypatch):
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "GET")
    assert e.value.reason == "no_account"
    _give(boxes, window={"from": 1, "to": 3}, mbit=40)
    at = lambda h: time.mktime((2026, 12, 21, h, 30, 0, 0, 0, -1))  # noqa: E731
    ip, mbit, short = fed_backup.route(USER, "POST", now=at(2))
    assert ip.startswith("172.30.") and mbit == 40 and short == SHORT
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "POST", now=at(12))
    assert e.value.reason == "outside_hours"
    assert fed_backup.route(USER, "GET", now=at(12))[0]  # reading back is any time
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "DELETE", tidy=True, now=at(2))
    assert e.value.reason == "tidy_closed"
    fed_pairing.set_trust(B, [])  # the trust taken back: read only at once
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "POST", now=at(2))
    assert e.value.reason == "read_only"
    monkeypatch.setattr(server, "address", lambda s, t=False: "")
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "GET", now=at(2))
    assert e.value.reason == "not_running"
    peer_link.set_switch(False)
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "GET")
    assert e.value.status == 409


def test_unpairing_keeps_the_backup_30_days_read_only_then_deletes_it(boxes):
    _give(boxes)
    fed_pairing.unpair(B, "sam")
    g = fed_backup.given(B)
    assert g["why"] == "unpaired" and not g["locked"] and 29 * 86400 < g["ends_at"] - time.time() <= 30 * 86400
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "PUT")
    assert e.value.reason == "read_only"
    assert fed_backup.route(USER, "GET")  # the friend may still fetch it
    assert any(k.get("text", {}).get("kind") == "backup_friend_given_kept" for _a, k in boxes.told)
    fed_backup.hourly(now=g["ends_at"] + 1)
    assert boxes.docker.wiped == 1 and fed_backup.given(B)["deleted"]
    assert fed_backup.status() == []
    fed_backup.hourly(now=g["ends_at"] + 2)  # no snapshots left: the record goes
    assert fed_backup.given(B) is None


def test_blocking_locks_the_backup_at_once(boxes):
    _give(boxes)
    fed_pairing.block(B, "sam")
    g = fed_backup.given(B)
    assert g["locked"] and g["why"] == "blocked"
    assert not boxes.docker.containers[server.name(SHORT)]["running"]
    with pytest.raises(fed_backup.Refused) as e:
        fed_backup.route(USER, "GET")
    assert e.value.reason == "locked"
    fed_backup.hourly()
    assert not boxes.docker.containers[server.name(SHORT)]["running"]  # a locked space is not started again


def test_stop_giving_space_tells_the_friend_and_delete_now_needs_it(boxes):
    _give(boxes)
    with pytest.raises(LinkError) as e:
        fed_backup.delete_now(B)
    assert e.value.key == "still_given"
    boxes.be(B)
    fed_backup_guest._put(A, name="attic", created_at=time.time(), terms={})
    boxes.be(A)
    fed_backup.end(B, "stopped", "sam")
    boxes.be(B)
    assert fed_backup_guest._load()[A]["ended_until"] > time.time()
    boxes.be(A)
    fed_backup.delete_now(B, "sam")
    assert fed_backup.given(B)["deleted"] and boxes.docker.wiped == 1
    assert not (boxes.keys / SHORT).exists() and server.name(SHORT) not in boxes.docker.containers
    with pytest.raises(LinkError):
        fed_backup.end(B)
    with pytest.raises(LinkError):
        fed_backup.delete_now(B)


def test_delete_now_deletes_a_space_whose_server_never_started_and_says_when_it_cannot(boxes):
    _give(boxes)
    fed_backup.end(B, "stopped", "sam")
    _made_before(boxes)  # as a give that stopped at the password left it: made, never started
    boxes.docker.wipe_fails = True
    with pytest.raises(LinkError) as e:
        fed_backup.delete_now(B, "sam")
    assert e.value.key == "backup_server"  # never "done" while the backup is still there
    assert not fed_backup.given(B)["deleted"] and "federation.backup_deleted" not in [a for a, *_ in boxes.audit]
    boxes.docker.wipe_fails = False
    fed_backup.delete_now(B, "sam")
    assert fed_backup.given(B)["deleted"] and boxes.docker.wiped == 1
    assert "federation.backup_deleted" in [a for a, *_ in boxes.audit]


def test_on_kiboto_os_giving_space_passes_the_docker_proxy(boxes, monkeypatch, tmp_path):
    """Every Docker call of giving, tidying and deleting judged by Kiboto OS's proxy, as the web process
    without root sends it (the elevated header gets the root service's ticket first, as docker_client
    does): no write into a container, only the one password folder mounted."""
    import base64 as b64

    from backend import config, fsutil
    from backend import docker_proxy as dp
    from backend.services import elevation_grants, host_door

    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    monkeypatch.delenv("KIBOTO_DATA_HOST_PATHS", raising=False)
    monkeypatch.setattr(fsutil, "_PROTECTED", None)
    monkeypatch.setattr(elevation_grants, "use", lambda digest, **_kw: "")  # no admin allowed anything
    monkeypatch.setattr(dp, "TICKET_KEY_PATH", str(tmp_path / "none" / "docker-ticket.key"))
    data.mkdir(exist_ok=True)
    refused = []

    def judged(raw, method, path, headers):
        hdrs = {k.lower(): v for k, v in (headers or {}).items()}
        if hdrs.get(dp.ELEVATED_HEADER) == "1":
            digest = hashlib.sha256(raw or b"").hexdigest()
            with contextlib.suppress(ValueError):
                ticket = host_door._docker_elevation_ticket(method, path, digest, b64.b64encode(raw or b"").decode())
                hdrs[dp.ELEVATION_TICKET_HEADER] = ticket["ticket"]
        ok, why, _reasons, _fwd = dp.judge_request(method, path, hdrs, raw, require_ticket=True)
        if not ok:
            refused.append((method, path, why))
        return ok, why

    real, real_raw = boxes.docker.request, boxes.docker.raw

    def request(method, path, body=None, headers=None, **k):
        ok, why = judged(json.dumps(body).encode() if body is not None else None, method, path, headers)
        return real(method, path, body, headers=headers, **k) if ok else (403, {"message": why})

    def raw_request(method, path, body=None, headers=None, **k):
        ok, why = judged(body, method, path, headers)
        return (
            real_raw(method, path, body, headers=headers, **k) if ok else (403, json.dumps({"message": why}).encode())
        )

    monkeypatch.setattr(docker_client, "docker_request", request)
    monkeypatch.setattr(docker_client, "raw_request", raw_request)
    g = _give(boxes)
    assert g["quota"] == 10 * GB and boxes.docker.containers[server.name(SHORT)]["running"]
    assert fed_backup.tidy_open(B)["path"] and boxes.docker.containers[server.name(SHORT, tidy=True)]["running"]
    fed_backup.end(B, "stopped", "sam")
    fed_backup.delete_now(B, "sam")
    assert fed_backup.given(B)["deleted"] and boxes.docker.wiped == 1
    assert refused == [] and boxes.docker.archives == {}
    # what it does not do still is refused: a write into the server, its folder of every account
    ok, why = judged(b"tar", "PUT", f"/containers/{server.name(SHORT)}/archive?path={server.SECRETS}", {})
    assert not ok and "confirmation" in why
    body = server.create_body(SHORT, str(boxes.pal.root / "tank" / f"kiboto-friend-{SHORT}"), GB)
    body["HostConfig"]["Mounts"][1]["Source"] = str(data / "federation")
    assert judged(json.dumps(body).encode(), "POST", "/containers/create?name=x", server.ELEVATED)[0] is False


def test_usage_is_measured_after_writes_and_warned_once_per_crossing(boxes):
    _give(boxes, gb=1)
    fed_backup.hourly()
    assert fed_backup.given(B)["used_at"]  # the first look measures once
    boxes.docker.used_kb = int(0.85 * GB / 1024)
    fed_backup.hourly()
    assert fed_backup.given(B)["used"] == 0  # nothing written through the listener: no measure
    fed_backup.count(SHORT, 4096)
    fed_backup.hourly()
    full = [k for _a, k in boxes.told if k.get("text", {}).get("kind") == "backup_friend_given_full"]
    assert len(full) == 1 and full[0]["text"]["params"]["pct"] == 80
    fed_backup.count(SHORT, 1)
    fed_backup.hourly()
    assert len([1 for _a, k in boxes.told if k.get("text", {}).get("kind") == "backup_friend_given_full"]) == 1
    boxes.docker.used_kb = int(0.97 * GB / 1024)
    fed_backup.count(SHORT, 1)
    fed_backup.hourly()
    assert [
        k["text"]["params"]["pct"]
        for _a, k in boxes.told
        if k.get("text", {}).get("kind") == "backup_friend_given_full"
    ] == [80, 95]


# --- tidying --------------------------------------------------------------------------------------------
def test_the_tidy_window_needs_a_snapshot_and_closes_in_two_hours(boxes):
    _give(boxes)
    now = time.time()
    opened = fed_backup.tidy_open(B, now)
    assert opened["path"] == f"/fed/v1/tidy/{USER}/" and opened["until"] == now + fed_backup.TIDY_SECS
    (snap,) = boxes.pal.snaps
    assert snap["worm"] == "governance" and snap["days"] == 30 and snap["of"] == f"kiboto-friend-{SHORT}"
    assert server.name(SHORT, tidy=True) in boxes.docker.containers
    assert fed_backup.route(USER, "DELETE", tidy=True, now=now + 60)
    assert fed_backup.tidy_open(B, now + 60)["until"] == opened["until"]  # already open: the same window
    with pytest.raises(LinkError):
        fed_backup.tidy_open("ffffffffffffffff", now)
    fed_backup.hourly(now=now + fed_backup.TIDY_SECS + 1)
    assert server.name(SHORT, tidy=True) not in boxes.docker.containers and not fed_backup.given(B)["tidy_until"]
    with pytest.raises(LinkError) as e:
        fed_backup.tidy_open(B, now + 86400)
    assert e.value.key == "not_due"
    fed_backup._put(B, used=int(0.95 * GB * 10))
    assert fed_backup.tidy_open(B, now + 86400)  # at 90 % full it is due at once
    assert [s["name"] for s in fed_backup.snapshots(B)]


def test_without_a_snapshot_the_tidy_window_needs_the_administrators_ok(boxes):
    _give(boxes, pool="plain")
    with pytest.raises(LinkError) as e:
        fed_backup.tidy_open(B)
    assert e.value.key == "no_snapshot"
    _give(boxes, pool="plain", untidy=True)
    assert fed_backup.tidy_open(B)["path"]
    assert fed_backup.snapshots(B) == []


def test_old_snapshots_go_after_30_days(boxes):
    _give(boxes)
    fed_backup.tidy_open(B)
    later = time.time() + 31 * 86400
    fed_backup.hourly(now=later)
    assert boxes.pal.snaps == []


def test_put_back_stops_the_server_rolls_back_and_starts_it(boxes, monkeypatch):
    from backend.services import snapshot_service

    rolled = []
    monkeypatch.setattr(snapshot_service, "rollback", lambda name, pool_id=None, **k: rolled.append((name, pool_id)))
    _give(boxes)
    fed_backup.tidy_open(B)
    snap = fed_backup.snapshots(B)[0]["name"]
    with pytest.raises(LinkError):
        fed_backup.put_back(B, "other@x")
    started = fed_backup.put_back(B, snap, "sam")
    for _ in range(100):
        if rolled and boxes.docker.containers.get(server.name(SHORT), {}).get("running"):
            break
        time.sleep(0.02)
    assert started["job_id"] and rolled == [(snap, "tank")]
    assert boxes.docker.containers[server.name(SHORT)]["running"]


# --- disks ----------------------------------------------------------------------------------------------
def test_a_first_copy_is_taken_in_only_before_the_first_backup(boxes, tmp_path, monkeypatch):
    disks = tmp_path / "disks"
    seed = disks / "usb1" / "seedfolder"
    (seed / "keys").mkdir(parents=True)
    (seed / "config").write_text("x")
    monkeypatch.setattr(fed_backup, "DISK_ROOT", str(disks) + "/")
    _give(boxes)
    with pytest.raises(LinkError) as e:
        fed_backup.take_in(B, "/etc")
    assert e.value.key == "bad_disk"
    with pytest.raises(LinkError) as e:
        fed_backup.take_in(B, str(disks / "usb1"))
    assert e.value.key == "not_a_backup"
    boxes.docker.has_repo = True
    with pytest.raises(LinkError) as e:
        fed_backup.take_in(B, str(seed))
    assert e.value.key == "has_backup"
    boxes.docker.has_repo = False
    monkeypatch.setattr(fed_backup.time, "sleep", lambda s: None)
    assert fed_backup.take_in(B, str(seed), "sam")["job_id"]
    for _ in range(100):
        if fed_backup.given(B).get("seeded_at") and not fed_backup._copies:
            break
        time.sleep(0.02)
    assert fed_backup.given(B)["seeded_at"]
    body = next(
        c[2] for c in boxes.docker.calls if c[1].startswith(f"/containers/create?name={server.copy_name(SHORT)}")
    )
    assert body["Cmd"] == ["cp", "-a", "/from", f"/to/{USER}"] and body["HostConfig"]["Mounts"][0]["Source"] == str(
        seed
    )
    out = fed_backup.copy_out(B, str(disks / "usb1"), "sam")
    assert out["job_id"]


# --- the link -------------------------------------------------------------------------------------------
def test_only_the_open_answer_carries_the_password(boxes, caplog):
    caplog.set_level(logging.DEBUG)
    boxes.be(B)
    with pytest.raises(LinkError):
        fed_backup_guest._open(A)  # nothing given yet
    boxes.be(A)
    _give(boxes)
    pw = boxes.password()
    assert len(pw) >= 40
    boxes.be(B)
    said, _link = fed_backup_guest._open(A)
    assert said["password"] == pw and said["user"] == USER and said["path"] == f"/fed/v1/backup/{USER}/"
    state = peer_link.call(A, "fbk.state", {})
    assert state["given"] and "password" not in json.dumps(state)
    boxes.be(A)
    places = [
        json.dumps(fed_backup.status()),
        json.dumps(boxes.audit),
        json.dumps(boxes.told, default=str),
        caplog.text,
    ]
    places.append(json.dumps(boxes.docker.calls, default=str))
    assert not [p for p in places if pw in p]
    with open(fed_backup.GIVEN_FILE) as fh:
        assert pw not in fh.read()  # kept sealed


def test_a_friend_without_the_trust_cannot_ask(boxes):
    _give(boxes)
    fed_pairing.set_trust(B, [])
    boxes.be(B)
    with pytest.raises(LinkError):
        peer_link.call(A, "fbk.open", {})


def test_the_switch_stops_and_starts_the_servers(boxes):
    _give(boxes)
    assert fed_backup.follow_switch(False) == 1
    assert not boxes.docker.containers[server.name(SHORT)]["running"]
    assert fed_backup.follow_switch(True) == 1
    assert boxes.docker.containers[server.name(SHORT)]["running"]


# --- the proxy ------------------------------------------------------------------------------------------
def test_paths_stay_inside_the_account():
    assert fed_backup_proxy.clean(USER, "config") == f"/{USER}/config"
    assert fed_backup_proxy.clean(USER, "data/ab/") == f"/{USER}/data/ab/"
    assert fed_backup_proxy.clean(USER, "") == f"/{USER}/"
    assert fed_backup_proxy.clean(USER, "../kbf00000000/config") == ""
    assert fed_backup_proxy.clean("kbfzz", "config") == "" and fed_backup_proxy.clean(USER, "a b") == ""


def test_pacing_holds_the_speed(monkeypatch):
    slept = []

    async def sleep(s):
        slept.append(s)

    monkeypatch.setattr(fed_backup_proxy.asyncio, "sleep", sleep)
    monkeypatch.setattr(fed_backup_proxy, "_paces", {})

    async def go():
        await fed_backup_proxy.pace("aa", 125_000, 1)  # one Mbit: a second for 125 kB
        await fed_backup_proxy.pace("aa", 125_000, 1)
        await fed_backup_proxy.pace("aa", 1, 0)

    asyncio.run(go())
    assert len(slept) == 1 and 0.9 < slept[0] <= 1.0


@pytest.fixture
def listener(boxes, monkeypatch):
    from starlette.testclient import TestClient

    from backend.services import peer_listener

    seen = []

    async def body(data):
        yield data

    def upstream(req: httpx.Request):
        seen.append(req)
        if req.url.path.endswith("/config") and req.method == "GET":
            heads = {"Content-Type": "application/octet-stream", "Content-Length": "3", "X-Secret": "no"}
            return httpx.Response(200, content=body(b"cfg"), headers=heads)
        return httpx.Response(200, content=body(b""))

    monkeypatch.setattr(fed_backup_proxy, "_client", {"c": httpx.AsyncClient(transport=httpx.MockTransport(upstream))})
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: True)
    _give(boxes, mbit=0)
    client = TestClient(peer_listener.app(), client=(ADDR[B], 50000))  # B, the box the space was given to
    client.seen = seen
    return client


def test_the_listener_forwards_to_the_accounts_server(listener, boxes):
    r = listener.get(f"/fed/v1/backup/{USER}/config", headers={"Authorization": "Basic eDp5"})
    assert r.status_code == 200 and r.content == b"cfg" and "x-secret" not in r.headers
    req = listener.seen[-1]
    assert req.url.path == f"/{USER}/config" and req.headers["authorization"] == "Basic eDp5"
    assert str(req.url).startswith("http://172.30.")
    r = listener.post(f"/fed/v1/backup/{USER}/data/ab", content=b"x" * 100)
    assert r.status_code == 200 and fed_backup._traffic[SHORT] == 100
    assert listener.get(f"/fed/v1/backup/{USER}/../x").status_code == 404
    assert listener.get("/fed/v1/backup/kbf00000000/config").status_code == 404
    r = listener.put(f"/fed/v1/backup/{USER}/data/x", headers={"Content-Length": str(fed_backup_proxy.MAX_BODY + 1)})
    assert r.status_code == 413
    assert listener.delete(f"/fed/v1/tidy/{USER}/locks/1").status_code == 403
    fed_backup.pause(B, True)
    assert listener.get(f"/fed/v1/backup/{USER}/config").status_code == 503


def test_the_listener_refuses_outside_the_tailnet(listener, monkeypatch):
    from backend.services import peer_listener

    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: False)
    monkeypatch.setattr(peer_listener, "from_tunnel", lambda host: False)
    assert listener.get(f"/fed/v1/backup/{USER}/config").status_code == 403


def test_the_listener_says_when_the_server_is_away(listener, monkeypatch):
    def away(req):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(fed_backup_proxy, "_client", {"c": httpx.AsyncClient(transport=httpx.MockTransport(away))})
    assert listener.get(f"/fed/v1/backup/{USER}/config").status_code == 502


# --- the box that backs up ----------------------------------------------------------------------------
def test_hours_meet_and_the_lower_speed_applies():
    meet = fed_backup_guest.meet
    assert meet({"from": 1, "to": 6}, {"from": 0, "to": 7}) == {"from": 1, "to": 6}
    assert meet({"from": 22, "to": 4}, {"from": 1, "to": 8}) == {"from": 1, "to": 4}
    assert meet(None, None) is None and meet(None, {"from": 2, "to": 5}) == {"from": 2, "to": 5}
    assert meet({"from": 10, "to": 12}, {"from": 1, "to": 3}) == {"from": 1, "to": 3}  # not meeting: theirs
    assert (
        fed_backup_guest.lower(20, 50) == 20
        and fed_backup_guest.lower(0, 50) == 50
        and fed_backup_guest.lower(0, 0) == 0
    )
    assert fed_backup_guest.kib(8) == 976


def _start(boxes, **kw):
    boxes.be(B)
    args = {"paths": ["/mnt/user/Family"], "apps": False, "window": {"from": 1, "to": 6}, "mbit": 20}
    args.update(kw)
    return fed_backup_guest.start(A, **args, actor="den")


def test_starting_a_backup_takes_the_friends_terms(boxes):
    _give(boxes, window={"from": 0, "to": 7}, mbit=50)
    with pytest.raises(LinkError):
        boxes.be(B)
        fed_backup_guest.start("ffffffffffffffff", ["/mnt/user/Family"])
    b = _start(boxes)
    repo = offsite_backup.get_repo(fed_backup_guest.repo_id(A))
    assert repo["location"] == f"rest:http://{ADDR[A]}:8095/fed/v1/backup/{USER}/"
    assert repo["rest_user"] == USER and repo["rest_password"] != boxes.password()
    assert repo["window"] == {"from": 1, "to": 6} and repo["limits"] == {"up_kib": 2441, "down_kib": 2441}
    assert repo["check_percent"] == 2 and repo["friend"] == A and repo["hour"] == 1
    assert b["runs_mbit"] == 20 and b["terms"]["quota"] == 10 * GB and "password" not in json.dumps(b)
    assert boxes.password() not in json.dumps(fed_backup_guest.status())
    assert boxes.password() not in json.dumps(offsite_backup.list_repos())
    # the friend's terms change: the next look takes them
    boxes.be(A)
    _give(boxes, window={"from": 2, "to": 4}, mbit=10)
    boxes.be(B)
    fed_backup_guest.hourly()
    repo = offsite_backup.get_repo(fed_backup_guest.repo_id(A))
    assert repo["window"] == {"from": 2, "to": 4} and repo["limits"]["up_kib"] == fed_backup_guest.kib(10)
    # a save on the Backups page keeps what makes it a friend's backup
    offsite_backup.save_repo(repo["id"], "renamed", repo["location"], repo["paths"], hour=3)
    assert offsite_backup.get_repo(repo["id"])["friend"] == A


def test_a_first_copy_on_a_disk_moves_to_the_friend_once_taken_in(boxes, tmp_path):
    _give(boxes)
    disk = tmp_path / "usb"
    disk.mkdir()
    with pytest.raises(LinkError):
        _start(boxes, seed_disk="/nowhere")
    fed_backup_guest._disk_folder = lambda path, peer: str(disk / ("kiboto-friend-seed-" + peer[:8]))  # the test's disk
    b = _start(boxes, seed_disk=str(disk))
    assert b["seeding"] and b["seed_folder"].endswith("kiboto-friend-seed-" + A[:8])
    with pytest.raises(LinkError) as e:
        fed_backup_guest.seeded(A)
    assert e.value.key == "not_taken_in"
    boxes.be(A)
    fed_backup._put(B, seeded_at=time.time())
    boxes.be(B)
    fed_backup_guest.hourly()
    repo = offsite_backup.get_repo(fed_backup_guest.repo_id(A))
    assert repo["location"].startswith("rest:http://") and not fed_backup_guest._load()[A]["seeding"]
    with pytest.raises(LinkError):
        fed_backup_guest.seeded(A)


def test_tidying_prunes_through_the_window_then_closes_it(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    pruned = []
    monkeypatch.setattr(offsite_backup, "prune_at", lambda rid, loc: pruned.append(loc) or True)
    assert fed_backup_guest.tidy(A)
    assert pruned == [f"rest:http://{ADDR[A]}:8095/fed/v1/tidy/{USER}/"]
    boxes.be(A)
    assert not fed_backup.given(B)["tidy_until"]  # told it was done
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_backup_guest.tidy(A)
    assert e.value.key == "refused"  # not due: the friend's box said so
    with pytest.raises(LinkError):
        fed_backup_guest.tidy("ffffffffffffffff")


def test_a_failed_prune_still_closes_the_window(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)

    def fails(rid, loc):
        raise offsite_backup.ResticError("broken")

    monkeypatch.setattr(offsite_backup, "prune_at", fails)
    with pytest.raises(LinkError) as e:
        fed_backup_guest.tidy(A)
    assert e.value.key == "tidy_failed"
    boxes.be(A)
    assert not fed_backup.given(B)["tidy_until"]


def test_watching_tells_each_problem_once(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    now = time.time()
    rec = fed_backup_guest._put(A, created_at=now - 10 * 86400, seen_at=now - 8 * 86400, checked_at=now, last_tidy=now)
    repo = offsite_backup.get_repo(rid)
    assert set(fed_backup_guest.alerts(rec, repo, now)) == {"no_backup", "away"}
    boxes.away.add(A)
    fed_backup_guest.hourly(now)
    fed_backup_guest.hourly(now + 3600)
    kinds = [
        k["text"]["kind"] for _a, k in boxes.told if k.get("text", {}).get("kind", "").startswith("backup_friend_")
    ]
    assert sorted(kinds) == ["backup_friend_away", "backup_friend_no_backup"]
    boxes.away.clear()
    fed_backup_guest.hourly(now)  # the friend answers again: "away" clears
    assert "away" not in fed_backup_guest.shown(A)["alerts"]
    rec = {"terms": {"quota": 100, "used": 85}, "rollback": True, "seen_at": now, "created_at": now}
    assert set(fed_backup_guest.alerts(rec, {"check_failed": True, "last_backup": now}, now)) == {
        "check_failed",
        "rollback",
        "space",
    }
    assert fed_backup_guest.alerts({"ended_until": now}, None, now) == ["ended"]


def test_the_weekly_check_reads_2_percent_and_finds_a_rollback(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    checks = []
    snaps = [[{"full_id": "b" * 64}, {"full_id": "a" * 64}], [{"full_id": "a" * 64}]]
    monkeypatch.setattr(offsite_backup, "check_now", lambda rid, pct: checks.append(pct))
    monkeypatch.setattr(offsite_backup, "snapshots", lambda rid: snaps.pop(0))
    fed_backup_guest._check(A, time.time())
    assert checks == [2] and fed_backup_guest._load()[A]["newest"] == "b" * 64
    fed_backup_guest._check(A, time.time())
    assert fed_backup_guest._load()[A]["rollback"] is True


def test_the_friend_ending_or_unpairing_stops_the_backup(boxes):
    _give(boxes)
    _start(boxes)
    boxes.be(A)
    fed_backup.end(B, "stopped", "sam")
    boxes.be(B)
    rec = fed_backup_guest._load()[A]
    assert rec["ended_until"] and offsite_backup.get_repo(fed_backup_guest.repo_id(A))["hour"] is None
    assert fed_backup_guest.shown(A)["ended_until"]
    fed_backup_guest.hourly(rec["ended_until"] + 1)
    assert A not in fed_backup_guest._load()


def test_unpairing_on_the_backing_up_side_keeps_the_record_30_days(boxes):
    _give(boxes)
    _start(boxes)
    fed_pairing.unpair(A, "den")
    rec = fed_backup_guest._load()[A]
    assert rec["ended_until"] - time.time() > 29 * 86400
    fed_backup_guest.hourly()
    assert "ended" in fed_backup_guest._load()[A]["alerts"]


def test_stopping_forgets_the_backup_but_keeps_its_key(boxes):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    os.makedirs(offsite_backup.KEY_DIR, exist_ok=True)
    with open(offsite_backup._key_file(rid), "w") as fh:
        fh.write("k")
    fed_backup_guest.stop(A, "den")
    assert A not in fed_backup_guest._load() and os.path.exists(offsite_backup._key_file(rid))
    with pytest.raises(KeyError):
        offsite_backup.get_repo(rid)


def test_the_friends_end_op_is_bounded(boxes):
    boxes.be(B)
    assert fed_backup_guest._op_ended(A, {"until": 1}, {}) == {"ok": True}  # no backup there: nothing
    fed_backup_guest._put(A, name="attic", created_at=time.time())
    fed_backup_guest._op_ended(A, {"until": time.time() + 400 * 86400}, {})
    assert fed_backup_guest._load()[A]["ended_until"] <= time.time() + 30 * 86400 + 1
    fed_backup_guest._op_ended(A, {"until": "x"}, {})


# --- off-site backup's part -----------------------------------------------------------------------------
def test_windows_and_limits_reach_restic(boxes, monkeypatch):
    t = lambda h: time.mktime((2026, 12, 21, h, 0, 0, 0, 0, -1))  # noqa: E731
    assert offsite_backup.in_window({"from": 22, "to": 4}, t(23)) and offsite_backup.in_window(
        {"from": 22, "to": 4}, t(2)
    )
    assert not offsite_backup.in_window({"from": 22, "to": 4}, t(12)) and offsite_backup.in_window(None, t(12))
    assert offsite_backup.in_window({"from": 5, "to": 5}, t(1))
    repo = {"limits": {"up_kib": 100, "down_kib": "x"}, "http_proxy": "http://172.30.0.4:1055"}
    assert offsite_reader.limit_args(repo) == ["--limit-upload", "100"]
    assert (
        offsite_reader.proxy_env(repo)["HTTP_PROXY"] == "http://172.30.0.4:1055" and offsite_reader.proxy_env({}) == {}
    )
    with pytest.raises(ValueError):
        offsite_reader.proxy_env({"http_proxy": "http://evil.example:1/"})
    assert offsite_backup._env({"id": "x", "location": "/x", **repo})["HTTPS_PROXY"] == "http://172.30.0.4:1055"


def test_a_friends_backup_stops_at_the_end_of_its_hours(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    stopped = []
    monkeypatch.setattr(offsite_backup, "cancel", lambda r: stopped.append(r) or True)
    started = []
    monkeypatch.setattr(offsite_backup, "_start", lambda *a, **k: started.append(a))
    t = lambda h: time.mktime((2026, 12, 21, h, 0, 0, 0, 0, -1))  # noqa: E731
    offsite_backup.run_due(t(12))
    assert stopped == [rid] and not started


def test_set_friend_fields_and_move(boxes):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    with pytest.raises(ValueError):
        offsite_backup.set_friend_fields(rid, location="/etc")
    with pytest.raises(KeyError):
        offsite_backup.set_friend_fields("nope", friend=None)
    assert "limits" not in offsite_backup.set_friend_fields(rid, limits=None)
    moved = offsite_backup.move_repo(rid, "/mnt/disks/usb/x")
    assert moved["location"] == "/mnt/disks/usb/x" and not moved["has_rest_password"]
    with pytest.raises(KeyError):
        offsite_backup.move_repo("nope", "/mnt/disks/usb/x")
    assert offsite_backup.busy(rid) is False


def test_prune_at_needs_a_verified_complete_backup(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    tidy = f"rest:http://{ADDR[A]}:8095/fed/v1/tidy/{USER}/"
    assert offsite_backup.prune_at(rid, tidy) is False  # no complete backup yet
    pair = {"files": "a" * 64, "settings": "b" * 64}
    offsite_backup._update(rid, complete_pair=pair)
    ran = []
    monkeypatch.setattr(offsite_backup, "_pair_state", lambda repo, p: "unverified")
    assert offsite_backup.prune_at(rid, tidy) is False
    monkeypatch.setattr(offsite_backup, "_pair_state", lambda repo, p: "ok")
    monkeypatch.setattr(offsite_backup, "_pruning_held", lambda: False)
    monkeypatch.setattr(offsite_backup, "_run_full", lambda repo, args: ran.append((repo["location"], args)))
    assert offsite_backup.prune_at(rid, tidy) is True
    assert ran[0][0] == tidy and "--prune" in ran[0][1]
    monkeypatch.setattr(offsite_backup, "_pruning_held", lambda: True)
    assert offsite_backup.prune_at(rid, tidy) is False


def test_the_check_uses_the_backups_own_share(boxes, monkeypatch):
    _give(boxes)
    _start(boxes)
    rid = fed_backup_guest.repo_id(A)
    ran = []
    monkeypatch.setattr(offsite_backup, "_unlock", lambda repo: None)
    monkeypatch.setattr(offsite_backup, "run_restic", lambda repo, args, **k: ran.append(args) or "")
    assert offsite_backup.check(rid)["read_percent"] == 2
    assert ran[-1][-1] == "--read-data-subset=2%"


# --- the routes -----------------------------------------------------------------------------------------
def test_the_routes(client, auth_headers, monkeypatch):
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: False)
    r = client.get("/api/federation/backups", headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is False
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: True)
    monkeypatch.setattr(peer_link, "status", lambda: {"links": [{"id": B}]})
    monkeypatch.setattr(peer_link, "link", lambda p: {"origin": "friend", "name": "cellar", "grants": ["backups"]})
    monkeypatch.setattr(fed_backup, "pools", lambda: [])
    monkeypatch.setattr(fed_backup, "status", lambda: [])
    monkeypatch.setattr(fed_backup_guest, "status", lambda: [])
    from backend.services import usb_copy

    monkeypatch.setattr(usb_copy, "disks", lambda: [{"path": "/mnt/disks/usb", "name": "usb", "free_bytes": 1}])
    st = client.get("/api/federation/backups", headers=auth_headers).json()
    assert st["friends"] == [{"id": B, "name": "cellar", "backups_here": True}] and st["disks"][0]["name"] == "usb"
    calls = []
    rec = lambda name: lambda *a: calls.append((name, a)) or {"ok": name}  # noqa: E731
    for mod, fn in (
        (fed_backup, "give"),
        (fed_backup, "pause"),
        (fed_backup, "end"),
        (fed_backup, "delete_now"),
        (fed_backup, "snapshots"),
        (fed_backup, "put_back"),
        (fed_backup, "take_in"),
        (fed_backup, "copy_out"),
        (fed_backup_guest, "start"),
        (fed_backup_guest, "seeded"),
        (fed_backup_guest, "tidy"),
        (fed_backup_guest, "stop"),
    ):
        monkeypatch.setattr(mod, fn, rec(fn))
    base = "/api/federation/backups"
    h = auth_headers
    assert (
        client.put(
            f"{base}/given/{B}", json={"gb": 5, "pool": "tank", "window": {"from": 1, "to": 6}}, headers=h
        ).status_code
        == 200
    )
    assert client.put(f"{base}/given/{B}", json={"gb": 0}, headers=h).status_code == 422
    assert client.post(f"{base}/given/{B}/pause", json={"on": True}, headers=h).status_code == 200
    assert client.delete(f"{base}/given/{B}", headers=h).status_code == 200
    assert client.post(f"{base}/given/{B}/delete", headers=h).status_code == 200
    assert client.get(f"{base}/given/{B}/snapshots", headers=h).status_code == 200
    assert client.post(f"{base}/given/{B}/put-back", json={"snapshot": "a@b"}, headers=h).status_code == 200
    assert client.post(f"{base}/given/{B}/take-in", json={"path": "/mnt/disks/usb"}, headers=h).status_code == 200
    assert client.post(f"{base}/given/{B}/copy-out", json={"path": "/mnt/disks/usb"}, headers=h).status_code == 200
    assert client.put(f"{base}/to/{B}", json={"paths": ["/mnt/user/x"], "mbit": 5}, headers=h).status_code == 200
    assert client.post(f"{base}/to/{B}/seeded", headers=h).status_code == 200
    assert client.post(f"{base}/to/{B}/tidy", headers=h).status_code == 200
    assert client.delete(f"{base}/to/{B}", headers=h).status_code == 200
    assert client.put(f"{base}/given/nothex", json={"gb": 5}, headers=h).status_code == 422
    assert calls[0] == ("give", (B, 5, "tank", {"from": 1, "to": 6}, 0, False, calls[0][1][6]))

    def refuse(*a):
        raise LinkError("not_due", "Not yet.")

    monkeypatch.setattr(fed_backup_guest, "tidy", refuse)
    r = client.post(f"{base}/to/{B}/tidy", headers=h)
    assert (
        r.status_code == 409 and r.json()["error"]["code"] == "fed_not_due"
        if isinstance(r.json().get("error"), dict)
        else r.status_code == 409
    )

    def bad(*a):
        raise ValueError("Not a field.")

    monkeypatch.setattr(fed_backup_guest, "seeded", bad)
    assert client.post(f"{base}/to/{B}/seeded", headers=h).status_code == 400
    monkeypatch.setattr(offsite_backup, "start_backup", lambda rid, owner=None: {"status": "started", "job": "j"})
    assert client.post(f"{base}/to/{B}/now", headers=h).json()["status"] == "started"

    def busy(rid, owner=None):
        raise offsite_backup.BusyError("busy")

    monkeypatch.setattr(offsite_backup, "start_backup", busy)
    assert client.post(f"{base}/to/{B}/now", headers=h).status_code == 409

    def missing(rid, owner=None):
        raise KeyError(rid)

    monkeypatch.setattr(offsite_backup, "start_backup", missing)
    assert client.post(f"{base}/to/{B}/now", headers=h).status_code == 404


def test_the_hourly_look_runs_both_sides_only_while_on(boxes, monkeypatch):
    from backend.services import federation, scheduler

    _give(boxes)
    seen = []
    monkeypatch.setattr(fed_backup_guest, "hourly", lambda now=None: seen.append(now) or 0)
    assert federation.backups_hourly(time.time()) == 1 and len(seen) == 1
    monkeypatch.setattr(federation, "tidy", lambda: 0)
    monkeypatch.setattr(peer_link, "hourly", lambda now=None: 0)
    scheduler._friends_hourly(time.time())
    assert len(seen) == 2
    peer_link.set_switch(False)
    assert federation.backups_hourly(time.time()) == 0
