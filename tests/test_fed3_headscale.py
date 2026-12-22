"""Friends' Kiboto F3 (ADR 0028): a friend's box on another network joins this box's own Headscale as one
tagged node from a small tunnel of its own. The host's policy writer and its Headscale steps, the
guest's tunnel container, and two boxes pairing that way.

Two boxes live in one test, as in test_fed2_pairing: each request to the other box runs that box's code
on its own files. Headscale and Docker are fakes that record what they were asked."""

import json
import logging
import os
import pathlib

import pytest
from starlette.testclient import TestClient

from backend.services import (
    fed_headscale,
    fed_pairing,
    fed_policy,
    fed_tunnel,
    federation,
    firewall,
    headscale_server,
    headscale_state,
    peer_link,
    peer_listener,
)
from backend.services.peer_link import LinkError

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"
# how each box is seen by the other: A on its own server as tag:nas, B as its tunnel's tagged node there
ADDR = {A: "100.64.0.1", B: "100.64.0.9"}
NAMES = {A: "attic", B: "cellar"}
JOIN_KEY = "hskey-auth-" + "Q" * 40  # what the fake server hands out as a single-use key
SERVER = "home.example.org"
PROXY = "http://172.30.0.2:1055"


# --- the policy --------------------------------------------------------------------------------------
HOUSEHOLD = {"grants": [{"src": ["autogroup:member"], "dst": ["tag:nas"], "ip": ["tcp:443"]}]}


def test_the_policy_gets_two_grants_per_friend_and_keeps_the_household_rules():
    for shorts in ([], ["0a0b0c0d"], ["0a0b0c0d", "11111111", "abcdef01"]):
        doc = fed_policy.with_friends(HOUSEHOLD, shorts)
        assert doc["grants"][0] == HOUSEHOLD["grants"][0]  # untouched
        ours = doc["grants"][1:]
        assert len(ours) == 2 * len(shorts)
        for s in shorts:
            tag = f"tag:kb-fed-{s}"
            assert {"src": [tag], "dst": ["tag:nas"], "ip": ["tcp:8095"]} in ours
            assert {"src": ["tag:nas"], "dst": [tag], "ip": ["tcp:8095"]} in ours
            assert doc["tagOwners"][tag] == []
        assert fed_policy.friends_in(doc) == set(shorts)
        assert "*" not in json.dumps(doc)  # never an ACL star
    three = fed_policy.with_friends(HOUSEHOLD, ["0a0b0c0d", "11111111", "abcdef01"])
    assert three["tagOwners"]["tag:nas"] == []
    none = fed_policy.with_friends(three, [])  # all gone again: no tag left behind
    assert fed_policy.friends_in(none) == set() and none["grants"] == HOUSEHOLD["grants"]
    assert not any(k.startswith("tag:kb-fed-") for k in none.get("tagOwners", {}))
    # later batches add ports (backups, folders) to the friend's grant to this NAS
    assert fed_policy.grants_for("0a0b0c0d", (8095, 8000))[0]["ip"] == ["tcp:8000", "tcp:8095"]


@pytest.mark.parametrize(
    "doc",
    [
        {},  # no grants and no acls: Headscale lets everything through
        {"grants": [{"src": ["*"], "dst": ["tag:nas"], "ip": ["*"]}]},
        {"acls": [{"action": "accept", "src": ["autogroup:tagged"], "dst": ["tag:nas:*"]}]},
        {"grants": ["not a rule"]},
    ],
)
def test_a_policy_that_would_let_a_friend_in_wider_is_refused(doc):
    assert fed_policy.refused(doc)
    with pytest.raises(fed_policy.PolicyRefused):
        fed_policy.with_friends(doc, ["0a0b0c0d"])
    assert fed_policy.with_friends({"grants": [{"src": ["*"]}]}, [], check=False)  # taking away always works


def test_the_policy_reads_kibotos_own_file_and_forgiving_hujson():
    from backend.services import headscale_config

    assert fed_policy.read(headscale_config.POLICY_NOBODY) == {"grants": []}
    text = '// a note\n{\n  "grants": [\n    {"src": ["autogroup:member"], "dst": ["tag:nas"], "ip": ["tcp:443"]},\n  ],\n}\n'
    assert fed_policy.read(text) == HOUSEHOLD
    for bad in ("not json", "[1, 2]", "{"):
        with pytest.raises(fed_policy.PolicyRefused):
            fed_policy.read(bad)
    written = fed_policy.render(fed_policy.with_friends(HOUSEHOLD, ["0a0b0c0d"]))
    assert (
        written.startswith("// Written by Kiboto") and fed_policy.read(written)["grants"][0] == HOUSEHOLD["grants"][0]
    )
    assert fed_policy.short_of("tag:kb-fed-0a0b0c0d") == "0a0b0c0d" and fed_policy.short_of("tag:nas") == ""
    with pytest.raises(ValueError):
        fed_policy.tag("../etc")


