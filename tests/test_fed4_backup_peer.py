"""Friends' Kiboto F4 (ADR 0028): a friend's backup space answers only the friend's box it was given to.

The listener's way to the backup servers (fed_backup_proxy) takes a request for an account only from
where that friend's box sends: its tailnet address as linked, or across two Headscale servers this box's
tunnel to it; once unpaired (kept 30 days, read only), the tailnet address its space kept, for a friend
on the same tailnet only. Anything else is answered as if there were no such account (nothing about it
shows: paused, locked, ended) and recorded in the security log once per account and address, with the
box's name and the address, never the request's credentials or the account's password.

Two boxes as in test_fed4_friend_backup: A gives space, B backs up there."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from backend import users_db
from backend.services import fed_backup, fed_backup_guest, fed_backup_proxy, fed_pairing, fed_tunnel, peer_link
from backend.services.peer_link import LinkError
from tests.test_fed4_friend_backup import ADDR, USER, A, B, Boxes, _give

OTHER = "100.64.0.77"  # another device on the same tailnet
TUNNEL = "abcd1234"
CREDS = "Basic a2JmZWVlZWVlZWU6aHVudGVyMg=="


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    for mod in (fed_backup, fed_backup_guest):  # the work runs at once, in the test
        monkeypatch.setattr(mod, "_spawn", lambda target, name, *args: target(*args))
    b = Boxes(tmp_path, monkeypatch)
    b.pair()
    return b


@pytest.fixture
def ask(boxes, monkeypatch):
    """ask(address, method, path) -> the listener's answer to a request from that address; `.seen` the
    requests that reached the account's server, `.logged` the security log lines."""
    from starlette.testclient import TestClient

    from backend.services import peer_listener

    seen, logged = [], []

    async def body(data):
        yield data

    def upstream(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, content=body(b"cfg"))

    monkeypatch.setattr(fed_backup_proxy, "_client", {"c": httpx.AsyncClient(transport=httpx.MockTransport(upstream))})
    monkeypatch.setattr(fed_backup_proxy, "_logged", {})
    monkeypatch.setattr(fed_backup_proxy, "_tunnels", {"at": -1e9, "by": {}})
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: True)
    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **k: logged.append((a, k)))
    _give(boxes)

    def go(address, method="GET", path="config"):
        client = TestClient(peer_listener.app(), client=(address, 50000))
        return client.request(method, f"/fed/v1/backup/{USER}/{path}", headers={"Authorization": CREDS})

    go.seen, go.logged = seen, logged
    return go


def test_only_the_box_the_space_was_given_to_reaches_it(ask, boxes, caplog):
    caplog.set_level(logging.DEBUG)
    assert ask(ADDR[B]).status_code == 200 and len(ask.seen) == 1
    assert ask(f"::ffff:{ADDR[B]}").status_code == 200  # the dual-stack socket's spelling of B's address
    for address in (OTHER, ADDR[A], "fd7a:115c:a1e0::77"):
        r = ask(address, "PUT", "data/ab")
        assert r.status_code == 404 and r.json()["error"] == "fed_backup_no_account"  # as for no account
    assert len(ask.seen) == 2  # nothing reached the server
    lines = [(a, k) for a, k in ask.logged if a[0] == "federation.backup_refused"]
    assert [(a[1], k["actor_ip"], k["details"]["box"]) for a, k in lines] == [
        ("failure", OTHER, "cellar"),
        ("failure", ADDR[A], "cellar"),
        ("failure", "fd7a:115c:a1e0::77", "cellar"),
    ]
    ask(OTHER)  # the same address again: no second line
    assert len([a for a, _k in ask.logged if a[0] == "federation.backup_refused"]) == 3
    # never the request's credentials or the account's password
    told = json.dumps([[list(a), k] for a, k in ask.logged]) + caplog.text
    assert CREDS not in told and "a2JmZWVl" not in told and boxes.password() not in told


def test_another_address_learns_nothing_about_the_account(ask, boxes):
    fed_backup.pause(B, True)
    assert ask(ADDR[B]).status_code == 503  # B is told it is paused
    r = ask(OTHER)
    assert r.status_code == 404 and r.json()["error"] == "fed_backup_no_account"
    assert ask("testclient").status_code == 404  # not an address at all
    assert any(k["actor_ip"] == "testclient" for a, k in ask.logged if a[0] == "federation.backup_refused")


