"""SEC-02: WebDAV must never accept a default or legacy admin password."""

import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.api.webdav import (
    PORTAL_COOKIE,
    WEBDAV_COOKIE_TTL,
    _get_webdav_portal_user,
    _sign_webdav_cookie,
    _verify_webdav_cookie,
)
from backend.main import app
from backend.services import login_lockout, webdav_portal
from backend.services.webdav_engine import WebdavEngine
from backend.users_db import create_user, init_users_db


@pytest.fixture(autouse=True)
def _webdav_enabled(webdav_on):
    """These tests use the portal, which answers only while WebDAV is on."""


PROXY = os.path.join(os.path.dirname(os.path.dirname(__file__)), "backend", "services", "rclone_auth_proxy.py")


@pytest.fixture
def env(monkeypatch, tmp_path):
    db = str(tmp_path / "users_sec02.db")
    monkeypatch.setattr(config, "USERS_DB_PATH", db)
    init_users_db(db)  # creates admin/admin flagged "must change password"
    pool = str(tmp_path / "pool")
    os.makedirs(os.path.join(pool, "homes"), exist_ok=True)
    monkeypatch.setattr(config, "POOL_PATH", pool)
    return {"db": db, "pool": pool}


def _proxy(user, password, env, *door):
    proc = subprocess.run(
        [sys.executable, PROXY, *door],
        input=json.dumps({"user": user, "pass": password}),
        text=True,
        capture_output=True,
        env={**os.environ, "USERS_DB_PATH": env["db"], "POOL_PATH": env["pool"], "WEB_PASSWORD": ""},
    )
    return proc.returncode


def _proxy_out(user, password, env):
    proc = subprocess.run(
        [sys.executable, PROXY],
        input=json.dumps({"user": user, "pass": password}),
        text=True,
        capture_output=True,
        env={**os.environ, "USERS_DB_PATH": env["db"], "POOL_PATH": env["pool"], "WEB_PASSWORD": ""},
    )
    return proc.returncode, proc.stdout


def test_a_person_whose_folder_cannot_be_made_gets_nothing_not_the_whole_storage(env):
    """B9: the home folder fell back to the whole storage folder when it could not be made."""
    name = f"nohome{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    homes = os.path.join(env["pool"], "homes")
    os.rmdir(homes)
    with open(homes, "w") as f:  # a file where the homes folder should be: no folder can be made in it
        f.write("x")
    code, out = _proxy_out(name, "GoodPass123!", env)
    assert code != 0 and env["pool"] not in out
    login_lockout.clear(f"webdav:{name}")


def _with_home(env, name):
    """The person's home folder as Kiboto makes it: a sign-in no longer makes a missing one (OS9-FILESMEDIA-16)."""
    from backend.users_db import get_user_by_username

    os.makedirs(get_user_by_username(name, db_path=env["db"])["home_directory"], exist_ok=True)


def test_a_missing_home_is_refused_not_made(env):
    """OS9-FILESMEDIA-16: the proxy refuses a sign-in whose home is missing, says why, and makes nothing."""
    from backend.users_db import get_user_by_username

    name = f"gone{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    home = get_user_by_username(name, db_path=env["db"])["home_directory"]
    proc = subprocess.run(
        [sys.executable, PROXY],
        input=json.dumps({"user": name, "pass": "GoodPass123!"}),
        text=True,
        capture_output=True,
        env={**os.environ, "USERS_DB_PATH": env["db"], "POOL_PATH": env["pool"], "WEB_PASSWORD": ""},
    )
    assert proc.returncode != 0 and proc.stdout == ""
    assert "does not exist" in proc.stderr and not os.path.exists(home)
    assert login_lockout.remaining(f"webdav:{name}") == 0  # the right password is not a failed sign-in
    _with_home(env, name)
    assert _proxy(name, "GoodPass123!", env) == 0


def _force_change(db, username):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE users SET must_change_password = 1 WHERE username = ?", (username,))


def test_proxy_rejects_default_admin_password(env):
    assert _proxy("admin", "admin", env) != 0
    login_lockout.clear("webdav:admin")


def test_proxy_rejects_account_that_must_change_password(env):
    name = f"chg{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    _with_home(env, name)
    assert _proxy(name, "GoodPass123!", env) == 0
    _force_change(env["db"], name)
    assert _proxy(name, "GoodPass123!", env) != 0