# --- the invite --------------------------------------------------------------------------------------
def test_a_headscale_invite_carries_the_server_and_key_and_reads_back():
    extra = fed_pairing.pack_headscale(SERVER, JOIN_KEY)
    inv = {"t": 1, "expires": 1_900_000_000, "secret": b"s" * 16, "fp": b"f" * 13, "ip": "100.64.0.1", "port": 8095}
    text = fed_pairing.encode({**inv, "extra": extra})
    assert len(text) < 260  # about 150 signs of data, as base32
    back = fed_pairing.decode(text)
    assert fed_pairing.unpack_headscale(back["extra"]) == (SERVER, JOIN_KEY)
    for bad in (b"", b"\x05abc", extra[:-1], extra + b"x", bytes([4]) + b"-bad" + bytes([16]) + b"A" * 16):
        with pytest.raises(LinkError):
            fed_pairing.unpack_headscale(bad)
    with pytest.raises(LinkError):
        fed_pairing.pack_headscale("not a name", JOIN_KEY)
    with pytest.raises(LinkError):
        fed_pairing.pack_headscale(SERVER, "short")


# --- two boxes ---------------------------------------------------------------------------------------
class FakeHeadscale:
    """Headscale's admin interface on A: nodes, keys and the policy check, recorded."""

    def __init__(self, etc):
        self.etc = etc
        self.nodes_ = [_node("1", ["tag:nas"], ADDR[A])]
        self.made: list[tuple[list[str], int]] = []
        self.expired: list[str] = []
        self.deleted: list[str] = []
        self.checked: list[str] = []
        self.refuse = ""
        self.down = False

    def nodes(self):
        if self.down:
            from backend.services.headscale_api import HeadscaleApiError

            raise HeadscaleApiError("The remote access server is not running.")
        return [dict(n) for n in self.nodes_]

    def create_key(self, user_id="", tags=(), minutes=15):
        self.made.append((list(tags), minutes))
        return {"id": str(len(self.made) + 6), "key": JOIN_KEY, "expires": 0}

    def expire_key(self, key_id):
        self.expired.append(key_id)

    def delete_node(self, node_id):
        self.deleted.append(node_id)
        self.nodes_ = [n for n in self.nodes_ if n["id"] != node_id]

    def check_policy(self, path):
        assert path == fed_headscale.INSIDE_NEXT
        self.checked.append((self.etc / fed_headscale.NEXT).read_text())
        return self.refuse


def _node(nid, tags, ip, online=True):
    return {
        "id": nid,
        "name": "",
        "hostname": "",
        "user": "",
        "user_id": "",
        "tags": tags,
        "ips": [ip],
        "online": online,
        "last_seen": 1.0,
    }


class Boxes:
    """A hosts on its own Headscale; B joins it through its tunnel (both faked at their edges)."""

    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.events: list[tuple[str, str, str]] = []
        self.sent: list[tuple[str, str, str]] = []  # (caller, url, proxy)
        self.tunnels: dict[str, tuple[str, str]] = {}  # B's tunnels: short -> (login url, key)
        self.hups = 0
        etc = tmp_path / "hs-etc"
        etc.mkdir()
        self.hs = FakeHeadscale(etc)
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.events.append((self.me, e, d)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: "")
        # A's server: on, at SERVER, its files in etc; B has none
        monkeypatch.setattr(headscale_state, "is_on", lambda: self.me == A)
        monkeypatch.setattr(headscale_state, "state", lambda: {"hostname": SERVER, "enabled": self.me == A})
        monkeypatch.setattr(headscale_server, "folders", lambda: {"etc": str(etc)})
        monkeypatch.setattr(fed_headscale, "_api", lambda: self.hs)
        monkeypatch.setattr(fed_headscale, "_reload", self.hup)
        monkeypatch.setattr(fed_headscale, "_fresh", {})
        # B's tunnels: started, listed and proxied without Docker
        monkeypatch.setattr(fed_tunnel, "start", self.start_tunnel)
        monkeypatch.setattr(fed_tunnel, "tunnels", self.list_tunnels)
        monkeypatch.setattr(fed_tunnel, "remove", lambda short: self.tunnels.pop(short, None))
        monkeypatch.setattr(fed_tunnel, "proxy", lambda short: PROXY)
        peer_link._next.clear()
        peer_link._reserved.clear()
        peer_link._last.clear()
        from backend import rate_limit

        rate_limit.reset()
        self.be(A)

    def hup(self):
        self.hups += 1

    def start_tunnel(self, short, url, key, sleep=None):
        assert self.me == B and peer_link.friends_enabled()
        self.tunnels[short] = (url, key)

    def list_tunnels(self):
        return [{"short": s, "running": True, "ip": "172.30.0.2", "made": 0.0} for s in self.tunnels]

    def be(self, who):
        self.me = who
        d = self.dirs[who]
        peer_link.SETTINGS_FILE = str(d / "federation.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")
        peer_link.BLOCKED_FILE = str(d / "federation" / "blocked.json")
        fed_pairing.PAIRING_FILE = str(d / "federation" / "pairing.json")

    def on(self, *boxes):
        here = self.me
        for b in boxes:
            self.be(b)
            peer_link.set_switch(True)
        self.be(here)

    def send(self, url, body, proxy=""):
        caller = self.me
        self.sent.append((caller, url, proxy))
        target = next(b for b, ip in ADDR.items() if f"//{ip}:" in url)
        self.be(target)
        try:
            if url.endswith(fed_pairing.PAIR_PATH):
                return fed_pairing.answer_pair(body, ADDR[caller])
            return peer_link.answer_call(body, ADDR[caller])
        finally:
            self.be(caller)

    def invite(self, how="headscale"):
        self.be(A)
        return fed_pairing.make_invite("sam", how)

    def pair(self):
        self.on(A, B)
        made = self.invite()
        self.be(B)
        fed_pairing.join(made["invite"], "den")
        self.be(A)
        fed_pairing.confirm(B, True, "sam")
        self.be(B)
        fed_pairing.confirm(A, True, "den")
        self.be(A)
        return made

    def policy(self):
        return fed_policy.read((self.hs.etc / "policy.hujson").read_text())


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    return Boxes(tmp_path, monkeypatch)


