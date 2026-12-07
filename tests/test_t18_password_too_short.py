"""A too-short password says so, in the reader's language: the request models no longer refuse it
first with the generic 422 "Some details are not valid" (VM trial 18). password_problem's sentence
carries text {"msg_key": "srv.pw_too_short", "params": {"n": 8}}, which the page words in its language."""

from backend import config

TOO_SHORT = {"msg_key": "srv.pw_too_short", "params": {"n": config.MIN_PASSWORD_LENGTH}}


def _too_short(r):
    body = r.json()
    assert r.status_code == 400, r.text
    assert body["error"] == "weak_password"
    assert body["text"] == TOO_SHORT
    assert "at least" in body["detail"]


def test_accepting_an_invite_with_a_short_password_says_it_is_too_short(client, auth_headers):
    made = client.post("/api/invites", json={"role_id": "kid", "days": 3}, headers=auth_headers)
    assert made.status_code == 200, made.text
    r = client.post(f"/api/invite/{made.json()['token']}/accept", json={"username": "sam", "password": "short"})
    _too_short(r)


def test_choosing_your_own_password_at_first_sign_in_says_it_is_too_short(client, auth_headers):
    me = client.get("/api/auth/me", headers=auth_headers).json()
    r = client.post(
        f"/api/users/{me['id']}/password",
        json={"new_password": "short", "current_password": "admin"},
        headers=auth_headers,
    )
    _too_short(r)


def test_a_new_person_with_a_short_password_is_told_why(client, auth_headers):
    r = client.post(
        "/api/users",
        json={"username": "sam", "password": "short", "role_id": "share_user"},
        headers=auth_headers,
    )
    _too_short(r)


def test_a_missing_password_is_still_a_validation_error(client):
    r = client.post("/api/invite/not-a-real-token/accept", json={"username": "sam"})
    assert r.status_code == 422
