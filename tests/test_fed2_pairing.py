"""Friends' Kiboto F2 (ADR 0028): pairing two households' boxes by invite and check numbers, trust,
unpairing, blocking, renewing the link and a new box key.

Two boxes live in one test: each request to the other box runs that box's code on its own files."""

import base64
import json
import logging
import pathlib

import pytest
from starlette.testclient import TestClient

from backend.services import fed_pairing, firewall, peer_link, peer_listener
from backend.services.peer_link import LinkError

A, B, C = "1111111111111111", "eeeeeeeeeeeeeeee", "5555555555555555"
ADDR = {A: "100.64.0.1", B: "100.64.0.2", C: "100.64.0.3"}
NAMES = {A: "attic", B: "cellar", C: "garage"}


class Boxes:
    """Three boxes; `be` switches whose files the code reads; requests go to the box at the address."""

    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B, C)}
        self.me = A
        self.away: set[str] = set()
        self.events: list[tuple[str, str, str, str]] = []  # (box, event, detail, actor)
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.events.append((self.me, e, d, a)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[self.me])
        peer_link._next.clear()
        peer_link._reserved.clear()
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

    def on(self, *boxes):
        here = self.me
        for b in boxes:
            self.be(b)
            peer_link.set_switch(True)
        self.be(here)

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

    def invite(self, host=A):
        here = self.me
        self.be(host)
        try:
            return fed_pairing.make_invite("sam")["invite"]
        finally:
            self.be(here)

    def pair(self, host=A, guest=B, confirm=True):
        self.on(host, guest)
        text = self.invite(host)
        self.be(guest)
        shown = fed_pairing.join(text, "den")
        if confirm:
            self.be(host)
            fed_pairing.confirm(guest, True, "sam")
            self.be(guest)
            fed_pairing.confirm(host, True, "den")
        self.be(host)
        return shown

    def kinds(self, who):
        return [e for b, e, _d, _a in self.events if b == who]


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    return Boxes(tmp_path, monkeypatch)


def _waiting(peer):
    return {w["id"]: w for w in fed_pairing.status()["waiting"]}.get(peer)


# --- the invite --------------------------------------------------------------------------------------
@pytest.mark.parametrize("ip", ["100.64.0.1", "fd7a:115c:a1e0::5"])
def test_an_invite_reads_back_as_it_was_made(ip):
    inv = {"t": 0, "expires": 1_900_000_000, "secret": b"s" * 16, "fp": b"f" * 13, "ip": ip, "port": 8095}
    text = fed_pairing.encode({**inv, "extra": b"later"})
    assert text.startswith("kbinv1:") and len(text) < 120
    back = fed_pairing.decode(text)
    assert back == {**inv, "extra": b"later"}
    # pasted with a line break, dashes or in small letters: the same invite
    loose = text[:20].lower() + "\n " + "-".join(text[20:])
    assert fed_pairing.decode(loose) == back


def test_a_same_tailnet_invite_is_short():
    inv = {"t": 0, "expires": 1_900_000_000, "secret": b"s" * 16, "fp": b"f" * 13, "ip": "100.64.0.1", "port": 8095}
    text = fed_pairing.encode(inv)
    assert len(text) <= 80 and fed_pairing.decode(text)["extra"] == b""


@pytest.mark.parametrize("text", ["", "hello", "kbinv1:", "kbinv1:AAAA", "kbinv2:ABCDEFGH"])
def test_text_that_is_no_invite_is_refused(text):
    with pytest.raises(LinkError) as e:
        fed_pairing.decode(text)
    assert e.value.key == "bad_invite"


def test_a_mistyped_invite_is_refused():
    inv = {"t": 0, "expires": 1_900_000_000, "secret": b"s" * 16, "fp": b"f" * 13, "ip": "100.64.0.1", "port": 8095}
    text = fed_pairing.encode(inv)
    wrong = text[:30] + ("A" if text[30] != "A" else "B") + text[31:]
    with pytest.raises(LinkError) as e:
        fed_pairing.decode(wrong)
    assert e.value.key == "bad_invite"
    with pytest.raises(LinkError):
        fed_pairing.decode(text[:-6])  # cut short


