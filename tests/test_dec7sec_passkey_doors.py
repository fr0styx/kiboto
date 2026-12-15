"""OS10-SEC-5: a passkey is a second step at the file doors too. The WebDAV page, WebDAV and SFTP
refuse the account password alone; the first passkey gives the shared folders (SMB) a password of
their own, shown once, and ends open SMB sessions so mapped drives ask for it."""

import io
import json
import os
import secrets
import uuid

import pytest

from backend import users_db
from backend.services import login_lockout, passkeys, rclone_auth_proxy, samba_engine, smb_sessions
from backend.users_db import create_user, users_db_session

GOOD = "GoodPass123!"
CREATED_AT = 1_780_000_000.0  # a fixed moment: the row only needs one


class Passdb:
    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    def sync_samba_user(self, username, password=None, delete=False):
        self.calls.append((username, password))
        return self.ok

    def list_shares(self):
        return []


@pytest.fixture
def passdb(monkeypatch):
    db = Passdb()
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: db)
    return db


@pytest.fixture
def closed(monkeypatch):
    ended = []
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: ended.append(name) or 1)
    return ended


def person(tmp_path=None):
    name = f"den{secrets.token_hex(3)}"
    home = None
    if tmp_path is not None:
        home = tmp_path / "homes" / name
        home.mkdir(parents=True)
    return create_user(name, name, GOOD, role_id="share_user", home_directory=str(home) if home else None)


def give_passkey(user, portal_only=False):
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO passkeys (id, user_id, credential_id, credential, rp_id, name, created_at, portal_only) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, user["id"], os.urandom(16), b"x", "nas.example", "Phone", CREATED_AT, int(portal_only)),
        )


def test_only_a_passkey_that_is_a_second_step_counts(passdb):
    user = person()
    assert not users_db.smb_has_own_password(user)
    give_passkey(user, portal_only=True)  # one for the family portal only is no second step here
    assert not users_db.passkey_second_step(user["id"]) and not users_db.smb_has_own_password(user)
    give_passkey(user)
    assert users_db.passkey_second_step(user["id"]) and users_db.smb_has_own_password(user)
    assert users_db.smb_has_own_password({"id": "nobody", "mfa_enabled": 1})


def test_a_store_without_passkeys_means_nobody_has_one(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    sqlite3.connect(db).close()
    assert users_db.passkey_second_step("anyone", db_path=str(db)) is False


def test_a_passkey_accounts_new_password_stays_out_of_samba(passdb):
    user = person()
    give_passkey(user)
    passdb.calls.clear()
    users_db.update_user_password(user["id"], "NewPass123!x")
    assert passdb.calls == []


# --- SFTP and WebDAV --------------------------------------------------------------------------------
def sign_in(monkeypatch, capsys, name, door="sftp"):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": name, "pass": GOOD})))
    monkeypatch.setattr("sys.argv", ["rclone_auth_proxy"] + ([door] if door else []))
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    capsys.readouterr()
    login_lockout.clear(login_lockout.account_key(name))
    return done.value.code


@pytest.mark.parametrize("door", ["sftp", ""])
def test_sftp_and_webdav_refuse_the_bare_password_of_a_passkey_account(monkeypatch, capsys, tmp_path, door):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    user = person(tmp_path)
    assert sign_in(monkeypatch, capsys, user["username"], door) == 0
    give_passkey(user)
    assert sign_in(monkeypatch, capsys, user["username"], door) == 1


# --- the WebDAV page -----------------------------------------------------------------------------
def test_the_webdav_page_refuses_the_bare_password_of_a_passkey_account(client, webdav_on):
    user = person()
    give_passkey(user)
    r = client.post("/webdav/auth/login", data={"username": user["username"], "password": GOOD})
    assert r.status_code == 403 and "kiboto_dav_portal" not in r.cookies


def test_a_portal_cookie_made_before_the_passkey_stops_working(webdav_on):
    from types import SimpleNamespace

    from backend.api import webdav as webdav_api

    user = person()
    cookie = webdav_api._sign_webdav_cookie(user["username"], "user")
    ok = webdav_api._verify_webdav_cookie
    try:
        webdav_api._verify_webdav_cookie = lambda value, *_a, **_kw: (user["username"], "user")
        req = SimpleNamespace(cookies={webdav_api.PORTAL_COOKIE: cookie}, state=SimpleNamespace())
        req.headers, req.client = {}, SimpleNamespace(host="192.0.2.8")
        assert webdav_api._get_webdav_portal_user(req, {})["username"] == user["username"]
        give_passkey(user)
        assert webdav_api._get_webdav_portal_user(req, {}) is None
    finally:
        webdav_api._verify_webdav_cookie = ok


# --- the first passkey makes a shared folders password --------------------------------------------
def _signed_in(client, user, monkeypatch):
    from backend.api import passkeys as passkeys_api

    monkeypatch.setattr(passkeys_api, "is_person_session", lambda principal: True)
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": user["username"], "password": GOOD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"} if r.json().get("token") else {}


