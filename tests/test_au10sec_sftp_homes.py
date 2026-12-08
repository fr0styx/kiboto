"""OS10-SEC-3: SFTP accounts never reach people's private folders.

An account could be given the homes folder or one person's folder, an account with no folders
landed in the private folder of the person with its name, and an old SFTP account opened the
folder of a person added later with the same name. A new account with no folders gets a folder of
its own; one made before keeps homes/<name> (where its files are) unless a person has its name.
Files are never moved.
"""

import io
import json
import os
import sys

import pytest

from backend import config, fsutil, places, runtime
from backend.services import rclone_auth_proxy as proxy
from backend.services import sftp_engine


@pytest.fixture
def pool(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    (pool / "homes" / "alice").mkdir(parents=True)
    (pool / "photos").mkdir()
    data = tmp_path / "data"
    (data / "sftp").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr(places, "homes_root", lambda: str(pool / "homes"))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(sftp_engine, "SFTP_USERS_FILE", str(data / "sftp" / "users.json"))
    fsutil.reset_protected_dirs()
    yield pool
    fsutil.reset_protected_dirs()


def _engine():
    return sftp_engine.SFTPEngine.__new__(sftp_engine.SFTPEngine)


def _kiboto_os(pool, monkeypatch):
    """A managed host whose pool is the test's storage folder and holds people's private folders."""
    from backend.hardware.pal import system_disk

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [{"mountpoint": str(pool)}])
    monkeypatch.setattr(places, "recorded", lambda kind: str(pool / "homes") if kind == "homes" else "")


def test_an_sftp_account_cannot_be_given_private_folders(pool):
    for bad in ("homes", "homes/alice", str(pool / "homes" / "alice")):
        with pytest.raises(ValueError, match="private folders"):
            _engine().add_user({"username": "mallory", "password": "x" * 12, "shares": [bad]})
    assert _engine().add_user({"username": "aunt", "password": "x" * 12, "shares": ["photos"]})["shares"] == ["photos"]


def test_an_account_with_no_folders_gets_one_of_its_own(pool):
    _engine().add_user({"username": "alice", "password": "x" * 12})
    assert (pool / "sftp" / "alice").is_dir()
    stored = json.loads((pool.parent / "data" / "sftp" / "users.json").read_text())
    assert stored[0]["own_folder"] is True
    _engine().add_user({"username": "aunt", "password": "x" * 12, "shares": ["photos"]})
    assert json.loads((pool.parent / "data" / "sftp" / "users.json").read_text())[1]["own_folder"] is False
    assert proxy.sftp_own_folder(str(pool), "Alice") == str(pool / "sftp" / "alice")


def test_on_kiboto_os_the_own_folder_is_made_as_a_shared_folder_is(pool, monkeypatch):
    from backend.hardware import pal_storage

    made = []
    _kiboto_os(pool, monkeypatch)
    monkeypatch.setattr(
        pal_storage,
        "get_storage_platform",
        lambda **_kw: type("P", (), {"make_share_folder": lambda s, p: made.append(p)})(),
    )
    sftp_engine.make_own_folder("bob", str(pool))
    assert made == [str(pool / "sftp" / "bob")]


def test_an_own_folder_that_cannot_be_made_refuses_the_account(pool, monkeypatch):
    def fail(*_a, **_kw):
        raise OSError("read-only")

    monkeypatch.setattr(os, "makedirs", fail)
    with pytest.raises(ValueError, match="could not be made"):
        _engine().add_user({"username": "carl", "password": "x" * 12})


def test_a_new_account_missing_its_own_folder_gets_it_at_start(pool, monkeypatch):
    monkeypatch.setattr(sftp_engine, "person_named", lambda _n: False)
    (pool.parent / "data" / "sftp" / "users.json").write_text(
        json.dumps([{"username": "new", "shares": [], "own_folder": True}, {"username": "pics", "shares": ["photos"]}])
    )
    assert sftp_engine.own_folders_missing() == [("new", False)]
    sftp_engine._make_missing_own_folders()
    assert (pool / "sftp" / "new").is_dir() and sftp_engine.own_folders_missing() == []


