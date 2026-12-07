"""Kiboto OS (decision 14): the root service checks an administrator's password against its own
copy (/etc/kiboto/admin-verifiers.json), never the accounts database the web process can write.
The copy changes only through the door, which checks each change itself; a machine from before it
is filled once from the accounts database (trust on first use); the Companion keeps no copy."""

import io
import json
import os
import uuid

import pytest

from backend.passwords import hash_password
from backend.services import admin_verifiers as av
from backend.services import as_data_owner, elevation_grants, host_door, ssh_admin

RIGHT = "Right-Pass-41"
NEWER = "Newer-Pass-52"
PLANTED = "Planted-Pass-63"
DIGEST = "a" * 64


def name(prefix):
    return f"{prefix}{uuid.uuid4().hex[:8]}"  # the accounts database lasts across tests


@pytest.fixture
def copy(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "PATH", str(tmp_path / "etc" / "admin-verifiers.json"))
    monkeypatch.setattr(av, "SEEDED", str(tmp_path / "etc" / "admin-verifiers.seeded"))
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "admin-verifiers.seeded").write_text("1\n")  # the door's start filled it (empty)
    av.clear()
    elevation_grants.clear()
    yield tmp_path
    av.clear()
    elevation_grants.clear()


def stored() -> dict:
    with open(av.PATH, encoding="utf-8") as f:
        return json.load(f)


def admin_in_copy(user_id="u1", password=RIGHT):
    av.record_here("add", user_id, "admin", hash_password(password), "", "")  # the first one, taken once


@pytest.fixture
def account_ok(monkeypatch):
    """The account part of the root check (active, administrator, code) answers yes."""
    seen = []

    def run(module, req):
        seen.append(req)
        return 0, "yes\n"

    monkeypatch.setattr(as_data_owner, "run", run)
    return seen


# --- the root copy is what counts -----------------------------------------------------------------
def test_a_hash_planted_in_the_accounts_database_does_not_allow_root(copy, account_ok, client):
    from backend.users_db import get_user_by_username, update_user_password

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], RIGHT)
    update_user_password(admin["id"], PLANTED)  # what a taken-over web process could write
    assert ssh_admin._reauth(admin["id"], PLANTED, "") is False
    with pytest.raises(PermissionError):
        elevation_grants.grant_here(admin["id"], PLANTED, "", [DIGEST])
    assert elevation_grants.use(DIGEST) == ""
    assert account_ok == []  # refused before the database was even asked
    assert ssh_admin._reauth(admin["id"], RIGHT, "") is True
    assert "password" not in account_ok[0]  # the password never leaves root


def test_an_account_not_in_the_copy_is_refused(copy, account_ok):
    admin_in_copy("u1")
    assert av.verify_here("u2", RIGHT) is False
    assert ssh_admin._reauth("u2", RIGHT, "") is False


def test_wrong_passwords_make_the_account_wait(copy):
    admin_in_copy()
    for _ in range(av.TRIES):
        assert av.verify_here("u1", "Wrong-Pass-1") is False
    with pytest.raises(PermissionError, match="Too many"):
        av.verify_here("u1", RIGHT)


# --- each change is checked by the root service ---------------------------------------------------
def test_a_new_password_needs_the_old_one(copy):
    admin_in_copy()
    before = stored()
    with pytest.raises(PermissionError):
        av.record_here("password", "u1", "admin", hash_password(NEWER), "u1", "Wrong-Pass-1")
    assert stored() == before
    av.record_here("password", "u1", "admin", hash_password(NEWER), "u1", RIGHT)
    assert av.verify_here("u1", NEWER) and not av.verify_here("u1", RIGHT)


def test_a_new_administrator_needs_an_administrators_password(copy):
    admin_in_copy()
    with pytest.raises(PermissionError):
        av.record_here("add", "u2", "second", hash_password(NEWER), "u1", "Wrong-Pass-1")
    with pytest.raises(PermissionError):
        av.record_here("add", "u2", "second", hash_password(NEWER), "u9", RIGHT)  # not an administrator
    av.record_here("add", "u2", "second", hash_password(NEWER), "u1", RIGHT)
    assert av.verify_here("u2", NEWER)


