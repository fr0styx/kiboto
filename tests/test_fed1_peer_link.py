"""Friends' Kiboto F1 (ADR 0028): the sealed link between boxes, its listener on port 8095, the
switch, the firewall's rules for the port, and settings backups leaving the box key out.

Two boxes live in one test: each call to the other box runs that box's code on its own files."""

import json
import os
import time

import pytest
from starlette.testclient import TestClient

from backend.services import backup_engine, federation, firewall, peer_link, peer_listener

REAL_START = peer_listener.start  # tests/conftest.py stubs it in every test; the real-port test puts it back
A, B = "1111111111111111", "eeeeeeeeeeeeeeee"  # A has the lower id: it starts each new day key
URL = {A: "http://100.64.0.1:8095", B: "http://100.64.0.2:8095"}


class Two:
    """Two linked boxes; `be` switches whose files the code reads, `send` delivers to the other box."""

    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.wire: list[dict] = []  # every envelope sent
        self.events: list[tuple[str, str]] = []
        self.tamper = None  # a function that changes an envelope on its way
        for name in ("SETTINGS_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda event, detail, actor: self.events.append((event, detail)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: "attic" if self.me == A else "cellar")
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

    def on(self, *boxes):
        here = self.me
        for b in boxes:
            self.be(b)
            peer_link.set_switch(True)
        self.be(here)

    def send(self, url, envelope):
        target = A if url.startswith(URL[A]) else B
        if self.tamper:
            envelope = self.tamper(dict(envelope))
        self.wire.append(envelope)
        caller = self.me
        self.be(target)
        try:
            return peer_link.answer_call(envelope, "100.64.0.9")
        finally:
            self.be(caller)

    def deliver(self, to, envelope):
        """An envelope (a copy of one sent before) delivered again, as someone on the network would."""
        caller = self.me
        self.be(to)
        try:
            return peer_link.handle_call(envelope)
        finally:
            self.be(caller)

    def link(self, grants=(), binding=b"b" * 32, proof=b"p" * 32):
        self.on(A, B)
        self.be(A)
        private, offered = peer_link.offer(B)
        self.be(B)
        said = peer_link.answer(
            A,
            offered,
            binding,
            proof,
            name="attic",
            url=URL[A],
            path=peer_link.CALL_PATH,
            grants=list(grants),
            origin="friend",
        )
        self.be(A)
        peer_link.finish(
            B,
            private,
            offered,
            said,
            binding,
            proof,
            name="cellar",
            url=URL[B],
            path=peer_link.CALL_PATH,
            grants=list(grants),
            origin="friend",
        )

    def links(self, who):
        return json.loads((self.dirs[who] / "federation" / "links.json").read_text())


@pytest.fixture
def two(tmp_path, monkeypatch):
    return Two(tmp_path, monkeypatch)


def _restart():
    """What a restart forgets: everything peer_link keeps in memory."""
    peer_link._next.clear()
    peer_link._reserved.clear()
    peer_link._last.clear()


# --- the switch and the box key ----------------------------------------------------------------------
def test_off_by_default_nothing_is_made_and_nothing_answers(two):
    assert peer_link.enabled() is False
    assert peer_link.fingerprint() == "" and not os.path.exists(peer_link.IDENTITY_FILE)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.handle_call({"v": 1})
    assert e.value.key == "off"
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.offer(B)
    assert e.value.key == "off"
    assert peer_link.rekey_due() == 0
    assert firewall.tailnet_only() == {"federation": ((8095,), False)}


def test_the_box_key_is_made_once_sealed_and_shown_as_a_fingerprint(two):
    peer_link.set_switch(True)
    with open(peer_link.IDENTITY_FILE) as f:
        kept = json.load(f)
    assert kept["key"].startswith("enc") and len(kept["public"]) == 44
    fp = peer_link.fingerprint()
    assert fp.startswith("kb-") and len(fp) == 3 + 24 and fp.count("-") == 5
    peer_link.set_switch(False)
    peer_link.set_switch(True)
    assert peer_link.fingerprint() == fp  # made once, kept when turned off and on
    assert oct(os.stat(os.path.dirname(peer_link.IDENTITY_FILE)).st_mode & 0o777) == "0o700"


def test_the_box_key_and_links_stay_out_of_settings_backups_the_switch_goes_in():
    assert not backend_wanted(os.path.join("federation", "identity.json"))
    assert not backend_wanted(os.path.join("federation", "links.json"))
    assert backend_wanted("federation.json")
    assert backup_engine._machine_only(["federation", "identity.json"])  # nor put back by a restore


def backend_wanted(rel):
    return backup_engine._wanted(rel, 100)


# --- envelopes ---------------------------------------------------------------------------------------
def test_a_round_trip_both_ways_and_nothing_readable_on_the_wire(two):
    two.link()
    two.be(A)
    said = peer_link.call(B, "hello")
    assert said["name"] == "cellar" and said["version"]
    two.be(B)
    assert peer_link.call(A, "hello")["name"] == "attic"
    for env in two.wire:
        assert set(env) == {"v", "from", "to", "seq", "e", "n", "c"}
        assert "hello" not in json.dumps(env) and "attic" not in json.dumps(env)
    assert two.links(A)[B]["link_key"].startswith("enc") and two.links(A)[B]["keys"]["0"]["k"].startswith("enc")
    assert peer_link.status()["links"][0]["fingerprint"].startswith("kb-")


@pytest.mark.parametrize(
    "change, key",
    [
        (
            lambda env: {**env, "c": env["c"][:-4] + ("AAAA" if not env["c"].endswith("AAAA") else "BBBB")},
            "bad_message",
        ),
        (lambda env: {**env, "seq": env["seq"] + 1}, "bad_message"),  # the number is sealed in
        (lambda env: {**env, "e": env["e"] + 1}, "epoch"),
        (lambda env: {**env, "to": "abcdefabcdefabcd"}, "not_linked"),
        (lambda env: {**env, "from": "abcdefabcdefabcd"}, "not_linked"),
        (lambda env: {**env, "v": 2}, "bad_message"),
        (lambda env: {**env, "seq": True}, "bad_message"),
    ],
)
def test_a_changed_message_is_refused(two, change, key):
    two.link()
    two.be(A)
    two.tamper = change
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, "hello")
    assert e.value.key == key


