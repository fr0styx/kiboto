"""Snapshots through the host door (ADR 0006), as the test machine runs them: the held folder is
reached by a link (/proc/self/fd/N on Linux), and a share may be on a pool that isn't the first,
where the door, which knows no SMB or NFS shares, can't tell the pool from the share."""

import os
import shutil
from types import SimpleNamespace

import pytest

from backend import door_places
from backend.services import share_quiet, snapshot_held
from backend.services import snapshot_service as snaps
from backend.services.dir_fds import fd_path, open_dir_nofollow

SNAP = "photos@auto-20261027-1000"


@pytest.fixture
def linked(tmp_path, monkeypatch):
    """fd_path as on Linux: a link to the held folder, so the bug shows on any machine."""
    links = tmp_path / "links"
    links.mkdir()

    def as_link(fd, fallback):
        link = links / f"fd{fd}"
        if link.is_symlink():
            link.unlink()
        os.symlink(fallback, link)
        return str(link)

    monkeypatch.setattr(snapshot_held, "fd_path", as_link)
    return links


class TwoPools:
    """The door's platform: two pools, the share on the second, no SMB or NFS shares known."""

    def __init__(self, root):
        self.pools = {"tank": root / "storage" / "tank", "second": root / "storage" / "second"}
        for p in self.pools.values():
            (p / "@snapshots").mkdir(parents=True)
        self.live = self.pools["second"] / "photos"
        self.live.mkdir()
        self.said = ""

    def list_pools(self):
        return [SimpleNamespace(id=pid) for pid in self.pools]

    def get_pool_path(self, pool_id):
        return str(self.pools[pool_id])

    def snapshot_pool_of(self, share):
        return self.said

    def list_shares(self):
        return []

    def list_snapshots(self, pool_id):
        return [{"name": p.name, "path": str(p)} for p in (self.pools[pool_id] / "@snapshots").iterdir()]

    def create_snapshot(self, pool_id, share, name, **kw):
        shutil.copytree(self.pools[pool_id] / share, self.pools[pool_id] / "@snapshots" / name)
        return {"status": "created"}


@pytest.fixture
def door_pal(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    pal = TwoPools(root)
    (pal.live / "album").mkdir()
    (pal.live / "album" / "a.jpg").write_text("old a")
    pal.create_snapshot("second", "photos", SNAP)
    (pal.live / "album" / "a.jpg").write_text("new a")
    monkeypatch.setattr(snaps, "_pal", lambda: pal)
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(p) for p in pal.pools.values()])
    monkeypatch.setattr(door_places, "recorded", lambda kind: "")
    monkeypatch.setattr(snapshot_held, "_web_uid", lambda: -1)
    monkeypatch.setattr("backend.services.encrypted_folders.listing", lambda: [])
    monkeypatch.setattr(share_quiet, "apps_on", lambda root: [])
    monkeypatch.setattr("backend.hardware.pal.generic_linux.is_mount_point", lambda p, *a: False)
    monkeypatch.setattr("backend.config.ALLOWED_BROWSE_ROOTS", [str(root / "storage")])  # a replace has its bin
    return pal


# --- 1. the held folder reached by a link ---------------------------------------------------------
def test_a_snapshot_is_browsed_from_the_held_folder_not_through_its_link(door_pal, linked):
    with snapshot_held.in_door():
        listed = snaps.listing_here(SNAP, "album", pool_id="second")
        top = snaps.listing_here(SNAP, "", pool_id="second")
    assert [e["name"] for e in listed["entries"]] == ["a.jpg"] and listed["path"] == "album"
    assert [e["name"] for e in top["entries"]] == ["album"]


def test_restore_and_rollback_also_work_when_the_held_folder_is_a_link(door_pal, linked):
    with snapshot_held.in_door():
        snaps.restore_here(SNAP, "album/a.jpg", overwrite=True, pool_id="second")
        assert (door_pal.live / "album" / "a.jpg").read_text() == "old a"
        (door_pal.live / "added.jpg").write_text("added later")
        snaps.rollback(SNAP, pal=door_pal, pool_id="second")
    assert not (door_pal.live / "added.jpg").exists()


def test_a_walk_starts_from_a_held_fd_and_still_refuses_links_on_the_way(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    os.symlink(tmp_path / "a", tmp_path / "link")
    top = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fd = open_dir_nofollow(top, "a/b")
        assert os.fstat(fd).st_ino == os.stat(tmp_path / "a" / "b").st_ino
        os.close(fd)
        os.fstat(top)  # the walk works on a copy: the held fd stays open
        with pytest.raises(OSError):
            open_dir_nofollow(top, "link/b")
        with pytest.raises(PermissionError):
            open_dir_nofollow(top, "../x")
    finally:
        os.close(top)


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="Linux's /proc form only")
def test_the_proc_link_of_a_held_folder_is_no_start_for_a_nofollow_walk(tmp_path):
    (tmp_path / "a").mkdir()
    top = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            os.close(open_dir_nofollow(fd_path(top, str(tmp_path)), "a"))  # what the door did
        os.close(open_dir_nofollow(top, "a"))
    finally:
        os.close(top)


# --- 2. a share on a pool that isn't the first ----------------------------------------------------
def test_the_door_finds_a_snapshot_on_the_second_pool_without_being_told(door_pal):
    with snapshot_held.in_door():
        listed = snaps.listing_here(SNAP, "album")
        got = snaps.restore_here(SNAP, "album/a.jpg")
        snaps.rollback_here(SNAP)
    assert [e["name"] for e in listed["entries"]] == ["a.jpg"]
    assert got["restored"].startswith("album/a (restored ")
    assert (door_pal.live / "album" / "a.jpg").read_text() == "old a"
    assert any(n.startswith("photos@before-rollback-") for n in os.listdir(door_pal.pools["second"] / "@snapshots"))


def test_a_pool_the_platform_names_is_used_and_an_unknown_snapshot_falls_back_to_the_first(door_pal, monkeypatch):
    door_pal.said = "second"
    assert snaps._pool_holding(SNAP, door_pal) == "second"
    door_pal.said = ""
    assert snaps._pool_holding("photos@nowhere", door_pal) == "tank"
    assert snaps._pool_holding("photos", door_pal) == "tank"  # a share, not a snapshot: as before

    def broken(pool_id):
        raise OSError("pool unreadable")

    monkeypatch.setattr(door_pal, "list_snapshots", broken)
    assert snaps._pool_holding(SNAP, door_pal) == "tank"


def test_the_web_process_tells_the_door_which_pool(door_pal, monkeypatch):
    calls = []
    door_pal.said = "second"  # the web process knows the SMB and NFS shares
    monkeypatch.setattr(snaps, "_through_door", lambda: True)
    monkeypatch.setattr(
        snaps, "_door", lambda op, **kw: calls.append((op, kw["pool_id"])) or {"path": "", "entries": []}
    )
    snaps.browse(SNAP)
    snaps.restore(SNAP, "album/a.jpg")
    snaps.rollback(SNAP)
    snaps.browse(SNAP, pool_id="tank")  # a pool the caller gives goes as it is
    assert calls == [
        ("snapshots.list", "second"),
        ("snapshots.restore", "second"),
        ("snapshots.rollback", "second"),
        ("snapshots.list", "tank"),
    ]