def test_only_the_first_administrator_is_taken_without_a_password(copy):
    admin_in_copy("u1")
    av.record_here("remove", "u1", "", "", "u1", RIGHT)  # with the password of who takes them out
    assert stored()["admins"] == {}
    with pytest.raises(PermissionError):
        av.record_here("add", "u3", "late", hash_password(NEWER), "", "")  # empty again, but not the first


def test_the_first_administrators_first_password_change_is_taken(copy):
    # a new machine: the copy was made before the first account had its password
    av.record_here("password", "u1", "admin", hash_password(RIGHT), "u1", "first-time-pass")
    assert av.verify_here("u1", RIGHT)


def test_only_a_password_hash_is_recorded(copy):
    with pytest.raises(ValueError):
        av.record_here("add", "u1", "admin", RIGHT, "", "")  # a password, not a hash
    with pytest.raises(ValueError):
        av.record_here("rename", "u1", "admin", hash_password(RIGHT), "", "")


def test_the_copy_is_roots_alone(copy):
    admin_in_copy()
    assert os.stat(av.PATH).st_mode & 0o777 == 0o600


def test_an_unreadable_copy_is_never_taken_as_empty(copy):
    os.makedirs(os.path.dirname(av.PATH), exist_ok=True)
    with open(av.PATH, "w", encoding="utf-8") as f:
        f.write("{not json")
    with pytest.raises(RuntimeError):
        av.record_here("add", "u1", "admin", hash_password(RIGHT), "", "")


def test_the_door_has_the_operation():
    op = host_door.OPERATIONS["accounts.admin_verifier"]
    assert set(op.args) == {"change", "user_id", "username", "verifier", "actor_id", "password"}


# --- machines from before: filled once --------------------------------------------------------------
def test_the_copy_is_filled_once_from_the_accounts_database(copy, monkeypatch):
    os.remove(av.SEEDED)  # a machine from before the copy
    monkeypatch.setattr(av, "_from_database", lambda: {"u1": {"username": "admin", "hash": hash_password(RIGHT)}})
    assert av.seed_once_here() is True
    assert av.verify_here("u1", RIGHT) and os.path.exists(av.SEEDED)
    os.remove(av.PATH)  # gone later: never filled from the database again
    assert av.seed_once_here() is False and not os.path.exists(av.PATH)


def test_an_existing_copy_is_never_filled_from_the_database(copy, monkeypatch):
    admin_in_copy()
    monkeypatch.setattr(av, "_from_database", lambda: {"u9": {"username": "x", "hash": hash_password(PLANTED)}})
    assert av.seed_once_here() is False and av.verify_here("u9", PLANTED) is False


def test_the_database_listing_names_active_local_administrators(client):
    from backend.users_db import create_user, get_user_by_username

    create_user(name("kim"), "Kim", "Kim-Pass-74", role_id="share_user")
    found = av._admins_in_database()
    admin = get_user_by_username("admin")
    assert admin["id"] in found and all(not v["username"].startswith("kim") for v in found.values())


def test_the_console_reset_copies_that_one_password(copy, monkeypatch, tmp_path):
    admin_in_copy("u1", RIGHT)
    monkeypatch.setattr(
        av,
        "_from_database",
        lambda: {"u1": {"username": "admin", "hash": hash_password(NEWER)}, "u2": {"username": "b", "hash": "x" * 30}},
    )
    note = tmp_path / "note"
    note.write_text("u1")
    monkeypatch.setattr("sys.stdin", io.StringIO(NEWER + "\n"))  # the one-time password root made
    from backend.services import console_reset

    assert console_reset.main(["sync", str(note)]) == 0
    assert av.verify_here("u1", NEWER) and "u2" not in stored()["admins"]


