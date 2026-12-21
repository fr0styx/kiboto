"""Several Kiboto boxes from one place (ADR 0030), batch M1: the switch "Manage several boxes", the
grants watch and manage (given only by the managed box, only to the household's own boxes), Pause,
peer_link.allowed() no longer letting `household` imply them, household calls only from home or the
tailnet, and the managed box's routes.

Two boxes live in one test, as in tests/test_fed1_peer_link.py: `be` switches whose files the code
reads, and a call to the other box runs that box's code on its own files."""

import json
import threading

import pytest

from backend.services import boxes, firewall, peer_link, peer_listener

A, B = "1111111111111111", "eeeeeeeeeeeeeeee"  # B is the managed box in most tests
URL = {A: "http://100.64.0.1:8082", B: "http://100.64.0.2:8082"}
PASSWORD = "admin"  # tests/conftest.py's administrator


class Two:
    def __init__(self, tmp_path, monkeypatch):
        self.dirs = {b: tmp_path / b for b in (A, B)}
        self.me = A
        self.events: list[tuple[str, str]] = []
        for name in ("SETTINGS_FILE", "BOXES_FILE", "IDENTITY_FILE", "LINKS_FILE", "PINS_FILE"):
            monkeypatch.setattr(peer_link, name, getattr(peer_link, name))
        monkeypatch.setattr(peer_link, "ID_SOURCE", [lambda: self.me])
        monkeypatch.setattr(peer_link, "audit", lambda event, detail, actor: self.events.append((event, detail)))
        monkeypatch.setattr(peer_link, "_post", self.send)
        monkeypatch.setattr(peer_link, "my_name", lambda: "attic" if self.me == A else "cellar")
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
        peer_link._next.clear()
        peer_link._reserved.clear()

    def boxes_on(self, *who):
        here = self.me
        for b in who:
            self.be(b)
            boxes.set_enabled(True, "sam")
        self.be(here)

    def friends_on(self, *who):
        """Friends' Kiboto on: a friend's box is linked only while it is (fix5-1)."""
        here = self.me
        for b in who:
            self.be(b)
            peer_link.set_switch(True)
        self.be(here)

    def send(self, url, envelope):
        target = A if url.startswith(URL[A]) else B
        caller = self.me
        self.be(target)
        try:
            return peer_link.answer_call(envelope, "100.64.0.9")
        finally:
            self.be(caller)

    def link(self, origin="fleet", grants=("household",)):
        """Links A and B as fleet.link_up does (origin and grants as given), with Manage several boxes on
        both (either switch lets a link be made)."""
        self.boxes_on(A, B)
        self.be(A)
        private, offered = peer_link.offer(B)
        record = {"path": "/api/fleet/peer/call", "grants": list(grants), "origin": origin}
        self.be(B)
        said = peer_link.answer(A, offered, b"b" * 32, b"p" * 32, name="attic", url=URL[A], **record)
        self.be(A)
        peer_link.finish(B, private, offered, said, b"b" * 32, b"p" * 32, name="cellar", url=URL[B], **record)

    def links(self, who):
        return json.loads((self.dirs[who] / "federation" / "links.json").read_text())

    def write_link(self, who, peer, **change):
        """Changes a link record by hand, as an edited file or a bug would."""
        data = self.links(who)
        data[peer].update(change)
        (self.dirs[who] / "federation" / "links.json").write_text(json.dumps(data))


@pytest.fixture
def two(tmp_path, monkeypatch):
    return Two(tmp_path, monkeypatch)


@pytest.fixture
def ops(monkeypatch):
    """Two made-up operations needing watch and manage (M2 and M3 add the real ones)."""
    ran: list[str] = []
    monkeypatch.setitem(peer_link.OPS, "test.look", (lambda peer, args, rec: ran.append("look") or {"ok": 1}, "watch"))
    monkeypatch.setitem(peer_link.OPS, "test.act", (lambda peer, args, rec: ran.append("act") or {"ok": 1}, "manage"))
    monkeypatch.setitem(peer_link.OPS, "test.space", (lambda peer, args, rec: {"ok": 1}, "backups"))
    return ran