def test_a_friend_on_another_network_pairs_through_the_hosts_headscale(boxes, caplog):
    caplog.set_level(logging.DEBUG)
    made = boxes.pair()
    short = made["id"][:8]
    assert made["way"] == "headscale"
    # A: the friend's tag with its two grants, checked by Headscale before it was put in place, and read again
    assert fed_policy.friends_in(boxes.policy()) == {short}
    assert boxes.hs.checked and boxes.hups >= 1
    assert not (boxes.hs.etc / fed_headscale.NEXT).exists()
    assert boxes.hs.made == [([f"tag:kb-fed-{short}"], 24 * 60)]  # a single-use key for that tag, for a day
    assert boxes.hs.expired == ["7"]  # spent as soon as the invite was used
    link = peer_link.link(B)
    assert link["transport"] == "headscale" and link["fed_tag"] == short and link["url"] == "http://100.64.0.9:8095"
    # B: its tunnel signed in to A's server with the invite's key; it reaches A through the tunnel only
    boxes.be(B)
    assert boxes.tunnels == {short: (f"https://{SERVER}", JOIN_KEY)}
    link = peer_link.link(B if False else A)
    assert link["transport"] == "headscale" and link["fed_tunnel"] == short and "fed_tag" not in link
    assert all(proxy == PROXY for caller, _url, proxy in boxes.sent if caller == B)
    assert all(proxy == "" for caller, _url, proxy in boxes.sent if caller == A)  # A calls B's tag direct
    assert peer_link.call(A, "hello")["name"] == "attic"
    assert boxes.sent[-1] == (B, "http://100.64.0.1:8095/fed/v1/call", PROXY)
    # the key is in the invite only: never in a kept file, a status, the security log or the log
    for who in (A, B):
        boxes.be(who)
        for path in pathlib.Path(boxes.dirs[who]).rglob("*.json"):
            assert JOIN_KEY not in path.read_text()
        assert JOIN_KEY not in json.dumps(fed_pairing.status())
    assert not any(JOIN_KEY in d for _b, _e, d in boxes.events)
    assert JOIN_KEY not in caplog.text and JOIN_KEY not in json.dumps(boxes.policy())


def test_renewing_the_link_keeps_the_way_it_travels(boxes):
    boxes.pair()
    boxes.be(B)
    fed_pairing.renew(A, "den")
    link = peer_link.link(A)
    assert link["transport"] == "headscale" and link["fed_tunnel"]
    boxes.be(A)
    fed_pairing.renew(B, "sam")
    assert peer_link.link(B)["fed_tag"]


def test_unpairing_removes_the_tag_the_node_and_the_tunnel(boxes):
    made = boxes.pair()
    short = made["id"][:8]
    boxes.hs.nodes_.append(_node("5", [f"tag:kb-fed-{short}"], ADDR[B]))
    assert fed_pairing.unpair(B, "sam") is True
    assert fed_policy.friends_in(boxes.policy()) == set()
    assert "5" in boxes.hs.deleted and "1" not in boxes.hs.deleted  # never this NAS's own node
    boxes.be(B)
    assert boxes.tunnels == {}  # told over the link: its tunnel went too


def test_a_withdrawn_invite_takes_its_key_and_tag_with_it(boxes):
    boxes.on(A)
    made = boxes.invite()
    assert fed_policy.friends_in(boxes.policy()) == {made["id"][:8]}
    assert fed_pairing.withdraw(made["id"], "sam") is True
    assert boxes.hs.expired == ["7"]
    fed_headscale._fresh.clear()
    assert fed_headscale.tidy() == 0
    assert fed_policy.friends_in(boxes.policy()) == set()


def test_the_hourly_tidy_keeps_what_is_held_and_drops_the_rest(boxes, monkeypatch):
    boxes.pair()
    held = fed_policy.friends_in(boxes.policy())
    stale = "deadbeef"
    fed_headscale.set_friends(held | {stale}, boxes.hs)
    boxes.hs.nodes_.append(_node("9", [f"tag:kb-fed-{stale}"], "100.64.0.20"))
    monkeypatch.setattr(federation, "_firewall_follows", lambda: None)
    boxes.tunnels.clear()  # the fake's tunnels are B's: A has none
    assert federation.tidy() == 1 and boxes.hs.deleted == ["9"]
    assert fed_policy.friends_in(boxes.policy()) == held
    # off: nothing is looked at
    peer_link.set_switch(False)
    assert federation.tidy() == 0


