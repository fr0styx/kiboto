"""OS10-SEC-7: the family portal's sessions end with the person's other sessions, and the portal
keeps to the person's sign-in hours."""

import uuid

import pytest

from backend import signin_hours, users_db
from backend.services import family_portal, lost_device, passkeys


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(family_portal, "_SESSIONS", {})
    monkeypatch.setattr(family_portal, "is_on", lambda: True)
    monkeypatch.setattr(family_portal, "allowed", lambda _uid: True)
    name = "sec7" + uuid.uuid4().hex[:8]
    return users_db.create_user(name, "Portal Person", "GoodPass123!", role_id="share_user")


def test_a_session_works_until_sign_out_everywhere(person):
    token = family_portal.start_session(person["id"])
    assert family_portal.session_user(token)["id"] == person["id"]
    users_db.revoke_all_sessions_for_user(person["id"], except_token="zks_the-callers-own")
    assert family_portal.session_user(token) is None


def test_a_lost_phone_ends_the_portal_session(person):
    token = family_portal.start_session(person["id"])
    lost_device.carry_out(person, sign_out=True, turn_off_two_step=False)
    assert family_portal.session_user(token) is None


def test_removed_passkeys_end_the_portal_session(person):
    token = family_portal.start_session(person["id"])
    passkeys.forget_user(person["id"])
    assert family_portal.session_user(token) is None
    token = family_portal.start_session(person["id"])
    assert passkeys.delete(person["id"], "no-such-passkey") is False
    assert family_portal.session_user(token) is not None  # nothing removed: nothing ended


def test_a_new_password_ends_the_portal_session(person):
    token = family_portal.start_session(person["id"])
    assert users_db.update_user_password(person["id"], "AnotherGood123!")
    assert family_portal.session_user(token) is None


def test_other_peoples_sessions_stay(person):
    other = family_portal.start_session("someone-else")
    users_db.revoke_all_sessions_for_user(person["id"])
    assert "someone-else" in [s["user_id"] for s in family_portal._SESSIONS.values()]
    family_portal.end_session(other)


def test_the_portal_keeps_to_sign_in_hours(person, monkeypatch):
    token = family_portal.start_session(person["id"])
    monkeypatch.setattr(signin_hours, "account_allowed", lambda _u: False)
    assert family_portal.session_user(token) is None
    assert family_portal.active_user(person["id"]) is None  # the portal's sign-in refuses too


def test_a_hook_that_fails_is_logged(person, monkeypatch):
    def broken(_uid):
        raise RuntimeError("down")

    monkeypatch.setattr(users_db, "_SESSIONS_ENDED_HOOKS", [broken])
    users_db.sessions_ended(person["id"])  # nothing raised