def test_an_invite_needs_the_switch_the_tailnet_and_room(boxes, monkeypatch):
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite()
    assert e.value.key == "off"
    boxes.on(A)
    monkeypatch.setattr(fed_pairing, "my_address", lambda: "")
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite()
    assert e.value.key == "no_tailnet"
    monkeypatch.setattr(fed_pairing, "my_address", lambda: ADDR[A])
    for _ in range(fed_pairing.MAX_INVITES):
        fed_pairing.make_invite()
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite()
    assert e.value.key == "too_many"
    monkeypatch.setattr(fed_pairing, "MAX_FRIENDS", 0)
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite()
    assert e.value.key == "too_many"


def test_an_invite_is_kept_sealed_and_can_be_withdrawn(boxes):
    boxes.on(A)
    made = fed_pairing.make_invite("sam")
    secret = fed_pairing.decode(made["invite"])["secret"]
    kept = pathlib.Path(fed_pairing.PAIRING_FILE).read_text()
    assert base64.b64encode(secret).decode() not in kept and made["invite"] not in kept
    assert [i["id"] for i in fed_pairing.status()["invites"]] == [made["id"]]
    assert "federation.invited" in boxes.kinds(A)
    assert fed_pairing.withdraw(made["id"], "sam") is True and fed_pairing.status()["invites"] == []
    assert fed_pairing.withdraw(made["id"]) is False


# --- pairing -----------------------------------------------------------------------------------------
def test_two_boxes_pair_and_both_see_the_same_check_numbers(boxes):
    boxes.pair(confirm=False)
    boxes.be(A)
    host = _waiting(B)
    boxes.be(B)
    guest = _waiting(A)
    assert host["numbers"] == guest["numbers"]
    assert len(host["numbers"].split(" ")) == 4 and all(len(g) == 3 for g in host["numbers"].split(" "))
    assert host["role"] == "host" and guest["role"] == "guest"
    boxes.be(A)
    assert host["fingerprint"] == peer_link.fingerprint(open_pub(boxes, B)) and host["name"] == "cellar"
    # nothing is linked before the owners compared the numbers
    assert not peer_link.linked(B)
    assert fed_pairing.confirm(B, True, "sam") == {"paired": True, "both": False}
    assert peer_link.linked(B) and peer_link.link(B)["both"] is False
    boxes.be(B)
    assert not peer_link.linked(A)
    assert fed_pairing.confirm(A, True, "den") == {"paired": True, "both": True}
    boxes.be(A)
    assert peer_link.link(B)["both"] is True  # told by the other box
    assert peer_link.call(B, "hello")["name"] == "cellar"
    boxes.be(B)
    assert peer_link.call(A, "hello")["name"] == "attic"
    friend = fed_pairing.status()["friends"][0]
    assert friend["id"] == A and friend["grants"] == [] and friend["origin"] == "friend"
    assert friend["transport"] == "tailnet" and friend["both"] is True
    assert {"federation.invited", "federation.invite_used", "federation.paired"} <= set(boxes.kinds(A))
    assert {"federation.invite_taken", "federation.paired"} <= set(boxes.kinds(B))


def open_pub(boxes, who):
    here = boxes.me
    boxes.be(who)
    try:
        return peer_link.box_public()
    finally:
        boxes.be(here)


def test_the_host_calls_the_guest_at_the_address_it_came_from(boxes):
    boxes.pair()
    assert peer_link.link(B)["url"] == "http://100.64.0.2:8095"
    boxes.be(B)
    assert peer_link.link(A)["url"] == "http://100.64.0.1:8095"
    assert fed_pairing._url("::ffff:100.64.0.2", 8095) == "http://100.64.0.2:8095"
    assert fed_pairing._url("fd7a:115c:a1e0::2", 8095) == "http://[fd7a:115c:a1e0::2]:8095"


