"""E4: an administrator locked out gets back in from the console (backend/reset_admin.py and the
root-only `kiboto` command of Kiboto OS)."""

import io
import os
import subprocess
from pathlib import Path

import pytest

from backend import reset_admin
from backend.passwords import verify_password

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    """A users database of its own: the shared one's admin signs every other test in."""
    from backend import config, users_db

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(data / "users.db"))
    users_db.init_users_db(str(data / "users.db"))
    return users_db


def _run(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = reset_admin.run(list(argv), out=out, err=err, euid=os.getuid())
    return code, out.getvalue(), err.getvalue()


def _admins(db):
    return [u for u in db.list_users() if u.get("role_id") in reset_admin.ADMIN_ROLES]


def test_the_one_administrator_gets_a_one_time_password_and_their_sessions_end(own_db):
    (admin,) = _admins(own_db)
    with own_db.users_db_session() as conn:  # the page refuses to switch off the last one; a hand edit can
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (admin["id"],))
    code, out, err = _run()
    assert code == 0, err
    password = out.split("is now: ")[1].split("\n")[0]
    after = own_db.get_user_by_id(admin["id"])
    assert verify_password(password, after["password_hash"])
    assert after["must_change_password"] in (1, True)
    assert after["status"] == "active"
    assert "Kiboto then asks for a new one" in out
    assert "was switched off and is on again" in out
    with own_db.users_db_session(readonly=True) as conn:
        row = conn.execute(
            "SELECT event_type, actor_username, status FROM security_audit_log WHERE event_type = 'auth.console_reset'"
        ).fetchone()
    assert tuple(row) == ("auth.console_reset", "console", "warning")


def test_with_several_administrators_it_asks_which(own_db):
    own_db.create_user("bea", "Bea", "Bea-Secret-123", role_id="superadmin")
    code, _, err = _run()
    assert code == 1 and "say which with --user" in err and "bea" in err
    code, _, err = _run("--user", "nobody")
    assert code == 1 and "not an administrator" in err
    own_db.create_user("carl", "Carl", "Carl-Secret-123", role_id="share_user")
    assert _run("--user", "carl")[0] == 1  # not an administrator: no reset
    code, out, _ = _run("--user", "BEA")
    assert code == 0 and out.startswith("The password of bea is now: ")


def test_clear_2fa_turns_two_factor_off_and_says_so(own_db):
    (admin,) = _admins(own_db)
    own_db.enable_user_mfa(admin["id"], "JBSWY3DPEHPK3PXP", ["code-1"])
    code, out, _ = _run()
    assert code == 0 and "still has two-factor sign-in" in out
    code, out, _ = _run("--clear-2fa")
    assert code == 0 and "Two-factor sign-in is off" in out
    assert not own_db.get_user_by_id(admin["id"])["mfa_enabled"]


def _passkey(db, user_id, name, portal_only=0):
    with db.users_db_session() as conn:
        conn.execute(
            "INSERT INTO passkeys (id, user_id, credential_id, credential, rp_id, name, created_at, portal_only) "
            "VALUES (?, ?, ?, ?, 'nas.example.org', ?, 1.0, ?)",
            (f"pk-{name}", user_id, name.encode(), b"x", name, portal_only),
        )


def test_without_clear_2fa_it_names_the_passkeys_kiboto_will_still_ask_for(own_db):
    from backend.services import passkeys

    (admin,) = _admins(own_db)
    _passkey(own_db, admin["id"], "Phone\x1b[2J")
    code, out, _ = _run()
    assert code == 0 and "still has two-factor sign-in" in out and "--clear-2fa" in out
    assert "1 passkey (Phone[2J)" in out  # the name reaches root's terminal without its control characters
    assert "without the password" in out  # a passkey is a way in by itself too
    assert passkeys.has_passkeys(admin["id"])