def _refused(two, op):
    two.be(A)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.call(B, op)
    return e.value


# --- the switch ----------------------------------------------------------------------------------
def test_off_by_default_and_nothing_is_made(two):
    two.be(B)
    assert peer_link.boxes_enabled() is False and peer_link.enabled() is False
    out = boxes.status()
    assert out == {"enabled": False, "fingerprint": "", "limit": 8, "boxes": []}
    assert not (two.dirs[B] / "boxes.json").exists() and not (two.dirs[B] / "federation").exists()


def test_the_switch_alone_links_boxes_but_never_opens_port_8095(two, monkeypatch):
    started = []
    monkeypatch.setattr(peer_listener, "start", lambda port=8095: started.append(port) or True)
    two.be(B)
    out = boxes.set_enabled(True, "sam", "192.0.2.5")
    assert out["enabled"] is True and out["fingerprint"].startswith("kb-")  # the box key was made
    assert peer_link.enabled() is True and peer_link.friends_enabled() is False
    assert peer_listener.start_if_enabled() is False and started == []
    assert firewall.tailnet_only()["federation"][1] is False  # the firewall names no port for it
    assert peer_link.status()["enabled"] is False  # Friends' Kiboto stays off
    assert json.loads((two.dirs[B] / "boxes.json").read_text()) == {"enabled": True}
    boxes.set_enabled(True, "sam")  # again: nothing new to log
    boxes.set_enabled(False, "sam")
    assert peer_link.enabled() is False


def test_turning_it_on_and_off_is_in_the_security_log(two, monkeypatch):
    seen = []
    monkeypatch.setattr(boxes, "audit", lambda event, actor, ip, **d: seen.append((event, actor, ip)))
    two.be(B)
    boxes.set_enabled(True, "sam", "192.0.2.5")
    boxes.set_enabled(False, "sam", "192.0.2.5")
    assert seen == [("boxes.on", "sam", "192.0.2.5"), ("boxes.off", "sam", "192.0.2.5")]


# --- an existing RES-9 pair gains nothing on upgrade ------------------------------------------------
def test_an_existing_res9_pair_gains_nothing_on_upgrade(two, ops):
    """A pair that moved onto the sealed link in F1 holds `household` only: it keeps the summary and
    backup space it had, and gets neither watch nor manage, with the switch off or on."""
    two.link(origin="fleet", grants=("household",))
    rec = two.links(B)[A]
    assert rec["grants"] == ["household"] and "paused" not in rec
    for on in (False, True):
        two.be(B)
        boxes.set_enabled(on, "sam")
        two.be(A)
        boxes.set_enabled(True, "sam")  # the caller's side must be on to call at all
        assert peer_link.allowed(rec, "watch") is False and peer_link.allowed(rec, "manage") is False
        assert peer_link.allowed(rec, "backups") is True and peer_link.allowed(rec, "sharing") is True
        assert peer_link.allowed(rec, "known") is True
        if on:
            assert "does not allow" in str(_refused(two, "test.look"))
            assert "does not allow" in str(_refused(two, "test.act"))
            assert peer_link.call(B, "test.space") == {"ok": 1}
    assert ops == []
    two.be(B)
    listed = boxes.status()["boxes"]
    assert [(b["id"], b["watch"], b["manage"], b["paused"]) for b in listed] == [(A, False, False, False)]


def test_household_no_longer_implies_a_need_it_does_not_name(two):
    rec = {"grants": ["household"], "origin": "fleet"}
    assert peer_link.allowed(rec, "something_later") is False
    assert peer_link.allowed({"grants": ["something_later"], "origin": "fleet"}, "something_later") is True


def test_pairing_never_brings_watch_or_manage(two):
    two.link(origin="fleet", grants=("household", "watch", "manage"))
    assert two.links(B)[A]["grants"] == ["household"] and two.links(A)[B]["grants"] == ["household"]


