"""OS9-FILESMEDIA-4: over SMB a role may do no more with files than on the web: a guest reads a
share whose default is "write", a role with no file rights is not let in, and a guest's own private
folder opens read-only."""

import os

import pytest

from backend.services import samba_engine, share_access
from backend.services.samba_engine import SambaShareConfig, access_lines
from backend.users_db import create_user, delete_user, get_user_by_username


@pytest.fixture
def people():
    def make(name, role):
        return get_user_by_username(name) or create_user(name, name.title(), "GoodPass123!", role_id=role)

    made = {
        "gus": make("fm9_gus", "guest"),
        "ops": make("fm9_ops", "app_operator"),
        "sue": make("fm9_sue", "share_user"),
    }
    yield made
    for user in made.values():  # the household other tests see stays as it was
        delete_user(user["id"])


def _lines(share="family"):
    return access_lines(SambaShareConfig(name=share, path=f"/mnt/user/{share}"))


def test_role_caps_follow_the_web_scopes():
    caps = samba_engine.role_caps()
    assert caps["guest"] == "read" and caps["share_user"] == "write" and caps["superadmin"] == "write"
    assert caps["app_operator"] == "read"  # system:view opens Files read-only on the web too
    assert caps["backup_operator"] == "read"


def test_a_guest_reads_a_share_everyone_may_write(people, monkeypatch):
    share_access.save_config({"default_level": "write", "shares": {}})
    lines = _lines()
    valid = lines[0].split("=", 1)[1].split()
    assert {"fm9_gus", "fm9_sue", "admin"} <= set(valid)
    readers = lines[1].split("=", 1)[1].split()
    assert "fm9_gus" in readers and "fm9_sue" not in readers and "admin" not in readers


def test_a_role_without_file_rights_is_not_let_in(people, monkeypatch):
    share_access.save_config({"default_level": "write", "shares": {}})
    monkeypatch.setattr(samba_engine, "role_caps", lambda: {"guest": "read", "share_user": "write"})
    valid = _lines()[0].split("=", 1)[1].split()
    assert "fm9_ops" not in valid and "fm9_sue" in valid


def test_capped():
    assert samba_engine._capped("write", "read") == "read"
    assert samba_engine._capped("read", "write") == "read"
    assert samba_engine._capped("write", "none") == "none"