def test_a_box_that_cannot_host_says_why_and_defaults_to_the_tailnet(boxes, monkeypatch):
    boxes.on(A)
    assert fed_headscale.can_host() == {"can": True, "why": ""}
    assert boxes.invite(how="")["way"] == "headscale"  # where it can host, invites go that way
    boxes.hs.nodes_ = []
    assert fed_headscale.can_host() == {"can": False, "why": "not_joined"}
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "not_joined"
    boxes.hs.down = True
    assert fed_headscale.can_host()["why"] == "server_down"
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "server_down"
    monkeypatch.setattr(headscale_state, "is_on", lambda: False)
    assert fed_headscale.can_host()["why"] == "no_server"
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "no_server"
    monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[A])
    assert boxes.invite(how="")["way"] == "tailnet"
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite("sam", "carrier pigeon")
    assert e.value.key == "bad_way"
    peer_link.set_switch(False)
    with pytest.raises(LinkError) as e:
        fed_headscale.prepare_invite("0a0b0c0d" * 2, 0)
    assert e.value.key == "off"


def test_a_policy_headscale_refuses_is_not_put_in_place(boxes):
    boxes.on(A)
    (boxes.hs.etc / "policy.hujson").write_text(json.dumps(HOUSEHOLD))
    boxes.hs.refuse = "tag:kb-fed-x: not allowed"
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "policy" and "not allowed" in str(e.value)
    assert json.loads((boxes.hs.etc / "policy.hujson").read_text()) == HOUSEHOLD
    assert not (boxes.hs.etc / fed_headscale.NEXT).exists() and boxes.hs.made == []
    # a household rule that would let friends in wider: refused before Headscale is asked
    (boxes.hs.etc / "policy.hujson").write_text('{"grants": [{"src": ["*"], "dst": ["*"], "ip": ["*"]}]}')
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "policy"
    (boxes.hs.etc / "policy.hujson").write_text("written by hand {")
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "policy"


def test_a_key_headscale_does_not_make_leaves_no_tag(boxes, monkeypatch):
    boxes.on(A)
    from backend.services.headscale_api import HeadscaleApiError

    def refuse(**_kw):
        raise HeadscaleApiError("Headscale refused preauthkeys create.")

    monkeypatch.setattr(boxes.hs, "create_key", refuse)
    with pytest.raises(LinkError) as e:
        boxes.invite()
    assert e.value.key == "headscale"
    assert fed_policy.friends_in(boxes.policy()) == set() and fed_pairing.status()["invites"] == []


def test_the_health_of_friends_on_another_network(boxes, monkeypatch):
    made = boxes.pair()
    short = made["id"][:8]
    boxes.hs.nodes_.append(_node("5", [f"tag:kb-fed-{short}"], ADDR[B]))
    hosted = federation.health()
    assert hosted["host"] == {"can": True, "why": ""}
    assert hosted["friends"][0] | {"last_seen": 0} == {
        "id": B,
        "name": "cellar",
        "role": "host",
        "node": True,
        "online": True,
        "last_seen": 0,
    }
    boxes.be(B)
    monkeypatch.setattr(
        fed_tunnel,
        "status",
        lambda s: {"state": "Running", "online": True, "peers": [{"ips": [ADDR[A]], "online": True, "last_seen": ""}]},
    )
    seen = federation.health()
    assert seen["host"]["why"] == "no_server"
    assert seen["friends"] == [{"id": A, "name": "attic", "role": "guest", "tunnel": "up", "online": True}]
    peer_link.set_switch(False)
    with pytest.raises(LinkError):
        federation.health()


# --- the guest's tunnel ------------------------------------------------------------------------------
class FakeDocker:
    """Docker as the tunnel asks it: containers, networks, volumes and execs, recorded. Writing files
    into a container is refused, as Kiboto OS's Docker proxy refuses it (SEC-25)."""

    def __init__(self):
        self.calls: list[tuple[str, str, object]] = []
        self.headers: list[dict | None] = []
        self.containers: dict[str, dict] = {}
        self.networks: dict[str, dict] = {}
        self.state = "Running"
        self.execs: list[list[str]] = []
        self.image = True

    def request(self, method, path, body=None, headers=None, **_kw):
        self.calls.append((method, path, body))
        self.headers.append(headers)
        if path.startswith("/images/"):
            return (200 if self.image else 404), {}
        if method == "POST" and path == "/networks/create":
            self.networks[body["Name"]] = {"IPAM": {"Config": [{"Subnet": "172.30.0.0/24", "Gateway": "172.30.0.1"}]}}
            return 201, {}
        if method == "GET" and path.startswith("/networks/"):
            found = self.networks.get(path.split("/")[2])
            return (200, found) if found else (404, {})
        if method == "POST" and path.startswith("/containers/create"):
            name = path.split("name=")[1]
            self.containers[name] = {"body": body, "running": False}
            return 201, {"Id": "c1"}
        if method == "POST" and path.endswith("/start"):
            self.containers[path.split("/")[2]]["running"] = True
            return 204, {}
        if method == "POST" and path.endswith(("/stop?t=5", "/restart?t=5")):
            self.containers[path.split("/")[2]]["running"] = path.endswith("restart?t=5")
            return 204, {}
        if method == "DELETE" and path.startswith("/containers/"):
            self.containers.pop(path.split("/")[2].split("?")[0], None)
            return 204, {}
        if method == "DELETE" and path.startswith("/networks/"):
            self.networks.pop(path.split("/")[2], None)
            return 204, {}
        if method == "GET" and path.startswith("/containers/json"):
            rows = [
                {
                    "Labels": c["body"]["Labels"],
                    "State": "running" if c["running"] else "exited",
                    "Created": 100,
                    "NetworkSettings": {"Networks": {n: {"IPAddress": "172.30.0.2"}}},
                }
                for n, c in self.containers.items()
            ]
            return 200, rows
        return 204, {}

    def raw(self, method, path, body=None, timeout=15.0, headers=None):
        raise AssertionError(f"no file is written into a container: {method} {path}")

    def execute(self, name, argv):
        self.execs.append(argv)
        if argv[1:3] == [f"--socket={fed_tunnel.SOCKET}", "status"]:
            doc = {
                "BackendState": self.state,
                "Self": {"Online": True},
                "Peer": {"k": {"TailscaleIPs": [ADDR[A]], "Online": True}},
            }
            return {"success": True, "exit_code": 0, "output": json.dumps(doc)}
        return {"success": True, "exit_code": 0, "output": ""}


