"""Going back a version keeps today's sign-ins (services/signin_carry): a password changed since does not
go back, a person removed since does not come back, and one added since is still there."""

import json
import os
import sqlite3
import time

import pytest

from backend import users_db
from backend.passwords import verify_password
from backend.services import data_snapshot, signin_carry
from backend.services import native_update as nu

OLD, NEW = "Leaked-Pass-41", "Changed-Pass-77"


class Box:
    """A data folder with real accounts, and the snapshot taken before an update."""

    def __init__(self, data, monkeypatch):
        self.data, self.db, self._mp = data, str(data / "users.db"), monkeypatch
        data.mkdir()
        (data / "settings.json").write_text('{"theme": "that day"}')
        (data / "smb_accounts.json").write_text('{"uids": {"sam": 20000}, "next": 20001}')
        (data / "sftp").mkdir()
        (data / "sftp" / "users.json").write_text('["that day"]')
        (data / "sftp" / "config.json").write_text('"that day"')
        users_db.init_users_db(self.db)
        for name in ("sam", "gone", "off", "demoted"):
            role = "superadmin" if name in ("sam", "demoted") else "share_user"
            users_db.create_user(name, name.title(), OLD, role_id=role, db_path=self.db)

    def id(self, name):
        return (users_db.get_user_by_username(name, db_path=self.db) or {}).get("id")

    def sql(self, *args):
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(*args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def snapshot(self, kind="update"):
        return data_snapshot.take_snapshot(str(self.data), "before", extra={"kind": kind, "from_release": "a"})

    def signs_in(self, name, password):
        user = users_db.get_user_by_username(name, db_path=self.db)
        return bool(user and user["status"] == "active" and verify_password(password, user["password_hash"]))

    def since(self):
        """What a household does between the update and going back."""
        (self.data / "settings.json").write_text('{"theme": "today"}')
        users_db.update_user_password(self.id("sam"), NEW, db_path=self.db)
        users_db.delete_user(self.id("gone"), db_path=self.db)
        users_db.create_user("added", "Added", NEW, role_id="share_user", db_path=self.db)
        self.sql("UPDATE users SET status = 'disabled' WHERE username = 'off'")
        self.sql("UPDATE users SET role_id = 'share_user' WHERE username = 'demoted'")


@pytest.fixture
def box(tmp_path, monkeypatch):
    return Box(tmp_path / "data", monkeypatch)


def _passkey(box, name, user, portal_only=0):
    box.sql(
        "INSERT INTO passkeys (id, user_id, credential_id, credential, rp_id, name, created_at, portal_only) "
        "VALUES (?, ?, ?, ?, 'nas.example.org', ?, 1.0, ?)",
        (name, box.id(user), name.encode(), b"x", name, portal_only),
    )


def _session(box, name, user):
    box.sql(
        "INSERT INTO sessions (session_id_hash, user_id, username, created_at, expires_at, last_active_at) "
        "VALUES (?, ?, ?, 1.0, 9e9, 1.0)",
        (name, box.id(user), user),
    )


def _token(box, name, user):
    box.sql(
        "INSERT INTO api_tokens (token_id, user_id, name, token_hash, masked_token, scopes_json, created_at) "
        "VALUES (?, ?, ?, ?, '', '[]', 1.0)",
        (name, box.id(user), name, name),
    )


def test_passwords_and_people_are_todays_and_the_settings_are_that_days(box):
    snap = box.snapshot()
    box.since()
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert data_snapshot.SIGN_INS_SAID == []
    assert json.loads((box.data / "settings.json").read_text()) == {"theme": "that day"}
    assert box.signs_in("sam", NEW) and not box.signs_in("sam", OLD)
    assert box.id("gone") is None and not box.signs_in("gone", OLD)
    assert box.signs_in("added", NEW)
    assert not box.signs_in("off", OLD) and box.id("off")
    assert box.sql("SELECT role_id FROM users WHERE username = 'demoted'") == [("share_user",)]
    # doing it again (a power cut before the end) gives the same
    before = box.sql("SELECT * FROM users ORDER BY id")
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert box.sql("SELECT * FROM users ORDER BY id") == before
    assert not [n for n in os.listdir(box.data) if "carried" in n or "restore-tmp" in n]


def test_what_was_taken_away_since_stays_away_and_what_was_added_stays(box):
    for name in ("kept", "lost phone"):
        _passkey(box, name, "sam")
        _token(box, name, "sam")
        _session(box, name, "sam")
    _passkey(box, "theirs", "gone")
    box.sql("INSERT INTO invites (id, token_hash, role_id, created_at, expires_at) VALUES ('i', 'h', 'kid', 1, 9e9)")
    box.sql(
        "INSERT INTO known_devices (user_id, device_key, first_seen, last_seen) VALUES (?, 'd', 1, 1)",
        (box.id("gone"),),
    )
    snap = box.snapshot()
    sam = box.id("sam")
    box.sql("DELETE FROM passkeys WHERE id IN ('lost phone', 'theirs')")
    box.sql("DELETE FROM api_tokens WHERE token_id = 'lost phone'")
    box.sql("DELETE FROM sessions WHERE session_id_hash = 'lost phone'")
    box.sql("UPDATE sessions SET locked_at = 5.0 WHERE session_id_hash = 'kept'")
    box.sql("UPDATE invites SET uses = 1")
    box.sql("DELETE FROM users WHERE username = 'gone'")
    users_db.enable_user_mfa(sam, "JBSWY3DPEHPK3PXP", ["code"], db_path=box.db)
    _passkey(box, "new phone", "sam")
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert data_snapshot.SIGN_INS_SAID == []
    assert box.sql("SELECT id FROM passkeys ORDER BY id") == [("kept",), ("new phone",)]
    assert box.sql("SELECT token_id FROM api_tokens") == [("kept",)]
    assert box.sql("SELECT session_id_hash, locked_at FROM sessions") == [("kept", 5.0)]
    assert box.sql("SELECT uses FROM invites") == [(1,)]
    assert box.sql("SELECT * FROM known_devices") == []
    mfa = users_db.get_user_mfa(sam, db_path=box.db)
    assert mfa["mfa_enabled"] and mfa["mfa_secret"] == "JBSWY3DPEHPK3PXP" and mfa["recovery_codes_count"] == 1


def test_the_files_with_sign_ins_of_their_own_stay_todays(box):
    private = box.data / "samba" / "private"
    private.mkdir(parents=True)
    (private / "passdb.tdb").write_text("that day")
    (private / "secrets.tdb").write_text("that day")
    snap = box.snapshot()
    for path in ("smb_accounts.json", "sftp/users.json", "sftp/config.json", "samba/private/passdb.tdb"):
        (box.data / path).write_text("today")
    (private / "secrets.tdb").write_text("today")
    data_snapshot.restore_snapshot(snap, str(box.data))
    for path in signin_carry.KEEP:
        assert (box.data / path).read_text() == "today", path
    assert (box.data / "sftp" / "config.json").read_text() == '"that day"'
    assert (private / "secrets.tdb").read_text() == "that day"


def test_undoing_a_going_back_puts_todays_data_in_whole(box):
    """The older version did not start: the copy made a moment ago goes back as it was, never mixed with
    what the older version left (it may know less than today's accounts hold)."""
    snap = box.snapshot(kind="revert")
    box.since()
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert box.signs_in("sam", OLD) and box.signs_in("gone", OLD) and box.id("added") is None
    assert (box.data / "sftp" / "users.json").read_text() == '["that day"]'


def test_an_older_version_without_a_column_or_a_role(box):
    _passkey(box, "kept", "sam")
    snap = box.snapshot()
    conn = sqlite3.connect(os.path.join(snap, "users.db"))
    conn.execute("ALTER TABLE users DROP COLUMN signin_hours_json")
    conn.execute("ALTER TABLE passkeys DROP COLUMN portal_only")
    conn.execute("DROP TABLE console_shares")
    conn.execute("DROP TABLE known_devices")
    conn.execute("DELETE FROM roles WHERE id = 'kid'")
    conn.commit()
    conn.close()
    box.since()
    box.sql("UPDATE users SET signin_hours_json = '{}', role_id = 'kid' WHERE username = 'demoted'")
    users_db.create_user("child", "Child", NEW, role_id="kid", db_path=box.db)
    _passkey(box, "portal", "sam", portal_only=1)
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert data_snapshot.SIGN_INS_SAID == []
    assert box.signs_in("sam", NEW) and not box.signs_in("sam", OLD) and box.id("gone") is None
    # that version would take the portal's passkey for a full sign-in: left out
    assert box.sql("SELECT id FROM passkeys") == [("kept",)]
    # a role it does not know: never the administrator they were that day, and never a guess
    assert box.sql("SELECT status FROM users WHERE username = 'demoted'") == [("disabled",)]
    assert box.id("child") is None


def test_an_older_version_without_passkeys_and_one_with_a_table_more(box):
    snap = box.snapshot()
    conn = sqlite3.connect(os.path.join(snap, "users.db"))
    conn.execute("DROP TABLE passkeys")
    conn.commit()
    conn.close()
    _token(box, "theirs", "gone")
    box.since()
    box.sql("DROP TABLE api_tokens")
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert data_snapshot.SIGN_INS_SAID == [] and box.signs_in("sam", NEW)
    assert box.sql("SELECT * FROM api_tokens") == []


def test_two_people_who_swapped_names(box):
    snap = box.snapshot()
    a, b = box.id("off"), box.id("gone")
    box.sql("UPDATE users SET username = 'x' WHERE id = ?", (a,))
    box.sql("UPDATE users SET username = 'off' WHERE id = ?", (b,))
    box.sql("UPDATE users SET username = 'gone' WHERE id = ?", (a,))
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert data_snapshot.SIGN_INS_SAID == [] and (box.id("gone"), box.id("off")) == (a, b)


def test_a_secret_key_replaced_since_still_opens_todays_second_step(box, monkeypatch):
    from backend import config

    that_day, today = "a" * 64, "b" * 64
    key = box.data / "secret.key"
    key.write_text(that_day)
    snap = box.snapshot()
    key.write_text(today)
    monkeypatch.setattr(config, "SECRET_KEY", today)
    users_db.enable_user_mfa(box.id("sam"), "JBSWY3DPEHPK3PXP", [], db_path=box.db)
    for _ in range(2):  # and again after a power cut before the key's own turn
        data_snapshot.restore_snapshot(snap, str(box.data))
        assert key.read_text() == that_day
        monkeypatch.setattr(config, "SECRET_KEY", that_day)
        assert users_db.get_user_mfa(box.id("sam"), db_path=box.db)["mfa_secret"] == "JBSWY3DPEHPK3PXP"
        key.write_text(today)


@pytest.mark.parametrize("after_accounts", [False, True])
def test_a_power_cut_leaves_todays_accounts_or_the_finished_ones(box, monkeypatch, after_accounts):
    snap = box.snapshot()
    box.since()
    real = os.replace

    def cut(src, dst):
        if after_accounts:
            real(src, dst)
        raise KeyboardInterrupt

    monkeypatch.setattr(data_snapshot.os, "replace", cut)
    with pytest.raises(KeyboardInterrupt):
        data_snapshot.restore_snapshot(snap, str(box.data))
    monkeypatch.setattr(data_snapshot.os, "replace", real)
    assert json.loads((box.data / "settings.json").read_text()) == {"theme": "today"}  # accounts come first
    for _ in range(2):
        assert box.signs_in("sam", NEW) and not box.signs_in("sam", OLD)
        assert box.id("gone") is None and box.id("added")
        data_snapshot.restore_snapshot(snap, str(box.data))
    assert json.loads((box.data / "settings.json").read_text()) == {"theme": "that day"}


def test_changes_still_in_the_wal_are_todays_too(box):
    snap = box.snapshot()
    held = sqlite3.connect(box.db)
    held.execute("PRAGMA wal_autocheckpoint=0")
    held.execute("UPDATE users SET status = 'disabled' WHERE username = 'gone'")
    held.commit()
    assert os.path.getsize(box.db + "-wal") > 0
    data_snapshot.restore_snapshot(snap, str(box.data))
    held.close()
    assert not box.signs_in("gone", OLD)


def _damaged(box):
    for suffix in ("-wal", "-shm"):
        if os.path.exists(box.db + suffix):
            os.remove(box.db + suffix)
    with open(box.db, "r+b") as f:
        f.seek(100)
        f.write(b"\xff" * 6000)


@pytest.mark.parametrize(
    ("break_it", "why"),
    [
        (_damaged, "Error"),
        (lambda b: os.remove(b.db), "gone"),
        (lambda b: b.sql("UPDATE users SET status = 'disabled'"), "no administrator"),
        (lambda b: b.sql("PRAGMA user_version = 2"), "another way"),
        (lambda b: b.sql("ALTER TABLE users RENAME COLUMN password_hash TO secret_hash"), "another way"),
    ],
)
def test_going_back_still_works_when_todays_accounts_cannot_be_kept_and_says_so(box, break_it, why):
    snap = box.snapshot()
    break_it(box)
    (box.data / "settings.json").write_text('{"theme": "today"}')
    data_snapshot.restore_snapshot(snap, str(box.data))
    assert box.signs_in("sam", OLD) and json.loads((box.data / "settings.json").read_text()) == {"theme": "that day"}
    (said,) = data_snapshot.SIGN_INS_SAID
    assert why in said and "change again any password" in said
    assert not [n for n in os.listdir(box.data) if "carried" in n]


def test_the_restore_command_prints_why(box, capsys):
    snap = box.snapshot()
    assert data_snapshot.main(["x", "restore", snap, str(box.data)]) == 0
    assert capsys.readouterr().out == ""
    os.remove(box.db)
    assert data_snapshot.main(["x", "restore", snap, str(box.data)]) == 0
    assert capsys.readouterr().out.startswith(data_snapshot.SIGN_INS_MARK)


# --- the updater ---------------------------------------------------------------------------------
@pytest.fixture
def machine(box, tmp_path, monkeypatch):
    """Version `a` ran, `b` runs now; the snapshot of before the update."""
    for name in ("a", "b"):
        (tmp_path / "releases" / name).mkdir(parents=True)
    nu.point_at(str(tmp_path / "releases" / "b"), str(tmp_path))
    monkeypatch.setattr(nu, "ensure_units", lambda rel, run=None: [])
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok"))
    box.prefix, box.run = str(tmp_path), lambda cmd, timeout=60, **k: (0, "0")
    return box


def _result(box):
    return json.loads((box.data / "update_result.json").read_text())


def test_going_back_from_the_page_or_the_console_keeps_them(machine):
    snap = machine.snapshot()
    machine.since()
    assert nu.back(snap, str(machine.data), 8082, machine.prefix, machine.run) == "reverted"
    assert machine.signs_in("sam", NEW) and not machine.signs_in("sam", OLD) and machine.id("gone") is None
    assert _result(machine)["reason"] == "ok"


def test_the_return_after_an_update_that_did_not_hold_keeps_them(machine, monkeypatch):
    def new_version_ran(port, **k):
        machine.since()
        return False, "it did not answer"

    monkeypatch.setattr(nu, "healthy", new_version_ran)
    monkeypatch.setattr(nu, "_keep_a_copy", lambda rel, data: None)
    rel = os.path.join(machine.prefix, "releases", "a")
    assert nu.apply(rel, str(machine.data), 8082, "img", machine.prefix, machine.run) == "rolled_back"
    assert machine.signs_in("sam", NEW) and not machine.signs_in("sam", OLD) and machine.id("gone") is None


def test_a_version_gone_back_to_that_does_not_start_loses_nothing_of_today(machine, monkeypatch):
    snap = machine.snapshot()
    machine.since()
    _passkey(machine, "portal", "sam", portal_only=1)
    today = {t: machine.sql(f"SELECT * FROM {t} ORDER BY 1") for t in ("users", "passkeys")}
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "it did not answer"))
    assert nu.back(snap, str(machine.data), 8082, machine.prefix, machine.run) == "not_reverted"
    assert today == {t: machine.sql(f"SELECT * FROM {t} ORDER BY 1") for t in ("users", "passkeys")}