# --- friends never ------------------------------------------------------------------------------------
def test_a_friends_box_can_never_be_given_watch_or_manage(two, ops):
    two.friends_on(A, B)
    two.link(origin="federation", grants=("sharing",))
    two.be(B)
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.set_box_grants(A, True, True, False)
    assert e.value.key == "not_household"
    assert boxes.status()["boxes"] == []  # not even listed
    # a hand-edited file (or a bug) that gives it anyway is still refused on every call
    two.write_link(B, A, grants=["sharing", "watch", "manage"])
    rec = two.links(B)[A]
    assert peer_link.allowed(rec, "watch") is False and peer_link.allowed(rec, "manage") is False
    assert "does not allow" in str(_refused(two, "test.act"))
    assert ops == []
    for origin in ("friend", "", None):
        assert peer_link.allowed({**rec, "origin": origin}, "manage") is False


# --- giving, taking, pausing ------------------------------------------------------------------------
def test_give_pause_take_and_the_switch(two, ops):
    two.link()
    two.be(B)
    boxes.set_grants(A, True, True, False, "sam")
    assert sorted(two.links(B)[A]["grants"]) == ["household", "manage", "watch"]
    two.be(A)
    assert peer_link.call(B, "test.look") == {"ok": 1} and peer_link.call(B, "test.act") == {"ok": 1}
    two.be(B)
    out = boxes.set_grants(A, True, True, True, "sam")  # Pause: managing stops at once, watching stays
    assert out["boxes"][0]["paused"] is True
    assert "does not allow" in str(_refused(two, "test.act"))
    assert peer_link.call(B, "test.look") == {"ok": 1}
    two.be(B)
    boxes.set_grants(A, True, True, False, "sam")  # resumed
    two.be(A)
    assert peer_link.call(B, "test.act") == {"ok": 1}
    two.be(B)
    boxes.set_enabled(False, "sam")  # the switch off on the managed box: both refused at once
    rec = two.links(B)[A]
    assert peer_link.allowed(rec, "watch") is False and peer_link.allowed(rec, "manage") is False
    boxes.set_enabled(True, "sam")
    boxes.set_grants(A, False, False, False, "sam")  # taken back
    assert two.links(B)[A]["grants"] == ["household"]
    assert "does not allow" in str(_refused(two, "test.look"))
    assert ops == ["look", "act", "look", "act"]


def test_nothing_is_given_while_the_switch_is_off_but_taking_back_works(two):
    two.link()
    two.be(B)
    boxes.set_grants(A, True, False, False, "sam")
    boxes.set_enabled(False, "sam")
    with pytest.raises(peer_link.LinkError) as e:
        boxes.set_grants(A, True, True, False, "sam")
    assert e.value.key == "off"
    boxes.set_grants(A, False, False, False, "sam")
    assert two.links(B)[A]["grants"] == ["household"]
    with pytest.raises(peer_link.LinkError) as e:
        peer_link.set_box_grants("abcdefabcdefabcd", False, False, False)
    assert e.value.key == "not_linked"


def test_paused_is_kept_only_with_manage(two):
    two.link()
    two.be(B)
    boxes.set_grants(A, True, False, True, "sam")
    assert two.links(B)[A]["paused"] is False


def test_at_most_eight_boxes_watch_or_manage_one(two):
    two.link()
    two.be(B)
    data = two.links(B)
    for i in range(8):
        data[f"{i:016x}"] = {"name": f"box {i}", "origin": "fleet", "grants": ["household", "watch"]}
    (two.dirs[B] / "federation" / "links.json").write_text(json.dumps(data))
    with pytest.raises(peer_link.LinkError) as e:
        boxes.set_grants(A, True, False, False, "sam")
    assert e.value.key == "too_many"
    boxes.set_grants(f"{0:016x}", False, False, False, "sam")  # one taken back: room again
    boxes.set_grants(A, True, False, False, "sam")
    assert "watch" in two.links(B)[A]["grants"]