@pytest.fixture
def docker(monkeypatch, tmp_path):
    from backend import docker_client, runtime
    from backend.services import container_mutator, docker_range

    fake = FakeDocker()
    monkeypatch.setattr(docker_client, "docker_request", fake.request)
    monkeypatch.setattr(docker_client, "raw_request", fake.raw)
    monkeypatch.setattr(docker_client, "execute_in_container", fake.execute)
    monkeypatch.setattr(docker_range, "with_range", lambda body, request: body)
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, timeout: True)
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    monkeypatch.setattr(peer_link, "SETTINGS_FILE", str(tmp_path / "federation.json"))
    monkeypatch.setattr(peer_link, "LINKS_FILE", str(tmp_path / "links.json"))
    monkeypatch.setattr(fed_pairing, "PAIRING_FILE", str(tmp_path / "pairing.json"))
    monkeypatch.setattr(fed_tunnel, "_addresses", {"at": 0.0, "ips": frozenset()})
    monkeypatch.setattr(fed_tunnel, "FILES_DIR", str(tmp_path / "data" / "federation" / "tunnel-files"))
    peer_link.set_switch(True)
    return fake


def _files(short="0a0b0c0d"):
    """The tunnel's own folder: {name: (bytes, mode)}."""
    folder = pathlib.Path(fed_tunnel.FILES_DIR) / short
    return {p.name: (p.read_bytes(), p.stat().st_mode & 0o777) for p in folder.iterdir()} if folder.is_dir() else None


def test_the_tunnel_container_is_userspace_with_no_powers_and_no_key(docker):
    body = fed_tunnel.create_body("0a0b0c0d", f"https://{SERVER}")
    hc = body["HostConfig"]
    assert body["Image"].startswith("tailscale/tailscale@sha256:") and len(fed_tunnel.DIGEST) == 71
    assert "TS_USERSPACE=true" in body["Env"] and "TS_AUTH_ONCE=true" in body["Env"]
    assert "TS_AUTHKEY=file:/etc/kiboto-fed/.kiboto-key" in body["Env"]  # only the file's path
    assert "TS_SERVE_CONFIG=/etc/kiboto-fed/kiboto-serve.json" in body["Env"]
    assert "TS_EXTRA_ARGS=--login-server=https://home.example.org --accept-routes=false" in body["Env"]
    assert hc["NetworkMode"] == "kiboto-fed-0a0b0c0d" and hc["CapDrop"] == ["ALL"] and "CapAdd" not in hc
    assert hc["ReadonlyRootfs"] is True and "no-new-privileges:true" in hc["SecurityOpt"]
    assert "Binds" not in hc and "Devices" not in hc and "Privileged" not in hc  # no /dev/net/tun
    # root without capabilities in Kiboto's group: it reads its own folder, which only that group may
    assert body["User"] == f"0:{os.getegid()}"
    assert hc["Mounts"] == [
        {"Type": "volume", "Source": "kiboto-fed-0a0b0c0d", "Target": "/var/lib/tailscale"},
        {"Type": "bind", "Source": f"{fed_tunnel.FILES_DIR}/0a0b0c0d", "Target": "/etc/kiboto-fed", "ReadOnly": True},
    ]
    # the proxy listens on the container's own address only, never on all (the tailnet side would reach it)
    assert 'TS_OUTBOUND_HTTP_PROXY_LISTEN="$a:1055"' in body["Cmd"][2] and "0.0.0.0" not in json.dumps(body)
    assert json.loads(fed_tunnel.serve_config("172.30.0.1")) == {"TCP": {"8095": {"TCPForward": "172.30.0.1:8095"}}}
    with pytest.raises(ValueError):
        fed_tunnel.name("../x")