def test_clear_2fa_removes_the_passkeys_and_says_which(own_db):
    from backend.services import passkeys

    (admin,) = _admins(own_db)
    own_db.create_user("bea", "Bea", "Bea-Secret-123", role_id="share_user")
    bea = own_db.get_user_by_username("bea")["id"]
    for who, name, portal in ((admin["id"], "Phone", 0), (admin["id"], "Laptop", 0), (admin["id"], "TV", 1)):
        _passkey(own_db, who, name, portal)
    _passkey(own_db, bea, "Bea's phone")
    code, out, err = _run("--clear-2fa")
    assert code == 0, err
    assert "2 passkeys (Phone, Laptop)" in out and "1 family portal passkey (TV)" in out
    assert "authenticator" not in out  # there was none: not said to be removed
    assert "Two-factor sign-in is off" in out
    # what sign-in asks (api/auth.py): neither a code nor a passkey any more
    assert not passkeys.has_passkeys(admin["id"]) and passkeys.count_for(admin["id"]) == 0
    assert passkeys.count_for(bea) == 1  # nobody else's
    with own_db.users_db_session(readonly=True) as conn:
        row = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'auth.console_reset'"
        ).fetchone()
    assert '"passkeys_removed": 3' in row[0]


def test_clear_2fa_removes_everything_and_with_nothing_there_it_says_that(own_db):
    (admin,) = _admins(own_db)
    own_db.enable_user_mfa(admin["id"], "JBSWY3DPEHPK3PXP", ["code-1"])
    _passkey(own_db, admin["id"], "Phone")
    code, out, _ = _run("--clear-2fa")
    assert code == 0 and "the authenticator code and its recovery codes, 1 passkey (Phone)" in out
    with own_db.users_db_session(readonly=True) as conn:
        row = conn.execute(
            "SELECT mfa_enabled, mfa_secret, mfa_recovery_codes_json FROM users WHERE id = ?", (admin["id"],)
        ).fetchone()
    assert tuple(row) == (0, "", "[]")
    code, out, _ = _run("--clear-2fa")
    assert code == 0 and "had no second sign-in step" in out and "Two-factor sign-in is off" not in out
    code, out, _ = _run()
    assert code == 0 and "two-factor" not in out.lower()


def test_only_root_or_kiboto_s_own_account_may_run_it():
    assert reset_admin.allowed(0, 0) is None  # the container, as root
    assert reset_admin.allowed(990, 990) is None  # Kiboto's own account (what `kiboto` runs it as)
    assert "Run this as root" in reset_admin.allowed(1000, 990)
    assert "files the service cannot open" in reset_admin.allowed(0, 990)


def test_a_refused_caller_changes_nothing(own_db):
    (admin,) = _admins(own_db)
    before = own_db.get_user_by_id(admin["id"])["password_hash"]
    out, err = io.StringIO(), io.StringIO()
    assert reset_admin.run([], out=out, err=err, euid=os.getuid() + 1) == 1
    assert own_db.get_user_by_id(admin["id"])["password_hash"] == before and out.getvalue() == ""


def test_the_password_fits_the_policy():
    from backend.password_policy import password_problem

    for _ in range(20):
        assert password_problem(reset_admin.new_password()) is None


def test_the_kiboto_command_is_root_only_and_runs_as_the_data_owner():
    script = (ROOT / "packaging" / "kiboto-cli.sh").read_text()
    assert '[ "$(id -u)" = 0 ]' in script
    assert 'runuser -u "$owner"' in script and "-m backend.reset_admin" in script
    install = (ROOT / "packaging" / "install.sh").read_text()
    assert 'install -m 755 "$src/packaging/kiboto-cli.sh" /usr/local/sbin/kiboto' in install
    assert "rm -f /usr/local/sbin/kiboto" in install
    if os.getuid() != 0:
        r = subprocess.run(
            ["sh", str(ROOT / "packaging" / "kiboto-cli.sh"), "reset-admin"], capture_output=True, text=True
        )
        assert r.returncode == 1 and "Run this as root" in r.stderr


def test_the_reset_account_is_noted_for_the_root_services_copy(own_db, tmp_path):
    """Kiboto OS: kiboto-cli.sh then copies that one password to the root service, as root."""
    note = tmp_path / "note"
    code, _, _ = _run("--note-for-root", str(note))
    assert code == 0 and note.read_text() == _admins(own_db)[0]["id"]
    script = (ROOT / "packaging" / "kiboto-cli.sh").read_text()
    assert "--note-for-root" in script and "console_reset sync" in script