def test_a_message_from_another_pairing_cannot_be_read(two, tmp_path, monkeypatch):
    two.link(binding=b"x" * 32)
    two.be(A)
    peer_link.call(B, "hello")
    sent = two.wire[-1]
    two.link(binding=b"y" * 32)  # paired again: a new link key on both sides
    with pytest.raises(peer_link.LinkError) as e:
        two.deliver(B, sent)
    assert e.value.key == "bad_message"


def test_a_message_is_accepted_once_also_after_a_restart(two):
    two.link()
    two.be(A)
    peer_link.call(B, "hello")
    sent = two.wire[-1]
    with pytest.raises(peer_link.LinkError) as e:
        two.deliver(B, sent)
    assert e.value.key == "replay"
    _restart()  # both boxes restart: the numbers seen are on disk
    with pytest.raises(peer_link.LinkError) as e:
        two.deliver(B, sent)
    assert e.value.key == "replay"
    peer_link.call(B, "hello")  # and the sender goes on above any number it may have used
    assert two.wire[-1]["seq"] > sent["seq"]
    assert two.links(A)[B]["tx_reserved"] > two.wire[-1]["seq"]


def test_out_of_order_within_the_window_is_fine_older_is_not(two):
    two.link()
    two.be(A)
    key = peer_link._key(peer_link.link(B), 0)
    sent = [peer_link.seal(key, A, B, peer_link._next_seq(B), 0, {"op": "hello", "args": {}}) for _ in range(3)]
    for env in reversed(sent):  # the last first: each is still new to B
        assert two.deliver(B, env)["from"] == B
    with pytest.raises(peer_link.LinkError) as e:
        two.deliver(B, sent[0])
    assert e.value.key == "replay"
    rec = {"rx_high": 0, "rx_bits": 0}
    assert peer_link._accept_seq(rec, 5) and peer_link._accept_seq(rec, 3) and peer_link._accept_seq(rec, 4)
    assert not peer_link._accept_seq(rec, 3) and not peer_link._accept_seq(rec, 0)
    assert peer_link._accept_seq(rec, 5 + peer_link.WINDOW)
    assert not peer_link._accept_seq(rec, 5)  # fell out of the window
    assert peer_link._accept_seq(rec, 6)  # still inside it, never seen
    assert peer_link._accept_seq(rec, 1000) and rec["rx_bits"] == 1


