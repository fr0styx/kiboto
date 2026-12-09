"""After a whole-box restore on a fresh Kiboto OS install the host door still knew only the fresh
install's administrator: its copies of the administrators' password hashes and second steps had been
filled once at its first start. Root work with a restored administrator's password and code was
refused. The door now fills them again from the restored accounts database (read and checked as at
the first fill) when an administrator it knows allowed that restore with their own password, never on
the web process's word alone."""

import contextlib
import importlib
import inspect
import io
import json
import os
import sys
import time
import types
import uuid

import pytest

from backend import config, runtime
from backend.passwords import hash_password
from backend.services import admin_second_steps, as_data_owner, host_door, restore_permit, ssh_admin
from backend.services import admin_verifiers as av
from backend.totp import generate_totp_code, generate_totp_secret

FRESH = "admin-fresh-install"  # the fresh install's administrator, gone from the restored database
FRESH_PW = "Fresh-Pass-31"
RESTORED_PW = "Restored-Pass-42"
PLANTED_PW = "Planted-Pass-53"


def _in_process(module, req):
    """as_data_owner.run with the module's own listing, in this process against the test database.
    The account part of root work (ssh_reauth: active, administrator, code) has its own tests."""
    if module == "backend.services.ssh_reauth":
        return 0, "yes\n"
    mod = importlib.import_module(module)
    out, was = io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(json.dumps(req))
    try:
        with contextlib.redirect_stdout(out):
            code = mod.main([]) if inspect.signature(mod.main).parameters else mod.main()
    finally:
        sys.stdin = was
    return code, out.getvalue()


@pytest.fixture
def box(tmp_path, monkeypatch, client):
    """Kiboto OS whose door's copies hold only the fresh install's administrator, and an accounts
    database (as restored) with an administrator who has a second step and a person who is none."""
    from backend.users_db import create_user, enable_user_mfa

    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "admin-verifiers.seeded").write_text("1\n")
    monkeypatch.setattr(av, "PATH", str(etc / "admin-verifiers.json"))
    monkeypatch.setattr(av, "SEEDED", str(etc / "admin-verifiers.seeded"))
    monkeypatch.setattr(restore_permit, "PATH", str(etc / "restore-permit.json"))
    monkeypatch.setattr(ssh_admin, "TICKET_FILE", str(tmp_path / "run" / "ssh-admin.ticket"))
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(runtime, "native", lambda: False)  # the places have their own tests
    monkeypatch.setattr(config, "reload_secret_key", lambda: False)
    monkeypatch.setattr(as_data_owner, "run", _in_process)
    av.clear()
    av.record_here("add", FRESH, "admin", hash_password(FRESH_PW), "", "")  # the first one, taken once
    tag = uuid.uuid4().hex[:8]
    admin = create_user(f"restored{tag}", "Restored", RESTORED_PW, role_id="superadmin")
    person = create_user(f"person{tag}", "Person", "Person-Pass-64", role_id="share_user")
    secret, person_secret = generate_totp_secret(), generate_totp_secret()
    enable_user_mfa(admin["id"], secret, [])
    enable_user_mfa(person["id"], person_secret, [])
    yield types.SimpleNamespace(admin=admin["id"], person=person["id"], secret=secret, etc=etc, tmp=tmp_path)
    av.clear()


def _door(op, **args):
    return host_door.handle({"op": op, "args": args}, 0)


def _ticket(user_id, password, code=""):
    return _door("host.ssh_admin_ticket", user_id=user_id, password=password, code=code)


def _admins():
    with open(av.PATH, encoding="utf-8") as f:
        return json.load(f)["admins"]


def test_a_restored_administrator_works_for_root_after_a_restore_an_administrator_allowed(box):
    assert _ticket(box.admin, RESTORED_PW, generate_totp_code(box.secret))["ok"] is False  # the trial's 403
    assert _door("restore.permit", user_id=FRESH, password=FRESH_PW) == {"ok": True, "result": {"allowed": True}}
    done = _door("restore.applied")
    assert done["ok"] and done["result"]["admins"] >= 1
    assert _ticket(box.admin, RESTORED_PW, "")["ok"] is False  # its second step came with it
    assert _ticket(box.admin, RESTORED_PW, generate_totp_code(box.secret))["ok"] is True
    assert box.admin in admin_second_steps._load()["people"]
    for path in (av.PATH, admin_second_steps.PATH):
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert not os.path.exists(restore_permit.PATH)  # used up


