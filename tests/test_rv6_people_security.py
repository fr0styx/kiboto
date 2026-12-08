"""People and sign-in: what a deleted account leaves behind, what an API token may not do for its
owner, the two-step counters, notification servers, sign-in hours at every door, and editing a
stronger account.

- A deleted account's name stayed in share levels, encrypted folders' lists, alert routes and push
  subscriptions, so a new account with the same name inherited them; its share links went on
  working for whoever took the name.
- Any API token could export or erase its owner's data, change their alerts, account and sessions,
  make confirmations for those and new tokens; a token whose scopes the role no longer allows
  still signed in.
- A right password cleared the address counters before a wrong inline code was checked, and that
  code never counted against the account.
- Apprise json://, form://, xml:// and mailto addresses and the mail server were not checked.
- WebDAV's page and proxy sign-in skipped sign-in hours.
- users:write could change a stronger person's e-mail address.
"""

import json
import secrets
import time
from datetime import datetime

import pytest
from starlette.requests import Request

from backend.api import auth as auth_api
from backend.users_db import (
    create_scoped_api_token,
    create_user,
    enable_user_mfa,
    get_user_by_id,
    update_user_profile,
)
from tests.test_set01_share_links import sandbox  # noqa: F401 (the fixture)

ADMIN = auth_api.ADMIN_USER_ID


def _name(prefix):
    return f"{prefix}{secrets.token_hex(3)}"


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _closed_hours():
    """Sign-in hours that never include now: one hour on another day."""
    return {"days": [(datetime.now().weekday() + 3) % 7], "start": "08:00", "end": "09:00"}


# ---------- 1. a deleted account leaves nothing a new account of its name could inherit ----------


@pytest.fixture
def name_files(tmp_path, monkeypatch):
    from backend.services import encrypted_index as ei
    from backend.services import notifications as nt
    from backend.services import share_access
    from backend.services import web_push as wp

    monkeypatch.setattr(share_access, "_file", lambda: str(tmp_path / "share_access.json"))
    monkeypatch.setattr(ei, "SETTINGS_FILE", str(tmp_path / "encrypted_folders.json"))
    monkeypatch.setattr(nt, "ROUTES_FILE", str(tmp_path / "routes.json"))
    monkeypatch.setattr(wp, "SUBS_FILE", str(tmp_path / "subs.json"))
    share_access.save_config(
        {"default_level": "none", "shares": {"Family": {"users": {"olga": "write", "mum": "read"}}, "Media": {}}}
    )
    folders = {
        "Medical": {"share": "Family", "people": ["Olga", "mum"]},
        "Diary": {"share": "Family", "people": ["olga"]},
        "Open": {"share": "Family"},
    }
    (tmp_path / "encrypted_folders.json").write_text(json.dumps({"folders": folders}))
    (tmp_path / "routes.json").write_text(
        json.dumps({"people": {"olga": {"email": "o@example.com"}, "mum": {"email": "m@example.com"}}})
    )
    subs = {
        "https://push.example/1": {"user": "olga", "p256dh": "x", "auth": "y"},
        "https://push.example/2": {"user": "mum", "p256dh": "x", "auth": "y"},
    }
    (tmp_path / "subs.json").write_text(json.dumps(subs))
    return tmp_path


def test_a_deleted_account_leaves_every_list_kept_by_name(name_files):
    from backend.services import encrypted_index as ei
    from backend.services import notifications as nt
    from backend.services import share_access
    from backend.services import web_push as wp

    auth_api._forget_name_grants("olga")
    assert share_access.load_config()["shares"]["Family"]["users"] == {"mum": "read"}
    assert ei.people_of("Medical") == ["mum"]
    assert ei.people_of("Diary") == []  # stays closed: never "everyone who may use the share"
    assert ei.people_of("Open") is None
    assert set(nt.get_routes()) == {"mum"}
    assert [s["user"] for s in wp.subscriptions()] == ["mum"]
    # nothing left to forget the second time, and an empty name touches nothing
    assert share_access.forget_person("olga") is False and share_access.forget_person("") is False
    from backend.services import encrypted_folders

    assert encrypted_folders.forget_person("olga") == []
    assert nt.forget_route("olga") is False and wp.forget_person("olga") == 0