def test_a_message_too_old_or_from_the_future_is_refused(two, monkeypatch):
    two.link()
    two.be(A)
    real = time.time

    def skewed(env):
        monkeypatch.setattr(peer_link.time, "time", lambda: real() + peer_link.CLOCK_SLACK_SECS + 1)
        return env

    two.tamper = skewed
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, "hello")
    assert e.value.key == "clock"


def test_unreadable_messages_from_one_address_are_refused_for_a_while(two):
    two.link()
    two.be(B)
    for _ in range(peer_link.UNREADABLE[0]):
        with pytest.raises(peer_link.LinkError):
            peer_link.answer_call({"v": 1, "from": A, "to": B, "seq": 1, "e": 0, "n": "x", "c": "y"}, "100.64.0.9")
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.answer_call({}, "100.64.0.9")
    assert e.value.key == "busy" and e.value.wait > 0


def test_what_a_box_may_ask_follows_its_trust(two, monkeypatch):
    seen = []
    monkeypatch.setitem(
        peer_link.OPS, "test.backups", (lambda peer, args, rec: seen.append(args) or {"ok": 1}, "backups")
    )
    two.link(grants=[])
    two.be(A)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, "test.backups", {"x": 1})
    assert e.value.key == "refused" and seen == []
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, "no.such.thing")
    assert e.value.key == "refused"
    two.link(grants=["household"])
    two.be(A)
    assert peer_link.call(B, "test.backups", {"x": 1}) == {"ok": 1} and seen == [{"x": 1}]


def test_a_link_needs_the_offer_signed_and_the_answer_proved(two):
    two.on(A, B)
    two.be(A)
    private, offered = peer_link.offer(B)
    two.be(B)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.answer(
            A,
            {**offered, "x_pub": peer_link._x_public(peer_link.X25519PrivateKey.generate())},
            b"b",
            b"p",
            name="a",
            url="",
            path="",
            grants=[],
            origin="t",
        )
    assert e.value.key == "bad_link"
    with pytest.raises(peer_link.LinkError):
        peer_link.answer(B, offered, b"b", b"p", name="a", url="", path="", grants=[], origin="t")  # not from itself
    said = peer_link.answer(A, offered, b"b", b"p", name="a", url=URL[A], path="/x", grants=[], origin="t")
    two.be(A)
    with pytest.raises(peer_link.LinkError) as e:  # a box without the pairing's secret cannot answer
        peer_link.finish(B, private, offered, said, b"b", b"q", name="c", url="", path="", grants=[], origin="t")
    assert e.value.key == "bad_link" and not peer_link.linked(B)


def test_a_new_box_key_on_the_same_id_is_logged(two):
    two.link()
    two.be(B)
    os.remove(peer_link.IDENTITY_FILE)  # B restored on new hardware: a new box key
    two.link()
    assert any(event == "federation.key_changed" for event, _ in two.events)


