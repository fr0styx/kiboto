"""Several Kiboto boxes from one place (ADR 0030), batch M6: pairing two of the household's own boxes on
the home network (or over the tailnet) with the ceremony of Friends' Kiboto (ADR 0028): an invite as text
or a QR code, single use, 24 hours; X25519 with the HMAC proof; check numbers read from both screens.

Three boxes live in one test, as in tests/test_fed2_pairing.py: `be` switches whose files the code reads,
and a request to the other box runs that box's code on its own files."""

import json

import pytest

from backend.services import boxes, boxes_act, boxes_pair, fed_pairing, peer_link
from backend.services.fed_pairing import HOME_BOX
from backend.services.peer_link import LinkError

A, B, C = "1111111111111111", "eeeeeeeeeeeeeeee", "5555555555555555"
ADDR = {A: "192.0.2.10", B: "192.0.2.11", C: "100.64.0.3"}  # A and B at home, C on the tailnet only
TAILNET = {A: "100.64.0.1", B: "100.64.0.2", C: "100.64.0.3"}
NAMES = {A: "attic", B: "cellar", C: "garage"}
PORT = 8082
PASSWORD = "admin"  # tests/conftest.py's administrator


class Boxes:
    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B, C)}
        self.me = A
        self.away: set[str] = set()
        self.events: list[tuple[str, str, str, str]] = []  # (box, event, detail, actor)
        self.asked: list[tuple[str, str]] = []  # (box asked, path)
        for name in ("SETTINGS_FILE", "BOXES_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE", "BLOCKED_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(fed_pairing, "PAIRING_FILE", fed_pairing.PAIRING_FILE)
        monkeypatch.setattr(boxes_act, "ACCOUNTS_FILE", boxes_act.ACCOUNTS_FILE)
        monkeypatch.setattr(boxes_act, "LINKED_FILE", boxes_act.LINKED_FILE)
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.events.append((self.me, e, d, a)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: NAMES[self.me])
        monkeypatch.setattr(fed_pairing, "my_address", lambda: TAILNET[self.me])
        monkeypatch.setattr(boxes_pair, "_home_ips", lambda: [] if self.me == C else [ADDR[self.me]])
        monkeypatch.setattr(boxes_pair, "_web_port", lambda: PORT)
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
        peer_link.BOXES_FILE = str(d / "boxes.json")
        peer_link.IDENTITY_FILE = str(d / "federation" / "identity.json")
        peer_link.LINKS_FILE = str(d / "federation" / "links.json")
        peer_link.PINS_FILE = str(d / "federation" / "pins.json")
        peer_link.BLOCKED_FILE = str(d / "federation" / "blocked.json")
        fed_pairing.PAIRING_FILE = str(d / "federation" / "pairing.json")
        boxes_act.ACCOUNTS_FILE = str(d / "federation" / "box_accounts.json")
        boxes_act.LINKED_FILE = str(d / "federation" / "box_linked.json")
        peer_link._next.clear()
        peer_link._reserved.clear()

    def on(self, *who, friends=False):
        here = self.me
        for b in who:
            self.be(b)
            if friends:
                peer_link.set_switch(True)
            else:
                boxes.set_enabled(True, "sam")
        self.be(here)

    def send(self, url, body):
        target = next(b for b in (A, B, C) if f"//{ADDR[b]}:" in url or f"//{TAILNET[b]}:" in url)
        self.asked.append((target, url.split(f":{PORT}", 1)[-1] if f":{PORT}" in url else url))
        if target in self.away:
            raise LinkError("unreachable", "The other box did not answer.")
        caller = self.me
        self.be(target)
        try:
            if url.endswith(fed_pairing.HOUSEHOLD_PAIR_PATH):
                return boxes_pair.answer(body, ADDR[caller])
            if url.endswith(fed_pairing.PAIR_PATH):
                return fed_pairing.answer_pair(body, ADDR[caller])
            return peer_link.answer_call(body, ADDR[caller])
        finally:
            self.be(caller)

    def invite(self, host=A, where="home"):
        here = self.me
        self.be(host)
        try:
            return boxes_pair.make_invite(where, "sam", ADDR[host] if where == "home" else "", PORT)["invite"]
        finally:
            self.be(here)

    def pair(self, host=A, guest=B, confirm=True, where="home"):
        self.on(host, guest)
        text = self.invite(host, where)
        self.be(guest)
        shown = boxes_pair.join(text, "den", "", None)
        if confirm:
            self.be(host)
            boxes_pair.confirm(guest, True, "sam")
            self.be(guest)
            boxes_pair.confirm(host, True, "den")
        self.be(host)
        return shown

    def links(self, who):
        return json.loads((self.dirs[who] / "federation" / "links.json").read_text())

    def kinds(self, who):
        return [e for b, e, _d, _a in self.events if b == who]


@pytest.fixture
def three(tmp_path, monkeypatch):
    return Boxes(tmp_path, monkeypatch)


def _waiting(peer):
    return {w["id"]: w for w in boxes_pair.status()["waiting"]}.get(peer)


# --- the ceremony, for a household box --------------------------------------------------------------
def test_two_household_boxes_pair_on_the_home_network(three):
    shown = three.pair(confirm=False)
    assert shown["name"] == "attic" and shown["role"] == "guest"
    assert shown["fingerprint"] == peer_link.fingerprint()  # A's, as B shows it
    three.be(A)
    host_side = _waiting(B)
    assert host_side["numbers"] == shown["numbers"] and host_side["role"] == "host"
    assert len(shown["numbers"].split(" ")) == 4
    # the request went to A's web port at its home address, never to port 8095
    assert (A, fed_pairing.HOUSEHOLD_PAIR_PATH) in three.asked
    assert all(":8095" not in path for _b, path in three.asked)
    assert boxes_pair.confirm(B, True, "sam") == {"paired": True, "both": False}
    assert boxes_pair.status()["unconfirmed"] == [{"id": B, "name": "cellar"}]
    three.be(B)
    assert boxes_pair.confirm(A, True, "den") == {"paired": True, "both": True}
    for me, other in ((A, B), (B, A)):
        rec = three.links(me)[other]
        assert rec["origin"] == "household" and rec["grants"] == ["household"]
        assert rec["url"] == f"http://{ADDR[other]}:{PORT}" and rec["path"] == "/api/fleet/peer/call"
        assert rec["transport"] == "home"
        three.be(me)
        # neither watch nor manage: only that box's SuperAdmin gives them, afterwards
        assert peer_link.box_grants(rec) == {"watch": False, "manage": False, "paused": False}
        assert peer_link.allowed(rec, "watch") is False and peer_link.allowed(rec, "manage") is False
        assert boxes.status()["boxes"][0]["origin"] == "household"
    three.be(A)
    assert three.links(A)[B]["both"] is True and boxes_pair.status()["unconfirmed"] == []
    assert peer_link.call(B, "hello")["name"] == "cellar"  # sealed, over the web port
    assert [k for k in three.kinds(A) if k.startswith("boxes.") and "linked" not in k][:3] == [
        "boxes.invited",
        "boxes.invite_used",
        "boxes.paired",
    ]
    assert {"boxes.invite_taken", "boxes.paired"} <= set(three.kinds(B))
    assert not [k for k in three.kinds(A) + three.kinds(B) if k.startswith("federation.") and k != "federation.linked"]


def test_a_tailnet_invite_names_the_tailnet_address_and_the_web_port(three):
    three.on(C, A)
    three.be(C)
    made = boxes_pair.make_invite("tailnet", "sam")
    assert made["where"] == "tailnet" and made["way"] == "household"
    inv = fed_pairing.decode(made["invite"])
    assert inv["t"] == fed_pairing.HOUSEHOLD and inv["ip"] == ADDR[C] and inv["port"] == PORT
    assert boxes_pair.status()["invites"] == [{"id": made["id"], "expires": made["expires"], "where": "tailnet"}]
    three.be(A)
    boxes_pair.join(made["invite"], "den", "", None)  # A says where C reaches it: its tailnet address too
    three.be(C)
    boxes_pair.confirm(A, True, "sam")
    assert three.links(C)[A]["url"] == f"http://{TAILNET[A]}:{PORT}" and three.links(C)[A]["transport"] == "tailnet"


def test_both_boxes_need_manage_several_boxes_never_friends_kiboto(three):
    three.on(A, B, friends=True)  # Friends' Kiboto alone
    three.be(A)
    with pytest.raises(LinkError) as e:
        boxes_pair.make_invite("home", "sam", ADDR[A], PORT)
    assert e.value.key == "off"
    three.on(A)  # Manage several boxes on A only
    text = three.invite(A)
    three.be(B)
    with pytest.raises(LinkError) as e:
        boxes_pair.join(text, "den")
    assert e.value.key == "off"
    three.on(B)
    three.be(A)
    boxes.set_enabled(False, "sam")  # off on the host now: the guest is told so
    three.be(B)
    with pytest.raises(LinkError) as e:
        boxes_pair.join(text, "den")
    assert e.value.key == "off" and "Manage several boxes is off on the other box" in str(e.value)
    # the refusal is in both boxes' security records
    assert "boxes.pair_refused" in three.kinds(A) and "boxes.pair_refused" in three.kinds(B)


def test_friends_and_household_invites_never_cross(three):
    three.on(A, B)
    three.on(A, B, friends=True)
    three.be(A)
    friend_text = fed_pairing.make_invite("sam", "tailnet")["invite"]
    home_text = three.invite(A)
    three.be(B)
    with pytest.raises(LinkError) as e:
        boxes_pair.join(friend_text, "den")
    assert e.value.key == "friend_invite"
    with pytest.raises(LinkError) as e:
        fed_pairing.join(home_text, "den")
    assert e.value.key == "household_invite"
    # a household invite's proof sent to the friends' door (and the other way round) finds no invite
    # there, and the invite is not spent by it
    inv = fed_pairing.decode(home_text)
    iid = fed_pairing.invite_id(inv["secret"])
    three.be(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.answer_pair(_request(B, inv, reach=""), ADDR[B])
    assert e.value.key == "no_invite"
    assert any(i["id"] == iid for i in boxes_pair.status()["invites"])
    assert fed_pairing.withdraw(iid, "sam") is False  # not a friend's invite
    assert fed_pairing.status()["invites"] and all(i["id"] != iid for i in fed_pairing.status()["invites"])
    assert boxes_pair.withdraw(iid, "sam") is True
    assert "boxes.invite_withdrawn" in three.kinds(A)


def _request(guest, inv, reach="192.0.2.11|8082"):
    """A guest's pairing request made by hand (as fed_pairing.join makes it)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    iid = fed_pairing.invite_id(inv["secret"])
    x = fed_pairing._x_pub(X25519PrivateKey.generate())
    here = peer_link.ID_SOURCE
    offer = fed_pairing._offer_text(iid, guest, x, peer_link.box_public(), reach)
    asked = {"v": 1, "i": iid, "box_id": guest, "box_pub": peer_link.box_public(), "x_pub": x, "name": "x"}
    asked["sig"] = peer_link.sign(offer)
    asked["proof"] = fed_pairing._mac(fed_pairing._invite_key(inv["secret"]), "guest", offer)
    if reach:
        ip, port = reach.split("|")
        asked.update(ip=ip, port=int(port))
    assert here
    return asked


def test_where_the_guest_is_reached_is_bound_to_its_proof(three):
    three.on(A, B)
    text = three.invite(A)
    inv = fed_pairing.decode(text)
    three.be(B)
    asked = _request(B, inv)
    asked["ip"] = "192.0.2.99"  # changed on the way
    three.be(A)
    with pytest.raises(LinkError) as e:
        boxes_pair.answer(asked, ADDR[B])
    assert e.value.key == "bad_invite"
    for bad in ({"ip": "127.0.0.1"}, {"ip": "1.2.3.4"}, {"port": 0}, {"port": "8082"}, {"ip": "nope"}):
        with pytest.raises(LinkError) as e:
            boxes_pair.answer({**asked, **bad}, ADDR[B])
        assert e.value.key == "bad_pair"
    assert [d for b, k, d, _a in three.events if b == A and k == "boxes.pair_refused"]


def test_the_check_numbers_of_a_household_pairing_are_not_a_friends(three):
    host = {"box_id": A, "box_pub": "a" * 43 + "=", "x_pub": "b" * 43 + "="}
    guest = {"box_id": B, "box_pub": "c" * 43 + "=", "x_pub": "d" * 43 + "="}
    assert fed_pairing.transcript("i" * 16, host, guest) != fed_pairing.transcript("i" * 16, host, guest, HOME_BOX)


def test_a_friends_box_never_becomes_a_household_box(three, monkeypatch):
    three.on(A, B, friends=True)
    three.on(A, B)
    three.be(A)
    text = fed_pairing.make_invite("sam", "tailnet")["invite"]
    three.be(B)
    transports = {**fed_pairing.TRANSPORTS, fed_pairing.TAILNET: lambda inv: f"http://{ADDR[A]}:{PORT}"}
    monkeypatch.setattr(fed_pairing, "TRANSPORTS", transports)
    fed_pairing.join(text, "den")
    three.be(A)
    fed_pairing.confirm(B, True, "sam")
    three.be(B)
    fed_pairing.confirm(A, True, "den")
    text = three.invite(A)
    asked = len(three.asked)
    with pytest.raises(LinkError) as e:  # the household pairing of a friend's box is refused
        boxes_pair.join(text, "den")
    assert e.value.key == "already_friend" and "already paired as friends' boxes" in str(e.value)
    assert len(three.asked) == asked  # said here at once: nothing was sent to A
    three.be(A)
    assert len(boxes_pair.status()["invites"]) == 1  # so A's invite is not used up
    three.be(B)
    peer_link.forget(A)  # B lost the link, A still has it: A refuses, and keeps its invite unused
    with pytest.raises(LinkError) as e:
        boxes_pair.join(text, "den")
    assert e.value.key == "already_friend"
    three.be(A)
    assert len(boxes_pair.status()["invites"]) == 1 and _waiting(B) is None
    with pytest.raises(LinkError):
        boxes_pair.unpair(B, "sam")  # not a household box: unpaired in Friends' Kiboto
    with pytest.raises(LinkError):
        boxes.set_grants(B, True, False, False, "sam")  # and never given watch or manage


def test_a_household_pair_never_gets_friend_grants(three):
    three.pair()
    three.on(A, B, friends=True)
    three.be(A)
    with pytest.raises(LinkError):
        fed_pairing.set_trust(B, ["backups", "sharing"], "sam")
    with pytest.raises(LinkError):
        fed_pairing.unpair(B, "sam")  # nor unpaired, blocked or renewed as a friend's box
    with pytest.raises(LinkError):
        fed_pairing.block(B, "sam")
    assert all(f["id"] != B for f in fed_pairing.status()["friends"])


def test_they_dont_match_drops_it_and_is_written_down(three):
    three.pair(confirm=False)
    three.be(A)
    assert boxes_pair.confirm(B, False, "sam") == {"paired": False}
    assert B not in (three.links(A) if (three.dirs[A] / "federation" / "links.json").exists() else {})
    assert "boxes.pair_refused" in three.kinds(A)
    with pytest.raises(LinkError) as e:
        boxes_pair.confirm(B, True, "sam")
    assert e.value.key == "not_found"
    three.be(B)
    with pytest.raises(LinkError) as e:  # a household pairing is not confirmed as a friend's
        fed_pairing.confirm(A, True, "den")
    assert e.value.key in ("off", "not_found")
    assert _waiting(A) is not None


def test_unpairing_tells_the_other_box_and_drops_linked_accounts(three):
    three.pair()
    three.be(B)
    boxes_act._edit(boxes_act.ACCOUNTS_FILE, lambda d: d.setdefault(A, {}).__setitem__("u1", {"local": "u9"}))
    three.be(A)
    boxes_act.note_linked(B, "u1", "den")
    assert boxes_pair.unpair(B, "sam") is True
    assert B not in three.links(A) and A not in three.links(B)
    assert boxes_act.linked_as(B, "u1") == ""
    three.be(B)
    assert boxes_act.mapping(A, "u1") is None
    assert "boxes.unpaired" in three.kinds(A) and "boxes.unpaired" in three.kinds(B)
    three.be(A)
    with pytest.raises(LinkError) as e:
        boxes_pair.unpair(B, "sam")
    assert e.value.key == "not_found"


def test_unpairing_while_the_other_box_is_away_still_unpairs_here(three):
    three.pair()
    three.away.add(B)
    three.be(A)
    boxes.set_enabled(False, "sam")  # also while Manage several boxes is off: it only keeps it out
    assert boxes_pair.unpair(B, "sam") is False
    assert B not in three.links(A)


def test_the_invite_is_used_once_and_limits_hold(three):
    three.on(A, B, C)
    text = three.invite(A)
    three.be(B)
    boxes_pair.join(text, "den")
    three.be(C)
    with pytest.raises(LinkError) as e:
        boxes_pair.join(text, "den")
    assert e.value.key in ("no_invite", "no_home")
    three.be(A)
    for _ in range(fed_pairing.MAX_INVITES):
        three.invite(A)
    with pytest.raises(LinkError) as e:
        three.invite(A)
    assert e.value.key == "too_many"
    with pytest.raises(LinkError) as e:  # its own invite
        three.be(A)
        boxes_pair.join(text, "den")
    assert e.value.key in ("self", "no_invite") or "own invite" in str(e.value)


def test_room_counts_household_boxes(three, monkeypatch):
    three.pair()
    monkeypatch.setattr(fed_pairing, "MAX_HOUSEHOLD", 1)
    three.be(A)
    with pytest.raises(LinkError) as e:
        three.invite(A)
    assert e.value.key == "too_many"


def test_status_shows_no_invite_text_key_or_address(three):
    three.on(A, B)
    text = three.invite(A)
    three.be(B)
    boxes_pair.join(text, "den")
    three.be(A)
    st = boxes_pair.status()
    shown = json.dumps(st)
    assert st["enabled"] is True and st["fingerprint"].startswith("kb-") and st["max"] == fed_pairing.MAX_HOUSEHOLD
    assert text not in shown and ADDR[B] not in shown and "link_key" not in shown
    assert [w["id"] for w in st["waiting"]] == [B]
    assert fed_pairing.status()["waiting"] == []  # the friends' card does not list it
    three.be(C)
    assert boxes_pair.status() == {
        "invites": [],
        "waiting": [],
        "max": 8,
        "enabled": False,
        "fingerprint": "",
        "unconfirmed": [],
    }


# --- where this box is reached -----------------------------------------------------------------------
def test_reach_here_prefers_the_page_address_at_home(monkeypatch):
    monkeypatch.setattr(boxes_pair, "_web_port", lambda: PORT)
    monkeypatch.setattr(boxes_pair, "_home_ips", lambda: ["192.0.2.20"])
    monkeypatch.setattr(fed_pairing, "my_address", lambda: "100.64.0.7")
    assert boxes_pair.reach_here("home", "192.0.2.5", 8443) == ("192.0.2.5", 8443)
    assert boxes_pair.reach_here("home", "[fd00::5]", None) == ("fd00::5", PORT)
    assert boxes_pair.reach_here("home", "kiboto.local", 80) == ("192.0.2.20", PORT)  # a name: not used
    assert boxes_pair.reach_here("home", "100.64.0.7", 80) == ("192.0.2.20", PORT)  # the tailnet: not home
    assert boxes_pair.reach_here("tailnet") == ("100.64.0.7", PORT)
    monkeypatch.setattr(boxes_pair, "_home_ips", lambda: [])
    with pytest.raises(LinkError) as e:
        boxes_pair.reach_here("home", "kiboto.local", 80)
    assert e.value.key == "no_home"
    monkeypatch.setattr(fed_pairing, "my_address", lambda: "")
    with pytest.raises(LinkError) as e:
        boxes_pair.reach_here("tailnet")
    assert e.value.key == "no_tailnet"
    with pytest.raises(LinkError) as e:
        boxes_pair.reach_here("away")
    assert e.value.key == "bad_where"


def test_this_boxes_own_addresses_and_web_port(monkeypatch):
    from backend.hardware.net import tailscale
    from backend.services import headscale_checks

    monkeypatch.setattr(headscale_checks, "lan_ips", lambda: ["192.0.2.30", "100.64.0.2", "127.0.0.1"])
    assert boxes_pair._home_ips() == ["192.0.2.30"]

    def broken():
        raise OSError("no")

    monkeypatch.setattr(headscale_checks, "lan_ips", broken)
    assert boxes_pair._home_ips() == []
    monkeypatch.setattr(tailscale, "settings", lambda: {"app_port": 9000})
    assert boxes_pair._web_port() == 9000
    monkeypatch.setattr(tailscale, "settings", lambda: {"app_port": "x"})
    assert boxes_pair._web_port() == 8082
    monkeypatch.setattr(tailscale, "settings", lambda: {"app_port": 70000})
    assert boxes_pair._web_port() == 8082


@pytest.mark.parametrize(
    "ip,ok",
    [
        ("192.0.2.5", True),
        ("10.1.2.3", True),
        ("fd00::1", True),
        ("100.64.0.1", True),
        ("fd7a:115c:a1e0::1", True),
        ("127.0.0.1", False),
        ("169.254.1.1", False),
        ("fe80::1", False),
        ("1.2.3.4", False),
        ("0.0.0.0", False),
        ("kiboto.local", False),
    ],
)
def test_only_home_and_tailnet_addresses(ip, ok):
    assert fed_pairing.household_address(ip) is ok


def test_an_invite_naming_another_address_is_refused():
    inv = {"t": fed_pairing.HOUSEHOLD, "expires": 1, "secret": b"s" * 16, "fp": b"f" * 13, "port": PORT, "extra": b""}
    with pytest.raises(LinkError) as e:
        fed_pairing.TRANSPORTS[fed_pairing.HOUSEHOLD]({**inv, "ip": "1.2.3.4"})
    assert e.value.key == "bad_invite"
    assert fed_pairing.TRANSPORTS[fed_pairing.HOUSEHOLD]({**inv, "ip": "192.0.2.5"}) == f"http://192.0.2.5:{PORT}"


def test_a_household_invite_with_no_address_is_not_made(three):
    three.on(A)
    three.be(A)
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite("sam", kind=HOME_BOX, reach=None)
    assert e.value.key == "no_address"
    with pytest.raises(LinkError) as e:
        fed_pairing.make_invite("sam", kind=HOME_BOX, reach=("1.2.3.4", PORT))
    assert e.value.key == "no_address"


# --- the routes ------------------------------------------------------------------------------------
def test_the_routes_ask_a_superadmin_and_their_password(client, auth_headers, three):
    three.on(A)
    three.be(A)
    r = client.get("/api/boxes/pairing", headers=auth_headers)
    assert r.status_code == 200 and r.json()["can_pair"] is True and r.json()["waiting"] == []
    r = client.post("/api/boxes/pairing/invites", json={"where": "home"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    r = client.post(
        "/api/boxes/pairing/invites",
        json={"where": "home", "current_password": PASSWORD},
        headers={**auth_headers, "Host": f"{ADDR[A]}:{PORT}"},
    )
    assert r.status_code == 200, r.text
    made = r.json()
    inv = fed_pairing.decode(made["invite"])
    assert (inv["ip"], inv["port"], made["where"]) == (ADDR[A], PORT, "home")
    assert client.delete(f"/api/boxes/pairing/invites/{made['id']}", headers=auth_headers).json() == {"ok": True}
    r = client.delete(f"/api/boxes/pairing/invites/{made['id']}", headers=auth_headers)
    assert r.status_code == 404 and r.json()["error"] == "boxes_pair_not_found"
    r = client.post("/api/boxes/pairing/join", json={"invite": "kbinv1:NOPE-NOPE"}, headers=auth_headers)
    assert r.status_code == 409
    r = client.post(
        "/api/boxes/pairing/join",
        json={"invite": "kbinv1:NOPE-NOPE", "current_password": PASSWORD},
        headers=auth_headers,
    )
    assert r.status_code == 400 and r.json()["error"] == "boxes_pair_bad_invite"
    r = client.post(f"/api/boxes/pairing/waiting/{B}", json={"match": True}, headers=auth_headers)
    assert r.status_code == 404 and r.json()["error"] == "boxes_pair_not_found"
    r = client.delete(f"/api/boxes/pairing/boxes/{B}", headers=auth_headers)
    assert r.status_code == 404
    boxes.set_enabled(False, "sam")
    r = client.post(
        "/api/boxes/pairing/invites", json={"where": "tailnet", "current_password": PASSWORD}, headers=auth_headers
    )
    assert r.status_code == 409 and r.json()["error"] == "boxes_pair_off"


def test_the_whole_pairing_through_the_routes(client, auth_headers, three):
    three.on(A, B)
    three.be(A)
    r = client.post(
        "/api/boxes/pairing/invites",
        json={"where": "home", "current_password": PASSWORD},
        headers={**auth_headers, "Host": f"{ADDR[A]}:{PORT}"},
    )
    text = r.json()["invite"]
    three.be(B)
    r = client.post(
        "/api/boxes/pairing/join",
        json={"invite": text, "current_password": PASSWORD},
        headers={**auth_headers, "Host": f"{ADDR[B]}:{PORT}"},
    )
    assert r.status_code == 200, r.text
    numbers = r.json()["numbers"]
    assert client.post(f"/api/boxes/pairing/waiting/{A}", json={"match": True}, headers=auth_headers).json() == {
        "paired": True,
        "both": False,
    }
    three.be(A)
    assert client.get("/api/boxes/pairing", headers=auth_headers).json()["waiting"][0]["numbers"] == numbers
    r = client.post(f"/api/boxes/pairing/waiting/{B}", json={"match": True}, headers=auth_headers)
    assert r.json() == {"paired": True, "both": True}
    r = client.get("/api/boxes/managers", headers=auth_headers)
    assert [(b["origin"], b["watch"], b["manage"]) for b in r.json()["boxes"]] == [("household", False, False)]
    r = client.delete(f"/api/boxes/pairing/boxes/{B}", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"told": True}


def test_only_a_superadmin_person_confirms(monkeypatch):
    from backend.api import boxes as boxes_api
    from backend.auth import AuthenticatedPrincipal
    from backend.errors import ApiError

    with pytest.raises(ApiError) as e:
        boxes_api._superadmin(AuthenticatedPrincipal({"user_id": "u1", "username": "jo", "role_id": "admin"}))
    assert e.value.error == "boxes_superadmin_only"
    with pytest.raises(ApiError) as e:
        boxes_api._superadmin(AuthenticatedPrincipal({"user_id": "u1", "username": "jo", "is_api_token": True}))
    assert e.value.error == "session_required"
    boxes_api._superadmin(AuthenticatedPrincipal({"user_id": "u2", "username": "sam", "role_id": "superadmin"}))


def test_the_answer_route_is_for_home_and_the_tailnet_only(client, three, monkeypatch):
    three.on(A, B)
    text = three.invite(A)
    inv = fed_pairing.decode(text)
    three.be(B)
    asked = _request(B, inv)
    three.be(A)
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: False)
    r = client.post("/api/boxes/pairing/answer", json=asked)
    assert r.status_code == 403 and r.json()["error"] == "fed_outside"
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: True)
    r = client.post("/api/boxes/pairing/answer", json={**asked, "proof": "0" * 64})
    assert r.status_code == 403 and r.json()["error"] == "fed_bad_invite"
    r = client.post("/api/boxes/pairing/answer", json=asked)
    assert r.status_code == 200, r.text
    assert r.json()["box_id"] == A and _waiting(B) is not None
    r = client.post("/api/boxes/pairing/answer", json=asked)  # used once
    assert r.status_code == 410 and r.json()["error"] == "fed_no_invite"
    assert client.post("/api/boxes/pairing/answer", json={"v": 1}).status_code == 422


def test_no_password_or_invite_reaches_the_logs_or_an_answer(client, auth_headers, three, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    secret = "Not-The-Password-4417"
    three.on(A)
    three.be(A)
    r = client.post(
        "/api/boxes/pairing/invites",
        json={"where": "home", "current_password": PASSWORD},
        headers={**auth_headers, "Host": f"{ADDR[A]}:{PORT}"},
    )
    text = r.json()["invite"]
    r2 = client.post("/api/boxes/pairing/join", json={"invite": text, "current_password": secret}, headers=auth_headers)
    st = client.get("/api/boxes/pairing", headers=auth_headers)
    shown = r2.text + st.text + caplog.text + json.dumps(three.events)
    assert secret not in shown and text not in shown and text[7:30] not in shown


def test_a_session_opened_from_another_box_asks_the_password_here_before_pairing():
    from backend import box_session

    assert box_session.sensitive("POST", "/api/boxes/pairing/invites")
    assert box_session.sensitive("POST", "/api/v1/boxes/pairing/join")
    assert box_session.sensitive("DELETE", "/api/boxes/pairing/boxes/" + B)
    assert not box_session.sensitive("GET", "/api/boxes/pairing")
