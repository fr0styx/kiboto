"""Turning two-factor on ends the person's open SMB sessions, as the first passkey does.

From then on the account password no longer opens the shared folders (SEC-28), but Samba refuses
only new sessions: an open mapped drive kept working with it. Its sessions now end, so the drive asks
for the shared folders' own password. While tests run nothing reaches the machine's own Samba."""

import secrets

import pytest

from backend.api import auth as auth_api
from backend.services import samba_engine, smb_sessions
from backend.totp import generate_totp_code
from backend.users_db import create_user

GOOD = "GoodPass123!"


class Passdb:
    def sync_samba_user(self, username, password=None, delete=False):
        return True

    def list_shares(self):
        return []


@pytest.fixture
def ended(monkeypatch):
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: Passdb())
    closed = []
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: closed.append(name) or 1)
    monkeypatch.setattr(auth_api, "_testing", lambda: False)  # as on a real machine, for this route only
    return closed


def _person(client):
    name = f"den{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id="share_user")
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert r.status_code == 200, r.text
    token = r.json().get("token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    setup = client.post("/api/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    return name, headers, setup.json()


def _enable(client, headers, setup, code):
    body = {
        "secret": setup["secret"],
        "code": code,
        "recovery_codes": setup["recovery_codes"],
        "current_password": GOOD,
    }
    return client.post("/api/auth/mfa/enable", headers=headers, json=body)


def test_turning_two_factor_on_ends_the_persons_open_drives(client, ended):
    name, headers, setup = _person(client)
    r = _enable(client, headers, setup, generate_totp_code(setup["secret"]))
    assert r.status_code == 200, r.text
    assert ended == [name]


def test_a_failed_turn_on_leaves_the_drives_alone(client, ended):
    _, headers, setup = _person(client)
    assert _enable(client, headers, setup, "000000").status_code == 400
    assert ended == []


def test_while_tests_run_samba_is_not_asked(monkeypatch):
    called = []
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: called.append(name))
    auth_api._end_open_drives("den")
    assert called == []
