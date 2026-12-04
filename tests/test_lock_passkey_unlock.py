"""A passkey as the lock screen's second step signs in anew; the locked session it replaces ends then,
and only that one (backend/api/desktop_lock.py end_replaced_lock)."""

import pytest

from backend import users_db
from backend.services import passkeys
from tests.test_passkeys import HOST, FakeAuthenticator, _add


@pytest.fixture
def ann():
    if not users_db.get_user_by_username("lk_ann"):
        users_db.create_user("lk_ann", "Ann", "a-long-password-2", role_id="share_user")
    user = users_db.get_user_by_username("lk_ann")
    passkeys.forget_user(user["id"])
    users_db.disable_user_mfa(user["id"])
    yield user
    passkeys.forget_user(user["id"])


def _sign_in(client) -> str:
    r = client.post("/api/auth/login", json={"username": "lk_ann", "password": "a-long-password-2"})
    assert r.status_code == 200 and r.json()["status"] == "ok", r.text
    return r.json()["token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "host": HOST}


def _passkey_step(client, phone, mfa_token: str, token: str):
    opts = client.post("/api/auth/passkey/login/options", json={"mfa_token": mfa_token}, headers=_bearer(token))
    assert opts.status_code == 200, opts.text
    body = opts.json()
    return client.post(
        "/api/auth/passkey/login",
        json={"ticket": body["ticket"], "credential": phone.get(body["options"])},
        headers=_bearer(token),
    )


def test_a_passkey_unlock_ends_the_locked_session_it_replaces_and_no_other(client, ann, monkeypatch):
    from backend.api import desktop_lock

    said = []
    real = desktop_lock.log_security_event
    monkeypatch.setattr(desktop_lock, "log_security_event", lambda *a, **k: (said.append((a, k)), real(*a, **k)))
    locked = _sign_in(client)
    other = _sign_in(client)  # the same person in another browser
    phone = FakeAuthenticator()
    _add(ann, phone)
    assert client.post("/api/auth/lock", headers=_bearer(locked)).json()["locked"] is True
    assert client.post("/api/auth/lock", headers=_bearer(other)).json()["locked"] is True

    step = client.post("/api/auth/unlock", json={"password": "a-long-password-2"}, headers=_bearer(locked))
    assert step.status_code == 200 and step.json()["status"] == "mfa_required" and step.json()["passkey"] is True
    done = _passkey_step(client, phone, step.json()["mfa_token"], locked)
    assert done.status_code == 200 and done.json()["token"], done.text

    assert users_db.validate_user_session(locked) is None  # ended, not left to expire
    assert users_db.validate_user_session(done.json()["token"])["locked"] is False
    still = users_db.validate_user_session(other)
    assert still is not None and still["locked"] is True  # the other browser keeps its own lock
    assert any(
        a[0] == "auth.session.unlocked" and k["details"] == {"method": "passkey", "new_session": True} for a, k in said
    )


def test_a_passkey_sign_in_that_did_not_come_from_the_lock_screen_ends_nothing(client, ann):
    locked = _sign_in(client)
    phone = FakeAuthenticator()
    _add(ann, phone)
    client.post("/api/auth/lock", headers=_bearer(locked))
    # the password step of an ordinary sign-in gives a token without the lock screen's mark
    step = client.post("/api/auth/login", json={"username": "lk_ann", "password": "a-long-password-2"})
    assert step.json()["status"] == "mfa_required"
    done = _passkey_step(client, phone, step.json()["mfa_token"], locked)
    assert done.status_code == 200, done.text
    assert users_db.validate_user_session(locked)["locked"] is True


def test_end_locked_session_ends_only_a_locked_session_of_that_person(ann):
    from backend.auth import create_session

    token = create_session("lk_ann")
    assert users_db.end_locked_session(token, ann["id"]) is False  # not locked
    users_db.set_session_locked(token, True)
    assert users_db.end_locked_session(token, "someone-else") is False
    assert users_db.end_locked_session("", ann["id"]) is False
    assert users_db.end_locked_session(token, "") is False
    assert users_db.validate_user_session(token)["locked"] is True
    assert users_db.end_locked_session(token, ann["id"]) is True
    assert users_db.validate_user_session(token) is None


def test_the_lock_screens_token_is_marked_and_an_ordinary_one_is_not():
    from backend.api.auth import create_mfa_token, verify_mfa_token

    assert verify_mfa_token(create_mfa_token("u1", "ann", True, lock_screen=True))["ls"] == 1
    assert "ls" not in verify_mfa_token(create_mfa_token("u1", "ann", False))
