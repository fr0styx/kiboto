"""Credentials are private throughout settings recovery."""

import io
import os
import stat
import zipfile

import pytest

from backend.services import backup_engine as engine


def _archive(name):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(name, b"fixture")
    out.seek(0)
    return out


@pytest.mark.parametrize("staged", [True, False])
@pytest.mark.parametrize("name", ["secret.key", "vapid.json", "security.json"])
def test_settings_are_owner_only_at_every_step(tmp_path, monkeypatch, name, staged):
    monkeypatch.setattr(engine, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(engine, "_restored_key_in_use", lambda _: None)
    old = os.umask(0o022)
    try:
        result = engine.restore_backup_archive(_archive(name), staged=staged, snapshot=False)
        assert result["restored"] == 1
        if staged:
            file = tmp_path / engine.STAGED_RESTORE_DIR / name
            assert stat.S_IMODE(file.stat().st_mode) == 0o600
            assert engine.apply_staged_restore(str(tmp_path)) == [name]
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
        assert (tmp_path / name).read_bytes() == b"fixture"
    finally:
        os.umask(old)


@pytest.mark.parametrize("name", ["secret.key", "vapid.json", "security.json", "users.db"])
def test_previous_version_staging_is_private_before_the_move(tmp_path, monkeypatch, name):
    monkeypatch.setattr(engine, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(engine, "_restored_key_in_use", lambda _: None)
    folder = tmp_path / engine.STAGED_RESTORE_DIR
    folder.mkdir()
    staged = folder / name
    staged.write_bytes(b"fixture")
    staged.chmod(0o644)
    engine._move_all([(name, str(staged), str(tmp_path / name))], str(folder))
    assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_failed_private_write_leaves_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "DATA_DIR", str(tmp_path))
    key = tmp_path / "secret.key"
    key.write_bytes(b"original")

    def fail(*args):
        raise OSError("full")

    monkeypatch.setattr(engine.shutil, "copyfileobj", fail)
    with pytest.raises(OSError, match="full"):
        engine.restore_backup_archive(_archive(key.name), snapshot=False)
    assert key.read_bytes() == b"original"
    assert not list(tmp_path.glob(".tmp-*"))


def test_malformed_name_is_refused_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="canonical"):
        engine.restore_backup_archive(_archive("./secret.key"), snapshot=False)
