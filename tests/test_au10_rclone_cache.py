"""A cloud drive's cache folders made by the host door (OS10-DOOR-12): reached from the data folder
one folder at a time, never through a link put in place of one of them, and the door makes none of
the web process's own folders when it starts an engine."""

import os

import pytest

from backend import config, door
from backend.services import rclone_engine as re_

IDS = (os.getuid(), os.getgid())


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(d))
    return d


def test_the_cache_chain_is_made_from_the_data_folder(data):
    cache = data / "rclone" / "vfs_cache" / "people" / "id-sam-1"
    assert re_._web_cache(str(cache), IDS) == str(cache / "web")
    assert (cache / "web").is_dir() and (cache / "web").stat().st_mode & 0o777 == 0o700


def test_a_link_in_place_of_the_cache_folder_is_never_followed(data, tmp_path):
    elsewhere = tmp_path / "etc-like"
    elsewhere.mkdir()
    (data / "rclone").mkdir()
    os.symlink(elsewhere, data / "rclone" / "vfs_cache")
    with pytest.raises(OSError):
        re_._web_cache(str(data / "rclone" / "vfs_cache" / "people" / "id-sam-1"), IDS)
    assert os.listdir(elsewhere) == []  # no folder chain and no web folder made there


def test_a_folder_made_on_the_way_is_given_to_the_web_user(data, monkeypatch):
    given = []
    monkeypatch.setattr(re_.os, "fchown", lambda fd, u, g: given.append((u, g)))
    (data / "rclone").mkdir()
    re_._web_cache(str(data / "rclone" / "vfs_cache"), (1234, 5678))
    assert given == [(1234, 5678), (1234, 5678)]  # vfs_cache, made here, and its web folder; not rclone


def test_the_door_makes_none_of_the_web_processs_folders(data, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(data / "rclone" / "vfs_cache"))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setenv(door.IN_DOOR, "1")
    re_.RcloneEngine()
    assert not (data / "rclone").exists() and (tmp_path / "remotes").is_dir()
    monkeypatch.delenv(door.IN_DOOR)
    re_.RcloneEngine()
    assert (data / "rclone" / "vfs_cache").is_dir()
