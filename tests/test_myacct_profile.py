"""My account: a person changes their own display name and e-mail address (the e-mail with their
current password); kids their name only, guests nothing; the sign-in name stays an administrator's."""

import pytest

from backend.api import my_profile
from backend.users_db import create_user, get_user_by_username, users_db_session

PASSWORD = "GoodPass123!"


def _login(client, username, role_id="share_user", email=""):
    if not get_user_by_username(username):
        create_user(username, username.title(), PASSWORD, role_id=role_id, email=email)
    r = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _security_events(kind):
    with users_db_session(None, readonly=True) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM security_audit_log WHERE event_type = ?", (kind,))]


def test_an_adult_changes_their_name_freely_and_their_email_with_their_password(client):
    headers = _login(client, "pr_ana", email="old@example.org")
    r = client.put("/api/auth/me/profile", json={"display_name": "  Ana Lima  "}, headers=headers)
    assert r.status_code == 200 and r.json()["changed"] == ["display_name"]
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["display_name"] == "Ana Lima" and me["email"] == "old@example.org" and me["username"] == "pr_ana"

    r = client.put(
        "/api/auth/me/profile", json={"display_name": "Ana Lima", "email": "new@example.org"}, headers=headers
    )
    assert r.status_code == 403 and r.json()["error"] == "invalid_credentials"
    r = client.put(
        "/api/auth/me/profile",
        json={"display_name": "Ana Lima", "email": "new@example.org", "current_password": "wrong"},
        headers=headers,
    )
    assert r.status_code == 403
    assert get_user_by_username("pr_ana")["email"] == "old@example.org"
    r = client.put(
        "/api/auth/me/profile",
        json={"display_name": "Ana Lima", "email": " new@example.org ", "current_password": PASSWORD},
        headers=headers,
    )
    assert r.status_code == 200 and r.json()["changed"] == ["email"]
    assert get_user_by_username("pr_ana")["email"] == "new@example.org"
    # the same address again needs no password; clearing it does
    assert (
        client.put(
            "/api/auth/me/profile", json={"display_name": "Ana Lima", "email": "new@example.org"}, headers=headers
        ).status_code
        == 200
    )
    assert (
        client.put("/api/auth/me/profile", json={"display_name": "Ana Lima", "email": ""}, headers=headers).status_code
        == 403
    )
    events = _security_events("user.profile.changed")
    assert events and all("example.org" not in (e.get("details_json") or "") for e in events)  # no address in the log


def test_wrong_passwords_lock_the_email_change_for_a_while(client):
    headers = _login(client, "pr_bo")
    body = {"display_name": "Bo", "email": "bo@example.org", "current_password": "nope"}
    codes = [client.put("/api/auth/me/profile", json=body, headers=headers).status_code for _ in range(12)]
    assert 429 in codes
    r = client.put("/api/auth/me/profile", json={**body, "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    "name, ok",
    [
        ("Kai", True),
        ("", False),
        ("   ", False),
        ("x" * 65, False),
        ("x" * 64, True),
        ("Bad\x07Bell", False),
        ("Evil‮txt.exe", False),
        ("Zoë 李", True),
    ],
    ids=["plain", "empty", "spaces", "too-long", "longest", "control", "direction", "letters"],
)
def test_a_display_name_is_one_to_sixty_four_plain_characters(client, name, ok):
    headers = _login(client, "pr_cy")
    r = client.put("/api/auth/me/profile", json={"display_name": name}, headers=headers)
    assert (r.status_code == 200) is ok, r.text
    if not ok:
        assert r.json()["error"] == "bad_name"


def test_a_badly_formed_email_is_refused():
    for bad in ("plain", "a@b", "a b@c.de", "@c.de", "a@.de", "a@c.d"):
        assert not my_profile.email_ok(bad), bad
    for good in ("", "a@c.de", "first.last+tag@sub.example.org"):
        assert my_profile.email_ok(good), good


def test_a_kid_changes_their_name_but_not_their_email(client):
    headers = _login(client, "pr_kid", role_id="kid")
    assert client.put("/api/auth/me/profile", json={"display_name": "Captain"}, headers=headers).status_code == 200
    r = client.put(
        "/api/auth/me/profile",
        json={"display_name": "Captain", "email": "k@example.org", "current_password": PASSWORD},
        headers=headers,
    )
    assert r.status_code == 403 and r.json()["error"] == "kid_email"


def test_guests_and_api_tokens_change_nothing(client, auth_headers):
    guest = _login(client, "pr_gus", role_id="guest")
    r = client.put("/api/auth/me/profile", json={"display_name": "New"}, headers=guest)
    assert r.status_code == 403 and r.json()["error"] == "guest"
    assert get_user_by_username("pr_gus")["display_name"] == "Pr_Gus"
    tok = client.post("/api/tokens", json={"name": "t", "scopes": ["*"]}, headers=auth_headers).json()["token"]
    r = client.put("/api/auth/me/profile", json={"display_name": "Bot"}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403 and r.json()["error"] == "session_required"


def test_the_people_route_no_longer_changes_a_non_admins_own_name_or_email(client, auth_headers):
    guest = _login(client, "pr_gia", role_id="guest", email="g@example.org")
    uid = get_user_by_username("pr_gia")["id"]
    r = client.put(f"/api/users/{uid}", json={"email": "other@example.org"}, headers=guest)
    assert r.status_code == 403 and r.json()["error"] == "use_my_account"
    r = client.put(f"/api/users/{uid}", json={"display_name": "Changed"}, headers=guest)
    assert r.status_code == 403
    # sending the values as they are (an older form) still works, and an administrator still changes them
    assert (
        client.put(
            f"/api/users/{uid}", json={"display_name": "Pr_Gia", "email": "g@example.org"}, headers=guest
        ).status_code
        == 200
    )
    assert client.put(f"/api/users/{uid}", json={"display_name": "Gia"}, headers=auth_headers).status_code == 200
    assert get_user_by_username("pr_gia")["display_name"] == "Gia"


def test_my_account_shows_member_since_and_when_the_password_was_chosen(client):
    headers = _login(client, "pr_dee")
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["created_at"] > 0 and me["password_changed_at"] == 0
    uid = me["id"]
    r = client.post(
        f"/api/users/{uid}/password",
        json={"current_password": PASSWORD, "new_password": "AnotherPass456!"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert get_user_by_username("pr_dee")["password_changed_at"] >= me["created_at"]


def test_an_older_users_table_gains_the_password_date_column(tmp_path):
    import sqlite3

    from backend.db_schema import ensure_columns

    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT)")
    assert "users.password_changed_at" in ensure_columns(conn, "users.db")