def test_an_invite_works_once(boxes):
    boxes.on(A, B, C)
    text = boxes.invite(A)
    boxes.be(B)
    fed_pairing.join(text)
    boxes.be(C)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "no_invite" and "Ask for a new one" in str(e.value)
    boxes.be(A)
    assert fed_pairing.status()["invites"] == [] and [w["id"] for w in fed_pairing.status()["waiting"]] == [B]


def test_five_wrong_tries_spend_an_invite(boxes):
    boxes.on(A, B)
    text = boxes.invite(A)
    iid = fed_pairing.invite_id(fed_pairing.decode(text)["secret"])
    boxes.be(B)
    me = {"box_id": B, "box_pub": peer_link.box_public(), "x_pub": peer_link.box_public()}
    offer = fed_pairing._offer_text(iid, B, me["x_pub"], me["box_pub"])
    wrong = {"v": 1, "i": iid, **me, "name": "x", "sig": peer_link.sign(offer), "proof": "0" * 64}
    boxes.be(A)
    for _ in range(fed_pairing.INVITE_TRIES):
        with pytest.raises(LinkError) as e:
            fed_pairing.answer_pair(wrong, ADDR[B])
        assert e.value.key in ("bad_invite", "no_invite")
    assert fed_pairing.status()["invites"] == []
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "no_invite"


