"""A home is made only through the one way homes are made (OS9-FILESMEDIA-16), and an account's
failed sign-ins through WebDAV and SFTP count in the same per-account lockout as the web sign-in."""

import io
import json
import os
import secrets

import pytest

from backend.api import auth as auth_api
from backend.services import login_lockout, rclone_auth_proxy
from backend.users_db import create_user, get_user_by_username

GOOD = "GoodPass123!"


def person(prefix="lk"):
    name = f"{prefix}{secrets.token_hex(3)}"
    return name, create_user(name, name, GOOD, role_id="share_user")


def proxy(monkeypatch, user, password, door="sftp"):
    """One sign-in through the SFTP (or WebDAV) proxy, in this process: its exit code."""
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": user, "pass": password})))
    monkeypatch.setattr("sys.argv", ["rclone_auth_proxy"] + ([door] if door == "sftp" else []))
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    return done.value.code


# --- one budget of guesses per account -----------------------------------------------------------
def test_proxy_failures_count_in_the_accounts_own_lockout(monkeypatch):
    name, _ = person()
    assert proxy(monkeypatch, name, "wrong-1") == 1
    assert login_lockout.account_remaining(name) == 0
    with open(login_lockout._path(), encoding="utf-8") as f:
        assert json.load(f)[login_lockout.account_key(name)]["count"] == 1
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        login_lockout.account_failure(name)  # guesses through the web sign-in or the WebDAV page
    assert login_lockout.account_remaining(name) > 0
    assert proxy(monkeypatch, name, GOOD) == 1  # locked through every door, the right password too


def test_a_name_with_no_account_keeps_no_account_counter(monkeypatch):
    typed = f"Typed-Secret-{secrets.token_hex(3)}"
    assert proxy(monkeypatch, typed, "x") == 1
    with open(login_lockout._path(), encoding="utf-8") as f:
        kept = json.load(f)
    assert login_lockout.account_key(typed) not in kept and f"webdav:{typed.lower()}" in kept


def test_the_web_sign_in_waits_for_guesses_made_elsewhere(client, monkeypatch):
    name, _ = person()
    monkeypatch.setattr(auth_api, "_failures", {})
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        login_lockout.account_failure(name)  # through SFTP or WebDAV
    assert auth_api._lockout_remaining(f"account:{name}") > 0
    r = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert r.status_code == 429


def test_web_sign_in_failures_count_for_webdav_and_sftp_too(client, monkeypatch):
    name, _ = person()
    monkeypatch.setattr(auth_api, "_failures", {})
    auth_api._register_failure(f"account:{name}")
    with open(login_lockout._path(), encoding="utf-8") as f:
        assert json.load(f)[f"account:{name}"]["count"] == 1
    for _ in range(auth_api._FREE_ATTEMPTS_ACCOUNT):
        auth_api._register_failure(f"account:{name}")
    assert login_lockout.account_remaining(name) > 0 and auth_api._lockout_remaining(f"account:{name}") > 0
    assert proxy(monkeypatch, name, GOOD) == 1


def test_the_webdav_page_counts_in_the_account_and_waits_for_it(client, webdav_on):
    name, _ = person()
    r = client.post("/webdav/auth/login", data={"username": name, "password": "wrong-password-1"})
    assert r.status_code == 200
    with open(login_lockout._path(), encoding="utf-8") as f:
        assert json.load(f)[f"account:{name}"]["count"] == 1
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        login_lockout.account_failure(name)
    r = client.post("/webdav/auth/login", data={"username": name, "password": GOOD})
    assert r.status_code == 429
    r = client.post("/webdav/auth/login", data={"username": "nobody-here", "password": "x"})
    assert r.status_code == 200  # a name with no account is not held by another's lockout


# --- twenty wrong passwords in a row at any door lock the account at every door --------------------
@pytest.fixture
def addresses(monkeypatch):
    """The address counting (tested on its own elsewhere) only noted, so an address is never blocked."""
    from backend.services import ip_block

    noted = []
    monkeypatch.setattr(ip_block, "record_auth_failure", lambda ip, service="web": noted.append(service))
    monkeypatch.setattr(auth_api, "_failures", {})
    return noted


@pytest.fixture
def front(monkeypatch, addresses):
    """Kiboto's WebDAV front with rclone behind it answering for itself, as it does from its own
    cache: a password it has seen before lets in, any other is a 401 the proxy never hears of."""
    import base64

    import httpx
    from starlette.testclient import TestClient

    from backend.services import webdav_engine, webdav_front

    reached = []

    def rclone(request):
        reached.append(request)
        auth = request.headers.get("authorization", "")
        if base64.b64decode(auth[6:]).decode().endswith(f":{GOOD}"):
            return httpx.Response(207, content=b"<multistatus/>")
        return httpx.Response(401, headers={"www-authenticate": 'Basic realm="rclone"'})

    monkeypatch.setattr(webdav_front, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(rclone)))
    app = TestClient(webdav_front.front_app(18084, webdav_engine.gate()), client=("203.0.113.9", 50000))

    def dav(name, password):
        token = base64.b64encode(f"{name}:{password}".encode()).decode()
        return app.request("PROPFIND", "/", headers={"authorization": f"Basic {token}", "depth": "0"}).status_code

    dav.reached = reached
    return dav


