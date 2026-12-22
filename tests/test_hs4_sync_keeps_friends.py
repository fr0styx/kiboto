"""A device sync on this NAS's own server keeps Friends' Kiboto access (ADR 0029 H4 beside ADR 0028 F3).

The device sync writes the household's access rules from people's roles every 15 minutes and after every
change to the people; Friends' Kiboto writes each friend's box into the same file (its tag in tagOwners
and its two grants, fed_headscale). The sync used to write the household's rules alone, so a friend's
box lost its tag and grants until the hourly tidy put them back, and lost them again at the next sync.
Proven here, with the real writers of both sides on one policy file and a fake server: a friend's box
present before a sync keeps its node, tag and grants exactly as F3 wrote them after it (and after the
next one); a friend removed by F3 stays removed through a sync; and the sync's own rules still change."""

import json
import os

import pytest

from backend.services import (
    fed_headscale,
    fed_policy,
    headscale_api,
    headscale_devices,
    headscale_policy,
    headscale_server,
    headscale_state,
)

NOW = 1_800_000_000.0
FRIEND = "0a0b0c0d"
OTHER = "abcdef01"
PORTS = {"web": ["tcp:443", "tcp:8082"], "apps": ["tcp:8096"], "files": ["tcp:445"]}
ADMIN = {"id": "s-1", "username": "admin", "display_name": "Admin", "role_id": "superadmin", "status": "active"}
ADULT = {"id": "a-1", "username": "sam", "display_name": "Sam", "role_id": "share_user", "status": "active"}


def _node(nid, user="", tags=(), ip="100.64.0.9"):
    return {
        "id": str(nid),
        "name": f"dev{nid}",
        "hostname": f"host{nid}",
        "user": user,
        "user_id": "",
        "tags": list(tags),
        "ips": [ip],
        "online": True,
        "last_seen": NOW - 60,
        "expiry": 0.0,
    }


class FakeServer:
    """Headscale's admin interface as both writers use it: users, nodes, the policy check; records calls."""

    def __init__(self):
        self.users_ = [{"id": "1", "name": "kb-s-1"}, {"id": "2", "name": "kb-a-1"}]
        self.nodes_ = [
            _node(1, tags=["tag:nas"], ip="100.64.0.1"),
            _node(2, "kb-a-1", ip="100.64.0.2"),
            _node(5, tags=[fed_policy.tag(FRIEND)], ip="100.64.0.9"),  # the friend's box, through its tunnel
        ]
        self.calls = []

    def users(self):
        return [dict(u) for u in self.users_]

    def nodes(self):
        return [dict(n) for n in self.nodes_]

    def delete_node(self, node_id):
        self.calls.append(("delete_node", node_id))
        self.nodes_ = [n for n in self.nodes_ if n["id"] != node_id]

    def expire_node(self, node_id):
        self.calls.append(("expire_node", node_id))

    def delete_user(self, user_id):
        self.calls.append(("delete_user", user_id))

    def check_policy(self, path):
        self.calls.append(("check_policy", os.path.basename(path)))
        return ""

    def touched(self, node_id):
        return [c for c in self.calls if c[0] in ("delete_node", "expire_node") and c[1] == node_id]


@pytest.fixture
def server(tmp_path, monkeypatch):
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    headscale_state.update(enabled=True, hostname="home.example.org")
    os.makedirs(home / "etc", exist_ok=True)
    api = FakeServer()
    monkeypatch.setattr(headscale_api, "adapter", lambda minor, socket_path="": api)
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})
    monkeypatch.setattr(headscale_server, "reload", lambda: True)
    monkeypatch.setattr(fed_headscale, "_reload", lambda: None)
    monkeypatch.setattr(fed_headscale, "_fresh", {})
    monkeypatch.setattr(headscale_policy, "ports", lambda: PORTS)
    monkeypatch.setattr(headscale_devices, "_audit", lambda *a, **k: None)
    from backend import users_db

    people = [dict(ADMIN), dict(ADULT)]
    monkeypatch.setattr(users_db, "list_users", lambda db_path=None: [dict(p) for p in people])
    api.people = people
    api.live = home / "etc" / headscale_policy.LIVE
    return api


