"""Making a btrfs share a subvolume lifts the read-only hold over the share before the swap (DOOR-10
found in a trial): the share was held open inside that mount across the umount, which then always
failed "target is busy". A share swapped for another folder or a link once the hold is lifted is
still never swapped out."""

import os

import pytest

from backend.hardware.pal import generic_linux as gl
from tests.test_nrel57_swap_convert import _btrfs


def _key(st):
    return (st.st_dev, st.st_ino)


def _open_on(target):
    """This process's open fds on the folder (as umount sees them: busy while any is)."""
    want, found = _key(os.stat(target)), []
    for n in os.listdir("/dev/fd"):
        try:
            if _key(os.fstat(int(n))) == want:
                found.append(int(n))
        except (OSError, ValueError):
            continue
    return found


def _share(tmp_path):
    share = tmp_path / "docs"
    share.mkdir()
    (share / "f.txt").write_text("keep")
    a, calls = gl.GenericLinuxStorageAdapter(str(tmp_path)), []
    a._run_cmd = _btrfs(calls)  # type: ignore[method-assign]
    return a, share, calls


def test_nothing_holds_the_share_when_the_hold_is_lifted(tmp_path):
    a, share, _calls = _share(tmp_path)
    busy = []

    def thaw():  # umount of the read-only mount over the share: "target is busy" while it is held
        busy.extend(_open_on(share))
        if busy:
            raise RuntimeError("The share's read-only hold could not be lifted (umount: target is busy)")

    old = a.convert_to_subvolume(str(share), before_swap=thaw)
    assert busy == []
    assert (share / "f.txt").read_text() == "keep" and os.path.isdir(old)


def test_a_folder_put_in_the_shares_place_after_the_thaw_is_not_swapped(tmp_path):
    a, share, calls = _share(tmp_path)

    def thaw():  # the share renamed away and another folder put in its place
        os.rename(share, tmp_path / "docs-away")
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "other.txt").write_text("not the share")

    with pytest.raises(FileNotFoundError, match="replaced while it was copied"):
        a.convert_to_subvolume(str(share), before_swap=thaw)
    assert sorted(os.listdir(tmp_path)) == ["docs", "docs-away"]  # the subvolume made is gone, nothing swapped
    assert (share / "other.txt").exists() and (tmp_path / "docs-away" / "f.txt").read_text() == "keep"
    assert any(c[:4] == ["btrfs", "subvolume", "delete", "--subvolid"] for c in calls)


def test_a_link_put_in_the_shares_place_after_the_thaw_is_refused(tmp_path):
    a, share, _calls = _share(tmp_path)
    victim = tmp_path / "victim"
    victim.mkdir()

    def thaw():
        os.rename(share, tmp_path / "docs-away")
        os.symlink(victim, tmp_path / "docs")

    with pytest.raises(OSError):
        a.convert_to_subvolume(str(share), before_swap=thaw)
    assert (tmp_path / "docs").is_symlink() and os.listdir(victim) == []
    assert not [n for n in os.listdir(tmp_path) if ".subvolume-" in n or ".before-subvolume-" in n]


def test_the_read_only_hold_over_a_zfs_share_never_stands_in_for_its_dataset(tmp_path):
    """The bind mount over the share is listed with the pool dataset's name as its source: the folder
    above the share is still that dataset's mount point ("isn't a ZFS dataset" before)."""
    pool = os.path.realpath(tmp_path)
    mounts = tmp_path / "mounts"
    mounts.write_text(
        f"tank {pool} zfs rw,xattr,noacl 0 0\n"
        f"tank/media {pool}/media zfs rw,xattr,noacl 0 0\n"
        f"tank {pool}/docs zfs ro,xattr,noacl 0 0\n"  # mount --bind docs docs; remount,bind,ro
    )
    assert gl.zfs_mounts(str(mounts)) == {"tank": pool, "tank/media": f"{pool}/media"}
    assert gl.zfs_dataset_at(pool, str(mounts)) == "tank"
    assert gl.zfs_dataset_at(f"{pool}/docs", str(mounts)) == ""
