"""SMB follows a person's sign-in hours whichever way users_db hands their row over: list_users()
gives the hours read already (signin_hours), get_user_by_id() the stored text (signin_hours_json).
Reading only the stored key found no hours in list_users() rows, so the once-a-minute check that
turns a kid's network account off outside their hours never did."""

import secrets
from datetime import datetime

import pytest

from backend import config, signin_hours, users_db
from backend.services import smb_hours

NEVER = {"days": [0], "start": "00:00", "end": "00:01"}  # Monday, one minute


class _Tuesday(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 2, 0)  # a Tuesday, 02:00


class FakeSamba:
    def __init__(self):
        self.calls = []

    def set_account_enabled(self, name, enabled):
        self.calls.append((name, enabled))
        return True


@pytest.fixture
def kid(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(signin_hours, "datetime", _Tuesday)
    monkeypatch.setattr(users_db, "_samba_engine", lambda: None)
    name = f"sam{secrets.token_hex(3)}"
    users_db.create_user(name, name, "GoodPass123!", role_id="share_user")
    uid = users_db.get_user_by_username(name)["id"]
    users_db.update_user_profile(uid, signin_hours=NEVER)
    return name, uid


def test_both_row_shapes_say_the_same(kid):
    name, uid = kid
    listed = next(u for u in users_db.list_users() if u["username"] == name)
    assert "signin_hours_json" not in listed and listed["signin_hours"] == NEVER
    stored = users_db.get_user_by_id(uid)
    assert signin_hours.network_open(stored) is False
    assert signin_hours.network_open(listed) is False
    assert signin_hours.account_allowed(listed) is False


def test_the_minute_check_turns_the_account_off_outside_its_hours(kid):
    name, _ = kid
    eng = FakeSamba()
    assert name in smb_hours.apply(eng)["off"]
    assert (name, False) in eng.calls


def test_no_hours_in_either_shape_is_open():
    assert signin_hours.of_account({"signin_hours": None}) is None
    assert signin_hours.of_account({"signin_hours_json": ""}) is None
    assert signin_hours.of_account(None) is None
    assert signin_hours.network_open({"signin_hours": None, "must_change_password": 0}) is True