def test_deleting_an_account_forgets_what_its_name_held(client, auth_headers, monkeypatch):
    forgotten = []
    monkeypatch.setattr(auth_api, "_forget_name_grants", forgotten.append)
    monkeypatch.setattr(auth_api, "_retire_files", lambda *a, **k: {"files": "none"})
    name = _name("rvdel")
    user = create_user(name, "Del", "Some-Pass-12345", role_id="kid")
    r = client.delete(f"/api/users/{user['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert forgotten == [name]


def _write_link(sandbox, token, **fields):  # noqa: F811
    try:
        with open(sandbox["links_file"], encoding="utf-8") as fh:
            links = json.load(fh)
    except FileNotFoundError:
        links = {}
    links[token] = {"token": token, "path": sandbox["file"], "filename": "readme.txt", **fields}
    with open(sandbox["links_file"], "w", encoding="utf-8") as fh:
        json.dump(links, fh)


def test_a_new_link_keeps_its_makers_id(client, auth_headers, sandbox):  # noqa: F811
    made = client.post("/api/fs/share-links", json={"path": sandbox["file"]}, headers=auth_headers)
    assert made.status_code == 200, made.text
    with open(sandbox["links_file"], encoding="utf-8") as fh:
        assert json.load(fh)[made.json()["token"]]["created_by_id"] == ADMIN
    assert client.get(f"/api/fs/shared/{made.json()['token']}").status_code == 200


def test_a_same_name_account_never_becomes_a_links_maker(client, auth_headers, sandbox):  # noqa: F811
    name = _name("rvmk")
    now = time.time()
    _write_link(sandbox, "byid", created_by=name, created_by_id="the-deleted-account", created_at=now)
    _write_link(sandbox, "old", created_by=name, created_at=now - 3600)  # made before ids were kept
    create_user(name, "Took the name", "Some-Pass-12345", role_id="superadmin")  # can read everything
    _write_link(sandbox, "later", created_by=name, created_at=time.time() + 5)  # made after the account
    assert client.get("/api/fs/shared/byid").status_code == 410
    assert client.get("/api/fs/shared/old").status_code == 410
    assert client.get("/api/fs/shared/later").status_code == 200

    listed = {i["token"]: i for i in client.get("/api/fs/share-links", headers=auth_headers).json()}
    assert listed["byid"]["maker_deleted"] is True and listed["byid"]["is_active"] is False
    assert listed["old"]["maker_deleted"] is True
    assert listed["later"]["maker_deleted"] is False and listed["later"]["is_active"] is True
    assert "created_by_id" not in listed["byid"]
    assert client.delete("/api/fs/share-links/byid", headers=auth_headers).status_code == 200  # an admin can


def test_a_same_name_account_does_not_see_or_stop_the_old_links(client, sandbox):  # noqa: F811
    name = _name("rvsee")
    _write_link(sandbox, "gone", created_by=name, created_by_id="the-deleted-account", created_at=time.time())
    user = create_user(name, "New", "Some-Pass-12345", role_id="share_user")
    _write_link(sandbox, "mine", created_by=name, created_by_id=user["id"], created_at=time.time())
    r = client.post("/api/auth/login", json={"username": name, "password": "Some-Pass-12345"})
    me = _bearer(r.json()["token"])
    assert [i["token"] for i in client.get("/api/fs/share-links", headers=me).json()] == ["mine"]
    assert client.delete("/api/fs/share-links/gone", headers=me).status_code == 403
    assert client.delete("/api/fs/share-links/mine", headers=me).status_code == 200


def test_an_upload_link_of_a_deleted_maker_takes_nothing(client, sandbox):  # noqa: F811
    import os

    name = _name("rvup")
    folder = os.path.dirname(sandbox["file"])
    _write_link(sandbox, "up", path=folder, kind="upload", created_by=name, created_by_id="gone", created_at=0)
    create_user(name, "New", "Some-Pass-12345", role_id="superadmin")
    r = client.post("/api/fs/shared/up/upload", content=b"x", headers={"X-File-Name": "a.txt"})
    assert r.status_code == 410


# ---------- 2. an API token is not its owner signed in ----------


@pytest.fixture
def admin_token():
    raw, _ = create_scoped_api_token(ADMIN, "script", ["users:read", "users:write", "users:delete", "shares:manage"])
    return _bearer(raw)


def test_a_token_gets_none_of_its_owners_own_routes(client, admin_token):
    assert client.get(f"/api/users/{ADMIN}/export", headers=admin_token).status_code == 403
    r = client.post(f"/api/users/{ADMIN}/erase-data", json={"parts": ["chats"]}, headers=admin_token)
    assert r.status_code == 403 and r.json()["error"] == "session_required"
    body = {"ntfy_topic": "", "email": "me@example.com", "events": ["ups"]}
    assert client.put("/api/notifications/notifications/me", json=body, headers=admin_token).status_code == 403
    assert client.put(f"/api/users/{ADMIN}", json={"display_name": "X"}, headers=admin_token).status_code == 403
    assert client.get("/api/auth/sessions", headers=admin_token).status_code == 403
    assert client.delete("/api/auth/sessions", headers=admin_token).status_code == 403
    assert client.delete("/api/auth/sessions/abc", headers=admin_token).status_code == 403
    made = client.post("/api/tokens", json={"name": "child", "scopes": ["users:read"]}, headers=admin_token)
    assert made.status_code == 403 and made.json()["error"] == "session_required"


def test_a_token_still_does_admin_work_on_others(client, admin_token):
    other = create_user(_name("rvoth"), "Other", "Some-Pass-12345", role_id="guest")
    r = client.put(f"/api/users/{other['id']}", json={"display_name": "Renamed"}, headers=admin_token)
    assert r.status_code == 200, r.text
    ok = client.post("/api/confirmations", json={"action": "share.delete", "target": "x"}, headers=admin_token)
    assert ok.status_code == 200  # scripts confirm destructive actions as before
    for action in ("users.export_data", "users.erase_data"):
        r = client.post("/api/confirmations", json={"action": action, "target": ADMIN}, headers=admin_token)
        assert r.status_code == 403, action


def test_a_person_still_reaches_their_own_routes(client, auth_headers):
    assert client.get(f"/api/users/{ADMIN}/export", headers=auth_headers).status_code == 200
    assert client.get("/api/auth/sessions", headers=auth_headers).status_code == 200
    r = client.post("/api/confirmations", json={"action": "users.export_data", "target": ADMIN}, headers=auth_headers)
    assert r.status_code == 200


def test_a_token_with_nothing_left_to_do_signs_in_to_nothing(client):
    user = create_user(_name("rvemp"), "Kid", "Some-Pass-12345", role_id="share_user")
    raw, _ = create_scoped_api_token(user["id"], "was wider", ["containers:manage"])
    assert client.get("/api/auth/me", headers=_bearer(raw)).status_code == 401
    raw2, _ = create_scoped_api_token(user["id"], "fits", ["shares:read"])
    assert client.get("/api/auth/me", headers=_bearer(raw2)).status_code == 200


# ---------- 3. a wrong inline code counts, and only both steps clear the counters ----------


def test_a_wrong_inline_code_counts_against_the_account(client):
    from backend.totp import generate_totp_secret

    name = _name("rvmfa")
    user = create_user(name, "Two step", "Some-Pass-12345", role_id="share_user")
    enable_user_mfa(user["id"], generate_totp_secret(), [])
    auth_api._failures.clear()
    auth_api._register_failure("testclient", is_ip=True)  # an earlier wrong password from here
    r = client.post("/api/auth/login", json={"username": name, "password": "Some-Pass-12345"})
    assert r.json()["status"] == "mfa_required"
    assert auth_api._norm_key("testclient") in auth_api._failures  # the password alone clears nothing
    r = client.post("/api/auth/login", json={"username": name, "password": "Some-Pass-12345", "mfa_code": "000000"})
    assert r.status_code == 401
    assert auth_api._norm_key(f"account:{name}") in auth_api._failures
    auth_api._failures.clear()


def test_the_right_inline_code_clears_the_counters(client, monkeypatch):
    from backend.totp import generate_totp_code, generate_totp_secret

    name = _name("rvok")
    secret = generate_totp_secret()
    user = create_user(name, "Two step", "Some-Pass-12345", role_id="share_user")
    enable_user_mfa(user["id"], secret, [])
    auth_api._failures.clear()
    auth_api._register_failure("testclient", is_ip=True)
    code = generate_totp_code(secret)
    r = client.post("/api/auth/login", json={"username": name, "password": "Some-Pass-12345", "mfa_code": code})
    assert r.status_code == 200, r.text
    assert auth_api._norm_key("testclient") not in auth_api._failures
    auth_api._failures.clear()


# ---------- 6. Apprise servers and the mail server ----------


@pytest.mark.parametrize(
    "url",
    [
        "json://127.0.0.1/hook",
        "form://localhost:8080/",
        "xml://169.254.169.254/latest",
        "jsons://[::1]/x",
        "mailtos://me:pw@10.0.0.2?smtp=127.0.0.1",
        "http://127.0.0.1/x",
    ],
)
def test_apprise_servers_on_this_machine_are_refused(url):
    from backend.services.ssrf_guard import validate_apprise_url

    assert validate_apprise_url(url)[0] is False


@pytest.mark.parametrize(
    "url",
    ["json://192.168.1.20:8123/hook", "tgram://2134567890:AAAbc/12345", "discord://1/2", "mailto://me:pw@10.0.0.2"],
)
def test_home_servers_and_services_still_pass(url):
    from backend.services.ssrf_guard import validate_apprise_url

    assert validate_apprise_url(url) == (True, "")


def test_the_mail_server_is_checked_too():
    from backend.services.ssrf_guard import validate_mail_host

    assert validate_mail_host("localhost")[0] is False
    assert validate_mail_host("127.0.0.1:25")[0] is False
    assert validate_mail_host("::1")[0] is False
    assert validate_mail_host("10.0.0.5:587") == (True, "")
    assert validate_mail_host("") == (True, "")


def test_saving_or_testing_a_server_on_this_machine_is_refused(client, auth_headers):
    r = client.post("/api/notifications/config", json={"apprise_urls": ["json://127.0.0.1/x"]}, headers=auth_headers)
    assert r.status_code == 400
    r = client.post("/api/notifications/config", json={"smtp_host": "localhost"}, headers=auth_headers)
    assert r.status_code == 400 and "mail server" in r.text
    body = {"channel": "email", "config": {"smtp_host": "127.0.0.1"}}
    assert client.post("/api/notifications/test-channel", json=body, headers=auth_headers).status_code == 400


# ---------- 7. sign-in hours at WebDAV's page and proxy sign-in ----------


@pytest.fixture
def webdav_on(monkeypatch):
    from backend.api import webdav as webdav_api

    engine = type("E", (), {"load_config": lambda self: {"enabled": True}})()
    monkeypatch.setattr(webdav_api, "get_webdav_engine", lambda: engine)
    return webdav_api


def test_webdavs_page_keeps_the_sign_in_hours(client, webdav_on):
    name = _name("rvdav")
    user = create_user(name, "Kid", "Some-Pass-12345", role_id="kid")
    update_user_profile(user["id"], signin_hours=_closed_hours())
    r = client.post(
        "/webdav/auth/login", data={"username": name, "password": "Some-Pass-12345"}, follow_redirects=False
    )
    assert r.status_code == 403 and webdav_on.PORTAL_COOKIE not in r.cookies
    bind = webdav_on._bind("192.0.2.7", "")  # the address and browser it is made for (OS10-SEC-6)
    cookie = webdav_on._sign_webdav_cookie(name, "user", bind=bind)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/webdav/",
        "query_string": b"",
        "client": ("192.0.2.7", 50000),
        "headers": [(b"cookie", f"{webdav_on.PORTAL_COOKIE}={cookie}".encode())],
    }
    assert webdav_on._get_webdav_portal_user(Request(scope), {}) is None
    update_user_profile(user["id"], signin_hours=None)
    assert webdav_on._get_webdav_portal_user(Request(scope), {})["username"] == name


