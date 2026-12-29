"""NARC-7: the secret key is saved durably, never over another, and Kiboto won't run without it."""

import os

import pytest

from backend import config


def test_the_key_is_written_in_place(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    config._persist_key("a" * 64, replace=False)
    assert (tmp_path / "secret.key").read_text() == "a" * 64
    assert oct((tmp_path / "secret.key").stat().st_mode & 0o777) == "0o600"
    with pytest.raises(FileExistsError):
        config._persist_key("b" * 64, replace=False)  # never over a key that exists
    assert (tmp_path / "secret.key").read_text() == "a" * 64
    assert [p.name for p in tmp_path.iterdir()] == ["secret.key"]  # no temporary file left


def test_an_empty_key_file_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    (tmp_path / "secret.key").write_text("")
    config._persist_key("c" * 64, replace=True)
    assert (tmp_path / "secret.key").read_text() == "c" * 64


def test_no_saved_key_means_no_start(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    monkeypatch.delenv("SECRET_KEY", raising=False)

    def cant(key, replace):
        raise OSError("read-only file system")

    monkeypatch.setattr(config, "_persist_key", cant)
    monkeypatch.setattr(config, "test_mode", lambda: False)  # the released image
    with pytest.raises(RuntimeError, match="Cannot save the secret key"):
        config._get_or_create_secret_key()
    monkeypatch.setattr(config, "test_mode", lambda: True)
    assert len(config._get_or_create_secret_key()) == 64


def test_json_writes_sync_their_folder(tmp_path, monkeypatch):
    from backend import fsutil

    synced = []
    # only this test's folder: another test's thread may write a JSON in the data folder meanwhile
    monkeypatch.setattr(fsutil, "_fsync_dir", lambda d: synced.append(d) if d.startswith(str(tmp_path)) else None)
    fsutil.atomic_write_json(str(tmp_path / "x.json"), {"a": 1})
    assert synced == [str(tmp_path)]
    fsutil._fsync_dir(str(tmp_path / "missing"))  # a folder that isn't there is not an error
    assert os.path.exists(tmp_path / "x.json")


@pytest.fixture
def start_path(tmp_path, monkeypatch):
    path = tmp_path / "secret.key"
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(path))
    for name in ("SECRET_KEY", "SECRET_KEY_FILE", "CREDENTIALS_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "test_mode", lambda: False)
    return path


def test_concurrent_creation_uses_the_key_already_published(start_path, monkeypatch):
    persist = config._persist_key
    winner = "a" * 64

    def publish_first(key, replace):
        persist(winner, replace=False)
        persist(key, replace=replace)

    monkeypatch.setattr(config, "_persist_key", publish_first)
    assert config._get_or_create_secret_key() == winner == start_path.read_text()
    assert list(start_path.parent.iterdir()) == [start_path]
    assert start_path.stat().st_mode & 0o777 == 0o600


def test_second_repair_never_replaces_the_first_repair(start_path, monkeypatch):
    start_path.touch()
    read = config._read_key
    winner = "b" * 64

    def repaired_after_read(path):
        value = read(path)
        if not value:
            config._persist_key(winner, replace=True)
        return value

    monkeypatch.setattr(config, "_read_key", repaired_after_read)
    assert config._get_or_create_secret_key() == winner == start_path.read_text()


@pytest.mark.parametrize("kind", ["empty", "link", "oversize"])
def test_conflict_never_accepts_invalid_file(start_path, monkeypatch, kind):
    def conflict(key, replace):
        if kind == "link":
            other = start_path.with_name("other")
            other.write_text("x" * 64)
            start_path.symlink_to(other)
        else:
            start_path.write_text("" if kind == "empty" else "x" * 4097)
        raise FileExistsError

    monkeypatch.setattr(config, "_persist_key", conflict)
    with pytest.raises(RuntimeError, match="concurrent creation"):
        config._get_or_create_secret_key()
    assert os.path.lexists(start_path)
