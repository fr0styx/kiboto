"""SE-11 through the public gate itself: Kiboto's sign-in answer (the real JSON shape, role in
"role_id") goes through read_login and the Funnel gate, so a guest or kid account signing in at a
public link whose setting is "everyone with an account" is refused and signed out, and gets in when
picked by name. Adults are unchanged, the gate at home is unchanged, and a kept setting narrows on
read (no data is rewritten)."""

import pytest

from backend.services import app_access as aa

ROLES = {"kid": "u-kid", "guest": "u-guest", "share_user": "u-ann"}
FORM = {"ip": "203.0.113.9", "scheme": "https", "mfa_token": ""}


def login_answer(role):
    """Kiboto's /api/auth/login answer for a signed-in person of this role."""
    uid = ROLES[role]
    return {
        "token": f"tok-{uid}",
        "user": {"id": uid, "username": uid[2:], "role": role, "role_id": role, "scopes": ["shares:read"]},
    }


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    revoked = []
    monkeypatch.setattr(aa, "_revoke", lambda token: revoked.append(token))
    monkeypatch.setattr(aa, "_audit", lambda event, detail, actor: None)
    monkeypatch.setattr(aa, "_WHO", {})
    monkeypatch.setattr("backend.services.people_groups.groups_of", lambda username: ["family"])
    yield revoked
    aa.app_gate.SESSIONS.end_app("jellyfin", aa.hooks())


def kept(monkeypatch, who):
    """The app's kept setting, read through app_access.who as the gate reads it."""
    monkeypatch.setattr(aa.store, "record", lambda name: {"who": aa.store.clean_who(who), "look_after": {}})


def sign_in(role, home=False):
    gate = aa.gate_for("jellyfin", 47120 if home else 10000, home=home)
    res = aa.read_login(200, login_answer(role))
    return gate.after_sign_in(res, "en", "/", FORM).status_code


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_everyone_at_a_public_link_refuses_kids_and_guests_and_signs_them_out(monkeypatch, quiet, role):
    kept(monkeypatch, {"mode": "everyone"})
    assert sign_in(role) == 403
    assert quiet == [f"tok-{ROLES[role]}"]


def test_everyone_at_a_public_link_still_lets_adults_in(monkeypatch, quiet):
    kept(monkeypatch, {"mode": "everyone"})
    assert sign_in("share_user") == 303
    assert quiet == []


def test_an_old_plain_everyone_setting_narrows_on_read(monkeypatch):
    kept(monkeypatch, "everyone")  # how settings were kept before the dict
    assert sign_in("guest") == 403 and sign_in("kid") == 403 and sign_in("share_user") == 303


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_kids_and_guests_picked_by_name_get_in_through_the_public_gate(monkeypatch, role):
    kept(monkeypatch, {"mode": "some", "people": [ROLES[role]], "groups": []})
    assert sign_in(role) == 303


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_a_group_pick_is_not_a_pick_by_name_at_the_public_gate(monkeypatch, role):
    kept(monkeypatch, {"mode": "some", "people": [], "groups": ["family"]})
    assert sign_in(role) == 403
    assert sign_in("share_user") == 303


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_the_gate_at_home_keeps_everyone_as_everyone(monkeypatch, role):
    kept(monkeypatch, {"mode": "everyone"})
    assert sign_in(role, home=True) == 303


def test_a_kid_session_ends_when_the_name_pick_becomes_everyone(monkeypatch, quiet):
    kept(monkeypatch, {"mode": "some", "people": ["u-kid"], "groups": []})
    gate = aa.gate_for("jellyfin", 10000)
    user = aa.read_login(200, login_answer("kid"))["user"]
    token = gate.sessions.new("jellyfin", "tok-u-kid", user)
    assert gate.sessions.get(token, "jellyfin", gate.who(), gate.hooks) == user
    kept(monkeypatch, {"mode": "everyone"})
    monkeypatch.setattr(aa, "_WHO", {})
    assert gate.sessions.get(token, "jellyfin", gate.who(), gate.hooks) is None
    assert quiet == ["tok-u-kid"]