def _doc(server):
    return fed_policy.read(server.live.read_text())


def _friends_part(doc):
    """What F3 wrote for friends' boxes: their tags' owners and their grants."""
    owners = {k: v for k, v in (doc.get("tagOwners") or {}).items() if fed_policy.short_of(k)}
    return owners, [g for g in doc.get("grants") or [] if fed_policy.ours(g)]


def test_a_friend_present_before_a_sync_is_still_there_after_it(server):
    assert headscale_devices.sync(NOW, server)["rules"] == "ok"  # the household's rules first
    assert fed_headscale.set_friends({FRIEND}, server) is True  # then F3 adds the friend's box
    written = _friends_part(_doc(server))
    assert written == (
        {fed_policy.tag(FRIEND): []},
        fed_policy.grants_for(FRIEND),
    )
    for _ in range(2):  # the 15-minute sync, twice
        assert headscale_devices.sync(NOW, server)["rules"] == "ok"
        doc = _doc(server)
        assert _friends_part(doc) == written  # exactly as F3 set them
        assert fed_policy.friends_in(doc) == {FRIEND}
        assert doc["tagOwners"]["tag:nas"] == ["group:admins"]  # the household's own owner of tag:nas
        assert doc["groups"]["group:adults"] == ["kb-a-1@"]  # and its own rules, from people's roles
    assert server.touched("5") == []  # the friend's node is neither deleted nor signed out
    assert any(n["id"] == "5" for n in server.nodes())
    # F3 finds what it wrote: nothing to write again (the two writers do not take turns)
    assert fed_headscale.set_friends({FRIEND}, server) is False


def test_the_syncs_own_changes_still_land_beside_the_friend(server):
    fed_headscale.set_friends({FRIEND}, server)
    headscale_devices.sync(NOW, server)
    server.users_.append({"id": "3", "name": "kb-k-1"})
    server.people.append({"id": "k-1", "username": "den", "role_id": "kid", "status": "active"})
    headscale_devices.sync(NOW, server)
    doc = _doc(server)
    assert doc["groups"]["group:kids"] == ["kb-k-1@"]
    assert fed_policy.friends_in(doc) == {FRIEND}
    assert server.live.read_text().startswith(headscale_policy.HEAD)


def test_a_removed_friend_stays_removed_through_a_sync(server, monkeypatch):
    fed_headscale.set_friends({FRIEND, OTHER}, server)
    headscale_devices.sync(NOW, server)
    assert fed_policy.friends_in(_doc(server)) == {FRIEND, OTHER}
    # FRIEND is unpaired: F3's tidy takes its tag, grants and node away
    monkeypatch.setattr(fed_headscale, "wanted", lambda: {OTHER})
    assert fed_headscale.tidy(server) == 1 and server.touched("5") == [("delete_node", "5")]
    for _ in range(2):
        headscale_devices.sync(NOW, server)
        doc = _doc(server)
        assert fed_policy.friends_in(doc) == {OTHER}
        assert fed_policy.tag(FRIEND) not in json.dumps(doc)
    assert not any(n["id"] == "5" for n in server.nodes())


def test_the_rules_with_no_friend_and_unreadable_live_rules_are_the_households_alone(server):
    headscale_devices.sync(NOW, server)
    assert _friends_part(_doc(server)) == ({}, [])
    doc = headscale_policy.build({"admins": ["kb-s-1"]}, PORTS)
    assert headscale_policy.with_friends_kept(doc, "") == doc
    assert headscale_policy.with_friends_kept(doc, "changed by hand {") == doc


def test_new_rules_that_would_let_a_friend_in_wider_keep_no_friend(server, caplog):
    live = fed_policy.render(fed_policy.with_friends({"grants": []}, [FRIEND]))
    wide = {"grants": [{"src": ["*"], "dst": ["tag:nas"], "ip": ["*"]}]}
    assert headscale_policy.with_friends_kept(wide, live) == wide
    assert "friends' boxes left out" in caplog.text
    kept = headscale_policy.with_friends_kept({"grants": []}, live)
    assert fed_policy.friends_in(kept) == {FRIEND} and kept["tagOwners"] == {fed_policy.tag(FRIEND): []}