def test_proxy_sign_in_keeps_the_sign_in_hours(client, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "ENABLE_PROXY_SSO", True)
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ["testclient", "127.0.0.1"])
    client.cookies.clear()
    name = _name("rvpx")
    assert client.get("/api/auth/me", headers={"Remote-User": name}).status_code == 200
    me = auth_api.get_user_by_username(name)
    update_user_profile(me["id"], signin_hours=_closed_hours())
    r = client.get("/api/auth/me", headers={"Remote-User": name})
    assert r.status_code == 403 and r.json()["error"] == "outside_signin_hours"


# ---------- 8. nobody edits a stronger account ----------


def test_users_write_cannot_edit_a_stronger_persons_details(client):
    raw, _ = create_scoped_api_token(ADMIN, "provisioner", ["users:read", "users:write", "shares:read"])
    boss = create_user(_name("rvboss"), "Boss", "Some-Pass-12345", role_id="superadmin")
    guest = create_user(_name("rvgst"), "Guest", "Some-Pass-12345", role_id="guest")
    r = client.put(f"/api/users/{boss['id']}", json={"email": "attacker@example.com"}, headers=_bearer(raw))
    assert r.status_code == 403
    assert get_user_by_id(boss["id"]).get("email") != "attacker@example.com"
    r = client.put(f"/api/users/{guest['id']}", json={"email": "guest@example.com"}, headers=_bearer(raw))
    assert r.status_code == 200, r.text