def test_an_administrator_the_restore_took_away_is_refused(box):
    _door("restore.permit", user_id=FRESH, password=FRESH_PW)
    _door("restore.applied")
    assert FRESH not in _admins()
    assert _ticket(FRESH, FRESH_PW)["ok"] is False


def test_someone_who_is_no_administrator_is_never_added(box):
    _door("restore.permit", user_id=FRESH, password=FRESH_PW)
    _door("restore.applied")
    assert box.person not in _admins()
    assert av.verify_here(box.person, "Person-Pass-64") is False


def test_the_web_processs_word_alone_changes_nothing(box):
    before = _admins()
    assert _door("restore.applied")["result"]["admins"] == 0  # no administrator allowed a restore
    assert _admins() == before and _ticket(box.admin, RESTORED_PW, generate_totp_code(box.secret))["ok"] is False


def test_a_forged_request_is_refused(box):
    forged = {"admins": {box.admin: {"username": "x", "hash": hash_password(PLANTED_PW)}}}
    refused = host_door.handle({"op": "restore.applied", "args": forged}, 0)
    assert refused["ok"] is False and "takes nothing" in refused["error"]
    wrong = _door("restore.permit", user_id=FRESH, password=PLANTED_PW)
    assert wrong["ok"] is False and wrong["kind"] == "permission"
    stranger = _door("restore.permit", user_id=box.admin, password=RESTORED_PW)  # not known to the door yet
    assert stranger["ok"] is False and not os.path.exists(restore_permit.PATH)
    assert _door("restore.applied")["result"]["admins"] == 0
    assert set(_admins()) == {FRESH}


def test_the_filled_copies_last_a_door_restart_and_the_permit_works_once(box):
    from backend.users_db import update_user_password

    _door("restore.permit", user_id=FRESH, password=FRESH_PW)
    _door("restore.applied")
    filled = _admins()
    host_door._admin_verifiers_at_start()  # the door starts again
    assert _admins() == filled
    assert _ticket(box.admin, RESTORED_PW, generate_totp_code(box.secret, time.time() + 30))["ok"] is True
    update_user_password(box.admin, PLANTED_PW)  # what a taken-over web process could write later
    assert _door("restore.applied")["result"]["admins"] == 0
    assert av.verify_here(box.admin, PLANTED_PW) is False


def test_a_restore_applied_while_the_door_was_down_is_taken_at_its_start(box, monkeypatch):
    data = box.tmp / "data"
    (data / ".restore-staged").mkdir(parents=True)
    (data / "users.db").write_text("")
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    _door("restore.permit", user_id=FRESH, password=FRESH_PW)
    host_door._admin_verifiers_at_start()  # the restore still waits: nothing yet
    assert set(_admins()) == {FRESH} and os.path.exists(restore_permit.PATH)
    os.rmdir(data / ".restore-staged")
    old = time.time() - 60
    os.utime(data / "users.db", (old, old))  # not changed since the permit: nothing
    host_door._admin_verifiers_at_start()
    assert set(_admins()) == {FRESH}
    os.utime(data / "users.db")
    host_door._admin_verifiers_at_start()
    assert box.admin in _admins() and FRESH not in _admins()
    assert not os.path.exists(restore_permit.PATH)


def test_an_old_or_damaged_permit_is_never_used(box):
    with open(restore_permit.PATH, "w") as f:
        json.dump({"by": FRESH, "at": int(time.time()) - restore_permit.LASTS - 10}, f)
    assert restore_permit.use_here() == {"admins": 0}
    assert not os.path.exists(restore_permit.PATH) and set(_admins()) == {FRESH}
    with open(restore_permit.PATH, "w") as f:
        f.write("not json")
    assert restore_permit.pending_here() is None and restore_permit.use_here() == {"admins": 0}


def test_an_accounts_database_with_no_administrator_keeps_the_copies(box, monkeypatch):
    _door("restore.permit", user_id=FRESH, password=FRESH_PW)
    monkeypatch.setattr(av, "_from_database", lambda: {})
    assert restore_permit.use_here() == {"admins": 0}
    assert set(_admins()) == {FRESH} and os.path.exists(restore_permit.PATH)  # tried again later
    with pytest.raises(ValueError):
        av.refill_here({})


def test_the_data_key_from_a_found_copy_allows_the_restore(box, monkeypatch):
    from backend import machine_key
    from backend.services import console_screen

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(machine_key, "adopt", lambda **_kw: "tpm")
    monkeypatch.setattr(machine_key, "note_recovery_changed", lambda: None)
    monkeypatch.setattr(console_screen, "refresh_here", lambda: None)
    assert _door("keys.adopt", data_key="k" * 64, box={}, user_id=FRESH, password=PLANTED_PW)["ok"] is False
    assert not os.path.exists(restore_permit.PATH)
    assert _door("keys.adopt", data_key="k" * 64, box={}, user_id=FRESH, password=FRESH_PW)["ok"] is True
    assert restore_permit.pending_here()["by"] == FRESH


