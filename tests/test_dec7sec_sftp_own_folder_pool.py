"""On Kiboto OS the storage folder is a folder of the system disk, where no shared folder is made.
An SFTP account given no folders gets its own folder on the pool that holds people's private
folders (else the first pool); with no pool yet it is refused at sign-in, and its start says why
once, not a traceback at every start of SFTP."""

import io
import json
import logging
import sys

import pytest

from backend import config, fsutil, places, runtime
from backend.hardware.pal import system_disk
from backend.services import rclone_auth_proxy as proxy
from backend.services import sftp_engine


@pytest.fixture
def os_host(tmp_path, monkeypatch):
    """A managed host: storage folder on the system disk, one pool at pools/p1 holding the homes."""
    storage, p1 = tmp_path / "storage", tmp_path / "pools" / "p1"
    (p1 / "homes").mkdir(parents=True)
    storage.mkdir()
    data = tmp_path / "data"
    (data / "sftp").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(storage), str(p1)])
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [{"mountpoint": str(p1)}])
    monkeypatch.setattr(system_disk, "first_pool", lambda: str(p1))
    monkeypatch.setattr(places, "recorded", lambda kind: str(p1 / "homes") if kind == "homes" else "")
    monkeypatch.setattr(places, "homes_root", lambda: str(p1 / "homes"))
    monkeypatch.setattr(sftp_engine, "SFTP_USERS_FILE", str(data / "sftp" / "users.json"))
    fsutil.reset_protected_dirs()
    yield storage, p1
    fsutil.reset_protected_dirs()


def no_pool(monkeypatch):
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [])
    monkeypatch.setattr(system_disk, "first_pool", lambda: "")
    monkeypatch.setattr(places, "recorded", lambda kind: "")


def test_the_own_folder_is_on_the_pool_that_holds_the_homes(os_host):
    storage, p1 = os_host
    assert proxy.sftp_own_folder(str(storage), "Bob") == str(p1 / "sftp" / "bob")


def test_homes_left_on_the_system_disk_send_it_to_the_first_pool(os_host, monkeypatch, tmp_path):
    storage, p1 = os_host
    monkeypatch.setattr(places, "recorded", lambda kind: str(storage / "homes"))
    assert proxy.own_folders_root(str(storage)) == str(p1)


def test_off_kiboto_os_it_stays_in_the_storage_folder(os_host, monkeypatch):
    storage, _ = os_host
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert proxy.sftp_own_folder(str(storage), "bob") == str(storage / "sftp" / "bob")


def test_the_folder_is_made_through_the_door_on_the_pool(os_host, monkeypatch):
    from backend.hardware import pal_storage

    storage, p1 = os_host
    made = []
    monkeypatch.setattr(
        pal_storage,
        "get_storage_platform",
        lambda **_kw: type("P", (), {"make_share_folder": lambda s, p: made.append(p)})(),
    )
    sftp_engine.make_own_folder("bob", str(storage))
    assert made == [str(p1 / "sftp" / "bob")]


def test_with_no_pool_a_new_account_with_no_folders_is_refused_with_why(os_host, monkeypatch):
    from backend.hardware import pal_storage

    no_pool(monkeypatch)
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda **_kw: pytest.fail("no folder is made"))
    engine = sftp_engine.SFTPEngine.__new__(sftp_engine.SFTPEngine)
    with pytest.raises(ValueError, match="Make a storage pool first"):
        engine.add_user({"username": "carl", "password": "x" * 12})


def test_a_missing_own_folder_is_said_once_without_a_traceback(os_host, monkeypatch, caplog):
    no_pool(monkeypatch)
    monkeypatch.setattr(sftp_engine, "person_named", lambda _n: False)
    (os_host[0].parent / "data" / "sftp" / "users.json").write_text(
        json.dumps([{"username": "new", "shares": [], "own_folder": True}])
    )
    assert sftp_engine.own_folders_missing() == [("new", False)]
    with caplog.at_level(logging.WARNING, logger=sftp_engine.logger.name):
        sftp_engine._make_missing_own_folders()
        sftp_engine._make_missing_own_folders()  # SFTP starts again at each change to a person
    said = [r for r in caplog.records if "new" in r.getMessage() and "folder" in r.getMessage()]
    assert len(said) == 1 and said[0].exc_info is None
    assert "Make a storage pool first" in said[0].getMessage()


def test_with_no_pool_the_account_is_refused_at_sign_in_never_served_the_storage(os_host, monkeypatch):
    from backend.passwords import hash_password
    from backend.services import login_lockout

    no_pool(monkeypatch)
    (os_host[0].parent / "data" / "sftp" / "users.json").write_text(
        json.dumps([{"username": "new", "shares": [], "own_folder": True, "password": hash_password("Secret-pass-1")}])
    )
    monkeypatch.setattr(login_lockout, "door_wait", lambda *_a, **_kw: 0)
    monkeypatch.setattr(login_lockout, "door_failure", lambda *_a, **_kw: None)
    monkeypatch.setattr(login_lockout, "clear", lambda *_a, **_kw: None)
    monkeypatch.setattr(proxy, "_account", lambda *_a, **_kw: None)
    monkeypatch.setattr(proxy, "_person_named", lambda *_a, **_kw: False)
    monkeypatch.setattr(sys, "argv", ["rclone_auth_proxy", "sftp"])
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"user": "new", "pass": "Secret-pass-1"})))
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as done:
        proxy.main()
    assert done.value.code == 1 and out.getvalue() == ""