def test_a_tunnel_starts_signs_in_and_forgets_its_key(docker):
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    net = docker.calls[[p for _m, p, _b in docker.calls].index("/networks/create")][2]
    assert net["Name"] == "kiboto-fed-0a0b0c0d"
    assert net["Options"] == {"com.docker.network.bridge.name": "kbfed0a0b0c0d"}
    # the create asks for the proxy's judgement: its folder is in Kiboto's data (test_fed3_tunnel_gate)
    made = [
        h for (_m, p, _b), h in zip(docker.calls, docker.headers, strict=True) if p.startswith("/containers/create")
    ]
    assert made == [{"X-Kiboto-Elevated": "1"}]
    # the key was in the tunnel's own folder until it was up, then Kiboto removed it; the serve file stays
    files = _files()
    assert set(files) == {fed_tunnel.SERVE_FILE} and files[fed_tunnel.SERVE_FILE][1] == 0o640
    folder = pathlib.Path(fed_tunnel.FILES_DIR)
    assert (folder.stat().st_mode & 0o777, (folder / "0a0b0c0d").stat().st_mode & 0o777) == (0o700, 0o750)
    # natively the tunnel reaches this box at its network's gateway
    assert json.loads(files[fed_tunnel.SERVE_FILE][0]) == {"TCP": {"8095": {"TCPForward": "172.30.0.1:8095"}}}
    # the key went to the folder only: no request, command or environment holds it, nothing ran in the container
    assert JOIN_KEY not in json.dumps([c for c in docker.calls]) and JOIN_KEY not in json.dumps(docker.execs)
    assert [a for a in docker.execs if "status" not in a] == []
    assert fed_tunnel.proxy("0a0b0c0d") == "http://172.30.0.2:1055"
    assert fed_tunnel.is_tunnel_address("172.30.0.2") and not fed_tunnel.is_tunnel_address("172.30.0.9")
    # a tunnel that is up already is kept (the same invite taken again)
    made = len(docker.calls)
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert not [c for c in docker.calls[made:] if c[0] != "GET"]


def test_the_key_is_in_the_folder_only_until_the_tunnel_is_up(docker, monkeypatch):
    seen = {}

    def up(short, sleep):
        seen.update(_files(short))  # what the tunnel reads while it signs in
        return True

    monkeypatch.setattr(fed_tunnel, "_wait_up", up)
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert seen[fed_tunnel.KEY_FILE] == (JOIN_KEY.encode(), 0o640)
    assert fed_tunnel.KEY_FILE not in _files()


def test_a_tunnel_that_does_not_sign_in_is_removed_with_its_key(docker):
    docker.state = "NeedsLogin"
    with pytest.raises(LinkError) as e:
        fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert e.value.key == "tunnel"
    assert docker.containers == {} and docker.networks == {}
    assert ("DELETE", "/volumes/kiboto-fed-0a0b0c0d", None) in docker.calls
    assert _files() is None  # the key file's folder too
    docker.image = False
    with pytest.raises(LinkError) as e:
        fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert "downloaded" in str(e.value)
    peer_link.set_switch(False)
    with pytest.raises(LinkError) as e:
        fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY)
    assert e.value.key == "off"


def test_in_a_container_kiboto_joins_the_tunnels_network(docker, monkeypatch):
    from backend import runtime

    me = {"Id": "k1", "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.5"}}}}

    def request(method, path, body=None, **kw):
        if path == "/containers/kiboto/json":
            return 200, me
        if path == "/networks/kiboto-fed-0a0b0c0d/connect":
            me["NetworkSettings"]["Networks"]["kiboto-fed-0a0b0c0d"] = {"IPAddress": "172.30.0.3"}
            return 200, {}
        return FakeDocker.request(docker, method, path, body)

    from backend import docker_client

    monkeypatch.setattr(docker_client, "docker_request", request)
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setattr(runtime, "own_container_refs", lambda: ("kiboto",))
    from backend.services import iscsi_target

    asked = []
    monkeypatch.setattr(iscsi_target, "host_path", lambda me, path: asked.append(path) or "/srv/kb" + path)
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    serve = json.loads(_files()[fed_tunnel.SERVE_FILE][0])
    assert serve["TCP"]["8095"]["TCPForward"] == "172.30.0.3:8095"  # Kiboto's own address there
    # Docker mounts the folder where the machine has it, through Kiboto's own mounts
    mounts = docker.containers["kiboto-fed-0a0b0c0d"]["body"]["HostConfig"]["Mounts"]
    assert mounts[1]["Source"] == "/srv/kb" + fed_tunnel.files_folder("0a0b0c0d") and asked
    monkeypatch.setattr(iscsi_target, "host_path", lambda me, path: "")
    with pytest.raises(LinkError) as e:
        fed_tunnel.files_on_host("0a0b0c0d")
    assert e.value.key == "tunnel"
    fed_tunnel.remove("0a0b0c0d")
    assert ("POST", "/networks/kiboto-fed-0a0b0c0d/disconnect", {"Container": "k1", "Force": True}) in docker.calls


