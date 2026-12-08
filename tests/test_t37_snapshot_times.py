"""T37-B: a snapshot's time is when it was taken, not its top folder's mtime (the share's)."""

import calendar
import os

from backend.hardware.pal import generic_linux as gl


def test_auto_snapshots_are_dated_by_their_name_not_the_folders_mtime(tmp_path):
    snaps = tmp_path / "@snapshots"
    snaps.mkdir()
    names = ["docs@auto-20261208-0308", "docs@auto-20261208-0309", "docs@auto-20261208-0311"]
    for n in names:
        (snaps / n).mkdir()
        os.utime(snaps / n, (1_700_000_000, 1_700_000_000))  # all three keep the share's old mtime
    pal = gl.GenericLinuxStorageAdapter.__new__(gl.GenericLinuxStorageAdapter)
    pal._read_worm = lambda item: None
    got = {s["name"]: s["created_at"] for s in pal._btrfs_snapshots("p1", str(snaps))}
    assert got["docs@auto-20261208-0308"] == calendar.timegm((2026, 12, 8, 3, 8, 0))
    assert got["docs@auto-20261208-0311"] == calendar.timegm((2026, 12, 8, 3, 11, 0))
    assert len(set(got.values())) == 3


def test_other_names_fall_back_to_the_folder_time(tmp_path):
    (tmp_path / "hand-made").mkdir()
    os.utime(tmp_path / "hand-made", (1_700_000_123, 1_700_000_123))
    assert gl._snapshot_time("hand-made", str(tmp_path / "hand-made")) == 1_700_000_123
    assert gl._snapshot_time("homes.sam@auto-20261208-031502", "/nope") == calendar.timegm((2026, 12, 8, 3, 15, 2))
