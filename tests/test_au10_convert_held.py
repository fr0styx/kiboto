"""A folder share made a subvolume or dataset of its own through folders held open
(OS10-DOOR-10): the copy goes into the new subvolume held open, the names are swapped only while
each still is the folder that was made, and a dataset not mounted where it was made is refused."""

import os

import pytest

from backend.hardware.pal import generic_linux as gl
from tests.test_nrel5_zfs_shares import _folder_share, zfs  # noqa: F401 (the fixture)
from tests.test_nrel57_swap_convert import _btrfs


def _where_held(fd, fallback):
    """The folder an fd holds, where it is now, on Linux (/proc) and on macOS (F_GETPATH) alike."""
    proc = f"/proc/{os.getpid()}/fd/{fd}"
    if os.path.isdir(proc):
        return proc
    import fcntl

    return fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0").decode()  # type: ignore[attr-defined]


def test_a_link_put_in_place_of_the_new_subvolume_is_never_swapped_in(tmp_path, monkeypatch):
    share = tmp_path / "docs"
    share.mkdir()
    (share / "f.txt").write_text("keep")
    victim = tmp_path / "victim"
    victim.mkdir()
    a, calls = gl.GenericLinuxStorageAdapter(str(tmp_path)), []
    fake = _btrfs(calls)
    monkeypatch.setattr(gl, "held_path", _where_held)  # the held folder itself, never a name looked up again

    def run(cmd):
        code = fake(cmd)
        if cmd[0] == "cp" and "-u" not in cmd:  # just after the copy: the new subvolume renamed away, a link put there
            new = next(n for n in os.listdir(tmp_path) if ".subvolume-" in n)
            os.rename(tmp_path / new, tmp_path / (new + ".away"))
            os.symlink(victim, tmp_path / new)
        return code

    monkeypatch.setattr(a, "_run_cmd", run)
    with pytest.raises(OSError):
        a.convert_to_subvolume(str(share))
    assert (share / "f.txt").read_text() == "keep" and not share.is_symlink()
    assert os.listdir(victim) == [] and victim.is_dir()
    assert [n for n in os.listdir(tmp_path) if n.endswith(".away")] == []  # the subvolume made was removed


def test_the_copy_goes_into_the_subvolume_held_open(tmp_path, monkeypatch):
    share = tmp_path / "docs"
    share.mkdir()
    (share / "f.txt").write_text("keep")
    a, calls = gl.GenericLinuxStorageAdapter(str(tmp_path)), []
    monkeypatch.setattr(a, "_run_cmd", _btrfs(calls))
    old = a.convert_to_subvolume(str(share))
    assert (share / "f.txt").read_text() == "keep" and os.path.isdir(old)
    cp = next(c for c in calls if c[0] == "cp")
    assert cp[:3] == ["cp", "-a", "--reflink=always"] and cp[-2].endswith("/.")


def test_a_dataset_not_mounted_where_it_was_made_is_destroyed(zfs, monkeypatch):  # noqa: F811
    a, fake, pool = zfs
    share = _folder_share(pool)
    monkeypatch.setattr(
        gl, "zfs_mounts", lambda: {d: ("/etc/cron.d" if ".dataset-" in d else m) for d, m in fake.datasets.items()}
    )
    with pytest.raises(RuntimeError, match="not opened where it was made"):
        a.convert_to_subvolume(str(share))
    assert (share / "a.txt").exists() and set(fake.datasets) == {"tank"}
    assert not any(c[0] == "cp" for c in fake.calls)