def test_widens_names_what_needs_a_superadmin():
    plain = {"grants": ["household"]}
    assert boxes.widens(plain, True, False, False) and boxes.widens(plain, False, True, False)
    assert not boxes.widens(plain, False, False, False)
    given = {"grants": ["household", "watch", "manage"], "paused": False}
    assert not boxes.widens(given, True, True, True) and not boxes.widens(given, False, False, False)
    paused = {**given, "paused": True}
    assert boxes.widens(paused, True, True, False)  # managing again after a pause
    assert not boxes.widens(paused, True, True, True) and not boxes.widens(paused, True, False, False)


def test_each_change_is_logged_with_the_box_and_giving_alerts_the_administrators(two, monkeypatch):
    seen = []
    monkeypatch.setattr(boxes, "audit", lambda event, actor, ip, **d: seen.append((event, d)))
    two.link()
    two.be(B)
    boxes.set_grants(A, True, True, False, "sam", "192.0.2.5")
    boxes.set_grants(A, True, True, True, "sam")
    boxes.set_grants(A, True, True, False, "sam")
    boxes.set_grants(A, False, False, False, "sam")
    names = [e for e, _ in seen if e not in ("boxes.on", "boxes.off")]
    assert names == [
        "boxes.manage_given",
        "boxes.manage_given",
        "boxes.paused",
        "boxes.resumed",
        "boxes.manage_taken",
        "boxes.manage_taken",
    ]
    seen = [(e, d) for e, d in seen if e not in ("boxes.on", "boxes.off")]
    assert seen[0][1]["name"] == "attic" and seen[0][1]["fingerprint"].startswith("kb-")
    assert {d["grant"] for e, d in seen if e == "boxes.manage_given"} == {"watch", "manage"}
    from backend.services import security_alerts

    assert security_alerts.ALERT_EVENTS["boxes.manage_given"][1] == "warning"


def test_the_security_log_line_names_the_box_and_no_key(two, monkeypatch):
    from backend.services import security_alerts
    from backend.users_db import query_security_audit_logs

    monkeypatch.setattr(security_alerts, "maybe_alert", lambda *a, **k: False)
    two.link()
    two.be(B)
    boxes.set_grants(A, True, False, False, "sam", "192.0.2.5")
    lines = [r for r in query_security_audit_logs(limit=500) if r.get("event_type") == "boxes.manage_given"]
    assert lines
    text = json.dumps(lines)
    assert "attic" in text and "link_key" not in text and two.links(B)[A]["link_key"] not in text


# --- household calls only from home or the tailnet -------------------------------------------------
def test_only_a_link_given_watch_or_manage_is_held_to_home_and_the_tailnet(two):
    two.link()
    two.be(B)
    assert peer_link.answered_from_anywhere(A) is True  # as before the upgrade
    assert peer_link.answered_from_anywhere("abcdefabcdefabcd") is True  # unknown: the link refuses it
    boxes.set_grants(A, True, False, False, "sam")
    assert peer_link.answered_from_anywhere(A) is False
    boxes.set_grants(A, False, False, False, "sam")
    assert peer_link.answered_from_anywhere(A) is True


def test_home_or_tailnet(monkeypatch):
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda a: a == "100.64.0.9")
    monkeypatch.setattr(firewall, "is_home", lambda a, *x, **k: a.startswith("192.168."))
    assert boxes.from_home_or_tailnet("100.64.0.9") and boxes.from_home_or_tailnet("192.168.1.4")
    assert not boxes.from_home_or_tailnet("203.0.113.7")

    def broken(a, *x, **k):
        raise OSError("no route table")

    monkeypatch.setattr(firewall, "is_home", broken)
    assert boxes.from_home_or_tailnet("203.0.113.7") is False


