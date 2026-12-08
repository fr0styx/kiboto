"""The WebDAV page and the family portal say it is the sign-in hours that keep a person out (not
that the account can't sign in), and a lost phone counts the family portal sessions it ended."""

import secrets
from datetime import datetime

import pytest

from backend import rate_limit, signin_hours, users_db
from backend.services import family_portal, lost_device, passkeys

NEVER = {"days": [0], "start": "00:00", "end": "00:01"}  # Monday, one minute


class _Tuesday(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 2, 0)  # a Tuesday, 02:00


def _kid(hours=NEVER):
    name = f"sam{secrets.token_hex(3)}"
    user = users_db.create_user(name, name, "GoodPass123!", role_id="share_user")
    if hours:
        users_db.update_user_profile(user["id"], signin_hours=hours)
    return users_db.get_user_by_id(user["id"])


def test_the_webdav_page_names_the_sign_in_hours(client, webdav_on, monkeypatch):
    monkeypatch.setattr(signin_hours, "datetime", _Tuesday)
    kid = _kid()
    r = client.post(
        "/webdav/auth/login", data={"username": kid["username"], "password": "GoodPass123!"}, follow_redirects=False
    )
    assert r.status_code == 403 and "sign-in hours" in r.text


@pytest.fixture
def portal(tmp_path, monkeypatch):
    monkeypatch.setattr(family_portal, "STATE_FILE", str(tmp_path / "family_portal.json"))
    monkeypatch.setattr(family_portal, "_SESSIONS", {})
    rate_limit.reset()
    yield family_portal
    rate_limit.reset()


def test_the_portal_says_its_the_sign_in_hours_and_counts_no_failure(client, portal, monkeypatch):
    from backend.api import portal as portal_api

    kid = _kid()
    portal.set_on(True)
    portal.allow(kid["id"], True)
    monkeypatch.setattr(signin_hours, "datetime", _Tuesday)
    monkeypatch.setattr(portal_api, "_same_site", lambda _r: None)
    monkeypatch.setattr(passkeys, "login_finish", lambda *_a, **_kw: (kid["id"], {}))
    hits = []
    monkeypatch.setattr(rate_limit, "hit", lambda *a, **_kw: hits.append(a))
    r = client.post("/portal/api/signin/finish", json={"ticket": "t" * 20, "credential": {}})
    assert r.status_code == 403 and "sign-in hours" in r.json()["detail"]
    assert r.headers[portal_api.REASON_HEADER] == "hours"
    assert hits == []  # the right passkey at the wrong hour is not a failed try


def test_the_portal_still_refuses_someone_not_allowed_as_before(client, portal, monkeypatch):
    from backend.api import portal as portal_api

    kid = _kid(hours=None)
    portal.set_on(True)
    monkeypatch.setattr(portal_api, "_same_site", lambda _r: None)
    monkeypatch.setattr(passkeys, "login_finish", lambda *_a, **_kw: (kid["id"], {}))
    r = client.post("/portal/api/signin/finish", json={"ticket": "t" * 20, "credential": {}})
    assert r.status_code == 401 and "can't use the family portal" in r.json()["detail"]
    assert portal_api.REASON_HEADER not in r.headers
    assert family_portal.outside_hours("") is False


@pytest.mark.parametrize("how", ["sign_out", "remove_passkeys"])
def test_a_lost_phone_counts_the_portal_session_it_ended(portal, how):
    kid = _kid(hours=None)
    token = family_portal.start_session(kid["id"])
    done = lost_device.carry_out(
        kid, sign_out=how == "sign_out", turn_off_two_step=False, remove_passkeys=how == "remove_passkeys"
    )
    assert family_portal.session_user(token) is None
    assert done["sessions_ended"] == 1


def test_ending_sessions_says_how_many_ended_elsewhere(portal, monkeypatch):
    kid = _kid(hours=None)
    family_portal.start_session(kid["id"])
    family_portal.start_session(kid["id"])
    monkeypatch.setattr(users_db, "_SESSIONS_ENDED_HOOKS", [family_portal.end_sessions, lambda _u: None])
    assert users_db.revoke_all_sessions_for_user(kid["id"]) == 2
    assert passkeys.forget_user(kid["id"]) == 0
