"""E5: on Kiboto OS the root service sets the SSH admin keys only with a ticket it gave out itself
after checking the person's password (and code), as the data folder's user. A ticket works once,
for two minutes; the operation of the version before stays for a web process of that version."""

import json
import time

import pytest

from backend.services import as_data_owner, ssh_admin, ssh_reauth

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl laptop"


@pytest.fixture
def os_here(monkeypatch, tmp_path):
    monkeypatch.setattr(ssh_admin.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "TICKET_FILE", str(tmp_path / "run" / "ssh-admin.ticket"))
    return tmp_path


def test_a_ticket_only_for_the_right_password(os_here, monkeypatch):
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: p == "right")
    with pytest.raises(PermissionError):
        ssh_admin.ticket_here("u1", "wrong")
    out = ssh_admin.ticket_here("u1", "right")
    assert len(out["ticket"]) > 30 and out["seconds"] == 120
    noted = json.loads((os_here / "run" / "ssh-admin.ticket").read_text())
    assert out["ticket"] not in json.dumps(noted)  # only its digest is kept


def test_a_ticket_works_once(os_here, monkeypatch):
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)
    done = []
    monkeypatch.setattr(ssh_admin, "set_keys_here", lambda lines, do=None: done.append(lines) or {"keys": []})
    ticket = ssh_admin.ticket_here("u1", "pw")["ticket"]
    ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u1")
    assert done == [[KEY]]
    with pytest.raises(PermissionError):
        ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u1")
    assert done == [[KEY]]


def test_a_wrong_or_late_ticket_sets_nothing_and_is_gone(os_here, monkeypatch):
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)
    monkeypatch.setattr(ssh_admin, "set_keys_here", lambda *a, **k: pytest.fail("keys set"))
    ticket = ssh_admin.ticket_here("u1", "pw")["ticket"]
    with pytest.raises(PermissionError):
        ssh_admin.set_keys_with_ticket_here([KEY], ticket + "x", "u1")
    with pytest.raises(PermissionError):  # the wrong guess used it up
        ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u1")
    ticket = ssh_admin.ticket_here("u1", "pw")["ticket"]
    now = time.time()
    monkeypatch.setattr(ssh_admin.time, "time", lambda: now + 121)
    with pytest.raises(PermissionError):
        ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u1")
    with pytest.raises(PermissionError):
        ssh_admin.set_keys_with_ticket_here([KEY], "", "u1")


def test_a_ticket_given_to_one_account_does_not_set_another_accounts_keys(os_here, monkeypatch):
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)
    monkeypatch.setattr(ssh_admin, "set_keys_here", lambda *a, **k: pytest.fail("keys set"))
    ticket = ssh_admin.ticket_here("u1", "pw")["ticket"]
    with pytest.raises(PermissionError):
        ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u2")
    with pytest.raises(PermissionError):  # and the try used it up
        ssh_admin.set_keys_with_ticket_here([KEY], ticket, "u1")


def test_set_keys_hands_the_account_to_the_root_service(monkeypatch):
    calls = []

    def via(op, here, **kw):
        calls.append((op, kw))
        return {"ticket": "t"} if op == "host.ssh_admin_ticket" else {"keys": []}

    monkeypatch.setattr(ssh_admin.door, "via", via)
    ssh_admin.set_keys([KEY], user_id="u7", password="pw")
    assert calls[1][0] == "host.ssh_admin_keys_ticket" and calls[1][1]["user_id"] == "u7"


@pytest.fixture
def root_copy_says_yes(monkeypatch):
    """The password itself is checked against the root service's own copy (decision 14)."""
    from backend.services import admin_verifiers

    monkeypatch.setattr(admin_verifiers, "verify_here", lambda user, pw: True)


def test_the_check_runs_as_the_data_owner_without_the_password(monkeypatch, root_copy_says_yes):
    seen = {}

    class Done:
        returncode, stdout = 0, "yes\n"

    def run(argv, **kw):
        seen.update(kw, argv=argv)
        return Done()

    monkeypatch.setattr(as_data_owner, "data_owner", lambda: (1000, 100))
    monkeypatch.setattr(as_data_owner.subprocess, "run", run)
    assert ssh_admin._reauth("u1", "s3cret-pass", "123456") is True
    assert seen["user"] == 1000 and seen["group"] == 100 and seen["extra_groups"] == []
    assert "s3cret-pass" not in " ".join(seen["argv"]) and "s3cret-pass" not in seen["input"]
    assert json.loads(seen["input"]) == {"user_id": "u1", "code": "123456"}


def test_a_password_the_root_copy_refuses_never_reaches_the_database(monkeypatch):
    from backend.services import admin_verifiers

    monkeypatch.setattr(admin_verifiers, "verify_here", lambda user, pw: False)
    monkeypatch.setattr(as_data_owner.subprocess, "run", lambda *a, **k: pytest.fail("the database was asked"))
    assert ssh_admin._reauth("u1", "pw", "") is False