def test_the_web_port_refuses_a_managed_link_from_outside_before_opening(client, two, monkeypatch):
    two.link()
    two.be(B)
    opened = []
    real = peer_link.answer_call
    monkeypatch.setattr(peer_link, "answer_call", lambda env, ip: opened.append(ip) or real(env, ip))
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: False)
    env = {"v": 1, "from": A, "to": B, "seq": 1, "e": 0, "n": "A" * 16, "c": "B" * 24}
    r = client.post("/api/fleet/peer/call", json=env)
    assert r.status_code == 403 and r.json()["error"] == "fed_bad_message"  # no grant: as before
    assert len(opened) == 1
    boxes.set_grants(A, False, True, False, "sam")
    r = client.post("/api/fleet/peer/call", json={**env, "seq": 2})
    assert r.status_code == 403 and r.json()["error"] == "fed_outside" and len(opened) == 1
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: True)
    r = client.post("/api/fleet/peer/call", json={**env, "seq": 3})
    assert r.json()["error"] == "fed_bad_message" and len(opened) == 2  # opened (and refused: a made-up text)


def test_the_calling_box_understands_the_refusal():
    assert "outside" in peer_link.THEIR_REASONS


# --- the routes ---------------------------------------------------------------------------------------
def _confirm(client, headers, target):
    r = client.post("/api/confirmations", json={"action": "boxes.give_manage", "target": target}, headers=headers)
    assert r.status_code == 200, r.text
    return {**headers, "X-Confirm-Token": r.json()["token"]}