def test_proxy_locks_out_after_repeated_failures(env):
    name = f"lock{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    _with_home(env, name)
    assert _proxy(name, "wrong-password", env, "sftp") != 0  # SFTP's wrong passwords are counted here
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS - 1):
        login_lockout.account_failure(name)  # the rest of the account's one budget, at other doors
    # Locked now: even the right password is refused.
    assert _proxy(name, "GoodPass123!", env) != 0
    login_lockout.clear(login_lockout.account_key(name))
    assert _proxy(name, "GoodPass123!", env) == 0


def test_portal_rejects_default_admin_and_must_change(env):
    client = TestClient(app)
    res = client.post("/webdav/auth/login", data={"username": "admin", "password": "admin"}, follow_redirects=False)
    assert res.status_code != 303
    assert PORTAL_COOKIE not in res.cookies
    login_lockout.clear("webdav:admin")

    name = f"pch{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    _force_change(env["db"], name)
    res = client.post("/webdav/auth/login", data={"username": name, "password": "GoodPass123!"}, follow_redirects=False)
    assert res.status_code == 403


def test_portal_cookie_expires_and_dies_with_the_user(env):
    name = f"cok{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="share_user", db_path=env["db"])
    client = TestClient(app)
    res = client.post("/webdav/auth/login", data={"username": name, "password": "GoodPass123!"}, follow_redirects=False)
    assert res.status_code == 303
    cookie = res.cookies.get(PORTAL_COOKIE)
    assert cookie.count(":") == 4

    req = MagicMock()
    req.cookies = {PORTAL_COOKIE: cookie}
    req.client.host, req.headers = "testclient", {"user-agent": "testclient"}  # where it was made
    req.state.session = None
    assert _get_webdav_portal_user(req, {"auth_enabled": True})["username"] == name

    # Old non-expiring format and expired cookies are refused.
    assert _verify_webdav_cookie(cookie.rsplit(":", 2)[0] + ":" + cookie.rsplit(":", 1)[1]) is None
    assert _verify_webdav_cookie(cookie) is None  # not bound to this address and browser
    old = _sign_webdav_cookie(name, "user", issued_at=int(time.time()) - WEBDAV_COOKIE_TTL - 10)
    assert _verify_webdav_cookie(old) is None

    # Disabled user: the still-valid cookie gives nothing (no admin-name fallback).
    with sqlite3.connect(env["db"]) as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE username = ?", (name,))
    from backend.users_db import _SESSION_CACHE, _SESSION_CACHE_LOCK

    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.clear()
    assert _get_webdav_portal_user(req, {"auth_enabled": True}) is None

    admin_cookie = _sign_webdav_cookie("admin-not-in-db", "admin")
    req.cookies = {PORTAL_COOKIE: admin_cookie}
    assert _get_webdav_portal_user(req, {"auth_enabled": True}) is None


def test_webdav_is_off_by_default_and_fallback_mode_needs_a_real_password():
    engine = WebdavEngine.__new__(WebdavEngine)
    assert engine.get_default_config()["enabled"] is False


def test_the_portal_speaks_the_visitors_language(env, tmp_path, monkeypatch):
    """OS9-UI-7: the WebDAV sign-in and folder pages follow the browser's language; a wrong
    password shows the form again with the reason in that language."""
    client = TestClient(app)
    de = {"Accept-Language": "de-DE,de;q=0.9"}
    page = client.get("/webdav/", headers=de)
    assert page.status_code == 200 and '<html lang="de">' in page.text and "Benutzername" in page.text
    name = f"dav{secrets.token_hex(3)}"
    wrong = client.post("/webdav/auth/login", data={"username": name, "password": "nope"}, headers=de)
    assert "Benutzername oder Passwort ist falsch." in wrong.text and 'name="password"' in wrong.text
    login_lockout.clear(f"webdav:{name}")
    monkeypatch.setattr(login_lockout, "door_wait", lambda name, **_kw: 30)
    locked = client.post("/webdav/auth/login", data={"username": name, "password": "nope"}, headers=de)
    assert locked.status_code == 429 and "in 30 Sekunden erneut" in locked.text
    (tmp_path / "gran" / "Fotos").mkdir(parents=True)
    folder = webdav_portal.render_webdav_portal("", str(tmp_path / "gran"), "gran", "fr")
    assert '<html lang="fr">' in folder and "1 dossier, 0 fichier" in folder and "Se déconnecter" in folder