# --- the day key -------------------------------------------------------------------------------------
def test_the_lower_id_starts_a_new_day_key_and_old_ones_go(two, monkeypatch):
    two.link()
    two.be(B)
    assert peer_link.rekey_due() == 0  # B has the higher id: it never starts one
    two.be(A)
    assert peer_link.rekey_due() == 1  # the first day key came from the link key alone: replaced at once
    assert peer_link.rekey_due() == 0  # not a day old yet
    a, b = two.links(A)[B], two.links(B)[A]
    assert a["tx_e"] == 1 and b["tx_e"] == 0 and b["pending"] == 1
    # the new day key is not the link key's alone: a copied data folder can't make it
    link_key = peer_link._unb64(peer_link.secret_box.unseal(a["link_key"]))
    assert peer_link._key(a, 1) != peer_link._day_key(link_key, A, B, 1)
    assert peer_link._key(a, 1) == peer_link._key(b, 1)
    two.be(B)
    assert peer_link.call(A, "hello")  # B still sends under day key 0, which A keeps for now
    assert two.wire[-1]["e"] == 0
    two.be(A)
    peer_link.call(B, "hello")
    assert two.wire[-1]["e"] == 1
    b = two.links(B)[A]
    assert b["tx_e"] == 1 and b["pending"] is None and b["keys"]["0"]["drop_at"]
    two.be(B)
    peer_link.call(A, "hello")
    assert two.wire[-1]["e"] == 1
    old = [env for env in two.wire if env["e"] == 0][-1]

    def time_up(data):
        for rec in data.values():
            rec["keys"]["0"]["drop_at"] = time.time() - 1
            peer_link._settle(rec, 1)

    for who in (A, B):  # once the old key's time is up it is gone, and so is what it opened
        two.be(who)
        peer_link._change(time_up)
        assert "0" not in two.links(who)[B if who == A else A]["keys"]
    with pytest.raises(peer_link.LinkError) as e:
        two.deliver(A, old)
    assert e.value.key == "epoch"
    # a day later the next one
    two.be(A)
    assert peer_link.rekey_due(now=time.time() + peer_link.REKEY_SECS + 1) == 1
    assert two.links(A)[B]["tx_e"] == 2


def test_a_new_day_key_must_be_signed_by_the_box_key_and_be_the_next(two):
    two.link()
    two.be(A)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(
            B, "rekey", {"e": 1, "pub": peer_link._x_public(peer_link.X25519PrivateKey.generate()), "sig": "AAAA"}
        )
    assert e.value.key == "refused"
    with pytest.raises(peer_link.LinkError):
        peer_link.call(B, "rekey", {"e": 5, "pub": "x", "sig": "y"})
    assert two.links(B)[A]["pending"] is None


def test_a_lost_answer_to_a_new_day_key_is_tried_again(two, monkeypatch):
    two.link()
    two.be(A)
    lose = [True]

    def send(url, env):
        out = two.send(url, env)
        if lose and lose.pop():
            raise peer_link.LinkError("unreachable", "lost on the way back")
        return out

    monkeypatch.setattr(peer_link, "_post", send)
    assert peer_link.rekey_due() == 0  # the answer was lost: A stays on day key 0
    assert two.links(A)[B]["tx_e"] == 0 and two.links(B)[A]["pending"] == 1
    assert peer_link.rekey_due() == 1  # tried again: B replaces the key that waited
    assert peer_link.call(B, "hello")
    assert two.links(B)[A]["tx_e"] == 1


# --- the listener ------------------------------------------------------------------------------------
@pytest.fixture
def listener(monkeypatch):
    monkeypatch.setattr(peer_listener, "_mesh", {})
    monkeypatch.setattr(firewall, "came_by_mesh", lambda ip: ip.startswith("100.") or ip.startswith("fd7a:"))

    def client(host="100.64.0.9"):
        return TestClient(peer_listener.app(), client=(host, 50000), raise_server_exceptions=False)

    return client


