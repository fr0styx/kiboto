"""GET /api/roles lists Kiboto's own roles and the household's custom ones. It was missing: a client
reading `roles` from the 404 answer saw an empty list on a fresh Kiboto OS install."""

import json
import time

from backend import users_db

BUILT_IN = {r["id"] for r in users_db.DEFAULT_ROLES}


def test_a_fresh_data_folder_has_every_built_in_role(tmp_path):
    db = str(tmp_path / "fresh" / "users.db")
    users_db.init_users_db(db)
    roles = users_db.list_roles(db)
    assert {r["id"] for r in roles} == BUILT_IN
    guest = next(r for r in roles if r["id"] == "guest")
    assert guest["is_system"] is True and guest["scopes"] == ["shares:read"] and guest["name"] == "Guest"


def test_custom_roles_come_after_the_built_in_ones(tmp_path):
    db = str(tmp_path / "users.db")
    users_db.init_users_db(db)
    with users_db.users_db_session(db) as conn:
        conn.execute(
            "INSERT INTO roles (id, name, description, scopes_json, is_system, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            ("media_helper", "Media helper", "", json.dumps(["shares:read", 7]), time.time()),
        )
        conn.execute(
            "INSERT INTO roles (id, name, description, scopes_json, is_system, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            ("broken", "", None, "not json", time.time()),
        )
    roles = users_db.list_roles(db)
    ids = [r["id"] for r in roles]
    assert set(ids[: len(BUILT_IN)]) == BUILT_IN
    custom = {r["id"]: r for r in roles[len(BUILT_IN) :]}
    assert custom["media_helper"]["scopes"] == ["shares:read"] and custom["media_helper"]["is_system"] is False
    assert custom["broken"] == {"id": "broken", "name": "broken", "description": "", "scopes": [], "is_system": False}


def test_the_api_lists_the_roles(client, auth_headers):
    r = client.get("/api/roles", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {x["id"] for x in body["roles"]} >= BUILT_IN and body["total"] == len(body["roles"])
    assert client.get("/api/v1/roles", headers=auth_headers).status_code == 200


def test_the_list_needs_a_sign_in(client):
    assert client.get("/api/roles").status_code == 401
