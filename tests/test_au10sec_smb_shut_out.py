"""OS10-SEC-8: a person whose network account is turned off (their sign-in hours ended, or an
administrator turned them off) loses what they still have open: SMB sessions and the sign-in
rclone keeps for SFTP and WebDAV."""

import pytest

from backend.services import file_sign_ins, smb_hours, smb_sessions


@pytest.fixture
def recorded(monkeypatch):
    seen = {"closed": [], "forgot": []}
    monkeypatch.setattr(smb_hours, "test_mode", lambda: False)
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: seen["closed"].append(name) or 1)
    monkeypatch.setattr(file_sign_ins, "forget", lambda name="", **_kw: seen["forgot"].append(name))
    return seen


def test_hours_ending_close_the_open_sessions(recorded, monkeypatch, tmp_path):
    from backend import config, users_db

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    rows = [{"username": "kid", "status": "active", "must_change_password": 1}, {"username": "mum", "status": "active"}]
    monkeypatch.setattr(users_db, "list_users", lambda *a, **k: rows)
    eng = type("E", (), {"set_account_enabled": lambda self, name, on: True})()
    assert smb_hours.apply(eng)["off"] == ["kid"]
    assert recorded == {"closed": ["kid"], "forgot": ["kid"]}
    smb_hours.apply(eng)
    assert recorded["closed"] == ["kid"]  # once, when it is turned off


def test_a_person_turned_off_loses_open_sessions(recorded):
    smb_hours.follow_status({"username": "teen"}, False)
    smb_hours.follow_status({"username": "teen"}, True)
    smb_hours.follow_status({}, False)
    assert recorded["closed"] == ["teen"]


def test_tests_leave_the_machine_alone(monkeypatch):
    called = []
    monkeypatch.setattr(smb_sessions, "close_person", lambda name, **_kw: called.append(name))
    smb_hours.shut_out("kid")  # test mode is on
    assert called == []


def _live(sessions):
    return {"supported": True, "sessions": sessions}


def test_only_that_persons_sessions_are_closed(monkeypatch):
    closed = []
    monkeypatch.setattr(
        smb_sessions,
        "list_sessions",
        lambda: _live(
            [
                {"pid": 101, "username": "kid"},
                {"pid": 102, "username": "DEN\\Kid"},
                {"pid": 103, "username": "mum"},
                {"pid": 0, "username": "kid"},
            ]
        ),
    )
    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: closed.append(pid))
    assert smb_sessions.close_person("kid") == 2
    assert closed == [101, 102]


def test_a_session_gone_or_failing_is_skipped(monkeypatch):
    def disconnect(pid):
        raise LookupError("gone") if pid == 1 else RuntimeError("smbcontrol failed")

    monkeypatch.setattr(
        smb_sessions, "list_sessions", lambda: _live([{"pid": 1, "username": "a"}, {"pid": 2, "username": "a"}])
    )
    monkeypatch.setattr(smb_sessions, "disconnect_session", disconnect)
    assert smb_sessions.close_person("a") == 0


def test_nothing_where_sessions_cannot_be_read(monkeypatch):
    monkeypatch.setattr(
        smb_sessions, "list_sessions", lambda: {"supported": False, "sessions": [{"pid": 1, "username": "a"}]}
    )
    assert smb_sessions.close_person("a") == 0

    def broken():
        raise RuntimeError("smbstatus failed")

    monkeypatch.setattr(smb_sessions, "list_sessions", broken)
    assert smb_sessions.close_person("a") == 0