def test_tunnels_follow_the_switch_and_go_when_nothing_holds_them(docker, monkeypatch):
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert fed_tunnel.tidy(now=200.0) == 0  # made a moment ago: an invite may be taken right now
    monkeypatch.setattr(fed_tunnel, "wanted", lambda: {"0a0b0c0d"})
    assert fed_tunnel.follow_switch(False) == 1 and not docker.containers["kiboto-fed-0a0b0c0d"]["running"]
    pathlib.Path(fed_tunnel.files_folder("0a0b0c0d"), fed_tunnel.SERVE_FILE).write_text("{}")
    assert fed_tunnel.follow_switch(True) == 1 and docker.containers["kiboto-fed-0a0b0c0d"]["running"]
    # the serve file written again with this box's current address
    assert json.loads(_files()[fed_tunnel.SERVE_FILE][0])["TCP"]["8095"]["TCPForward"] == "172.30.0.1:8095"
    assert fed_tunnel.tidy(now=10_000.0) == 0  # held
    monkeypatch.setattr(fed_tunnel, "wanted", lambda: set())
    assert fed_tunnel.tidy(now=10_000.0) == 1 and docker.containers == {}


def test_a_tunnel_link_sends_through_its_proxy_and_can_be_restarted(docker, monkeypatch):
    fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    rec = {
        "origin": "friend",
        "fed_tunnel": "0a0b0c0d",
        "transport": "headscale",
        "name": "attic",
        "url": "http://100.64.0.1:8095",
    }
    got = []
    monkeypatch.setattr(peer_link, "_post", lambda url, body, proxy="": got.append(proxy) or {})
    fed_tunnel.sender(A, rec)("http://100.64.0.1:8095/fed/v1/call", {})
    assert got == ["http://172.30.0.2:1055"]
    assert fed_tunnel.sender(B, {"transport": "headscale", "fed_tag": "0a0b0c0d"}) is None  # the host calls direct
    monkeypatch.setattr(peer_link, "link", lambda peer: rec if peer == A else None)
    fed_tunnel.restart(A)
    assert ("POST", "/containers/kiboto-fed-0a0b0c0d/restart?t=5", None) in docker.calls
    with pytest.raises(LinkError):
        fed_tunnel.restart(B)
    docker.containers.clear()
    with pytest.raises(LinkError) as e:
        fed_tunnel.proxy("0a0b0c0d")
    assert e.value.key == "unreachable"


def test_the_tunnel_reaches_the_host_only_at_a_tailnet_address(docker, monkeypatch):
    inv = {
        "t": 1,
        "secret": b"s" * 16,
        "ip": "192.0.2.10",
        "port": 8095,
        "extra": fed_pairing.pack_headscale(SERVER, JOIN_KEY),
    }
    with pytest.raises(LinkError) as e:
        fed_tunnel.reach(inv)
    assert e.value.key == "bad_invite"
    started = []
    monkeypatch.setattr(fed_tunnel, "start", lambda short, url, key: started.append((short, url)))
    assert fed_tunnel.reach({**inv, "ip": "100.64.0.1"}) == "http://100.64.0.1:8095"
    assert started == [(fed_pairing.invite_id(b"s" * 16)[:8], f"https://{SERVER}")]


# --- the listener and the firewall -------------------------------------------------------------------
def test_the_listener_takes_requests_from_a_tunnel_here(monkeypatch):
    monkeypatch.setattr(fed_tunnel, "is_tunnel_address", lambda host: host == "172.30.0.2")
    monkeypatch.setattr(peer_link, "answer_call", lambda envelope, address: {"heard": address})
    for host, code in (("172.30.0.2", 200), ("172.30.0.3", 403)):
        client = TestClient(peer_listener.app(), client=(host, 50000), raise_server_exceptions=False)
        r = client.post("/fed/v1/call", json={"v": 1})
        assert r.status_code == code
    assert r.json()["error"] == "fed_not_tailnet"


def test_the_firewall_lets_tunnels_reach_the_listener_only_while_on(monkeypatch, tmp_path):
    monkeypatch.setattr(peer_link, "SETTINGS_FILE", str(tmp_path / "federation.json"))
    st = firewall.cleaned({"enabled": True, "outside": {}})
    assert "kbfed" not in firewall.ruleset(st, onlink=())
    peer_link.set_switch(True)
    rules = firewall.ruleset(st, onlink=())
    accept = rules.index('iifname "kbfed*" tcp dport { 8095 } accept')
    drop = rules.index('iifname "kbfed*" drop')
    assert accept < drop < rules.index("# the home network")


