"""After settings came back on Kiboto OS (VM trial A, 8 Dec): Samba's accounts are not in the copy, so
each person's shares open again at their first sign-in on the web, and the restore, that sign-in and
the Shared folders page say so."""

import json

import pytest

from backend.services import moved_in, samba_engine, smb_after_move
from backend.services.samba_engine import SambaEngine

PEOPLE = [
    {"username": "admin", "status": "active", "idp_type": "local"},
    {"username": "sam", "status": "active", "idp_type": "local"},
    {"username": "den", "status": "active", "idp_type": "local", "mfa_enabled": 1},
    {"username": "away", "status": "disabled", "idp_type": "local"},
    {"username": "dir", "status": "active", "idp_type": "ldap"},
]


@pytest.fixture
def restored(monkeypatch, tmp_path):
    monkeypatch.setattr(smb_after_move, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(moved_in, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr("backend.users_db.list_users", lambda *_a, **_kw: PEOPLE)
    monkeypatch.setattr("backend.users_db.smb_has_own_password", lambda user, **_kw: bool(user.get("mfa_enabled")))
    (tmp_path / moved_in.SMB_AT_SIGN_IN).write_text('{"done": []}')  # moved_in.mark at the start after it
    return tmp_path


def test_nothing_is_said_when_no_settings_came_back(tmp_path):
    assert smb_after_move.waiting(str(tmp_path), PEOPLE) is None
    assert smb_after_move.note_for(PEOPLE[1], str(tmp_path)) == ""
    smb_after_move.note_done("sam", str(tmp_path))  # no record: none is made
    assert not smb_after_move.pending(str(tmp_path))


def test_who_waits_and_what_each_is_told(restored):
    assert smb_after_move.waiting() == ["admin", "den", "sam"]  # active accounts of this NAS only
    assert smb_after_move.note_for(PEOPLE[1]) == "sign_in"
    assert smb_after_move.note_for(PEOPLE[2]) == "own_password"  # two-step: a shared folders password
    assert smb_after_move.note_for(PEOPLE[4]) == ""
    smb_after_move.note_done("sam")
    smb_after_move.note_done("sam")
    assert json.loads((restored / smb_after_move.RECORD).read_text()) == {"done": ["sam"]}
    assert smb_after_move.waiting() == ["admin", "den"] and smb_after_move.note_for(PEOPLE[1]) == ""


def test_samba_taking_a_password_gives_the_person_their_shares_back(restored, monkeypatch):
    monkeypatch.setattr(SambaEngine, "_sync_samba_user", lambda self, username, password=None, delete=False: True)
    monkeypatch.setattr(samba_engine, "note_password_handed", lambda username, ok: None)
    engine = SambaEngine()
    assert engine.sync_samba_user("den", password="Abcde-fghij")  # a new shared folders password
    engine.sync_samba_user("sam", delete=True)
    assert smb_after_move.waiting() == ["admin", "sam"]


def test_the_first_sign_in_after_the_restore_says_the_shares_are_back(restored, client, monkeypatch):
    monkeypatch.setattr(SambaEngine, "_sync_samba_user", lambda self, username, password=None, delete=False: True)
    first = client.post("/api/auth/login", json={"password": "admin"})
    assert first.status_code == 200 and first.json()["shares_note"] == "back"
    assert "admin" not in smb_after_move.waiting()
    again = client.post("/api/auth/login", json={"password": "admin"})
    assert again.json()["shares_note"] == ""


def test_the_shared_folders_page_names_who_waits(restored, client, auth_headers, monkeypatch):
    status = client.get("/api/samba/status", headers=auth_headers).json()
    assert status["after_restore_waiting"] == ["admin", "den", "sam"] and status["after_restore_me"] == "sign_in"
    smb_after_move.note_done("admin")
    status = client.get("/api/samba/status", headers=auth_headers).json()
    assert status["after_restore_waiting"] == ["den", "sam"] and status["after_restore_me"] == ""
    monkeypatch.setattr(smb_after_move, "DATA_DIR", str(restored / "elsewhere"))
    status = client.get("/api/samba/status", headers=auth_headers).json()
    assert status["after_restore_waiting"] == [] and status["after_restore_me"] == ""
