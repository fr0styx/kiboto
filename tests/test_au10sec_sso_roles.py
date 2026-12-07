"""OS10-SEC-9: single sign-on settings (OIDC and LDAP) are an administrator's (system:config), and
can't hand out a role the caller could not give themselves."""

import json
import uuid

import pytest

from backend.users_db import create_scoped_api_token, create_user, users_db_session


def _token_with(scopes):
    role = "r" + uuid.uuid4().hex[:8]
    with users_db_session(None) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO roles (id, name, description, scopes_json, is_system, created_at) "
            "VALUES (?, ?, 'test role', ?, 0, 0)",
            (role, role, json.dumps(scopes)),
        )
    person = create_user("p" + uuid.uuid4().hex[:8], "P", "GoodPass123!", role_id=role)
    raw, _ = create_scoped_api_token(person["id"], "t", scopes)
    return {"Authorization": f"Bearer {raw}"}


@pytest.fixture(autouse=True)
def _no_saved_settings(monkeypatch, tmp_path):
    from backend.services import ldap_auth, oidc

    monkeypatch.setattr(oidc, "CONFIG_FILE", str(tmp_path / "oidc.json"))
    monkeypatch.setattr(ldap_auth, "CONFIG_FILE", str(tmp_path / "ldap.json"))


@pytest.mark.parametrize("path", ["/api/auth/oidc/settings", "/api/auth/ldap/settings"])
def test_a_user_manager_cannot_save_sign_in_settings(client, path):
    manager = _token_with(["users:read", "users:write", "system:view"])
    assert client.put(path, json={"default_role": "superadmin"}, headers=manager).status_code == 403
    assert client.put(path, json={"enabled": False}, headers=manager).status_code == 403


@pytest.mark.parametrize("path", ["/api/auth/oidc/settings", "/api/auth/ldap/settings"])
def test_settings_cannot_give_more_than_the_caller_has(client, path):
    config_only = _token_with(["system:config", "system:view"])
    for body in ({"default_role": "superadmin"}, {"role_map": {"g": "superadmin"}}, {"admin_groups": ["admins"]}):
        res = client.put(path, json=body, headers=config_only)
        assert res.status_code == 403, body
    reader = _token_with(["system:config", "*:read"])
    assert client.put(path, json={"default_role": "auditor"}, headers=reader).status_code == 200


def test_an_administrator_still_saves_them(client, auth_headers):
    res = client.put(
        "/api/auth/oidc/settings", json={"default_role": "superadmin", "admin_groups": ["admins"]}, headers=auth_headers
    )
    assert res.status_code == 200
    res = client.put("/api/auth/ldap/settings", json={"role_map": {"family": "share_user"}}, headers=auth_headers)
    assert res.status_code == 200