def test_a_right_proof_with_another_box_key_is_refused(boxes):
    """The guest must hold the box key it sends: its signature over the offer is checked too."""
    boxes.on(A, B, C)
    text = boxes.invite(A)
    inv = fed_pairing.decode(text)
    iid = fed_pairing.invite_id(inv["secret"])
    other = open_pub(boxes, C)
    boxes.be(B)
    offer = fed_pairing._offer_text(iid, B, other, other)
    said = {"v": 1, "i": iid, "box_id": B, "box_pub": other, "x_pub": other, "name": "x"}
    said |= {
        "sig": peer_link.sign(offer),
        "proof": fed_pairing._mac(fed_pairing._invite_key(inv["secret"]), "guest", offer),
    }
    boxes.be(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.answer_pair(said, ADDR[B])
    assert e.value.key == "bad_invite"


def test_an_expired_invite_is_refused_on_both_sides(boxes, monkeypatch):
    boxes.on(A, B)
    text = boxes.invite(A)
    later = 4_000_000_000.0  # long after any invite or pairing made now
    monkeypatch.setattr(fed_pairing, "_now", lambda: later)
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "expired"
    boxes.be(A)
    assert fed_pairing.status()["invites"] == []


def test_a_box_cannot_take_its_own_invite(boxes):
    boxes.on(A)
    text = boxes.invite(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "self"


def test_the_guest_checks_the_host_key_against_the_invite(boxes):
    boxes.on(A, B)
    inv = fed_pairing.decode(boxes.invite(A))
    forged = fed_pairing.encode({**inv, "fp": b"\x00" * 13})
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(forged)
    assert e.value.key == "bad_pair"
    assert _waiting(A) is None


def test_the_guest_checks_the_host_proof(boxes, monkeypatch):
    boxes.on(A, B)
    text = boxes.invite(A)
    real = boxes.send

    def changed(url, body):
        said = real(url, body)
        return {**said, "proof": "0" * 64}

    monkeypatch.setattr(peer_link, "_post", changed)
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "bad_pair"


def test_a_same_tailnet_invite_must_name_a_tailnet_address(boxes):
    boxes.on(A, B)
    inv = fed_pairing.decode(boxes.invite(A))
    boxes.be(B)
    for ip in ("192.0.2.7", "127.0.0.1", "10.0.0.1"):
        with pytest.raises(LinkError) as e:
            fed_pairing.join(fed_pairing.encode({**inv, "ip": ip}))
        assert e.value.key == "bad_invite", ip


def test_an_invite_of_an_unknown_transport_needs_a_newer_kiboto(boxes):
    boxes.on(A, B)
    inv = fed_pairing.decode(boxes.invite(A))
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(fed_pairing.encode({**inv, "t": 9}))
    assert e.value.key == "transport"


def test_the_friend_box_refusal_is_said_here(boxes):
    boxes.on(A, B)
    text = boxes.invite(A)
    boxes.be(A)
    peer_link.set_switch(False)
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "off" and "off on the friend's box" in str(e.value)
    boxes.away.add(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "unreachable"


def test_numbers_that_do_not_match_drop_the_pairing(boxes):
    boxes.pair(confirm=False)
    assert fed_pairing.confirm(B, False, "sam") == {"paired": False}
    assert not peer_link.linked(B) and _waiting(B) is None
    assert "federation.pair_refused" in boxes.kinds(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.confirm(B, True)
    assert e.value.key == "not_found"


def test_a_pairing_not_confirmed_in_time_is_dropped(boxes, monkeypatch):
    boxes.pair(confirm=False)
    later = 4_000_000_000.0  # long after any invite or pairing made now
    monkeypatch.setattr(fed_pairing, "_now", lambda: later)
    assert _waiting(B) is None
    with pytest.raises(LinkError) as e:
        fed_pairing.confirm(B, True)
    assert e.value.key == "not_found"


def test_boxes_already_paired_do_not_pair_again(boxes):
    boxes.pair()
    text = boxes.invite(A)
    boxes.be(B)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)
    assert e.value.key == "already"


# --- trust -------------------------------------------------------------------------------------------
def test_trust_starts_at_known_and_is_set_by_the_giving_box(boxes):
    boxes.pair()
    assert fed_pairing.raises(B, ["backups"]) is True
    assert fed_pairing.set_trust(B, ["sharing", "backups"], "sam") == ["backups", "sharing"]
    assert peer_link.link(B)["grants"] == ["backups", "sharing"]
    assert fed_pairing.raises(B, ["backups"]) is False  # less
    assert fed_pairing.set_trust(B, ["backups"], "sam") == ["backups"]
    assert "federation.trust_changed" in boxes.kinds(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.set_trust(B, ["root"])
    assert e.value.key == "bad_trust"
    boxes.be(B)
    assert peer_link.link(A)["grants"] == []  # the other direction is the other box's to set


def test_friend_actions_need_a_friend(boxes):
    boxes.on(A)
    for fn in (fed_pairing.raises, fed_pairing.set_trust):
        with pytest.raises(LinkError) as e:
            fn(B, [])
        assert e.value.key == "not_found"
    for fn in (fed_pairing.unpair, fed_pairing.block, fed_pairing.renew):
        with pytest.raises(LinkError) as e:
            fn(B)
        assert e.value.key == "not_found"


@pytest.mark.parametrize("op", ["fed.paired", "fed.unpair", "fed.renew"])
def test_friend_ops_refuse_a_box_paired_with_a_code(op):
    with pytest.raises(LinkError) as e:
        peer_link.OPS[op][0](B, {}, {"origin": "fleet"})
    assert e.value.key == "not_friend"


# --- unpairing and blocking --------------------------------------------------------------------------
def test_unpairing_tells_the_other_box_and_runs_the_hooks(boxes, monkeypatch):
    gone = []
    monkeypatch.setattr(fed_pairing, "ON_UNPAIR", [lambda peer: gone.append((boxes.me, peer))])
    boxes.pair()
    assert fed_pairing.unpair(B, "sam") is True
    assert not peer_link.linked(B)
    boxes.be(B)
    assert not peer_link.linked(A)
    assert gone == [(B, A), (A, B)]
    assert "federation.unpaired" in boxes.kinds(A) and "federation.unpaired" in boxes.kinds(B)


def test_unpairing_a_box_that_is_away(boxes, monkeypatch):
    def broken(peer):
        raise OSError("gone already")

    monkeypatch.setattr(fed_pairing, "ON_UNPAIR", [broken])
    boxes.pair()
    boxes.away.add(B)
    assert fed_pairing.unpair(B) is False
    assert not peer_link.linked(B)


def test_a_blocked_box_is_not_told_and_never_pairs_again(boxes):
    boxes.pair()
    fp = fed_pairing.block(B, "sam")
    assert not peer_link.linked(B)
    assert fed_pairing.status()["blocked"][0]["fingerprint"] == fp and fp == peer_link.fingerprint(open_pub(boxes, B))
    assert "federation.blocked" in boxes.kinds(A)
    boxes.be(B)
    assert peer_link.linked(A)  # not told
    fed_pairing.unpair(A)
    text = boxes.invite(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)  # A refuses it as host
    assert e.value.key == "blocked"
    text = boxes.invite(B)
    boxes.be(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.join(text)  # and as guest
    assert e.value.key == "blocked"
    with pytest.raises(LinkError) as e:
        peer_link.keep_link(B, open_pub(boxes, B), b"k" * 32, name="x", url="", path="", grants=[], origin="fleet")
    assert e.value.key == "blocked"


# --- renewing the link and a new box key --------------------------------------------------------------
def test_renewing_the_link_keeps_trust_and_talks_on(boxes):
    boxes.pair()
    fed_pairing.set_trust(B, ["backups"])
    before = peer_link.link(B)["link_key"]
    fed_pairing.renew(B, "sam")
    rec = peer_link.link(B)
    assert rec["link_key"] != before and rec["grants"] == ["backups"] and rec["both"] is True
    assert peer_link.call(B, "hello")["name"] == "cellar"
    boxes.be(B)
    assert peer_link.call(A, "hello")["name"] == "attic"
    assert peer_link.link(A)["grants"] == [] and peer_link.link(A)["origin"] == "friend"
    assert "federation.renewed" in boxes.kinds(A)


def test_a_renew_offer_must_carry_the_pinned_key(boxes):
    boxes.pair()
    boxes.be(B)
    rec = peer_link.link(A)
    with pytest.raises(LinkError) as e:
        peer_link.OPS["fed.renew"][0](A, {"box_pub": "x"}, rec)
    assert e.value.key == "bad_link"


def test_a_new_box_key_is_told_to_each_friend(boxes):
    boxes.pair()
    old_fp = peer_link.fingerprint()
    new_fp = peer_link.new_box_key("sam")
    assert new_fp != old_fp and peer_link.fingerprint() == new_fp
    assert peer_link.link(B)["key_told"] is False
    assert peer_link.tell_new_key_due() == 1 and "key_told" not in peer_link.link(B)
    boxes.be(B)
    assert peer_link.fingerprint(peer_link.link(A)["box_pub"]) == new_fp
    assert "federation.key_changed" in boxes.kinds(B)
    boxes.be(A)
    assert "federation.box_key_new" in boxes.kinds(A)
    assert peer_link.rekey(B) == 1  # signed with the new key, checked with the new pin
    assert peer_link.call(B, "hello")["name"] == "cellar"


def test_a_box_away_is_told_later_and_day_keys_go_on_meanwhile(boxes):
    boxes.pair()
    boxes.be(B)  # the higher id makes a new key while A is away
    boxes.away.add(A)
    peer_link.new_box_key()
    assert peer_link.tell_new_key_due() == 0
    with pytest.raises(LinkError) as e:
        peer_link.new_box_key()  # A was not told of the last one
    assert e.value.key == "key_waiting"
    boxes.away.clear()
    boxes.be(A)
    assert peer_link.rekey(B) == 1  # B answers with the key A knows
    boxes.be(B)
    assert peer_link.hourly() == 0 and "key_told" not in peer_link.link(A)
    boxes.be(A)
    assert peer_link.rekey(B) == 2


def test_a_new_key_must_be_signed_by_the_old_one(boxes):
    boxes.pair()
    boxes.be(B)
    rec = peer_link.link(A)
    other = open_pub(boxes, B)
    bad = {"pub": other, "sig_old": peer_link.sign("x"), "sig_new": peer_link.sign("x")}
    with pytest.raises(LinkError) as e:
        peer_link.OPS["box_key"][0](A, bad, rec)
    assert e.value.key == "bad_key"
    assert peer_link.OPS["box_key"][0](A, {"pub": rec["box_pub"]}, rec) == {"ok": True}


def test_reseal_keeps_the_old_box_key_usable(boxes, monkeypatch):
    boxes.pair()
    peer_link.new_box_key()
    from backend import secret_box

    calls = []
    real = secret_box.seal
    monkeypatch.setattr(secret_box, "seal", lambda v: calls.append(1) or real(v))
    assert peer_link.reseal() >= 3
    assert peer_link.tell_new_key_due() == 1


# --- the listener and the routes ---------------------------------------------------------------------
@pytest.fixture
def listener(monkeypatch):
    monkeypatch.setattr(peer_listener, "_mesh", {})
    monkeypatch.setattr(firewall, "came_by_mesh", lambda ip: ip.startswith("100."))

    def client(host=ADDR[B]):
        return TestClient(peer_listener.app(), client=(host, 50000), raise_server_exceptions=False)

    return client


def test_the_listener_takes_pairing_requests_from_the_tailnet_only(listener, boxes, monkeypatch):
    boxes.on(A, B)
    text = boxes.invite(A)
    assert listener("192.0.2.7").post(fed_pairing.PAIR_PATH, json={}).status_code == 403
    big = b"{" + b" " * (peer_listener.MAX_PAIR_BODY + 1) + b"}"
    assert listener().post(fed_pairing.PAIR_PATH, content=big).status_code == 413
    assert listener().get(fed_pairing.PAIR_PATH).status_code in (404, 405)
    c = listener()

    def through(url, body):
        boxes.be(A)
        try:
            r = c.post(fed_pairing.PAIR_PATH, json=body)
        finally:
            boxes.be(B)
        assert r.status_code == 200, r.text
        return r.json()

    boxes.be(B)
    shown = fed_pairing.join(text, post=through)
    assert shown["name"] == "attic"


def test_failed_pairing_requests_from_one_address_are_refused_for_a_while(listener, boxes, monkeypatch):
    monkeypatch.setattr(fed_pairing, "BAD_TRIES", (3, 600.0))
    boxes.on(A)
    boxes.be(A)
    c = listener()
    codes = [c.post(fed_pairing.PAIR_PATH, json={"v": 1}).status_code for _ in range(4)]
    assert codes[:3] == [403, 403, 403] and codes[3] == 429


def test_the_routes(client, auth_headers, boxes, monkeypatch):
    monkeypatch.setattr(peer_listener, "start", lambda port=8095: True)
    monkeypatch.setattr(firewall, "keep_current", lambda: False)
    h = auth_headers
    r = client.post("/api/federation/invites", json={"current_password": "admin"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "fed_off"
    boxes.on(A, B)
    r = client.post("/api/federation/invites", json={"current_password": "nope"}, headers=h)
    assert r.status_code == 403 and r.json()["error"] == "invalid_credentials"
    r = client.post("/api/federation/invites", json={"current_password": "admin"}, headers=h)
    assert r.status_code == 200, r.text
    made = r.json()
    assert made["invite"].startswith("kbinv1:")
    st = client.get("/api/federation", headers=h).json()
    assert [i["id"] for i in st["invites"]] == [made["id"]] and made["invite"] not in json.dumps(st)
    assert client.delete("/api/federation/invites/" + made["id"], headers=h).json() == {"ok": True}
    assert client.delete("/api/federation/invites/" + made["id"], headers=h).status_code == 404
    text = client.post("/api/federation/invites", json={"current_password": "admin"}, headers=h).json()["invite"]
    boxes.be(B)
    assert client.post("/api/federation/join", json={"invite": "kbinv1:" + "A" * 20}, headers=h).status_code == 400
    r = client.post("/api/federation/join", json={"invite": text}, headers=h)
    assert r.status_code == 200 and r.json()["id"] == A, r.text
    assert client.post(f"/api/federation/waiting/{A}", json={"match": True}, headers=h).json()["paired"] is True
    boxes.be(A)
    assert client.post(f"/api/federation/waiting/{B}", json={"match": True}, headers=h).json()["both"] is True
    assert client.post("/api/federation/waiting/zz", json={"match": True}, headers=h).status_code == 422
    # trust: more needs the password, less does not
    r = client.put(f"/api/federation/friends/{B}/trust", json={"grants": ["backups"]}, headers=h)
    assert r.status_code == 403
    r = client.put(
        f"/api/federation/friends/{B}/trust", json={"grants": ["backups"], "current_password": "admin"}, headers=h
    )
    assert r.json() == {"grants": ["backups"]}
    assert client.put(f"/api/federation/friends/{B}/trust", json={"grants": []}, headers=h).json() == {"grants": []}
    assert client.put(f"/api/federation/friends/{C}/trust", json={"grants": []}, headers=h).status_code == 404
    assert client.post(f"/api/federation/friends/{B}/renew", headers=h).json() == {"ok": True}
    r = client.post("/api/federation/box-key", json={"current_password": "admin"}, headers=h)
    assert r.status_code == 200 and r.json()["told"] == 1 and r.json()["fingerprint"].startswith("kb-")
    assert client.delete(f"/api/federation/friends/{B}", headers=h).json() == {"told": True}
    boxes.on(C)
    boxes.be(C)
    text = fed_pairing.make_invite()["invite"]
    boxes.be(A)
    client.post("/api/federation/join", json={"invite": text}, headers=h)
    boxes.be(C)
    fed_pairing.confirm(A, True)
    boxes.be(A)
    client.post(f"/api/federation/waiting/{C}", json={"match": True}, headers=h)
    r = client.post(f"/api/federation/friends/{C}/block", headers=h)
    assert r.status_code == 200 and r.json()["fingerprint"].startswith("kb-")
    assert [b["name"] for b in client.get("/api/federation", headers=h).json()["blocked"]] == ["garage"]


def test_only_a_superadmin_person_may_make_an_invite(client, auth_headers, boxes, monkeypatch):
    boxes.on(A)
    from backend.api import auth as auth_api

    monkeypatch.setattr(
        auth_api, "authenticated_user", lambda request: {"id": "x", "role_id": "admin", "username": "a"}
    )
    r = client.post("/api/federation/invites", json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "fed_superadmin"


def test_wrong_passwords_lock_the_tries(client, auth_headers, boxes, monkeypatch):
    boxes.on(A)
    from backend.api import auth as auth_api

    monkeypatch.setattr(auth_api, "lockout_remaining", lambda key, from_home=False: 30)
    r = client.post("/api/federation/invites", json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 429 and r.json()["error"] == "fed_busy"


def test_no_secret_reaches_the_status_the_log_or_the_security_log(boxes, caplog):
    caplog.set_level(logging.DEBUG)
    boxes.on(A, B)
    text = boxes.invite(A)
    secret = base64.b64encode(fed_pairing.decode(text)["secret"]).decode()
    boxes.be(B)
    fed_pairing.join(text)
    boxes.be(A)
    fed_pairing.confirm(B, True)
    boxes.be(B)
    fed_pairing.confirm(A, True)
    from backend import secret_box

    kept = [secret, text[7:]]
    for who in (A, B):
        boxes.be(who)
        for rec in peer_link._links().values():
            kept.append(secret_box.unseal(rec["link_key"]))
        kept.append(secret_box.unseal(json.loads(pathlib.Path(peer_link.IDENTITY_FILE).read_text())["key"]))
    said = json.dumps([fed_pairing.status(), peer_link.status()]) + caplog.text + json.dumps(boxes.events)
    for s in kept:
        assert s not in said