# --- the web side ---------------------------------------------------------------------------------
@pytest.fixture
def web(box, monkeypatch):
    """The web process with the door: restore_permit's calls run the root service's own function."""
    from backend import door

    calls = []

    def call(op, **kw):
        calls.append(op)
        try:
            return host_door.OPERATIONS[op].run(**kw)
        except PermissionError as e:
            raise door.DoorError(str(e), "permission") from None

    monkeypatch.setattr(
        restore_permit, "door", types.SimpleNamespace(available=lambda: True, call=call, DoorError=door.DoorError)
    )
    return calls


def _restored_as_fresh(monkeypatch):
    from backend.auth import AuthenticatedPrincipal, get_current_principal
    from backend.main import app

    who = AuthenticatedPrincipal(user_id=FRESH, username="admin", role_id="superadmin", scopes=["*"])
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, lambda: who)


def test_settings_from_an_off_site_backup_ask_for_your_own_password(web, monkeypatch, client, auth_headers):
    from backend.services import box_restore

    staged = []

    def restore_settings(repo, snap, before_staging=None, **_kw):
        before_staging()  # the copy is read; the password is checked before it is staged
        staged.append(repo)
        return {"restored": 3}

    monkeypatch.setattr(box_restore, "restore_settings", restore_settings)
    _restored_as_fresh(monkeypatch)
    url = "/api/offsite/repos/r1/restore-settings"
    asked = client.post(url, json={"snapshot": "latest"}, headers=auth_headers)
    assert asked.status_code == 409 and asked.json()["error"] == "admin_password_needed"
    wrong = client.post(url, json={"snapshot": "latest", "current_password": PLANTED_PW}, headers=auth_headers)
    assert wrong.status_code == 403 and staged == [] and not os.path.exists(restore_permit.PATH)
    ok = client.post(url, json={"snapshot": "latest", "current_password": FRESH_PW}, headers=auth_headers)
    assert ok.status_code == 200 and staged == ["r1"]
    assert restore_permit.pending_here()["by"] == FRESH


def test_a_restore_that_fails_takes_the_permit_away(web, monkeypatch, client, auth_headers):
    from backend.services import box_restore

    def fails(repo, snap, **_kw):
        raise ValueError("This backup holds no copy of the settings yet.")

    monkeypatch.setattr(box_restore, "restore_settings", fails)
    _restored_as_fresh(monkeypatch)
    r = client.post(
        "/api/offsite/repos/r1/restore-settings",
        json={"snapshot": "latest", "current_password": FRESH_PW},
        headers=auth_headers,
    )
    assert r.status_code == 400 and web[-1] == "restore.permit_drop"
    assert not os.path.exists(restore_permit.PATH)


def test_an_uploaded_settings_backup_asks_for_your_own_password(web, monkeypatch, client, auth_headers):
    from backend.api import backup as backup_api

    staged = []
    monkeypatch.setattr(backup_api, "_safe_restore_archive", lambda path, passphrase="": staged.append(path) or {})
    _restored_as_fresh(monkeypatch)
    asked = client.post("/api/system/restore", content=b"zip", headers=auth_headers)
    assert asked.status_code == 409 and staged == []
    wrong = client.post("/api/system/restore", content=b"zip", headers={**auth_headers, "X-Current-Password": "no"})
    assert wrong.status_code == 403 and staged == []
    ok = client.post("/api/system/restore", content=b"zip", headers={**auth_headers, "X-Current-Password": FRESH_PW})
    assert ok.status_code == 200 and len(staged) == 1 and restore_permit.pending_here()
    gone = client.delete("/api/system/restore/staged", headers=auth_headers)
    assert gone.status_code == 200 and not os.path.exists(restore_permit.PATH)


def test_off_kiboto_os_no_password_is_asked(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert restore_permit.asked("u1", "") is None
    assert restore_permit.ask("u1", "x") is False
    restore_permit.drop()  # nothing to tell


def test_a_root_service_that_is_down_stages_nothing(box, monkeypatch):
    monkeypatch.setattr(restore_permit.door, "available", lambda *a, **_kw: False)
    refused = restore_permit.asked(FRESH, FRESH_PW)
    assert refused.status_code == 503
