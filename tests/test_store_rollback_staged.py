"""A share rolled back by copy: the snapshot is copied whole into a hidden folder first and only then
swapped in by renames, with the share's apps stopped for the swap; a stop half-way leaves the share
as it was, and its files from before are kept (3 Dec)."""

import os
from pathlib import Path

import pytest

from backend.fsutil import ENCRYPTED_HIDDEN
from backend.services import share_quiet
from backend.services import snapshot_service as snaps
from tests.test_b12a_snapshots_default import FakePal

SNAP = "photos@auto-20261027-1000"


@pytest.fixture
def pal(tmp_path, monkeypatch):
    p = FakePal(tmp_path)
    monkeypatch.setattr(snaps, "_pal", lambda: p)
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(snaps, "_set_previous_versions", lambda share, on: None)
    monkeypatch.setattr("backend.services.encrypted_folders.listing", lambda: [])
    monkeypatch.setattr(share_quiet, "apps_on", lambda root: [])  # never this machine's Docker
    monkeypatch.setattr("backend.hardware.pal.generic_linux.is_mount_point", lambda p, *a: False)
    (p.live / "a.jpg").write_text("old a")
    (p.live / "b.jpg").write_text("old b")
    (p.live / ".RecycleBin").mkdir()
    (p.live / ENCRYPTED_HIDDEN).mkdir()
    p.create_snapshot("tank", "photos", SNAP)
    (p.live / "a.jpg").write_text("new a")
    (p.live / "b.jpg").write_text("new b")
    (p.live / "added.jpg").write_text("added later")
    (p.live / ".RecycleBin" / "deleted-today.jpg").write_text("keep me")
    return p


def _hidden(folder):
    return [n for n in os.listdir(folder) if ".rollback-" in n]


def test_the_copy_is_swapped_in_and_the_files_from_before_are_kept_beside(pal):
    res = snaps.rollback(SNAP, pal=pal, pool_id="tank")
    assert (pal.live / "a.jpg").read_text() == "old a" and not (pal.live / "added.jpg").exists()
    assert (pal.live / ".RecycleBin" / "deleted-today.jpg").read_text() == "keep me"
    assert (pal.live / ENCRYPTED_HIDDEN).is_dir()
    kept = res["kept"]
    assert os.path.dirname(kept) == str(pal.pool.resolve()) and ".before-rollback-" in kept
    assert Path(kept, "added.jpg").read_text() == "added later"
    assert Path(kept, "a.jpg").read_text() == "new a" and kept in res["detail"]
    assert _hidden(pal.pool) == [] and _hidden(pal.live) == []  # no copy left over


def test_a_copy_that_stops_half_way_leaves_the_share_as_it_was(pal, monkeypatch):
    real = snaps.shutil.copy2

    def full(src, dest, *a, **kw):
        if src.endswith("b.jpg"):
            raise OSError(28, "No space left on device")
        return real(src, dest, *a, **kw)

    monkeypatch.setattr(snaps.shutil, "copy2", full)
    with pytest.raises(OSError, match="No space"):
        snaps.rollback(SNAP, pal=pal, pool_id="tank")
    # the old copy removed the share's files first: a.jpg came back, b.jpg and added.jpg were gone
    assert (pal.live / "a.jpg").read_text() == "new a" and (pal.live / "b.jpg").read_text() == "new b"
    assert (pal.live / "added.jpg").read_text() == "added later"
    assert _hidden(pal.pool) == [] and not [n for n in os.listdir(pal.pool) if ".before-rollback-" in n]


def test_a_rename_that_fails_puts_everything_back(pal, monkeypatch):
    real = os.rename

    def rename(src, dest, *a, **kw):
        if ".rollback-" in str(src) and str(dest) == str(pal.live.resolve()):
            raise OSError(16, "Device or resource busy")
        return real(src, dest, *a, **kw)

    monkeypatch.setattr(snaps.os, "rename", rename)
    with pytest.raises(OSError, match="busy"):
        snaps.rollback(SNAP, pal=pal, pool_id="tank")
    assert (pal.live / "a.jpg").read_text() == "new a" and (pal.live / "added.jpg").exists()
    assert (pal.live / ".RecycleBin" / "deleted-today.jpg").read_text() == "keep me"
    assert _hidden(pal.pool) == []


def test_a_share_mounted_on_its_own_gets_its_entries_swapped_and_keeps_the_old_inside(pal, monkeypatch):
    monkeypatch.setattr("backend.hardware.pal.generic_linux.is_mount_point", lambda p, *a: True)  # a ZFS dataset
    inode = os.stat(pal.live).st_ino
    res = snaps.rollback(SNAP, pal=pal, pool_id="tank")
    assert os.stat(pal.live).st_ino == inode  # the folder itself stays (a mount point can't be renamed)
    assert (pal.live / "a.jpg").read_text() == "old a" and not (pal.live / "added.jpg").exists()
    assert (pal.live / ".RecycleBin" / "deleted-today.jpg").read_text() == "keep me"
    kept = res["kept"]  # beside it when on the same filesystem (here), else hidden inside it
    assert ".before-rollback-" in kept
    assert Path(kept, "added.jpg").read_text() == "added later"
    assert _hidden(pal.live) == [] and _hidden(pal.pool) == []


def test_the_apps_stop_for_the_swap_after_the_copy_is_made(pal, monkeypatch):
    order = []
    real_copy = snaps._copy_into
    monkeypatch.setattr(snaps, "_copy_into", lambda *a: order.append("copy") or real_copy(*a))
    monkeypatch.setattr(share_quiet, "apps_on", lambda root: [{"id": "x", "name": "immich"}])
    monkeypatch.setattr(share_quiet, "_stop", lambda apps: order.append("stop") or apps)
    monkeypatch.setattr(share_quiet, "_start", lambda apps: order.append("start"))
    real_swap = snaps._swap_beside
    monkeypatch.setattr(snaps, "_swap_beside", lambda *a: order.append("swap") or real_swap(*a))
    snaps.rollback(SNAP, pal=pal, pool_id="tank")
    assert order == ["copy", "stop", "swap", "start"]


def test_an_app_that_will_not_stop_leaves_the_share_and_drops_the_copy(pal, monkeypatch):
    def refuse(root):
        raise share_quiet.NotQuiet("The app immich could not be stopped, so nothing was changed.")

    monkeypatch.setattr(share_quiet, "apps_on", refuse)
    with pytest.raises(share_quiet.NotQuiet):
        snaps.rollback(SNAP, pal=pal, pool_id="tank")
    assert (pal.live / "a.jpg").read_text() == "new a" and _hidden(pal.pool) == []