def test_a_check_that_did_not_run_is_not_a_wrong_password(monkeypatch, root_copy_says_yes):
    class Broken:
        returncode, stdout = 1, ""  # a crash: Python's own exit code, no answer

    monkeypatch.setattr(as_data_owner, "data_owner", lambda: (1000, 100))
    monkeypatch.setattr(as_data_owner.subprocess, "run", lambda argv, **kw: Broken())
    with pytest.raises(RuntimeError, match="did not run"):
        ssh_admin._reauth("u1", "pw", "")


def test_never_as_root(monkeypatch, root_copy_says_yes):
    monkeypatch.setattr(as_data_owner, "data_owner", lambda: (0, 0))
    with pytest.raises(RuntimeError, match="root"):
        ssh_admin._reauth("u1", "pw", "")


def test_this_version_goes_through_the_ticket(monkeypatch):
    calls = []

    def via(op, here, **kw):
        calls.append(op)
        return {"ticket": "t0k"} if op == "host.ssh_admin_ticket" else {"keys": [], "ticket": kw.get("ticket")}

    monkeypatch.setattr(ssh_admin.door, "via", via)
    out = ssh_admin.set_keys([KEY], "u1", "pw", "")
    assert calls == ["host.ssh_admin_ticket", "host.ssh_admin_keys_ticket"] and out["ticket"] == "t0k"


def test_without_a_ticket_door_refuses(monkeypatch):
    calls = []

    def via(op, here, **kw):
        calls.append(op)
        return here(**kw)

    monkeypatch.setattr(ssh_admin.door, "via", via)
    with pytest.raises(ValueError, match="ticket"):
        ssh_admin.set_keys([KEY], "u1", "pw", "")
    assert calls == ["host.ssh_admin_ticket"]


def test_the_door_knows_the_ticket_operations():
    from backend.services import host_door

    assert set(host_door.OPERATIONS["host.ssh_admin_ticket"].args) == {"user_id", "password", "code"}
    assert set(host_door.OPERATIONS["host.ssh_admin_keys_ticket"].args) == {"lines", "ticket", "user_id"}
    assert "host.ssh_admin_keys" not in host_door.OPERATIONS


def test_the_account_check_reads_the_accounts_database_but_not_the_password(client):
    from backend.users_db import create_user, get_user_by_username

    admin = get_user_by_username("admin")
    assert ssh_reauth.check(admin["id"]) is True
    assert ssh_reauth.check("no-such-person") is False
    kid = create_user(f"kid{int(time.time() * 1000) % 10**8}", "Kid", "Kid-Pass-74", role_id="kid")
    assert ssh_reauth.check(kid["id"]) is False  # not an administrator


def test_a_code_is_asked_where_the_account_has_one(monkeypatch, client):
    from backend.users_db import get_user_by_username

    admin = get_user_by_username("admin")
    monkeypatch.setattr("backend.users_db.get_user_mfa", lambda uid: {"mfa_secret": "JBSWY3DPEHPK3PXP"})
    monkeypatch.setattr(ssh_reauth, "recovery_hashes", lambda uid: [])
    assert ssh_reauth.check(admin["id"], "") is False
    monkeypatch.setattr("backend.totp.verify_totp_code", lambda secret, code, user_id=None: code == "123456")
    assert ssh_reauth.check(admin["id"], "123456") is True


def test_the_helper_answers_by_exit_code(monkeypatch, capsys):
    import io

    monkeypatch.setattr(ssh_reauth, "check", lambda u, c: c == "ok")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user_id": "u", "code": "ok"})))
    assert ssh_reauth.main() == 0 and capsys.readouterr().out == "yes\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user_id": "u", "code": "no"})))
    assert ssh_reauth.main() == 0 and capsys.readouterr().out == "no\n"
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert ssh_reauth.main() == 2 and capsys.readouterr().out == ""


# --- the page's side: the code is checked, and a recovery code is used up only after -------------
@pytest.fixture
def totp_account(monkeypatch):
    seen = {"set": [], "used": []}
    monkeypatch.setattr("backend.users_db.get_user_mfa", lambda uid: {"mfa_secret": "JBSWY3DPEHPK3PXP"})
    monkeypatch.setattr("backend.services.passkeys.has_passkeys", lambda uid: False)
    monkeypatch.setattr("backend.totp.verify_totp_code", lambda secret, code, user_id=None: code == "123456")
    monkeypatch.setattr(ssh_reauth, "recovery_hashes", lambda uid: ["h"])
    monkeypatch.setattr("backend.totp.verify_and_consume_recovery_code", lambda hashes, code: (code == "rc-1", hashes))
    monkeypatch.setattr("backend.users_db.consume_user_recovery_code", lambda uid, code: seen["used"].append(code))
    monkeypatch.setattr(ssh_admin, "set_keys", lambda lines, *a: seen["set"].append((lines, a)) or {"keys": []})
    return seen