def test_the_routes_off_by_default_and_the_switch_asks_the_password(client, auth_headers, two):
    two.be(B)
    r = client.get("/api/boxes/managers", headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["can_give"] is True
    r = client.post("/api/boxes/switch", json={"enabled": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    r = client.post("/api/boxes/switch", json={"enabled": True, "current_password": "wrong one"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"
    assert peer_link.boxes_enabled() is False
    r = client.post("/api/boxes/switch", json={"enabled": True, "current_password": PASSWORD}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is True
    r = client.post("/api/boxes/switch", json={"enabled": False}, headers=auth_headers)  # off: no password
    assert r.status_code == 200 and r.json()["enabled"] is False


@pytest.mark.real_confirmations
def test_giving_needs_the_password_and_a_confirmation_taking_back_does_not(client, auth_headers, two):
    two.link()
    two.be(B)
    url = f"/api/boxes/managers/{A}"
    give = {"watch": True, "manage": True}
    r = client.post(url, json=give, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    r = client.post(url, json={**give, "current_password": "nope"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"
    r = client.post(url, json={**give, "current_password": PASSWORD}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "boxes.give_manage" and r.json()["target"] == "attic"
    assert two.links(B)[A]["grants"] == ["household"]
    r = client.post(url, json={**give, "current_password": PASSWORD}, headers=_confirm(client, auth_headers, "attic"))
    assert r.status_code == 200, r.text
    assert [(b["watch"], b["manage"]) for b in r.json()["boxes"]] == [(True, True)]
    r = client.post(url, json={**give, "paused": True}, headers=auth_headers)  # Pause: at once
    assert r.status_code == 200 and r.json()["boxes"][0]["paused"] is True
    r = client.post(url, json=give, headers=auth_headers)  # managing again is giving again
    assert r.status_code == 409
    r = client.post(url, json={"watch": False, "manage": False}, headers=auth_headers)  # taken back: at once
    assert r.status_code == 200 and r.json()["boxes"][0]["manage"] is False


def test_the_routes_refuse_friends_unknown_boxes_and_giving_while_off(client, auth_headers, two):
    two.friends_on(A, B)
    two.link(origin="federation", grants=())
    two.be(B)
    r = client.post(f"/api/boxes/managers/{A}", json={"watch": True, "manage": False}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "boxes_not_household"
    r = client.post(
        "/api/boxes/managers/abcdefabcdefabcd", json={"watch": False, "manage": False}, headers=auth_headers
    )
    assert r.status_code == 404 and r.json()["error"] == "boxes_not_linked"
    r = client.post("/api/boxes/managers/nope", json={"watch": False, "manage": False}, headers=auth_headers)
    assert r.status_code == 404
    two.write_link(B, A, origin="fleet")
    boxes.set_enabled(False, "sam")
    r = client.post(f"/api/boxes/managers/{A}", json={"watch": True, "manage": False}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "boxes_off"


def test_a_link_error_from_the_setter_is_said(client, auth_headers, two, monkeypatch):
    two.link()
    two.be(B)

    def full(*a, **k):
        raise peer_link.LinkError("too_many", "At most 8 boxes may watch or manage this one.")

    monkeypatch.setattr(boxes, "set_grants", full)
    r = client.post(f"/api/boxes/managers/{A}", json={"watch": False, "manage": False}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "boxes_too_many"


def test_only_a_superadmin_signed_in_as_a_person_gives(monkeypatch):
    from backend.api import boxes as boxes_api
    from backend.auth import AuthenticatedPrincipal
    from backend.errors import ApiError
    from backend.passwords import hash_password

    users = {"u1": {"id": "u1", "role_id": "storage_admin", "status": "active", "password_hash": hash_password("pw")}}
    monkeypatch.setattr("backend.users_db.get_user_by_id", lambda uid: users.get(uid))
    person = AuthenticatedPrincipal({"user_id": "u1", "username": "sam", "role_id": "storage_admin"})
    with pytest.raises(ApiError) as e:
        boxes_api._check_password(person, "pw", True)
    assert e.value.status_code == 403 and e.value.error == "boxes_superadmin_only"
    boxes_api._check_password(person, "pw", False)  # the switch: any administrator with their password
    token = AuthenticatedPrincipal({"user_id": "u1", "username": "sam", "is_api_token": True})
    with pytest.raises(ApiError) as e:
        boxes_api._check_password(token, "pw", False)
    assert e.value.error == "session_required"
    users["u1"]["status"] = "disabled"
    with pytest.raises(ApiError) as e:
        boxes_api._check_password(person, "pw", False)
    assert e.value.error == "reauth_failed"


def test_wrong_passwords_are_counted_and_then_held(monkeypatch):
    from backend.api import boxes as boxes_api
    from backend.auth import AuthenticatedPrincipal
    from backend.errors import ApiError
    from backend.passwords import hash_password
    from backend.services import login_lockout

    users = {"u2": {"id": "u2", "role_id": "superadmin", "status": "active", "password_hash": hash_password("pw")}}
    monkeypatch.setattr("backend.users_db.get_user_by_id", lambda uid: users.get(uid))
    monkeypatch.setattr(login_lockout, "remaining", lambda key, from_home=False: 30 if key == "boxes:u2" else 0)
    person = AuthenticatedPrincipal({"user_id": "u2", "username": "sam", "role_id": "superadmin"})
    with pytest.raises(ApiError) as e:
        boxes_api._check_password(person, "pw", True)
    assert e.value.status_code == 429


def test_no_password_reaches_the_log_the_security_log_or_an_answer(client, auth_headers, two, caplog):
    import logging

    from backend.users_db import query_security_audit_logs

    caplog.set_level(logging.DEBUG)
    secret = "Not-The-Password-7731"
    two.link()
    two.be(B)
    r = client.post(
        f"/api/boxes/managers/{A}",
        json={"watch": True, "manage": False, "current_password": secret},
        headers=auth_headers,
    )
    r2 = client.post("/api/boxes/switch", json={"enabled": True, "current_password": secret}, headers=auth_headers)
    shown = r.text + r2.text + caplog.text + json.dumps(query_security_audit_logs(limit=500))
    assert secret not in shown


def test_giving_sends_the_administrators_a_security_alert(two, monkeypatch):
    sent = []
    done = threading.Event()

    def record(*a, **k):
        sent.append((a, k))
        done.set()

    monkeypatch.setattr("backend.services.notifications.send_notification", record)
    two.link()
    two.be(B)
    boxes.set_grants(A, False, True, False, "sam", "192.0.2.5")
    assert done.wait(5)
    title, message = sent[0][0][:2]
    assert "may now see or manage" in title and "attic" in message
    assert sent[0][1]["text"]["params"]["what"]