# --- the web side ---------------------------------------------------------------------------------
@pytest.fixture
def kiboto_os(copy, monkeypatch):
    """Kiboto OS with its root service: door.via runs the root service's own function."""
    monkeypatch.setattr(av.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(av, "door", fake_door(lambda op, **kw: host_door.OPERATIONS[op].run(**kw)))
    return copy


def fake_door(call, up=True):
    """The door as admin_verifiers sees it (only there: other modules keep the real one)."""
    from types import SimpleNamespace

    from backend import door

    return SimpleNamespace(available=lambda: up, call=call, DoorError=door.DoorError, DOWN=door.DOWN)


def test_the_web_process_never_writes_the_copy_itself(copy, monkeypatch):
    monkeypatch.setattr(av.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(av, "door", fake_door(None, up=False))
    with pytest.raises(RuntimeError):
        av.record("add", "u1", "admin", hash_password(RIGHT))
    assert not os.path.exists(av.PATH)


def test_a_refusal_in_the_root_service_comes_back_as_the_same_error(copy, monkeypatch):
    from backend import door

    monkeypatch.setattr(av.runtime, "managed_host", lambda: True)

    def refused(op, **kw):
        raise door.DoorError("The password is not right.", "permission")

    monkeypatch.setattr(av, "door", fake_door(refused))
    with pytest.raises(PermissionError):
        av.record("password", "u1", "admin", hash_password(RIGHT), "u1", "Wrong-Pass-1")


def test_off_kiboto_os_nothing_is_kept(copy, monkeypatch):
    monkeypatch.setattr(av.runtime, "managed_host", lambda: False)
    assert av.record("add", "u1", "admin", hash_password(RIGHT)) is False
    assert not os.path.exists(av.PATH)


def test_changing_ones_own_password_keeps_approvals_working(kiboto_os, account_ok, client, auth_headers):
    from backend.users_db import get_user_by_username

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], "admin")
    r = client.post(
        f"/api/users/{admin['id']}/password",
        json={"new_password": NEWER, "current_password": "admin"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert av.verify_here(admin["id"], NEWER)
    assert elevation_grants.grant_here(admin["id"], NEWER, "", [DIGEST])["granted"] == 1


def test_a_password_the_root_service_refuses_is_not_changed(kiboto_os, client, auth_headers):
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_username

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], RIGHT)  # the copy knows another password than the database
    r = client.post(
        f"/api/users/{admin['id']}/password",
        json={"new_password": NEWER, "current_password": "admin"},
        headers=auth_headers,
    )
    assert r.status_code == 403
    assert verify_password("admin", get_user_by_username("admin")["password_hash"])  # unchanged


def test_a_root_service_that_cannot_record_stops_the_change(kiboto_os, monkeypatch, client, auth_headers):
    from backend.users_db import get_user_by_username

    monkeypatch.setattr(av, "door", fake_door(None, up=False))  # the root service is not running
    admin = get_user_by_username("admin")
    r = client.post(
        f"/api/users/{admin['id']}/password",
        json={"new_password": NEWER, "current_password": "admin"},
        headers=auth_headers,
    )
    assert r.status_code == 503 and r.json()["error"] == "admin_copy_failed"


