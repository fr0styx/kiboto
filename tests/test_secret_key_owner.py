"""secret.key made by root in another user's data folder belongs to that user (fresh install, step 9)."""

import os
import types

import pytest

from backend import config


def test_root_hands_the_key_to_the_folder_owner(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(config.os, "geteuid", lambda: 0)
    monkeypatch.setattr(config.os, "stat", lambda p: types.SimpleNamespace(st_uid=999, st_gid=987))
    monkeypatch.setattr(config.os, "fchown", lambda fd, u, g: calls.append((fd, u, g)))
    config._hand_to_folder_owner(7, str(tmp_path))
    assert calls == [(7, 999, 987)]


def test_a_root_owned_folder_or_a_non_root_process_changes_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(config.os, "fchown", lambda fd, u, g: calls.append((fd, u, g)))
    monkeypatch.setattr(config.os, "geteuid", lambda: 0)
    monkeypatch.setattr(config.os, "stat", lambda p: types.SimpleNamespace(st_uid=0, st_gid=0))
    config._hand_to_folder_owner(7, "y")
    monkeypatch.setattr(config.os, "geteuid", lambda: 999)
    config._hand_to_folder_owner(7, "y")
    assert calls == []


def test_the_key_is_written_through_it(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    monkeypatch.setattr(
        config,
        "_hand_to_folder_owner",
        lambda fd, folder: seen.append((os.fstat(fd).st_ino, folder)),
    )
    config._persist_key("k" * 64, replace=False)
    assert seen == [((tmp_path / "secret.key").stat().st_ino, str(tmp_path))]  # the very file that takes the name
    assert (tmp_path / "secret.key").read_text() == "k" * 64


@pytest.mark.parametrize("replace", [False, True])
def test_links_laid_in_the_data_folder_are_never_written_through(tmp_path, monkeypatch, replace):
    """Root makes the key in a folder the web process owns: neither the file a link points to nor its owner changes."""
    data, other = tmp_path / "data", tmp_path / "other"
    data.mkdir()
    other.write_text("not Kiboto's")
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(data / "secret.key"))
    (data / f"secret.key.tmp-{os.getpid()}").symlink_to(other)
    if replace:
        (data / "secret.key").write_text("")
    handed, real = [], os.stat
    folder = types.SimpleNamespace(st_uid=999, st_gid=987, st_mode=real(data).st_mode)
    with monkeypatch.context() as m:
        m.setattr(config.os, "geteuid", lambda: 0)
        m.setattr(config.os, "stat", lambda p, **k: folder if p == str(data) else real(p, **k))
        m.setattr(config.os, "chown", lambda p, u, g, **k: handed.append(real(p).st_ino))
        m.setattr(config.os, "fchown", lambda fd, u, g: handed.append(os.fstat(fd).st_ino))
        config._persist_key("k" * 64, replace=replace)
    assert other.read_text() == "not Kiboto's"
    assert (data / "secret.key").read_text() == "k" * 64 and not (data / "secret.key").is_symlink()
    assert handed == [(data / "secret.key").lstat().st_ino]
