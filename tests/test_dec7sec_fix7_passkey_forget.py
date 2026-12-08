"""The first passkey ends the account password's sign-ins at SFTP and WebDAV at once.

From the first passkey the account password no longer opens SFTP or WebDAV (OS10-SEC-5), but rclone
keeps a sign-in for minutes: the bare password kept working there until that ran out. The first
passkey now makes both servers forget what they kept, as turning two-factor on and changing the
password already did (users_db's sign-in hook, file_sign_ins.forget)."""

import secrets

import pytest

from backend import users_db
from backend.services import passkeys, samba_engine, smb_sessions
from backend.users_db import create_user, users_db_session

GOOD = "GoodPass123!"
CREATED_AT = 1_780_000_000.0  # a fixed moment: the row only needs one


class Passdb:
    def sync_samba_user(self, username, password=None, delete=False):
        return True

    def list_shares(self):
        return []


@pytest.fixture
def doors(monkeypatch):
    """Samba stands in, open SMB sessions are counted, and what the servers are told is recorded."""
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: Passdb())
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: 0)
    told = []
    monkeypatch.setattr(users_db, "second_step_added", lambda name, **_kw: told.append(name))

    def finish(user, ticket, response, name="", portal_only=False):
        with users_db_session() as conn:
            conn.execute(
                "INSERT INTO passkeys (id, user_id, credential_id, credential, rp_id, name, created_at, portal_only) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                (secrets.token_hex(8), user["id"], secrets.token_hex(8), b"x", "localhost", "k", CREATED_AT),
            )
        return {"id": "pk", "name": name or "Passkey"}

    monkeypatch.setattr(passkeys, "register_finish", finish)
    return told


def _signed_in(client, monkeypatch):
    from backend.api import passkeys as passkeys_api

    name = f"den{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id="share_user")
    monkeypatch.setattr(passkeys_api, "is_person_session", lambda principal: True)
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert r.status_code == 200, r.text
    token = r.json().get("token")
    return name, ({"Authorization": f"Bearer {token}"} if token else {})


def test_the_first_passkey_makes_sftp_and_webdav_forget_the_password(client, doors, monkeypatch):
    name, headers = _signed_in(client, monkeypatch)
    body = {"ticket": "t" * 20, "credential": {}, "name": "Phone"}
    assert client.post("/api/auth/passkeys", json=body, headers=headers).status_code == 200
    assert doors == [name]
    # a second passkey changes nothing: the account password stopped counting with the first
    assert client.post("/api/auth/passkeys", json=body, headers=headers).status_code == 200
    assert doors == [name]


def test_a_second_step_added_reaches_the_servers_hook(monkeypatch):
    heard = []
    monkeypatch.setattr(users_db, "_SIGN_IN_HOOKS", [heard.append])
    monkeypatch.setattr(users_db, "test_mode", lambda: False)
    users_db.second_step_added("den")
    assert heard == ["den"]


def test_while_tests_run_the_servers_are_left_alone(monkeypatch):
    heard = []
    monkeypatch.setattr(users_db, "_SIGN_IN_HOOKS", [heard.append])
    users_db.second_step_added("den")
    assert heard == []
