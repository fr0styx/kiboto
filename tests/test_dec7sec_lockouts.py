"""OS10-SEC-10: an account locked by guesses that all came from outside keeps signing in at home;
per-address locks still hold. OS10-SEC-13: wrong SMB passwords count toward the same account
budget, and a lock never switches off the person's drives."""

import json
import secrets

import pytest
from fastapi.testclient import TestClient

from backend.api import auth as auth_api
from backend.services import ip_block, login_lockout, samba_engine, smb_sessions, smb_signins, ssrf_guard
from backend.users_db import create_user

GOOD = "GoodPass123!"
HOME = ("192.0.2.40", 50000)  # a private address, nothing in front: home
OUTSIDE = {"cf-ray": "8f00"}  # came through a public tunnel: never home


@pytest.fixture(autouse=True)
def no_bridges(monkeypatch):
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    monkeypatch.setattr(auth_api, "_failures", {})


def person():
    name = f"sam{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id="share_user")
    return name


def lock_from_outside(name):
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1):
        auth_api._register_failure(f"account:{name}", from_home=False)


# --- the shared store -----------------------------------------------------------------------------
def test_a_lock_from_outside_holds_outside_only():
    name = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1):
        login_lockout.account_failure(name, from_home=False)
    assert login_lockout.account_remaining(name) > 0
    assert login_lockout.account_remaining(name, from_home=True) == 0
    assert login_lockout.door_wait(name) > 0 and login_lockout.door_wait(name, from_home=True) == 0


@pytest.mark.parametrize("last", [True, None])  # from home, or from an address not known (SFTP)
def test_one_failure_from_home_or_unknown_locks_home_too(last):
    name = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS):
        login_lockout.account_failure(name, from_home=False)
    login_lockout.door_failure(name, True, from_home=last)
    assert login_lockout.account_remaining(name, from_home=True) > 0


def test_a_lock_counted_before_holds_everywhere():
    name = person()
    key = login_lockout.account_key(name)
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1):
        login_lockout.register_failure(key, login_lockout.ACCOUNT_FREE_ATTEMPTS, login_lockout.ACCOUNT_MAX_LOCK_SECS)

    def strip(data):  # an entry written before the home mark existed
        data[key].pop("home", None)
        return None, True

    login_lockout._with_store(strip)
    assert login_lockout.account_remaining(name, from_home=True) > 0


def test_a_name_with_no_account_keeps_its_own_lock_marked_too():
    typed = f"nobody{secrets.token_hex(3)}"
    for _ in range(login_lockout.FREE_ATTEMPTS + 1):
        login_lockout.door_failure(typed, False, from_home=False)
    assert login_lockout.door_wait(typed) > 0 and login_lockout.door_wait(typed, from_home=True) == 0


# --- the web sign-in ------------------------------------------------------------------------------
def test_the_web_sign_in_lets_home_in_while_outside_waits():
    from app import app

    name = person()
    lock_from_outside(name)
    home = TestClient(app, client=HOME)
    r = home.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert r.status_code == 200, r.text
    outside = TestClient(app, client=("192.0.2.41", 50000))
    r = outside.post("/api/auth/login", json={"username": name, "password": GOOD}, headers=OUTSIDE)
    assert r.status_code == 429


def test_failures_from_outside_through_the_sign_in_are_marked_so():
    from app import app

    name = person()
    outside = TestClient(app, client=("192.0.2.42", 50000))
    for i in range(3):
        outside.post("/api/auth/login", json={"username": name, "password": f"wrong-{i}"}, headers=OUTSIDE)
    entry = auth_api._failures[f"account:{name}"]
    assert entry["count"] == 3 and entry["home"] is False
    TestClient(app, client=HOME).post("/api/auth/login", json={"username": name, "password": "wrong-home"})
    assert auth_api._failures[f"account:{name}"]["home"] is True


def test_the_per_address_lock_still_holds_at_home():
    from app import app

    name = person()
    home = TestClient(app, client=("192.0.2.43", 50000))
    codes = [
        home.post("/api/auth/login", json={"username": name, "password": f"wrong-{i}"}).status_code
        for i in range(auth_api._FREE_ATTEMPTS_USER + 2)
    ]
    assert codes[-1] == 429
    assert home.post("/api/auth/login", json={"username": name, "password": GOOD}).status_code == 429


def test_only_an_accounts_lock_is_lifted_at_home():
    auth_api._register_failure("user:x@192.0.2.44", is_ip=False, from_home=False)
    for _ in range(auth_api._FREE_ATTEMPTS_USER + 1):
        auth_api._register_failure("user:x@192.0.2.44", is_ip=False, from_home=False)
    assert auth_api._lockout_remaining("user:x@192.0.2.44", from_home=True) > 0