def _put(client, auth_headers, code):
    body = {"keys": [KEY], "current_password": "admin", "mfa_code": code}
    return client.put("/api/system/machine/ssh-admin", json=body, headers=auth_headers)


def test_a_recovery_code_is_used_up_only_once_the_keys_are_set(totp_account, client, auth_headers):
    assert _put(client, auth_headers, "rc-1").status_code == 200
    assert totp_account["used"] == ["rc-1"] and totp_account["set"][0][1][2] == "rc-1"  # the door sees it too


def test_a_wrong_code_sets_nothing(totp_account, client, auth_headers):
    assert _put(client, auth_headers, "999999").status_code == 403
    assert totp_account["set"] == [] and totp_account["used"] == []


def test_a_refusal_from_the_root_service_uses_nothing_up(totp_account, monkeypatch, client, auth_headers):
    def refused(*a):
        raise PermissionError("Confirm with your password again: the confirmation ran out or was used.")

    monkeypatch.setattr(ssh_admin, "set_keys", refused)
    r = _put(client, auth_headers, "rc-1")
    assert r.status_code == 403 and totp_account["used"] == []


# --- the root service's side -------------------------------------------------------------------
def test_the_owner_is_the_databases(monkeypatch, tmp_path):
    db = tmp_path / "users.db"
    db.write_text("")
    monkeypatch.setattr("backend.users_db.USERS_DB_PATH", str(db))
    st = db.stat()
    assert as_data_owner.data_owner() == (st.st_uid, st.st_gid)


def test_a_check_that_cannot_start_is_not_a_wrong_password(monkeypatch, root_copy_says_yes):
    def cannot(argv, **kw):
        raise OSError("no such program")

    monkeypatch.setattr(as_data_owner, "data_owner", lambda: (1000, 100))
    monkeypatch.setattr(as_data_owner.subprocess, "run", cannot)
    with pytest.raises(RuntimeError, match="did not run: OSError"):
        ssh_admin._reauth("u1", "pw", "")


def test_no_ticket_off_kiboto_os(monkeypatch):
    monkeypatch.setattr(ssh_admin.runtime, "managed_host", lambda: False)
    with pytest.raises(ValueError):
        ssh_admin.ticket_here("u1", "pw")


def test_a_disabled_account_gets_no_ticket(monkeypatch):
    monkeypatch.setattr("backend.users_db.get_user_by_id", lambda uid: {"status": "disabled", "scopes": ["*"]})
    assert ssh_reauth.check("u1") is False


def test_a_recovery_code_is_checked_without_being_used(monkeypatch):
    monkeypatch.setattr("backend.totp.verify_totp_code", lambda secret, code, user_id=None: False)
    monkeypatch.setattr(ssh_reauth, "recovery_hashes", lambda uid: ["h1"])
    monkeypatch.setattr("backend.totp.verify_and_consume_recovery_code", lambda hashes, code: (code == "rc", []))
    assert ssh_reauth._code_ok({"mfa_secret": "S"}, "rc", "u1") is True
    assert ssh_reauth._code_ok({"mfa_secret": "S"}, "nope", "u1") is False


def test_the_recovery_hashes_are_read_from_the_database(client):
    from backend.users_db import get_user_by_username, users_db_session

    admin = get_user_by_username("admin")

    def put(value):
        with users_db_session() as conn:
            conn.execute("UPDATE users SET mfa_recovery_codes_json = ? WHERE id = ?", (value, admin["id"]))

    with users_db_session(readonly=True) as conn:
        before = conn.execute("SELECT mfa_recovery_codes_json FROM users WHERE id = ?", (admin["id"],)).fetchone()[0]
    try:
        put(json.dumps(["a", 3]))
        assert ssh_reauth.recovery_hashes(admin["id"]) == ["a"]
        put("not json")
        assert ssh_reauth.recovery_hashes(admin["id"]) == []
        assert ssh_reauth.recovery_hashes("nobody") == []
    finally:
        put(before)  # the database is shared with the tests after this one


def test_the_helper_refuses_odd_requests_and_says_nothing_on_errors(monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("[1, 2]"))
    assert ssh_reauth.main() == 2

    seen = []

    def broken(user_id, code="", **_kw):  # check's own signature (A11-QA-14): the error is the database's
        seen.append(user_id)
        raise OSError("database is locked")

    monkeypatch.setattr(ssh_reauth, "check", broken)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user_id": "u", "password": "pw"})))
    assert ssh_reauth.main() == 3 and capsys.readouterr().out == ""
    assert seen == ["u"]  # the database error was reached, not a TypeError from the stand-in
