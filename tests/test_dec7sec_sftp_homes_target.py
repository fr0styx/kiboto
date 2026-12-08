"""An SFTP account's folder "homes" is the real homes folder (refused: private folders), not a
folder of that name in the storage folder, which on Kiboto OS is an old empty folder on the system
disk. And on Kiboto OS a folder on the system disk is refused as an SFTP folder, as for SMB."""

import os

import pytest

from backend import config, fsutil, places, runtime
from backend.hardware.pal import system_disk
from backend.services import rclone_auth_proxy as proxy
from backend.services import sftp_engine


@pytest.fixture
def os_host(tmp_path, monkeypatch):
    storage, p1 = tmp_path / "storage", tmp_path / "pools" / "p1"
    (p1 / "homes" / "den").mkdir(parents=True)
    (p1 / "photos").mkdir()
    (storage / "homes").mkdir(parents=True)  # the old empty one on the system disk
    (storage / "docs").mkdir()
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


def _add(shares):
    engine = sftp_engine.SFTPEngine.__new__(sftp_engine.SFTPEngine)
    return engine.add_user({"username": "aunt", "password": "x" * 12, "shares": shares})


def test_homes_names_the_real_homes_folder(os_host):
    storage, p1 = os_host
    for typed in ("homes", "/homes/", "Homes"):
        assert proxy.sftp_share_path(typed, str(storage)) == str(p1 / "homes")
    assert proxy.sftp_share_path("photos", str(storage)) == str(storage / "photos")
    assert proxy.sftp_share_path(str(p1 / "photos"), str(storage)) == str(p1 / "photos")


@pytest.mark.parametrize("typed", ["homes", "/homes"])
def test_an_account_given_homes_is_refused(os_host, typed):
    with pytest.raises(ValueError, match="private folders"):
        _add([typed])


def test_an_old_account_given_homes_is_served_nothing(os_host):
    storage, p1 = os_host
    assert proxy.sftp_folders(["homes", str(p1 / "photos")], str(storage)) == [os.path.realpath(p1 / "photos")]


def test_a_folder_on_the_system_disk_is_refused_one_on_a_pool_is_not(os_host):
    _, p1 = os_host
    with pytest.raises(ValueError, match="no shared folders on the system disk"):
        _add(["docs"])
    assert _add([str(p1 / "photos")])["shares"] == [str(p1 / "photos")]


def test_off_kiboto_os_a_folder_in_the_storage_folder_is_fine(os_host, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert _add(["docs"])["shares"] == ["docs"]


def test_the_list_shows_where_homes_really_is(os_host):
    from backend.api import sftp as sftp_api

    _, p1 = os_host
    assert sftp_api._where({"username": "old", "shares": ["homes"]})["home_dir"] == str(p1 / "homes")
