"""Activity audit: the intro says how long entries are really kept (the security log follows
KIBOTO_AUDIT_RETENTION_DAYS), and My activity says every role that reads the household's activity
today, a household's own roles included, rather than "administrators and Viewers"."""

import json
import sqlite3

from backend import config
from backend.users_db import create_user, create_user_session, get_user_by_username, users_db_session


def _signed_in(name, role="share_user"):
    user = get_user_by_username(name) or create_user(name, name, "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.30", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}


def test_the_timeline_says_how_long_each_kind_is_kept(client, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 30)
    r = client.get("/api/activity?limit=1", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["retention"] == {"signins": 30, "files": 90, "events": 90}
    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 0)  # 0: kept until deleted
    assert client.get("/api/activity?limit=1", headers=auth_headers).json()["retention"]["signins"] == 0


def test_my_activity_names_every_role_that_reads_the_household(client):
    with users_db_session() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO roles (id, name, description, scopes_json, is_system, created_at) VALUES (?,?,?,?,0,?)",
            ("sf_watch", "Night watch", "", json.dumps(["audit:*"]), 1_796_400_000.0),
        )
        conn.execute(
            "INSERT OR REPLACE INTO roles (id, name, description, scopes_json, is_system, created_at) VALUES (?,?,?,?,0,?)",
            ("sf_cook", "Cook", "", json.dumps(["shares:read"]), 1_796_400_000.0),
        )
    try:
        r = client.get("/api/activity/mine", headers=_signed_in("sf_lee"))
        assert r.status_code == 200, r.text
        ids = [x["id"] for x in r.json()["readers"]]
        assert {"superadmin", "storage_admin", "auditor", "sf_watch"} <= set(ids)
        assert "sf_cook" not in ids and "share_user" not in ids and "kid" not in ids
        # each role with its people (turned on), which My activity names: nobody has Night watch
        assert {"id": "sf_watch", "name": "Night watch", "files_only": False, "people": []} in r.json()["readers"]
    finally:
        with users_db_session() as conn:
            conn.execute("DELETE FROM roles WHERE id IN ('sf_watch', 'sf_cook')")


def test_readers_is_empty_rather_than_an_error_when_roles_cannot_be_read(monkeypatch):
    from backend.api import activity

    def broken():
        raise sqlite3.OperationalError("no database")

    monkeypatch.setattr("backend.users_db.list_roles", broken)
    assert activity.readers() == []