def test_after_unpairing_only_its_kept_address_may_fetch_it(ask, boxes):
    assert fed_backup.given(B)["reached_from"] == [ADDR[B]]
    fed_pairing.unpair(B, "sam")
    assert ask(ADDR[B]).status_code == 200  # the friend may still fetch it (decision 8)
    assert ask(ADDR[B], "PUT", "data/ab").status_code == 403  # read only
    assert ask(OTHER).status_code == 404
    fed_backup.on_unpair(B)  # nothing changes on a second look


def test_blocking_still_locks_it_for_the_friends_box_too(ask, boxes):
    fed_pairing.block(B, "sam")
    assert ask(ADDR[B]).status_code == 403
    assert ask(OTHER).status_code == 404


def test_a_friend_on_this_boxs_own_server_is_known_by_its_node(ask, boxes):
    """The host's side across two Headscale servers: the friend's tagged node on this box's server is
    the address it paired from. After unpairing its node goes and its address may become another's:
    nothing is kept for it."""
    peer_link.update(B, transport="headscale", fed_tag="0a0b0c0d")
    fed_backup.give(B, 10, "tank")  # what the space keeps follows the link
    assert fed_backup.given(B)["reached_from"] == []
    assert ask(ADDR[B]).status_code == 200 and ask(OTHER).status_code == 404
    fed_pairing.unpair(B, "sam")
    assert ask(ADDR[B]).status_code == 404


def test_a_friend_reached_through_a_tunnel_here_is_known_by_the_tunnel(ask, boxes, monkeypatch):
    """The guest's side: the friend's box is on another network and what it sends arrives from this
    box's tunnel to it; its own address there means nothing on this box's tailnet."""
    made = {"ip": "172.31.0.2"}
    looks = []

    def tunnels():
        looks.append(1)
        if made["ip"] == "":
            raise LinkError("docker", "Docker does not answer.")
        return [
            {"short": TUNNEL, "running": True, "ip": made["ip"], "made": 0.0},
            {"short": "ffffffff", "running": True, "ip": "172.31.9.2", "made": 0.0},
        ]

    monkeypatch.setattr(fed_tunnel, "tunnels", tunnels)
    peer_link.update(B, transport="headscale", fed_tunnel=TUNNEL)
    assert ask("172.31.0.2").status_code == 200
    assert ask("172.31.0.2").status_code == 200 and len(looks) == 1  # kept for a while
    assert ask(ADDR[B]).status_code == 404  # its address on the other network
    assert ask("172.31.9.2").status_code == 404  # another friend's tunnel
    made["ip"] = "172.31.0.3"  # the tunnel was made anew
    fed_backup_proxy._tunnels["at"] -= 3
    assert ask("172.31.0.3").status_code == 200
    made["ip"] = ""
    fed_backup_proxy._tunnels["at"] -= 60
    assert ask("172.31.0.3").status_code == 404  # Docker away: no tunnel is known
    fed_backup.hourly()
    assert fed_backup.given(B)["reached_from"] == []  # nothing kept for after unpairing


def test_the_hourly_look_and_a_restore_keep_where_the_friend_sends_from(boxes):
    _give(boxes)

    def drop(data):
        data[B].pop("reached_from", None)

    fed_backup._change(drop)  # a space given before this was kept
    fed_backup.hourly()
    assert fed_backup.given(B)["reached_from"] == [ADDR[B]]
    fed_backup.hourly()  # written only when it changes
    assert fed_backup.given(B)["reached_from"] == [ADDR[B]]
    new = "cccccccccccccccc"
    moved = fed_backup.move(B, new, "cellar", "kb-NEW")  # a restore from the friend backup code
    assert moved["reached_from"] == []  # never the lost box's address


def test_addresses_in_one_spelling():
    assert fed_backup.plain_address("::ffff:100.64.0.2") == "100.64.0.2"
    assert fed_backup.plain_address("fd7a:115c:a1e0::0002") == "fd7a:115c:a1e0::2"
    assert fed_backup.plain_address("fe80::1%eth0") == "fe80::1"
    assert fed_backup.plain_address("testclient") == "" and fed_backup.plain_address(None) == ""
    assert fed_backup.paired_from({"url": "http://[fd7a:115c:a1e0::9]:8095"}) == "fd7a:115c:a1e0::9"
    assert fed_backup.paired_from(None) == "" and fed_backup.reached_from({"url": ""}) == []
    assert fed_backup_proxy.from_friend("kbf00000000", OTHER)  # no such account: route says so
