"""WebDAV from home keeps working while an account is locked from outside only (OS10-SEC-10).

The WebDAV front let a home sign-in past an outside-only lock, but rclone's auth proxy, which sees no
address, held every lock and refused it; the front then counted that 401 as a wrong password from
home, which turned the lock into one that holds at home too. The front now tells the proxy "from
home" inside the proof only it can make, and a 401 while the account is locked is answered as the
lock, never counted as a guess. SFTP has no address at the proxy: every lock holds for it."""

import base64
import io
import json
import secrets
import sys

import httpx
import pytest
from starlette.testclient import TestClient

from backend.services import login_lockout, rclone_auth_proxy, webdav_engine, webdav_front
from backend.users_db import create_user

GOOD = "GoodPass123!"
SECRET = webdav_front.front_env()[webdav_front.FRONT_ENV]


@pytest.fixture
def person(tmp_path, monkeypatch):
    name = "dav" + secrets.token_hex(3)
    create_user(name, name, GOOD, role_id="share_user", home_directory=str(tmp_path / name))
    (tmp_path / name).mkdir()
    monkeypatch.setattr("backend.config.POOL_PATH", str(tmp_path))
    monkeypatch.setenv(rclone_auth_proxy.FRONT_ENV, SECRET)
    return name


def _lock_from_outside(name):
    for _ in range(login_lockout.ACCOUNT_FREE_ATTEMPTS + 1):
        login_lockout.account_failure(name, from_home=False)
    assert login_lockout.door_wait(name) > 0 and login_lockout.door_wait(name, from_home=True) == 0


def _proxy(monkeypatch, user, password, door=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": user, "pass": password})))
    monkeypatch.setattr("sys.argv", ["rclone_auth_proxy"] + ([door] if door else []))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    return done.value.code


def _entry(name):
    return login_lockout._with_store(lambda data: (dict(data.get(login_lockout.account_key(name)) or {}), False))


def test_the_proof_says_home_only_for_what_the_front_judged_so():
    assert rclone_auth_proxy.HOME_PROOF == webdav_front.HOME_PROOF
    argv = ["proxy"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(rclone_auth_proxy.FRONT_ENV, SECRET)
        assert rclone_auth_proxy.front_says("pw\x00" + SECRET, argv) == ("pw", False)
        assert rclone_auth_proxy.front_says("pw\x00home:" + SECRET, argv) == ("pw", True)
        assert rclone_auth_proxy.front_says("p\x00w\x00home:" + SECRET, argv) == ("p\x00w", True)
        for forged in ("pw\x00home:", "pw\x00home:not-it", "pw\x00home", "pw"):
            with pytest.raises(SystemExit):
                rclone_auth_proxy.front_says(forged, argv)
        assert rclone_auth_proxy.front_says("pw\x00home:" + SECRET, ["proxy", "sftp"])[1] is False


def test_webdav_from_home_signs_in_through_an_outside_only_lock(monkeypatch, person):
    _lock_from_outside(person)
    before = _entry(person)
    assert _proxy(monkeypatch, person, f"{GOOD}\x00home:{SECRET}") in (0, None)
    assert _proxy(monkeypatch, person, f"{GOOD}\x00{SECRET}") == 1  # from outside the lock holds
    after = _entry(person)
    assert after.get("count") == before.get("count") and after.get("home") is False  # nothing counted


def test_sftp_holds_every_lock(monkeypatch, person):
    _lock_from_outside(person)
    assert _proxy(monkeypatch, person, GOOD, door="sftp") == 1


def _front(monkeypatch, answers, home, wait):
    seen = []

    def answer(request):
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(answers, content=b"")

    told = {"failed": [], "user_failed": []}
    monkeypatch.setattr(webdav_front, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    gate = webdav_front.Gate(
        client_ip=lambda _r: "192.0.2.9",
        blocked=lambda _ip: False,
        failed=lambda ip: told["failed"].append(ip),
        observe=lambda *_a, **_kw: None,
        wait=wait,
        user_failed=lambda name, **kw: told["user_failed"].append((name, kw)),
        home=lambda _r: home,
    )
    client = TestClient(webdav_front.front_app(18084, gate), client=("192.0.2.9", 5000))
    basic = "Basic " + base64.b64encode(b"anna:pw").decode()
    resp = client.request("PROPFIND", "/", headers={"authorization": basic})
    return resp, seen, told


@pytest.mark.parametrize("home", [True, False])
def test_the_front_passes_its_judgement_on_in_the_proof(monkeypatch, home):
    _, seen, _ = _front(monkeypatch, 207, home, lambda *_a, **_kw: 0)
    pair = base64.b64decode(seen[-1][6:]).decode()
    assert pair == "anna:pw\x00" + ("home:" if home else "") + SECRET


def test_a_401_while_the_account_is_locked_is_the_lock_not_a_guess(monkeypatch):
    waits = iter([0, 30])  # free when the request went on, locked by the time rclone answered
    resp, _, told = _front(monkeypatch, 401, True, lambda *_a, **_kw: next(waits))
    assert resp.status_code == 429 and resp.headers["retry-after"] == "30"
    assert told == {"failed": [], "user_failed": []}


def test_a_wrong_password_is_still_counted_as_from_home(monkeypatch):
    resp, _, told = _front(monkeypatch, 401, True, lambda *_a, **_kw: 0)
    assert resp.status_code == 401
    assert told == {"failed": ["192.0.2.9"], "user_failed": [("anna", {"from_home": True})]}


def test_the_real_gate_reads_the_lock_with_the_home_mark(monkeypatch, person):
    _lock_from_outside(person)
    gate = webdav_engine.gate()
    assert gate.wait(person, from_home=True) == 0 and gate.wait(person) > 0