def test_the_result_says_when_they_could_not_be_kept(machine):
    snap = machine.snapshot()
    machine.sql("PRAGMA user_version = 2")
    assert nu.back(snap, str(machine.data), 8082, machine.prefix, machine.run) == "reverted"
    assert "today's sign-ins could not be kept" in _result(machine)["reason"]


def test_an_older_release_that_would_put_the_old_passwords_back_does_not_run_the_way_back(tmp_path):
    code = 'def _root_for_older\n"back-latest"\n"recovery_pending"\n"KIBOTO_BACK_TO"\n'
    for name in ("a", "b"):
        rel = tmp_path / "releases" / name
        (rel / "venv" / "bin").mkdir(parents=True)
        (rel / "venv" / "bin" / "python").write_text("")
        os.chmod(rel / "venv" / "bin" / "python", 0o755)
        (rel / "backend" / "services").mkdir(parents=True)
        (rel / "backend" / "services" / "native_update.py").write_text(code)
    nu.point_at(str(tmp_path / "releases" / "b"), str(tmp_path))
    snap_code = tmp_path / "releases" / "a" / "backend" / "services" / "data_snapshot.py"
    snap_code.write_text("protect=protect")
    pick = lambda: os.path.basename(nu._code_for_going_back({"from_release": "a"}, str(tmp_path)))  # noqa: E731
    assert pick() == "b"
    for lacks_the_other in ("signin_carry", "records_carry"):  # records_carry: which folders are encrypted today
        snap_code.write_text(f"protect=protect {lacks_the_other}")
        assert pick() == "b"
    snap_code.write_text("protect=protect signin_carry records_carry")
    assert pick() == "a"


def test_a_new_layout_of_the_accounts_must_be_taught_to_signin_carry():
    """A numbered migration of users.db changes what its columns mean: signin_carry then keeps nothing
    across it (it says so) until it is taught how. This fails when the first one is added."""
    from backend.db_schema import MIGRATIONS

    assert MIGRATIONS["users.db"] == []


def test_the_container_updaters_result_says_it_too(monkeypatch):
    from backend.services import self_updater

    monkeypatch.setattr(data_snapshot, "SIGN_INS_SAID", ["kept nothing"])
    assert self_updater._with_sign_ins("ok") == "ok; kept nothing"
    monkeypatch.setattr(data_snapshot, "SIGN_INS_SAID", [])
    assert self_updater._with_sign_ins("ok") == "ok"
