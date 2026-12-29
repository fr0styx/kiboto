"""`kiboto reset-admin` (OS10-DOOR-16): root makes the one-time password and keeps its own hash of it
in the root service's copy; a hash the data's owner wrote into the accounts database, a note naming
another account, or a link in place of the note never decides what the copy accepts."""

import io
import os
from pathlib import Path

import pytest

from backend import reset_admin
from backend.passwords import hash_password
from backend.services import admin_second_steps, console_reset
from backend.services import admin_verifiers as av
from tests.test_admin_verifiers import NEWER, RIGHT, admin_in_copy, copy, stored  # noqa: F401 (the fixture)
from tests.test_e4_reset_admin import _admins, _run, own_db  # noqa: F401 (the fixture)

ROOT = Path(__file__).resolve().parents[1]
PLANTED = "Planted-Pass-63"


def _sync(monkeypatch, note, password, *more):
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    return console_reset.main(["sync", str(note), *more])


@pytest.fixture
def db(monkeypatch):
    rows = {
        "u1": {"username": "admin", "hash": hash_password(NEWER)},
        "u2": {"username": "b", "hash": hash_password(RIGHT)},
    }
    monkeypatch.setattr(av, "_from_database", lambda: rows)
    return rows


def test_root_keeps_its_own_hash_of_the_password_it_made(copy, db, monkeypatch, tmp_path):  # noqa: F811
    admin_in_copy("u1", RIGHT)
    note = tmp_path / "note"
    note.write_text("u1")
    assert _sync(monkeypatch, note, NEWER) == 0
    assert av.verify_here("u1", NEWER) and stored()["admins"]["u1"]["hash"] != db["u1"]["hash"]


def test_a_hash_planted_in_the_database_is_never_copied(copy, db, monkeypatch, tmp_path):  # noqa: F811
    admin_in_copy("u1", RIGHT)
    db["u1"]["hash"] = hash_password(PLANTED)  # the data's owner wrote its own over the reset's
    note = tmp_path / "note"
    note.write_text("u1")
    assert _sync(monkeypatch, note, NEWER) == 1
    assert not av.verify_here("u1", PLANTED) and av.verify_here("u1", RIGHT)
    assert _sync(monkeypatch, note, "") == 1  # no password handed over: nothing set


def test_a_note_naming_another_account_sets_nothing(copy, db, monkeypatch, tmp_path):  # noqa: F811
    admin_in_copy("u1", RIGHT)
    note = tmp_path / "note"
    note.write_text("u2")  # u2's database hash is not the one-time password's
    assert _sync(monkeypatch, note, NEWER) == 1 and "u2" not in stored()["admins"]


def test_a_link_or_fifo_in_place_of_the_note_is_not_read(copy, db, monkeypatch, tmp_path):  # noqa: F811
    real = tmp_path / "real"
    real.write_text("u1")
    os.symlink(real, tmp_path / "note")
    assert _sync(monkeypatch, tmp_path / "note", NEWER) == 1
    os.mkfifo(tmp_path / "fifo")
    assert _sync(monkeypatch, tmp_path / "fifo", NEWER) == 1  # at once, not waiting for a writer


def test_clear_2fa_takes_that_accounts_second_step_out(copy, db, monkeypatch, tmp_path):  # noqa: F811
    cleared = []
    monkeypatch.setattr(admin_second_steps, "console_clear_here", lambda uid: cleared.append(uid) or True)
    note = tmp_path / "note"
    note.write_text("u1")
    assert _sync(monkeypatch, note, NEWER) == 0 and cleared == []
    assert _sync(monkeypatch, note, NEWER, "--clear-2fa") == 0 and cleared == ["u1"]
    assert _sync(monkeypatch, note, PLANTED, "--clear-2fa") == 1 and cleared == ["u1"]  # not the password made
    assert console_reset.main(["sync", str(note), "--other"]) == 2 and console_reset.main([]) == 2


def test_it_says_whether_roots_own_copy_lost_the_authenticator(copy, db, monkeypatch, tmp_path, capsys):  # noqa: F811
    note = tmp_path / "note"
    note.write_text("u1")
    monkeypatch.setattr(admin_second_steps, "console_clear_here", lambda uid: False)  # it held none
    assert _sync(monkeypatch, note, NEWER, "--clear-2fa") == 0 and capsys.readouterr().out == ""
    monkeypatch.setattr(admin_second_steps, "console_clear_here", lambda uid: True)
    assert _sync(monkeypatch, note, NEWER, "--clear-2fa") == 0 and "removed too" in capsys.readouterr().out

    def broken(uid):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(admin_second_steps, "console_clear_here", broken)
    assert _sync(monkeypatch, note, NEWER, "--clear-2fa") == 0
    assert "still has the account's authenticator" in capsys.readouterr().err


def test_root_makes_the_password_and_the_reset_sets_that_one(own_db, monkeypatch, capsys):  # noqa: F811
    assert console_reset.main(["new-password"]) == 0
    made = capsys.readouterr().out.strip()
    assert made.startswith("Kb-")
    monkeypatch.setattr("sys.stdin", io.StringIO(made + "\n"))
    code, out, _ = _run("--password-stdin")
    assert code == 0 and made in out
    (admin,) = _admins(own_db)
    from backend.passwords import verify_password

    assert verify_password(made, own_db.get_user_by_id(admin["id"])["password_hash"])
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    code, _, err = _run("--password-stdin")
    assert code == 1 and "not one Kiboto takes" in err


def test_the_console_command_hands_roots_password_over():
    script = (ROOT / "packaging" / "kiboto-cli.sh").read_text()
    assert "console_reset new-password" in script and "--password-stdin" in script
    assert (
        'console_reset sync "$note" ${only:+"$only"} ${clear:+"$clear"}' in script
        and "admin_second_steps console-sync" not in script
    )