# --- the WebDAV page and WebDAV -------------------------------------------------------------------
def test_the_webdav_page_lets_home_in_while_outside_waits(webdav_on):
    from app import app

    name = person()
    lock_from_outside(name)
    r = TestClient(app, client=HOME).post(
        "/webdav/auth/login", data={"username": name, "password": GOOD}, follow_redirects=False
    )
    assert r.status_code == 303
    r = TestClient(app, client=("192.0.2.45", 50000)).post(
        "/webdav/auth/login", data={"username": name, "password": GOOD}, headers=OUTSIDE, follow_redirects=False
    )
    assert r.status_code == 429


def test_the_webdav_front_tells_the_lockout_where_a_sign_in_came_from():
    import base64

    from backend.services import webdav_engine, webdav_front

    asked = []
    gate = webdav_engine.gate()
    gate.wait = lambda name, **kw: asked.append((name, kw)) or 30
    client = TestClient(webdav_front.front_app(18085, gate), client=HOME)
    basic = "Basic " + base64.b64encode(b"sam:x").decode()
    assert client.get("/docs/", headers={"authorization": basic}).status_code == 429
    assert asked == [("sam", {"from_home": True})]
    client.get("/docs/", headers={"authorization": basic, **OUTSIDE})
    assert asked[-1] == ("sam", {"from_home": False})


def test_a_wrong_webdav_password_is_counted_with_where_it_came_from(monkeypatch):
    from backend.services import webdav_engine

    name = person()
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1):
        webdav_engine._wrong_password(name, from_home=False)
    assert login_lockout.account_remaining(name) > 0 and login_lockout.account_remaining(name, from_home=True) == 0


# --- SMB --------------------------------------------------------------------------------------------
def _line(user, ip="192.0.2.50", status="NT_STATUS_WRONG_PASSWORD"):
    return json.dumps(
        {"Authentication": {"status": status, "remoteAddress": f"ipv4:{ip}:51234", "clientAccount": user}}
    )


@pytest.fixture
def smb_log(tmp_path, monkeypatch):
    smb_signins._reset_for_tests()
    ip_block._reset_for_tests()
    monkeypatch.setattr(ip_block, "block", lambda *a, **_kw: True)
    path = tmp_path / "auth.json"
    path.write_text("")
    smb_signins.check_once(str(path))  # the start: the end of the file is noted
    yield path
    smb_signins._reset_for_tests()
    ip_block._reset_for_tests()


def _add(path, *lines):
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in lines))


def test_the_account_name_is_read_whatever_form_the_client_sends():
    assert smb_signins.account_name("Sam") == "sam"
    assert smb_signins.account_name("DEN\\sam") == "sam"
    assert smb_signins.account_name("sam@den") == "sam"
    assert smb_signins.account_name("") == ""


def test_wrong_smb_passwords_count_toward_the_accounts_budget(smb_log):
    name = person()
    _add(smb_log, *[_line(name.upper()) for _ in range(3)], _line(name, status="NT_STATUS_OK"))
    assert smb_signins.check_once(str(smb_log)) == 3
    with open(login_lockout._path(), encoding="utf-8") as f:
        entry = json.load(f)[login_lockout.account_key(name)]
    assert entry["count"] == 3 and entry["home"] is True  # from a home address


def test_smb_guesses_from_outside_lock_outside_only(smb_log, monkeypatch):
    from backend.services import home_address

    name = person()
    judged = []
    monkeypatch.setattr(home_address, "from_home", lambda ip, headers, peer="": judged.append(ip) or False)
    _add(smb_log, *[_line(name, ip="192.0.2.60") for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1)])
    smb_signins.check_once(str(smb_log))
    assert judged == ["192.0.2.60"]  # each address judged once a round
    assert login_lockout.account_remaining(name) > 0 and login_lockout.account_remaining(name, from_home=True) == 0


def test_a_name_with_no_account_locks_nobody(smb_log):
    typed = f"nobody{secrets.token_hex(3)}"
    _add(smb_log, _line(typed), _line(""))
    assert smb_signins.check_once(str(smb_log)) == 2
    try:
        with open(login_lockout._path(), encoding="utf-8") as f:
            kept = json.load(f)
    except FileNotFoundError:  # nothing was ever counted in this worker
        kept = {}
    assert login_lockout.account_key(typed) not in kept and login_lockout.name_key(typed) not in kept


def test_a_lock_from_smb_guesses_leaves_the_persons_drives_alone(smb_log, monkeypatch):
    touched = []
    name = person()
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: touched.append(("close", name)))
    monkeypatch.setattr(
        samba_engine,
        "get_samba_engine",
        lambda: type("E", (), {"sync_samba_user": lambda *a, **k: touched.append(a)})(),
    )
    _add(smb_log, *[_line(name) for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1)])
    smb_signins.check_once(str(smb_log))
    assert login_lockout.account_remaining(name, from_home=True) > 0
    assert touched == []  # Samba's account and open sessions are untouched: the right password still opens
