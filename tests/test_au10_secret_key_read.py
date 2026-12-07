"""The secret key in the data folder read the way root reads a file the web user could swap
(OS10-DOOR-15): a FIFO, a link or an endless file there stops nothing that imports the settings and
is never replaced; apt's hook gives up after two minutes."""

import os

import pytest

from backend import config


@pytest.fixture
def key(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY_FILE", raising=False)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    return tmp_path / "secret.key"


def test_a_plain_key_is_read(key):
    key.write_text("k" * 64 + "\n")
    assert config._get_or_create_secret_key() == "k" * 64


def test_a_fifo_in_place_of_the_key_is_refused_at_once_and_kept(key):
    os.mkfifo(key)  # a plain open would wait here for a writer
    with pytest.raises(RuntimeError, match="It was not replaced"):
        config._get_or_create_secret_key()
    assert key.exists() and not key.is_file()


def test_a_link_in_place_of_the_key_is_refused_and_kept(key, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("t" * 64)
    os.symlink(target, key)
    with pytest.raises(RuntimeError, match="It was not replaced"):
        config._get_or_create_secret_key()
    os.remove(key)
    os.symlink(tmp_path / "missing", key)  # dangling: still never written through
    with pytest.raises(RuntimeError):
        config._get_or_create_secret_key()
    assert not (tmp_path / "missing").exists()


def test_a_huge_key_file_is_refused(key):
    key.write_bytes(b"x" * 10_000)
    with pytest.raises(RuntimeError):
        config._get_or_create_secret_key()


def test_apts_hook_has_a_time_limit():
    from backend.services import boot_environments as be

    text = be.apt_hook_text("/opt/kiboto", "/var/lib/kiboto")
    assert "timeout 120 /opt/kiboto/current/venv/bin/python" in text and "; true" in text


def test_an_empty_key_file_is_still_filled(key, monkeypatch):
    key.write_text("")
    saved = []
    monkeypatch.setattr(config, "_persist_key", lambda k, replace: saved.append(replace))
    assert len(config._get_or_create_secret_key()) == 64 and saved == [True]
