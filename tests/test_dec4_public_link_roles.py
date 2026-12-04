"""A public app link's "everyone with an account" means adult accounts (4 Dec): kids and guests get in
from outside only when picked by name. At home (an app's own Apps list, the gate at home) nothing
changes."""

from backend.services import app_access as aa

KID = {"id": "u-kid", "username": "kim", "scopes": ["shares:read"], "role": "kid", "groups": ["family"]}
GUEST = {"id": "u-guest", "username": "gus", "scopes": ["shares:read"], "role": "guest", "groups": []}
ADULT = {"id": "u-ann", "username": "ann", "scopes": ["shares:read"], "role": "share_user", "groups": ["family"]}
ADMIN = {"id": "u-admin", "username": "root", "scopes": ["*"], "role": "superadmin", "groups": []}


def outside(who):
    return {**who, "outside": True}


def test_everyone_through_a_public_link_lets_adults_in_but_not_kids_or_guests():
    who = {"mode": "everyone", "look_after": {}}
    assert aa.may_open(ADULT, outside(who))
    assert aa.may_open(ADMIN, outside(who))
    assert not aa.may_open(KID, outside(who))
    assert not aa.may_open(GUEST, outside(who))
    # at home "everyone" is still everyone (the app shows in a kid's own Apps)
    assert aa.may_open(KID, who) and aa.may_open(GUEST, who)


def test_from_outside_a_kid_or_guest_gets_in_only_when_picked_by_name():
    named = {"mode": "some", "people": ["u-kid", "u-guest"], "groups": [], "look_after": {}}
    assert aa.may_open(KID, outside(named)) and aa.may_open(GUEST, outside(named))
    by_group = {"mode": "some", "people": [], "groups": ["family"], "look_after": {}}
    assert not aa.may_open(KID, outside(by_group))  # a group is not a pick by name
    assert aa.may_open(ADULT, outside(by_group))
    assert aa.may_open(KID, by_group)  # at home the group still counts
    team = {"mode": "admins", "people": [], "groups": [], "look_after": {"people": ["u-kid"], "groups": []}}
    assert aa.may_open(KID, outside(team))  # named to look after it
    nobody = {"mode": "admins", "look_after": {}}
    assert not aa.may_open(KID, outside(nobody)) and not aa.may_open(ADULT, outside(nobody))


def test_the_funnel_gate_says_outside_and_the_gate_at_home_does_not(monkeypatch):
    monkeypatch.setattr(aa, "who", lambda name: {"mode": "everyone", "people": [], "groups": [], "look_after": {}})
    assert aa.gate_for("jellyfin", 10000).who()["outside"] is True
    assert aa.gate_for("jellyfin", 47120, home=True).who()["outside"] is False


def test_the_person_the_gate_keeps_carries_their_role(monkeypatch):
    monkeypatch.setattr("backend.services.people_groups.groups_of", lambda username: [])
    assert aa.person({"id": "u1", "username": "kim", "role_id": "kid"})["role"] == "kid"
    assert aa.person({"user_id": "u2", "username": "ann", "role": "share_user"})["role"] == "share_user"
    assert aa.person({"id": "u3", "username": "x"})["role"] == ""


def test_a_kid_signing_in_at_a_public_link_is_refused_and_signed_out(monkeypatch):
    revoked = []
    monkeypatch.setattr(aa, "_revoke", lambda token: revoked.append(token))
    monkeypatch.setattr(aa, "who", lambda name: {"mode": "everyone", "people": [], "groups": [], "look_after": {}})
    gate = aa.gate_for("jellyfin", 10000)
    form = {"ip": "203.0.113.9", "scheme": "https", "mfa_token": ""}
    res = gate.after_sign_in({"status": "ok", "token": "kid-token", "user": KID}, "en", "/", form)
    assert res.status_code == 403 and revoked == ["kid-token"]
    res = gate.after_sign_in({"status": "ok", "token": "ann-token", "user": ADULT}, "en", "/", form)
    assert res.status_code == 303 and revoked == ["kid-token"]
    gate.sessions.end_app("jellyfin", gate.hooks)