def test_the_listener_answers_nothing_outside_fed_v1(listener, two):
    c = listener()
    for method, path in (
        ("GET", "/"),
        ("GET", "/api/auth/login"),
        ("POST", "/api/auth/login"),
        ("GET", "/api/health"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
        ("POST", "/fed/v1/other"),
        ("GET", "/desktop"),
        ("POST", "/api/fleet/peer/call"),
    ):
        r = c.request(method, path)
        assert r.status_code == 404, (method, path, r.status_code)
    assert c.get("/fed/v1/call").status_code in (404, 405)


def test_the_listener_answers_only_the_tailnet_through_the_mesh(listener, two, monkeypatch):
    for host in ("192.0.2.7", "10.0.0.5", "127.0.0.1", "not-an-address"):
        r = listener(host).post(peer_link.CALL_PATH, json={})
        assert r.status_code == 403 and r.json()["error"] == "fed_not_tailnet", host
    monkeypatch.setattr(firewall, "came_by_mesh", lambda ip: False)  # in the range, but not through Tailscale
    assert listener("100.64.0.10").post(peer_link.CALL_PATH, json={}).json()["error"] == "fed_not_tailnet"


def test_the_listener_refuses_big_bodies_and_answers_sealed_calls(listener, two):
    c = listener()
    r = c.post(peer_link.CALL_PATH, content=b"{" + b" " * (peer_listener.MAX_BODY + 1) + b"}")
    assert r.status_code == 413
    assert c.post(peer_link.CALL_PATH, content=b"[1]").status_code == 400
    assert c.post(peer_link.CALL_PATH, json={}).status_code == 409  # off here
    two.link()
    two.be(A)
    rec = peer_link.link(B)
    env = peer_link.seal(peer_link._key(rec, 0), A, B, 7, 0, {"op": "hello", "args": {}})
    two.be(B)
    r = c.post(peer_link.CALL_PATH, json=env)
    assert r.status_code == 200
    two.be(A)
    assert peer_link._open(peer_link._key(rec, 0), r.json(), reply_to=env["n"])["name"] == "cellar"
    two.be(B)
    r = c.post(peer_link.CALL_PATH, json=env)
    assert r.status_code == 403 and r.json()["error"] == "fed_replay"


def test_the_listener_runs_only_while_the_switch_is_on(two, monkeypatch):
    started = []
    monkeypatch.setattr(peer_listener, "start", lambda port=8095: started.append(port) or True)
    monkeypatch.setattr(peer_listener, "stop", lambda: started.append("stop"))
    monkeypatch.setattr(firewall, "keep_current", lambda: started.append("rules") or False)
    federation.start_at_boot()
    assert started == ["stop"]
    out = federation.set_enabled(True, "sam")
    assert out["enabled"] is True and out["fingerprint"].startswith("kb-") and started[-2:] == [8095, "rules"]
    assert ("federation.on", f"this box's key: {out['fingerprint']}") in two.events
    federation.set_enabled(False, "sam")
    assert started[-2:] == ["stop", "rules"] and two.events[-1][0] == "federation.off"


def test_the_listener_binds_a_real_port_and_stops(two, monkeypatch):
    import socket

    monkeypatch.setattr(peer_listener, "start", REAL_START)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    two.on(A)
    assert peer_listener.start(port) is True and peer_listener.status()["listening"]
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            conn.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            assert b" 404 " in conn.recv(200)
    finally:
        peer_listener.stop()
    assert not peer_listener.running()


# --- the firewall ------------------------------------------------------------------------------------
def test_the_firewall_opens_8095_to_the_tailnet_only_and_only_while_on(two):
    st = firewall.cleaned({"enabled": True, "outside": dict.fromkeys(firewall.SERVICE_IDS, True)})
    assert "8095" not in firewall.ruleset(st, onlink=())  # off: the rules do not name it
    two.on(A)
    rules = firewall.ruleset(st, onlink=())
    lines = [line.strip() for line in rules.splitlines() if "8095" in line]
    assert lines == [
        # friends' tunnels (F3) on their own bridges reach the listener and nothing else
        'iifname "kbfed*" tcp dport { 8095 } accept  # federation: friends\' tunnels reach the listener',
        'iifname "tailscale*" ip saddr 100.64.0.0/10 tcp dport { 8095 } accept  # federation: the tailnet only',
        'iifname "tailscale*" ip6 saddr fd7a:115c:a1e0::/48 tcp dport { 8095 } accept  # federation: the tailnet only',
        "tcp dport { 8095 } drop  # federation: not from the home network or the outside",
    ]
    # before the home network's rules (fc00::/7 holds Tailscale's IPv6 range too), after the bridges'
    assert rules.index("dport { 8095 } drop") < rules.index("# the home network")
    assert rules.index('iifname { "docker0", "br-*" } drop') < rules.index("dport { 8095 }")
    assert "federation" not in firewall.SERVICE_IDS  # never one of the ticks for the outside


# --- keys after the install key changed ----------------------------------------------------------------
def test_reseal_keeps_every_key_usable(two):
    two.link()
    two.be(A)
    peer_link.rekey_due()
    before = two.links(A)[B]["link_key"]
    assert peer_link.reseal() >= 3  # the box key, the link key, the day keys
    assert two.links(A)[B]["link_key"] != before
    assert peer_link.call(B, "hello")["name"] == "cellar"
    assert peer_link.fingerprint()


# --- the routes --------------------------------------------------------------------------------------
def test_the_switch_route_is_off_by_default(client, auth_headers, two, monkeypatch):
    monkeypatch.setattr(peer_listener, "start", lambda port=8095: True)
    monkeypatch.setattr(firewall, "keep_current", lambda: False)
    r = client.get("/api/federation", headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["fingerprint"] == ""
    assert r.json()["port"] == 8095 and r.json()["links"] == []
    r = client.put("/api/federation", json={"enabled": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["fingerprint"].startswith("kb-")
    assert client.put("/api/federation", json={"enabled": False}, headers=auth_headers).json()["enabled"] is False


def test_the_sealed_routes_on_the_web_port(client, two):
    env = {"v": 1, "from": A, "to": B, "seq": 1, "e": 0, "n": "A" * 16, "c": "B" * 24}
    r = client.post("/api/fleet/peer/call", json=env)
    assert r.status_code == 409 and r.json()["error"] == "fed_off"  # off here: the pair keeps its tokens
    two.on(A)
    r = client.post("/api/fleet/peer/call", json=env)
    assert r.status_code == 403 and r.json()["error"] == "fed_not_linked"
    assert client.post("/api/fleet/peer/call", json={**env, "seq": -1}).status_code == 422
    offer = {"v": 1, "box_id": B, "box_pub": "A" * 44, "x_pub": "A" * 44, "sig": "A" * 88}
    assert client.post("/api/fleet/peer/link", json=offer).status_code == 401  # only with a pairing token


def test_no_key_reaches_the_status_the_log_or_the_security_log(two, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    two.link()
    two.be(A)
    peer_link.rekey_due()
    peer_link.call(B, "hello")
    secrets_kept = []
    for who in (A, B):
        two.be(who)
        ident = json.loads(open(peer_link.IDENTITY_FILE).read())  # noqa: SIM115
        secrets_kept.append(peer_link.secret_box.unseal(ident["key"]))
        for rec in two.links(who).values():
            secrets_kept.append(peer_link.secret_box.unseal(rec["link_key"]))
            secrets_kept += [peer_link.secret_box.unseal(k["k"]) for k in rec["keys"].values()]
    shown = json.dumps([peer_link.status(), federation.status()]) + caplog.text + json.dumps(two.events)
    assert secrets_kept and not any(s in shown for s in secrets_kept)
    assert "enc" not in json.dumps(peer_link.status())


def test_the_link_offer_route_needs_the_pairing_token_and_the_switch(client, two, tmp_path, monkeypatch):
    import hashlib

    from backend.services import fleet, fleet_buddy

    two.on(A, B)
    two.be(A)
    _private, offered = peer_link.offer(B)
    two.be(B)
    token_a, token_b = "a" * 43, "b" * 43
    state = {
        "box_id": B,
        "peers": {
            A: {
                "name": "attic",
                "address": "http://100.64.0.1:8082",
                "send": peer_link.secret_box.seal(token_b),
                "accept": hashlib.sha256(token_a.encode()).hexdigest(),
                "paired_at": 1.0,
                "offer_space": False,
            }
        },
    }
    monkeypatch.setattr(fleet, "STATE_FILE", str(tmp_path / "fleet-b.json"))
    (tmp_path / "fleet-b.json").write_text(json.dumps(state))
    bearer = {"Authorization": f"Bearer {fleet.TOKEN_PREFIX}{token_a}"}
    r = client.post("/api/fleet/peer/link", json={**offered, "box_id": "abcdefabcdefabcd"}, headers=bearer)
    assert r.status_code == 403  # not the box the token belongs to
    r = client.post("/api/fleet/peer/link", json=offered, headers=bearer)
    assert r.status_code == 200 and r.json()["box_id"] == B and len(r.json()["proof"]) == 64
    assert peer_link.link(A)["origin"] == "fleet" and peer_link.link(A)["grants"] == ["household"]
    assert fleet_buddy._op_buddy(A, {}, {}) == {
        "error": "The owner of that box hasn't allowed backups from this one yet."
    }
    assert "error" in fleet_buddy._op_buddy("abcdefabcdefabcd", {}, {})
    peer_link.set_switch(False)
    r = client.post("/api/fleet/peer/link", json=offered, headers=bearer)
    assert r.status_code == 409 and r.json()["error"] == "fed_off"


def test_what_the_other_box_said_when_it_refused(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    answers = []

    class Opener:
        def open(self, req, timeout):
            said = answers.pop(0)
            if isinstance(said, Exception):
                raise said

            class R(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            return R(json.dumps(said).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())

    def refused(code, body):
        return urllib.error.HTTPError("u", code, "no", {}, io.BytesIO(json.dumps(body).encode()))

    cases = [
        (refused(409, {"error": "fed_off"}), "off"),
        (refused(403, {"error": "fed_replay"}), "replay"),
        (refused(403, {"error": "fed_anything_else"}), "refused"),
        (refused(403, ["x"]), "refused"),
        (refused(404, {}), "old"),
        (urllib.error.HTTPError("u", 500, "no", {}, io.BytesIO(b"<html>")), "refused"),
        (urllib.error.URLError("down"), "unreachable"),
        ([1, 2], "refused"),
    ]
    for said, key in cases:
        answers.append(said)
        with pytest.raises(peer_link.LinkError) as e:
            peer_link._post("http://100.64.0.2:8095/fed/v1/call", {})
        assert e.value.key == key, said
    answers.append({"v": 1})
    assert peer_link._post("http://100.64.0.2:8095/fed/v1/call", {}) == {"v": 1}


def test_turning_it_on_while_another_program_holds_the_port_is_refused(client, auth_headers, two, monkeypatch):
    monkeypatch.setattr(peer_listener, "start", lambda port=8095: False)
    rules = []
    monkeypatch.setattr(firewall, "keep_current", lambda: rules.append(1) or False)
    r = client.put("/api/federation", json={"enabled": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "fed_port_taken"
    assert peer_link.enabled() is False and rules == []  # the firewall never named the port


def test_the_scheduler_looks_for_day_keys_once_an_hour_and_only_while_on(two, monkeypatch):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name) or True)
    monkeypatch.setattr(scheduler, "_REKEY", {"at": 0.0})
    scheduler._maybe_rekey_friends(10_000.0)
    assert "friends' day keys" not in ran  # off
    two.on(A)
    scheduler._maybe_rekey_friends(10_100.0)
    assert "friends' day keys" not in ran  # looked less than an hour ago
    scheduler._maybe_rekey_friends(10_000.0 + scheduler.REKEY_LOOK_SECS)
    assert ran == ["friends' day keys"]
    assert peer_link.rekey_due() == 0  # on, but no link yet
