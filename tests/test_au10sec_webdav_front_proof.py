"""OS10-SEC-17: rclone's WebDAV on loopback signs in only what came through Kiboto's front, which
counts every wrong password; a local program trying passwords there directly gets nowhere."""

import base64
import io
import json
import sys

import httpx
import pytest
from starlette.testclient import TestClient

from backend.services import rclone_auth_proxy, webdav_engine, webdav_front
from backend.users_db import create_user

GOOD = "GoodPass123!"


def _proxy(monkeypatch, user, password, door="webdav", secret=None):
    if secret is not None:
        monkeypatch.setenv(rclone_auth_proxy.FRONT_ENV, secret)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": user, "pass": password})))
    monkeypatch.setattr("sys.argv", ["rclone_auth_proxy"] + ([door] if door == "sftp" else []))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    return done.value.code


@pytest.fixture
def person(tmp_path, monkeypatch):
    import secrets as s

    name = "dav" + s.token_hex(3)
    user = create_user(name, name, GOOD, role_id="share_user", home_directory=str(tmp_path / name))
    (tmp_path / name).mkdir()
    monkeypatch.setattr("backend.config.POOL_PATH", str(tmp_path))
    return user["username"]


def test_the_proxy_and_the_front_name_the_proof_alike():
    assert rclone_auth_proxy.FRONT_ENV == webdav_front.FRONT_ENV
    assert rclone_auth_proxy.FRONT_SEP == webdav_front.FRONT_SEP


def test_a_right_password_without_the_front_proof_is_refused(monkeypatch, person):
    secret = webdav_front.front_env()[webdav_front.FRONT_ENV]
    assert _proxy(monkeypatch, person, GOOD, secret=secret) == 1  # straight to the loopback port
    assert _proxy(monkeypatch, person, GOOD + "\x00not-the-secret", secret=secret) == 1
    assert _proxy(monkeypatch, person, GOOD + "\x00" + secret, secret=secret) in (0, None)


def test_without_the_secret_and_for_sftp_nothing_changes():
    assert rclone_auth_proxy.through_front("pw", ["proxy", "sftp"]) == "pw"
    assert rclone_auth_proxy.through_front("pw", ["proxy"]) == "pw"  # an rclone started before


def test_the_front_adds_its_proof_to_what_it_passes_on(monkeypatch):
    seen = []

    def answer(request):
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(207, content=b"<multistatus/>")

    monkeypatch.setattr(webdav_front, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    client = TestClient(webdav_front.front_app(18084, webdav_engine.gate()), client=("192.0.2.9", 5000))
    basic = "Basic " + base64.b64encode(b"anna:pw").decode()
    client.request("PROPFIND", "/", headers={"authorization": basic})
    pair = base64.b64decode(seen[-1][6:]).decode()
    # 192.0.2.9 with nothing in front is judged home: the proof says so (OS10-SEC-10)
    assert pair == "anna:pw\x00home:" + webdav_front.front_env()[webdav_front.FRONT_ENV]
    assert webdav_front.with_front_proof("Bearer x") == "Bearer x"
    assert webdav_front.with_front_proof("Basic !!!") == "Basic !!!"


def test_rclone_is_started_with_the_secret(monkeypatch):
    env = webdav_front.front_env()
    assert list(env) == [webdav_front.FRONT_ENV] and len(env[webdav_front.FRONT_ENV]) >= 24
