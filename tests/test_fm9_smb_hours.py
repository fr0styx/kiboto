"""OS9-FILESMEDIA-7: sign-in hours and "must change password" reach the network shares: the person's
Samba account is off while either says no."""

import json
import uuid
from datetime import datetime

import pytest

from backend import config, signin_hours, users_db
from backend.services import smb_hours


class FakeSamba:
    def __init__(self, fail=()):
        self.calls = []
        self.synced = []
        self.fail = set(fail)

    def set_account_enabled(self, name, enabled):
        self.calls.append((name, enabled))
        return name not in self.fail

    def sync_samba_user(self, username, password=None, delete=False):
        self.synced.append((username, password))
        return True


NEVER = json.dumps({"days": [0], "start": "00:00", "end": "00:01"})  # Monday, one minute


@pytest.fixture
def people(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    rows = {
        "kid": {"username": "kid", "status": "active", "signin_hours_json": NEVER},
        "newbie": {"username": "newbie", "status": "active", "must_change_password": 1},
        "mum": {"username": "mum", "status": "active"},
        "off": {"username": "off", "status": "disabled", "signin_hours_json": NEVER},
    }
    monkeypatch.setattr(users_db, "list_users", lambda *a, **k: list(rows.values()))
    monkeypatch.setattr(signin_hours, "datetime", _Tuesday)
    return rows


class _Tuesday(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 2, 0)  # a Tuesday, 02:00


def test_outside_hours_and_before_a_new_password_the_account_is_off(people):
    eng = FakeSamba()
    assert smb_hours.apply(eng) == {"off": ["kid", "newbie"], "on": []}
    assert eng.calls == [("kid", False), ("newbie", False)]
    assert smb_hours.apply(eng) == {"off": [], "on": []}  # once, not every minute


def test_back_on_when_allowed_but_never_one_an_administrator_turned_off(people):
    eng = FakeSamba()
    smb_hours.apply(eng)
    people["kid"]["signin_hours_json"] = ""
    people["newbie"]["must_change_password"] = 0
    people["off"]["signin_hours_json"] = ""
    assert smb_hours.apply(eng) == {"off": [], "on": ["kid", "newbie"]}
    assert ("off", True) not in eng.calls
    assert smb_hours._turned_off() == set()


def test_a_failed_switch_is_tried_again(people):
    eng = FakeSamba(fail={"kid"})
    assert smb_hours.apply(eng)["off"] == ["newbie"]
    eng.fail.clear()
    assert smb_hours.apply(eng)["off"] == ["kid"]
    people["kid"]["signin_hours_json"] = ""
    eng.fail.add("kid")
    assert smb_hours.apply(eng)["on"] == []
    assert "kid" in smb_hours._turned_off()  # still owed its turn back on
    people["kid"]["status"] = "disabled"
    smb_hours.apply(eng)
    assert "kid" not in smb_hours._turned_off()  # turned off by an administrator: left to them


def test_nothing_without_a_file_server(people, monkeypatch):
    monkeypatch.setattr(users_db, "_SAMBA_ENGINE_GETTER", None)
    assert smb_hours.apply() == {"off": [], "on": []}


def test_network_open():
    assert signin_hours.network_open({"username": "a"})
    assert not signin_hours.network_open({"must_change_password": 1})
    assert signin_hours.network_open(None)


def test_a_temporary_password_never_reaches_samba(monkeypatch):
    eng = FakeSamba()
    monkeypatch.setattr(users_db, "_SAMBA_ENGINE_GETTER", lambda: eng)
    monkeypatch.setattr(users_db, "_SAMBA_REFRESH_HOOK", None)
    name = f"fm9{uuid.uuid4().hex[:6]}"
    user = users_db.create_user(name, "New", "Temp-pass-123", must_change_password=True, prehashed="h")
    assert eng.synced and eng.synced[-1][0] == name and eng.synced[-1][1] != "Temp-pass-123"
    users_db.update_user_profile(user["id"], status="disabled")
    users_db.update_user_profile(user["id"], status="active")
    assert eng.calls[-1] == (name, False)  # turned on again, but still before its new password
    users_db.update_user_password(user["id"], "Own-pass-456", prehashed="h")
    assert eng.synced[-1] == (name, "Own-pass-456")
    other = f"fm9{uuid.uuid4().hex[:6]}"
    users_db.create_user(other, "Plain", "Plain-pass-789", prehashed="h")
    assert eng.synced[-1] == (other, "Plain-pass-789")