def test_an_old_account_no_person_is_named_like_is_left_in_its_folder_at_start(pool, monkeypatch):
    monkeypatch.setattr(sftp_engine, "person_named", lambda _n: False)
    (pool.parent / "data" / "sftp" / "users.json").write_text(json.dumps([{"username": "old", "shares": []}]))
    assert sftp_engine.own_folders_missing() == []
    sftp_engine._make_missing_own_folders()
    assert not (pool / "sftp").exists()


def test_an_old_account_a_person_is_named_like_moves_to_its_own_folder_files_stay(pool, monkeypatch, caplog):
    (pool / "homes" / "alice" / "notes.txt").write_text("hers")
    monkeypatch.setattr(sftp_engine, "person_named", lambda n: n == "alice")
    (pool.parent / "data" / "sftp" / "users.json").write_text(json.dumps([{"username": "alice", "shares": []}]))
    assert sftp_engine.own_folders_missing() == [("alice", True)]
    with caplog.at_level("WARNING", logger=sftp_engine.logger.name):
        sftp_engine._make_missing_own_folders()
    assert (pool / "sftp" / "alice").is_dir() and list((pool / "sftp" / "alice").iterdir()) == []
    assert (pool / "homes" / "alice" / "notes.txt").read_text() == "hers"
    said = [r.getMessage() for r in caplog.records if "a person is named alice" in r.getMessage()]
    assert len(said) == 1 and "not moved" in said[0]
    caplog.clear()
    sftp_engine._make_missing_own_folders()  # said once: the folder is there now
    assert not [r for r in caplog.records if "a person is named" in r.getMessage()]


def test_a_person_lookup_that_fails_counts_as_a_person(monkeypatch):
    import sqlite3

    def broken(*_a, **_kw):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(sftp_engine._users_db, "get_user_by_username", broken)
    assert sftp_engine.person_named("old") is True
    monkeypatch.setattr(proxy, "get_user_by_username", broken)
    assert proxy._person_named("old", None) is True


def test_a_missing_own_folder_is_logged_not_raised(pool, monkeypatch):
    monkeypatch.setattr(sftp_engine, "own_folders_missing", lambda: [("old", True)])

    def refuse(name, _pool):
        raise ValueError("no")

    monkeypatch.setattr(sftp_engine, "make_own_folder", refuse)
    sftp_engine._make_missing_own_folders()  # nothing raised


def _sign_in(monkeypatch, user, password, person=False):
    from backend.services import login_lockout

    monkeypatch.setattr(login_lockout, "door_wait", lambda *_a, **_kw: 0)
    monkeypatch.setattr(login_lockout, "door_failure", lambda *_a, **_kw: None)
    monkeypatch.setattr(login_lockout, "clear", lambda *_a, **_kw: None)
    monkeypatch.setattr(proxy, "_account", lambda *_a, **_kw: None)
    monkeypatch.setattr(proxy, "_person_named", lambda *_a, **_kw: person)
    monkeypatch.setattr(sys, "argv", ["rclone_auth_proxy", "sftp"])
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"user": user, "pass": password})))
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as done:
        proxy.main()
    return done.value.code, out.getvalue()


def _store(pool, entries):
    from backend.passwords import hash_password

    for e in entries:
        e["password"] = hash_password("Secret-pass-1")
    (pool.parent / "data" / "sftp" / "users.json").write_text(json.dumps(entries))


def test_a_new_account_with_no_folders_signs_in_to_its_own_folder(pool, monkeypatch):
    _store(pool, [{"username": "alice", "shares": [], "own_folder": True}])
    (pool / "sftp" / "alice").mkdir(parents=True)
    code, out = _sign_in(monkeypatch, "alice", "Secret-pass-1")
    assert code in (0, None)
    assert json.loads(out)["_root"] == os.path.realpath(pool / "sftp" / "alice")