# --- the routes --------------------------------------------------------------------------------------
def test_the_routes(client, auth_headers, boxes, monkeypatch):
    h = auth_headers
    boxes.be(A)
    assert client.get("/api/federation/tunnels", headers=h).status_code == 409  # off
    boxes.on(A)
    assert client.get("/api/federation/tunnels", headers=h).json()["host"] == {"can": True, "why": ""}
    r = client.post("/api/federation/invites", json={"current_password": "admin", "how": "pigeon"}, headers=h)
    assert r.status_code == 422
    r = client.post("/api/federation/invites", json={"current_password": "admin", "how": "headscale"}, headers=h)
    assert r.status_code == 200 and r.json()["way"] == "headscale"
    boxes.hs.nodes_ = []
    r = client.post("/api/federation/invites", json={"current_password": "admin", "how": "headscale"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "fed_not_joined"
    assert client.post(f"/api/federation/friends/{B}/tunnel/restart", headers=h).status_code == 404


def test_kibotos_start_brings_the_tunnels_back_only_while_on(boxes, monkeypatch):
    seen = []
    monkeypatch.setattr(peer_listener, "start_if_enabled", lambda: None)
    monkeypatch.setattr(fed_tunnel, "follow_switch", seen.append)
    federation.start_at_boot()
    assert seen == []
    boxes.on(A)
    federation.start_at_boot()
    assert seen == [True]
    monkeypatch.setattr(fed_pairing, "HOSTS", {})
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite("sam", "headscale")
    assert e.value.key == "transport"


def test_docker_away_is_said_and_the_reload_only_logged(docker, monkeypatch):
    from backend import docker_client

    def away(*_a, **_kw):
        raise docker_client.DockerUnavailable(503, "no socket")

    monkeypatch.setattr(docker_client, "docker_request", away)
    with pytest.raises(LinkError) as e:
        fed_tunnel.start("0a0b0c0d", f"https://{SERVER}", JOIN_KEY, sleep=lambda s: None)
    assert e.value.key == "no_docker"
    assert fed_tunnel.tidy() == 0 and fed_tunnel.follow_switch(True) == 0  # never raise
    assert not fed_tunnel.is_tunnel_address("172.30.0.2")
    fed_headscale._reload()  # only logged


def test_a_folder_that_cannot_be_written_says_so_and_a_link_is_never_followed(docker, tmp_path):
    root = pathlib.Path(fed_tunnel.FILES_DIR)
    root.parent.mkdir(parents=True)
    root.write_text("not a folder")
    with pytest.raises(LinkError) as e:
        fed_tunnel._put("0a0b0c0d", {"x": b"y"})
    assert e.value.key == "tunnel"
    root.unlink()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root.mkdir()
    os.symlink(str(elsewhere), str(root / "0a0b0c0d"))  # the tunnel's folder swapped for a link
    with pytest.raises(LinkError):
        fed_tunnel._put("0a0b0c0d", {fed_tunnel.KEY_FILE: JOIN_KEY.encode()})
    assert list(elsewhere.iterdir()) == []
    (root / "0a0b0c0d").unlink()
    (root / "0a0b0c0d").mkdir()
    os.symlink(str(elsewhere / "key"), str(root / "0a0b0c0d" / fed_tunnel.KEY_FILE))  # a file swapped for a link
    fed_tunnel._put("0a0b0c0d", {fed_tunnel.KEY_FILE: JOIN_KEY.encode()})
    assert not (elsewhere / "key").exists() and _files()[fed_tunnel.KEY_FILE] == (JOIN_KEY.encode(), 0o640)
    fed_tunnel._drop_key("0a0b0c0d")
    fed_tunnel._drop_key("0a0b0c0d")  # gone already: never raises
    assert _files() == {}


def test_a_tunnel_an_earlier_version_made_is_made_again_with_its_folder(docker, monkeypatch):
    """Earlier versions kept the key and serve files in the tunnel's volume, written through Docker."""
    old = fed_tunnel.create_body("0a0b0c0d", f"https://{SERVER}")
    old["HostConfig"]["Mounts"] = old["HostConfig"]["Mounts"][:1]
    docker.containers["kiboto-fed-0a0b0c0d"] = {"body": old, "running": True}
    inner = docker.request

    def request(method, path, body=None, headers=None, **kw):
        if method == "GET" and path == "/containers/kiboto-fed-0a0b0c0d/json":
            made = docker.containers["kiboto-fed-0a0b0c0d"]["body"]
            mounts = [
                {"Type": m["Type"], "Destination": m["Target"], "Source": m["Source"]}
                for m in made["HostConfig"]["Mounts"]
            ]
            return 200, {"Config": {"Env": made["Env"]}, "Mounts": mounts}
        return inner(method, path, body, headers)

    from backend import docker_client

    monkeypatch.setattr(docker_client, "docker_request", request)
    monkeypatch.setattr(fed_tunnel, "wanted", lambda: {"0a0b0c0d"})
    docker.networks["kiboto-fed-0a0b0c0d"] = {"IPAM": {"Config": [{"Gateway": "172.30.0.1"}]}}
    assert fed_tunnel.follow_switch(True) == 1
    made = docker.containers["kiboto-fed-0a0b0c0d"]
    assert made["running"] and made["body"]["HostConfig"]["Mounts"][1]["Target"] == "/etc/kiboto-fed"
    assert ("DELETE", "/volumes/kiboto-fed-0a0b0c0d", None) not in docker.calls  # still signed in
    assert "https://home.example.org" in json.dumps(made["body"]["Env"])
    # made by this version: left as it is
    calls = len(docker.calls)
    assert fed_tunnel.follow_switch(True) == 0
    assert not [c for c in docker.calls[calls:] if c[0] in ("DELETE", "POST")]
    # one whose server can't be read from its settings is left too (the hourly tidy and Restart remain)
    assert fed_tunnel._login_of({"Config": {"Env": ["TS_EXTRA_ARGS=--accept-routes=false"]}}) == ""
    assert fed_tunnel._login_of({}) == ""