@pytest.fixture
def adds(monkeypatch):
    def finish(user, ticket, response, name="", portal_only=False):
        give_passkey(user)
        return {"id": "pk", "name": name or "Passkey"}

    monkeypatch.setattr(passkeys, "register_finish", finish)


def test_the_first_passkey_makes_a_shared_folders_password_and_ends_open_drives(
    client, passdb, closed, adds, monkeypatch
):
    user = person()
    headers = _signed_in(client, user, monkeypatch)
    passdb.calls.clear()
    r = client.post("/api/auth/passkeys", json={"ticket": "t" * 20, "credential": {}, "name": "Phone"}, headers=headers)
    assert r.status_code == 200, r.text
    made = r.json()["smb_password"]
    assert made["username"] == user["username"] and made["password"].count("-") == 3
    assert passdb.calls == [(user["username"], made["password"])] and closed == [user["username"]]
    # a second passkey changes nothing: the shared folders already have their own password
    r = client.post("/api/auth/passkeys", json={"ticket": "t" * 20, "credential": {}, "name": "Key"}, headers=headers)
    assert "smb_password" not in r.json() and len(passdb.calls) == 1
    status = client.get("/api/auth/mfa/status", headers=headers).json()
    assert status["mfa_enabled"] is False and status["smb_own_password"] is True
    # and Security makes a new one for a passkey account (it was "not needed" before)
    r = client.post("/api/auth/me/smb-password", json={"current_password": GOOD}, headers=headers)
    assert r.status_code == 200 and r.json()["password"].count("-") == 3


def test_when_samba_takes_no_password_the_account_password_is_still_shut_out(client, passdb, closed, adds, monkeypatch):
    user = person()
    headers = _signed_in(client, user, monkeypatch)
    passdb.ok = False
    passdb.calls.clear()
    r = client.post("/api/auth/passkeys", json={"ticket": "t" * 20, "credential": {}, "name": "Phone"}, headers=headers)
    assert r.status_code == 200 and r.json()["smb_password"] is None
    assert len(passdb.calls) == 2 and len(passdb.calls[1][1]) >= 32  # sealed with one nobody knows
    assert closed == [user["username"]]


def test_a_right_password_at_sign_in_is_not_handed_to_samba_for_a_passkey_account(monkeypatch):
    from backend.api import auth as auth_api

    handed = []
    monkeypatch.setattr(auth_api, "_hand_password_to_samba_again", lambda name, pw: handed.append(name))
    user = person()
    auth_api._password_was_right(user, GOOD, "192.0.2.4", user["username"], second_step=True)
    assert handed == []
    auth_api._password_was_right(user, GOOD, "192.0.2.4", user["username"], second_step=False)
    assert handed == [user["username"]]


# --- people who had a passkey before -------------------------------------------------------------
def test_existing_passkey_accounts_are_sealed_once(passdb, tmp_path):
    user = person()
    give_passkey(user)
    marker = str(tmp_path / "sealed")
    names = users_db.seal_smb_for_existing_passkeys(marker)
    assert user["username"] in names and os.path.exists(marker)
    assert any(n == user["username"] and len(p) >= 32 for n, p in passdb.calls)
    assert users_db.seal_smb_for_existing_passkeys(marker) == []


def test_the_upgrade_step_tells_each_person(monkeypatch, tmp_path):
    from backend import config
    from backend.services import notifications, security_upgrade

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    seen, told = [], []
    monkeypatch.setattr(users_db, "seal_smb_for_existing_passkeys", lambda marker: seen.append(marker) or ["den"])
    monkeypatch.setattr(
        notifications, "notify_person", lambda name, title, msg, **kw: told.append((name, title, kw.get("text")))
    )
    assert security_upgrade.run_passkey_smb_once() == ["den"]
    assert seen == [str(tmp_path / security_upgrade.MARKER_SMB_SECOND_STEP)]
    # A11-UX-15: in the person's language, from alert.smb_seal.*
    assert told == [("den", security_upgrade.SMB_SEAL_TITLE, notifications.alert_text("smb_seal"))]
    from backend import i18n

    assert i18n.t("alert.smb_seal.title", "", {}, "en") == security_upgrade.SMB_SEAL_TITLE
    assert i18n.t("alert.smb_seal.msg", "", {}, "en") == security_upgrade.SMB_SEAL_TEXT
    assert i18n.t("alert.smb_seal.title", "", {}, "de") not in ("", security_upgrade.SMB_SEAL_TITLE)