def test_an_old_account_no_person_is_named_like_keeps_its_folder(pool, monkeypatch):
    _store(pool, [{"username": "alice", "shares": []}])
    code, out = _sign_in(monkeypatch, "alice", "Secret-pass-1", person=False)
    assert code in (0, None)
    assert json.loads(out)["_root"] == os.path.realpath(pool / "homes" / "alice")


def test_an_old_account_a_person_is_named_like_never_signs_in_to_the_persons_folder(pool, monkeypatch):
    _store(pool, [{"username": "alice", "shares": []}])
    (pool / "sftp" / "alice").mkdir(parents=True)
    code, out = _sign_in(monkeypatch, "alice", "Secret-pass-1", person=True)
    assert code in (0, None)
    assert json.loads(out)["_root"] == os.path.realpath(pool / "sftp" / "alice")


def test_an_old_account_given_the_homes_folder_is_no_longer_served_it(pool, monkeypatch):
    _store(pool, [{"username": "old", "shares": ["homes"]}])
    code, _ = _sign_in(monkeypatch, "old", "Secret-pass-1")
    assert code == 1
    assert proxy.sftp_folders(["homes/alice", "photos"], str(pool)) == [os.path.realpath(pool / "photos")]


def test_the_list_says_where_each_account_lands_and_why(client, auth_headers, pool):
    from backend.users_db import create_user

    create_user("sec3shadow", "P", "GoodPass123!", role_id="share_user")
    (pool.parent / "data" / "sftp" / "users.json").write_text(
        json.dumps(
            [
                {"username": "old", "shares": ["homes"]},
                {"username": "own", "shares": [], "own_folder": True},
                {"username": "sec3kept", "shares": []},
                {"username": "sec3shadow", "shares": []},
            ]
        )
    )
    rows = {u["username"]: u for u in client.get("/api/sftp/users", headers=auth_headers).json()}
    assert rows["old"]["covers_homes"] is True
    assert rows["own"]["covers_homes"] is False
    assert rows["own"]["home_dir"] == str(pool / "sftp" / "own") and rows["own"]["named_like_person"] is False
    assert rows["sec3kept"]["home_dir"] == str(pool / "homes" / "sec3kept")
    assert rows["sec3kept"]["named_like_person"] is False
    assert rows["sec3shadow"]["home_dir"] == str(pool / "sftp" / "sec3shadow")
    assert rows["sec3shadow"]["named_like_person"] is True


def test_an_sftp_account_may_not_take_a_persons_name(client, auth_headers, pool):
    from backend.users_db import create_user

    create_user("sec3person", "P", "GoodPass123!", role_id="share_user")
    res = client.post(
        "/api/sftp/users", json={"username": "SEC3Person", "password": "Another-Good-1"}, headers=auth_headers
    )
    assert res.status_code == 400
    assert "name of a person" in res.text


def test_a_person_may_not_take_an_sftp_accounts_name(pool):
    from backend.errors import SaidError
    from backend.users_db import checked_username

    (pool.parent / "data" / "sftp" / "users.json").write_text(json.dumps([{"username": "bobsftp"}]))
    with pytest.raises(SaidError, match="SFTP account"):
        checked_username("BobSFTP")
    assert checked_username("bobperson") == "bobperson"


def test_a_name_that_cannot_be_looked_up_is_refused(monkeypatch):
    import sqlite3

    from backend.api import sftp as sftp_api

    def broken(*_a, **_kw):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr("backend.users_db.get_user_by_username", broken)
    assert sftp_api._is_person("anyone") is True


def test_where_shared_folders_are_not_kibotos_to_make_the_account_is_refused(pool, monkeypatch):
    from backend.hardware import pal_storage

    _kiboto_os(pool, monkeypatch)
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda **_kw: object())
    with pytest.raises(ValueError, match="could not be made"):
        sftp_engine.make_own_folder("dora", str(pool))
