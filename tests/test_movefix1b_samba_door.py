"""The root service only reads the list of shared folders. Making Samba's folder, its private folder
and its settings is the web process's work; done by root, by path, in a folder the web user owns, it
could be led anywhere."""

import json
import os
import stat

import pytest

from backend import door
from backend.services import samba_engine


@pytest.fixture
def samba(tmp_path, monkeypatch):
    folder = tmp_path / "samba"
    monkeypatch.setattr(samba_engine, "SAMBA_DIR", str(folder))
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(folder / "smb.conf"))
    monkeypatch.setattr(samba_engine, "SAMBA_SHARES_FILE", str(folder / "shares.json"))
    monkeypatch.setattr(samba_engine, "_SAMBA_ENGINE_INSTANCE", None)
    monkeypatch.setattr(samba_engine.runtime, "without_root", lambda: False)  # as in the root service
    monkeypatch.setattr(samba_engine.samba_host, "active", lambda: False)
    monkeypatch.setenv(door.IN_DOOR, "1")
    return folder


def _list(folder, *names):
    (folder / "shares.json").write_text(json.dumps([{"name": n, "path": f"/mnt/storage/tank/{n}"} for n in names]))


def _names():
    return [s.name for s in samba_engine.get_samba_engine().list_shares()]


def test_the_root_service_makes_nothing(samba):
    samba_engine.get_samba_engine()
    assert not samba.exists()


def test_the_root_service_changes_no_folder_behind_a_link(samba, tmp_path):
    theirs = tmp_path / "theirs"
    theirs.mkdir(mode=0o755)
    samba.mkdir()
    os.symlink(theirs, samba / "private")
    _list(samba, "photos")
    assert _names() == ["photos"]
    assert stat.S_IMODE(os.stat(theirs).st_mode) == 0o755
    assert sorted(os.listdir(samba)) == ["private", "shares.json"]  # no settings, no marker file


def test_the_root_service_reads_the_list_as_it_is_now(samba):
    samba.mkdir()
    _list(samba, "photos")
    assert _names() == ["photos"]
    _list(samba, "photos", "films")  # changed by the web process
    assert _names() == ["photos", "films"]


def test_the_root_service_reads_no_list_through_a_link(samba, tmp_path):
    samba.mkdir()
    _list(samba, "photos")
    os.rename(samba / "shares.json", tmp_path / "other.json")
    os.symlink(tmp_path / "other.json", samba / "shares.json")
    assert _names() == []
    os.unlink(samba / "shares.json")
    (samba / "shares.json").write_text("{broken")
    assert _names() == []