def test_a_new_administrator_asks_for_your_password(kiboto_os, client, auth_headers):
    from backend.users_db import get_user_by_username

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], "admin")
    second = name("second")
    body = {"username": second, "password": NEWER, "role_id": "superadmin"}
    r = client.post("/api/users", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    assert get_user_by_username(second) is None
    r = client.post("/api/users", json={**body, "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert av.verify_here(get_user_by_username(second)["id"], NEWER)
    plain = {"username": name("kid"), "password": NEWER, "role_id": "kid"}  # not an administrator: no password
    assert client.post("/api/users", json=plain, headers=auth_headers).status_code == 200


def test_making_and_unmaking_an_administrator(kiboto_os, client, auth_headers):
    from backend.users_db import create_user, get_user_by_username

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], "admin")
    kim = create_user(name("kim"), "Kim", "Kim-Pass-74", role_id="share_user")
    r = client.put(f"/api/users/{kim['id']}", json={"role_id": "superadmin"}, headers=auth_headers)
    assert r.status_code == 409
    r = client.put(
        f"/api/users/{kim['id']}", json={"role_id": "superadmin", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 200 and av.verify_here(kim["id"], "Kim-Pass-74")
    r = client.put(f"/api/users/{kim['id']}", json={"role_id": "share_user"}, headers=auth_headers)
    assert r.status_code == 409 and kim["id"] in stored()["admins"]  # taking rights away asks too
    r = client.put(
        f"/api/users/{kim['id']}", json={"role_id": "share_user", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 200 and kim["id"] not in stored()["admins"]


def test_resetting_another_administrators_password_asks_for_yours(kiboto_os, client, auth_headers):
    from backend.users_db import create_user, get_user_by_username

    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], "admin")
    other = create_user(name("second"), "Second", RIGHT, role_id="superadmin")
    av.record_here("add", other["id"], "second", hash_password(RIGHT), admin["id"], "admin")
    url = f"/api/users/{other['id']}/password"
    assert client.post(url, json={"new_password": NEWER}, headers=auth_headers).status_code == 409
    r = client.post(url, json={"new_password": NEWER, "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 200 and av.verify_here(other["id"], NEWER)


def test_deleting_an_administrator_takes_them_out(kiboto_os, monkeypatch, client, auth_headers):
    from backend.users_db import create_user, get_user_by_username

    monkeypatch.setattr("backend.confirmations.consume", lambda *a, **k: True)
    admin = get_user_by_username("admin")
    admin_in_copy(admin["id"], "admin")
    other = create_user(name("second"), "Second", RIGHT, role_id="superadmin")
    av.record_here("add", other["id"], "second", hash_password(RIGHT), admin["id"], "admin")
    r = client.delete(f"/api/users/{other['id']}", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    assert other["id"] in stored()["admins"] and get_user_by_username(other["username"])
    r = client.request("DELETE", f"/api/users/{other['id']}", json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert other["id"] not in stored()["admins"]


def test_taking_an_administrator_out_needs_an_administrators_password(copy):
    admin_in_copy("u1", RIGHT)
    av.record_here("add", "u2", "second", hash_password(NEWER), "u1", RIGHT)
    for actor, password in (("", ""), ("u1", "Wrong-Pass-1"), ("u3", RIGHT)):
        with pytest.raises(PermissionError):
            av.record_here("remove", "u2", "", "", actor, password)
    assert "u2" in stored()["admins"]
    assert av.record_here("remove", "u2", "", "", "u1", RIGHT) == {"recorded": True}
    assert av.record_here("remove", "u9", "", "", "", "") == {"recorded": False}  # nothing to take out


def test_a_copy_never_filled_takes_no_administrator_without_a_password(copy, monkeypatch):
    os.remove(av.SEEDED)  # the fill at the door's start failed: neither the copy nor the mark
    for answer in (lambda: {}, lambda: (_ for _ in ()).throw(RuntimeError("unreadable"))):
        monkeypatch.setattr(av, "_from_database", answer)
        with pytest.raises(PermissionError, match="not ready"):
            av.record_here("add", "u1", "admin", hash_password(PLANTED), "", "")
        assert not os.path.exists(av.PATH)
    monkeypatch.setattr(av, "_from_database", lambda: {"u1": {"username": "admin", "hash": hash_password(RIGHT)}})
    with pytest.raises(PermissionError):  # filled now, from the database: the usual checks
        av.record_here("add", "u2", "x", hash_password(PLANTED), "", "")
    assert av.verify_here("u1", RIGHT) and os.path.exists(av.SEEDED)
