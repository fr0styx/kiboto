"""Every token ends: 90 days unless chosen, at most a year, on its date when unused. A token in use
renews itself (at most once a day, only when less than half its lifetime is left), so nothing that
uses it breaks. Tokens made before get a year from the update, and the owner is told once how many."""

import sqlite3
import time

import pytest

from backend import config, users_db
from backend.services import security_upgrade

DAY = 86400


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "users.db")
    monkeypatch.setattr(config, "USERS_DB_PATH", path)
    users_db.init_users_db(path)
    users_db._TOKEN_RENEWED.clear()
    user = users_db.create_user("kim", "Kim", "a-Long-unique-pw-91", role_id="share_user", db_path=path)
    return path, user["id"]


def _end(path, token_id):
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT expires_at FROM api_tokens WHERE token_id = ?", (token_id,)).fetchone()[0]


def test_a_new_token_ends_after_90_days_unless_chosen_and_never_after_a_year(db):
    path, uid = db
    now = time.time()
    _raw, meta = users_db.create_scoped_api_token(uid, "t", ["system:read"], db_path=path)
    assert abs(meta["expires_at"] - (now + 90 * DAY)) < 60 and meta["lifetime_days"] == 90
    _raw, meta = users_db.create_scoped_api_token(uid, "y", ["system:read"], expires_in_days=365, db_path=path)
    assert abs(meta["expires_at"] - (now + 365 * DAY)) < 60
    for bad in (0, 366, 10_000):
        with pytest.raises(ValueError):
            users_db.create_scoped_api_token(uid, "x", ["system:read"], expires_in_days=bad, db_path=path)


def test_the_token_form_offers_up_to_a_year_and_no_never(client, auth_headers):
    r = client.post(
        "/api/tokens", json={"name": "forever", "preset": "monitoring", "expires_in_days": 400}, headers=auth_headers
    )
    assert r.status_code == 422
    r = client.post("/api/tokens", json={"name": "ha", "preset": "monitoring"}, headers=auth_headers)
    assert r.status_code == 200
    assert abs(r.json()["expires_at"] - (time.time() + 90 * DAY)) < 120
    listed = next(t for t in client.get("/api/tokens", headers=auth_headers).json() if t["name"] == "ha")
    assert listed["expires_at"]


def test_every_token_in_use_renews_at_most_once_a_day(db):
    path, uid = db
    raw, meta = users_db.create_scoped_api_token(uid, "ha", ["system:read"], expires_in_days=30, db_path=path)
    tok = users_db.validate_scoped_api_token(raw, db_path=path)
    assert tok["lifetime_days"] == 30
    now = time.time()
    assert not users_db.renew_token_if_due(tok, db_path=path, now=now + 10 * DAY)  # 20 days left: more than half
    later = now + 20 * DAY  # 10 days left: less than half
    assert users_db.renew_token_if_due(tok, db_path=path, now=later)
    assert abs(_end(path, meta["token_id"]) - (later + 30 * DAY)) < 1
    assert tok["expires_at"] == _end(path, meta["token_id"])  # the cached copy too
    tok["expires_at"] = later + DAY  # even if it looked due again the same day, no second write
    assert not users_db.renew_token_if_due(tok, db_path=path, now=later + 3600)


def test_an_unused_token_still_ends_on_its_date(db):
    path, uid = db
    raw, _meta = users_db.create_scoped_api_token(uid, "t", ["system:read"], expires_in_days=1, db_path=path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE api_tokens SET expires_at = ?", (time.time() - 1,))
    users_db._TOKEN_CACHE.clear()
    assert users_db.validate_scoped_api_token(raw, db_path=path) is None


def test_a_token_made_with_an_end_before_lifetimes_were_kept_renews_by_it(db):
    path, uid = db
    raw, meta = users_db.create_scoped_api_token(uid, "old", ["system:read"], expires_in_days=180, db_path=path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE api_tokens SET lifetime_days = 0 WHERE token_id = ?", (meta["token_id"],))
    users_db._TOKEN_CACHE.clear()
    assert round(users_db.validate_scoped_api_token(raw, db_path=path)["lifetime_days"]) == 180


def test_using_a_token_asks_for_its_renewal(client, monkeypatch):
    from backend.users_db import create_scoped_api_token, get_user_by_username, revoke_scoped_api_token

    admin = get_user_by_username("admin")
    raw, meta = create_scoped_api_token(admin["id"], "probe", ["system:view"])
    seen = []
    monkeypatch.setattr(users_db, "renew_token_if_due", lambda tok, **k: seen.append(tok["token_id"]) or False)
    try:
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {raw}"}).status_code == 200
        assert seen == [meta["token_id"]]
    finally:
        revoke_scoped_api_token(meta["token_id"])


def test_old_tokens_get_an_end_a_year_away_and_the_owner_is_told_once(db, monkeypatch):
    path, uid = db
    _raw, meta = users_db.create_scoped_api_token(uid, "old", ["system:read"], db_path=path)
    with sqlite3.connect(path) as conn:  # as a token made before every token ended
        conn.execute("UPDATE api_tokens SET expires_at = NULL WHERE token_id = ?", (meta["token_id"],))
    events = []
    from backend import state

    monkeypatch.setattr(state, "add_event", lambda *a, **k: events.append(a))
    assert security_upgrade.end_forever_tokens_at_start() == 1
    assert abs(_end(path, meta["token_id"]) - (time.time() + 365 * DAY)) < 60
    users_db._TOKEN_CACHE.clear()  # and it renews by a year while in use
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT lifetime_days FROM api_tokens").fetchone()[0] == 365
    assert len(events) == 1 and events[0][0] == "warning" and "1 token(s)" in events[0][2]
    assert events[0][3]["title_key"] == "ev.tokens_given_an_end.title" and events[0][3]["params"]["count"] == 1
    # later starts find none and say nothing
    assert security_upgrade.end_forever_tokens_at_start() == 0 and len(events) == 1
