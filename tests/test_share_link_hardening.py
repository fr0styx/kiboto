"""Symlink hardening for share-touching services: ha_folders, copy_engine, backup_engine, and fsutil.no_link_below."""

import asyncio
import errno
import io
import os
import time

import pytest

from backend import fsutil
from backend.services import backup_engine, copy_engine, ha_folders


def test_no_link_below_rejects_links_and_escapes(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "sub").mkdir()
    assert fsutil.no_link_below(str(root), str(root)) is True
    assert fsutil.no_link_below(str(root), str(root / "sub" / "new.txt")) is True
    assert fsutil.no_link_below(str(root), str(outside / "x.txt")) is False
    assert fsutil.no_link_below(str(root), str(root / ".." / "outside" / "x.txt")) is False

    # Symlinked intermediate directory
    (root / "jump").symlink_to(outside)
    assert fsutil.no_link_below(str(root), str(root / "jump" / "pwn.txt")) is False

    # Dangling symlink at leaf
    (root / "sub" / "dangling").symlink_to(outside / "nowhere")
    assert fsutil.no_link_below(str(root), str(root / "sub" / "dangling")) is False


def test_ha_folders_refuses_symlinks_in_fetch_put_away_and_prune(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_text("safe", encoding="utf-8")

    # Symlinked intermediate directory refused by _make_folders
    (root / "sub").symlink_to(outside)
    with pytest.raises(OSError) as err:
        ha_folders._make_folders(str(root), str(root / "sub" / "nested"), os.stat(root))
    assert err.value.errno == errno.ELOOP

    # Symlinked .part file refused by _fetch_file
    real_dir = root / "ok"
    real_dir.mkdir()
    local = real_dir / "file.txt"
    (real_dir / ("file.txt" + ha_folders.PART)).symlink_to(victim)
    with pytest.raises(OSError) as err2:
        ha_folders._fetch_file(lambda *a: {}, "share", "ok/file.txt", 3, 0, 0o644, str(local), os.stat(root))
    assert err2.value.errno == errno.ELOOP
    assert victim.read_text(encoding="utf-8") == "safe"

    # Symlinked .kiboto-versions refused by _put_away and ignored by prune_removed
    (real_dir / "gone.txt").write_text("bye", encoding="utf-8")
    (root / ha_folders.REMOVED).symlink_to(outside)
    with pytest.raises(OSError) as err3:
        ha_folders._put_away(str(root), "ok/gone.txt", "2020-01-01")
    assert err3.value.errno == errno.ELOOP
    assert ha_folders.prune_removed(str(root), now=time.time()) == 0
    assert victim.exists()

    # Real .kiboto-versions with a symlinked old day folder does not rmtree outside
    (root / ha_folders.REMOVED).unlink()
    hidden = root / ha_folders.REMOVED
    hidden.mkdir()
    (hidden / "2020-01-01").symlink_to(outside)
    old_real = hidden / "2020-01-02"
    old_real.mkdir()
    (old_real / "old.txt").write_text("x", encoding="utf-8")
    assert ha_folders.prune_removed(str(root), now=time.time()) == 1
    assert victim.exists() and not old_real.exists()


def test_copy_one_file_refuses_symlinks(tmp_path):
    src = tmp_path / "src.txt"
    src.write_text("photo", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched", encoding="utf-8")
    dst = tmp_path / "dst.txt"
    part = tmp_path / ("dst.txt" + copy_engine.PART_SUFFIX)
    part.symlink_to(outside)
    with pytest.raises(OSError) as err:
        asyncio.run(copy_engine.copy_one_file(str(src), str(dst), verify_checksum=False))
    assert err.value.errno == errno.ELOOP
    assert outside.read_text(encoding="utf-8") == "untouched"
    assert part.is_symlink()  # finally did not remove the symlink

    part.unlink()
    dst.symlink_to(outside)
    with pytest.raises(OSError) as err2:
        asyncio.run(copy_engine.copy_one_file(str(src), str(dst), verify_checksum=False))
    assert err2.value.errno == errno.ELOOP
    assert outside.read_text(encoding="utf-8") == "untouched"


def test_config_backup_local_folder_refuses_link_and_skips_link_retention(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    outside = tmp_path / "outside.kibak"
    outside.write_text("safe", encoding="utf-8")
    monkeypatch.setattr("backend.config.ALLOWED_BROWSE_ROOTS", [str(share)])
    monkeypatch.setattr(backup_engine, "job_passphrase", lambda j: "long-enough-passphrase")
    monkeypatch.setattr(
        "backend.services.backup_engine.generate_backup_zip_stream", lambda passphrase: io.BytesIO(b"zipbytes")
    )
    monkeypatch.setattr(backup_engine.time, "strftime", lambda fmt: "20261128_120000")

    name = f"{backup_engine.CONFIG_EXPORT_PREFIX}20261128_120000{backup_engine.SETTINGS_EXT}"
    (share / f".{name}.tmp").symlink_to(outside)
    job = {
        "destination_type": "local_folder",
        "local_path": str(share),
        "": "long-enough-passphrase",
        "retention": 1,
    }
    with pytest.raises(OSError) as err:
        backup_engine._export_settings(job, 1)
    assert err.value.errno == errno.ELOOP
    assert outside.read_text(encoding="utf-8") == "safe"

    # When clean, writes backup and does not remove a symlinked old entry
    (share / f".{name}.tmp").unlink()
    old_link = share / f"{backup_engine.CONFIG_EXPORT_PREFIX}20200101_000000{backup_engine.SETTINGS_EXT}"
    old_link.symlink_to(outside)
    out = backup_engine._export_settings(job, 1)
    assert os.path.isfile(out) and outside.read_text(encoding="utf-8") == "safe" and old_link.is_symlink()