def kept(name):
    try:
        with open(login_lockout._path(), encoding="utf-8") as f:
            return json.load(f).get(login_lockout.account_key(name)) or {}
    except FileNotFoundError:  # nothing counted at all yet
        return {}


def locked_everywhere(client, name):
    assert login_lockout.door_wait(name) > 0
    assert auth_api._lockout_remaining(f"account:{name}") > 0
    assert client.post("/api/auth/login", json={"username": name, "password": GOOD}).status_code == 429


def test_twenty_wrong_sftp_passwords_lock_the_account_at_every_door(client, monkeypatch, addresses):
    name, _ = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        assert proxy(monkeypatch, name, "wrong-sftp") == 1
    assert kept(name)["count"] == login_lockout.ACCOUNT_FREE_ATTEMPTS
    locked_everywhere(client, name)
    before = kept(name)
    assert proxy(monkeypatch, name, "wrong-again") == 1 and proxy(monkeypatch, name, GOOD) == 1
    assert kept(name)["count"] == before["count"] and kept(name)["locked_until"] == before["locked_until"]


def test_twenty_wrong_webdav_passwords_lock_the_account_at_every_door(client, front):
    name, _ = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        assert front(name, "wrong-dav") == 401  # answered by rclone itself: the proxy never ran
    assert kept(name)["count"] == login_lockout.ACCOUNT_FREE_ATTEMPTS
    locked_everywhere(client, name)
    before, sent = kept(name), len(front.reached)
    # the right password rclone has seen before is answered here, never reaching rclone's cache
    assert front(name, GOOD) == 429 and front(name, "wrong-again") == 429
    assert len(front.reached) == sent
    assert kept(name)["count"] == before["count"] and kept(name)["locked_until"] == before["locked_until"]


def test_twenty_wrong_passwords_on_the_webdav_page_lock_the_account_at_every_door(client, webdav_on, addresses):
    name, _ = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        assert client.post("/webdav/auth/login", data={"username": name, "password": "wrong-page"}).status_code == 200
    assert kept(name)["count"] == login_lockout.ACCOUNT_FREE_ATTEMPTS
    locked_everywhere(client, name)
    before = kept(name)
    assert client.post("/webdav/auth/login", data={"username": name, "password": GOOD}).status_code == 429
    assert kept(name)["count"] == before["count"] and kept(name)["locked_until"] == before["locked_until"]


def test_wrong_passwords_mixed_across_the_doors_are_one_budget(client, monkeypatch, front):
    name, _ = person()
    for _ in range(7):
        auth_api._register_failure(f"account:{name}")  # the web sign-in
    for _ in range(7):
        assert front(name, "wrong-dav") == 401
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS - 15):
        assert proxy(monkeypatch, name, "wrong-sftp") == 1
    assert login_lockout.door_wait(name) == 0  # one guess left
    assert proxy(monkeypatch, name, "wrong-sftp") == 1
    assert kept(name)["count"] == login_lockout.ACCOUNT_FREE_ATTEMPTS
    locked_everywhere(client, name)
    assert front(name, GOOD) == 429 and proxy(monkeypatch, name, GOOD) == 1


def test_the_webdav_proxy_leaves_counting_to_the_front(monkeypatch):
    name, _ = person()
    assert proxy(monkeypatch, name, "wrong", door="webdav") == 1
    assert kept(name) == {}  # counted once, by the front that saw the 401


def test_a_count_that_cannot_be_kept_is_zero(monkeypatch):
    def broken(fn):
        raise OSError("read-only")

    monkeypatch.setattr(login_lockout, "_with_store", broken)
    assert login_lockout.register_failure("account:x") == 0


# --- the WebDAV page makes a missing home only the way homes are made ----------------------------
@pytest.fixture
def portal(client, webdav_on, monkeypatch):
    from backend.api import webdav as webdav_api

    name, user = person("wh")
    bind = webdav_api._bind("testclient", "Mozilla/5.0")  # the address and browser the tests use
    client.cookies.set(webdav_api.PORTAL_COOKIE, webdav_api._sign_webdav_cookie(name, "user", bind=bind))
    yield name, user
    client.cookies.clear()


def test_a_missing_home_is_made_as_every_home_is(client, portal, monkeypatch, tmp_path):
    from backend.services import user_spaces

    name, user = portal
    stale = get_user_by_username(name)["home_directory"]
    assert not os.path.isdir(stale)
    made = []
    home = tmp_path / "homes" / name

    def ensure(username, quota_bytes=0, **_kw):
        made.append(username)
        home.mkdir(parents=True)
        return {"home": str(home), "subvolume": True, "fs_quota": False}

    monkeypatch.setattr(user_spaces, "ensure_home", ensure)
    r = client.get("/webdav/", headers={"accept": "text/html", "user-agent": "Mozilla/5.0"})
    assert made == [name] and not os.path.isdir(stale)  # never a plain folder at the stale place
    assert r.status_code != 503


def test_a_home_that_cannot_be_made_is_said_not_made_by_hand(client, portal, monkeypatch):
    from backend.services import user_spaces

    name, _ = portal

    def refuse(username, quota_bytes=0, **_kw):
        raise RuntimeError("the host door refused it")

    monkeypatch.setattr(user_spaces, "ensure_home", refuse)
    r = client.get("/webdav/", headers={"accept": "text/html", "user-agent": "Mozilla/5.0"})
    assert r.status_code == 503
    assert not os.path.isdir(get_user_by_username(name)["home_directory"])
