"""An off-site restore writes only into the folder that was checked, and leaves no set-user-ID or
set-group-ID bit behind (nor a file's sticky bit), whatever the backup says.

The root service checked the folder by its name and then handed that name to systemd and restic: a
folder on the way swapped for a link in between sent a root restore elsewhere. It now holds the
folder open from the check on and gives the unit a mount of that very folder. And a restore that
keeps owners (root's) could give back a set-user-ID root program from a crafted backup."""

import os
import stat
import types

import pytest

from backend import fd_mounts
from backend.services import offsite_backup as ob
from backend.services import offsite_reader as rd
from backend.services import restore_bits

SUID, SGID, STICKY = stat.S_ISUID, stat.S_ISGID, stat.S_ISVTX


class FakeMounts:
    """fd_mounts without the kernel: each place keeps a copy of the handle it would be a mount of."""

    def __init__(self):
        self.held = {}
        self.inodes = {}

    def bind_fd(self, fd, target):
        self.held[target] = os.dup(fd)
        self.inodes[target] = os.fstat(fd).st_ino

    def detach(self, target):
        fd = self.held.pop(target, None)
        if fd is not None:
            os.close(fd)


@pytest.fixture
def box(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    (storage / "media").mkdir(parents=True)
    outside = tmp_path / "system"
    outside.mkdir()
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "usb").write_text("the-key\n")
    monkeypatch.setattr(rd, "ENV_DIR", str(tmp_path / "run-env"))
    monkeypatch.setattr(rd, "RUN_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(rd, "RESTORE_BINDS", str(tmp_path / "binds"), raising=False)
    mounts = FakeMounts()
    monkeypatch.setattr(fd_mounts, "bind_fd", mounts.bind_fd)
    monkeypatch.setattr(fd_mounts, "detach", mounts.detach)
    import pwd

    me = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
    monkeypatch.setattr(pwd, "getpwnam", lambda name: me)
    repo = {"id": "usb", "location": "/mnt/disks/HOLIDAY/kiboto-backup", "paths": []}
    return types.SimpleNamespace(storage=storage, outside=outside, keys=keys, repo=repo, mounts=mounts)


def _restore(box, target, run, inside="/tank/family", in_storage=None):
    return rd.restore_with(
        "usb",
        box.repo,
        {"RESTIC_REPOSITORY": box.repo["location"]},
        str(box.keys / "usb"),
        ("abc123", inside, target),
        in_storage or (lambda p: p.startswith(str(box.storage) + os.sep)),
        run=run,
    )


def _arg(cmd, start):
    return next(c for c in cmd if c.startswith(start))


def _mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def _ours(path):
    """The test's own group on `path`: setting set-group-ID needs it on every system."""
    os.chown(path, -1, os.getgid())


# --- the folder: held from the check on ------------------------------------------------------------
def test_a_swap_after_the_check_changes_nothing_the_restore_writes_into(box, monkeypatch):
    target = box.storage / "media" / "restored"
    target.mkdir()
    import pwd

    me = pwd.getpwnam("kiboto")

    def swap_then_answer(name):  # after the check, before the run: the folder becomes a link out
        os.rename(target, box.storage / "media" / "moved")
        os.symlink(box.outside, target)
        return me

    monkeypatch.setattr(pwd, "getpwnam", swap_then_answer)
    seen = {}

    def run(cmd, timeout=0, **_kw):
        seen["cmd"] = cmd
        place = _arg(cmd, "--target=").split("=", 1)[1]
        fd = os.open("note.txt", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=box.mounts.held[place])
        os.close(fd)  # restic writes into the mount: the folder that was checked
        return 0, ""

    assert _restore(box, str(target), run) == {"done": True}
    place = os.path.join(rd.RESTORE_BINDS, "usb")
    assert _arg(seen["cmd"], "ReadWritePaths=") == f'ReadWritePaths="{place}"'
    assert not any(str(target) in c for c in seen["cmd"])  # never the name, which now leads out
    assert (box.storage / "media" / "moved" / "note.txt").exists()
    assert os.listdir(box.outside) == []
    assert not os.path.lexists(place) and box.mounts.held == {}


def test_a_link_put_on_the_way_while_it_is_checked_is_never_followed(box):
    media = box.storage / "media"
    target = media / "restored"
    calls = []

    def swaps_while_asked(path):
        if not calls:
            os.rename(media, box.storage / "media-old")
            os.symlink(box.outside, media)
        calls.append(path)
        return path.startswith(str(box.storage) + os.sep)

    never = lambda cmd, timeout=0, **_kw: pytest.fail("restic must not run")  # noqa: E731
    with pytest.raises(ValueError, match="on the storage"):
        _restore(box, str(target), never, in_storage=swaps_while_asked)
    assert os.listdir(box.outside) == []  # nothing made through the link either


def test_a_folder_that_is_somewhere_else_once_held_is_refused(box, monkeypatch):
    monkeypatch.setattr(rd, "_where", lambda fd, asked: str(box.outside))
    never = lambda cmd, timeout=0, **_kw: pytest.fail("restic must not run")  # noqa: E731
    with pytest.raises(ValueError, match="on the storage"):
        _restore(box, str(box.storage / "media" / "r"), never)
    with pytest.raises(ValueError, match="on the storage"):
        _restore(box, str(box.storage / "media" / ".." / "media" / "r"), never)


def test_where_a_held_folder_is_comes_from_the_kernel_where_there_is_one(tmp_path):
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        where = rd._where(fd, "/asked")
        assert where == (str(tmp_path) if os.path.islink(f"/proc/self/fd/{fd}") else "/asked")
    finally:
        os.close(fd)


def test_the_mount_folder_must_be_roots_own_and_a_failed_mount_leaves_nothing(box, monkeypatch):
    target = box.storage / "media" / "r"
    never = lambda cmd, timeout=0, **_kw: pytest.fail("restic must not run")  # noqa: E731
    os.makedirs(rd.RESTORE_BINDS)
    me = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: me + 1)
    with pytest.raises(ValueError, match="root's own"):
        _restore(box, str(target), never)
    monkeypatch.setattr(os, "geteuid", lambda: me)

    def cannot(fd, place):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(fd_mounts, "bind_fd", cannot)
    with pytest.raises(ValueError, match="could not be prepared"):
        _restore(box, str(target), never)
    assert os.listdir(rd.RESTORE_BINDS) == []


def test_a_mount_left_by_a_restore_that_was_cut_off_is_taken_away_first(box):
    stale = os.path.join(rd.RESTORE_BINDS, "usb")
    os.makedirs(stale)
    box.mounts.held[stale] = os.open(box.outside, os.O_RDONLY)
    assert _restore(box, str(box.storage / "media" / "r"), lambda cmd, timeout=0, **_kw: (0, "")) == {"done": True}
    assert box.mounts.held == {} and not os.path.lexists(stale)


# --- the bits: never kept --------------------------------------------------------------------------
def _crafted(top):
    """What a crafted backup restores: special bits everywhere, ordinary modes beside them."""
    family = top / "tank" / "family"
    family.mkdir(parents=True)
    for d in (top / "tank", family):
        _ours(d)
    os.chmod(top / "tank", 0o2755)
    (family / "shared").mkdir()
    _ours(family / "shared")
    os.chmod(family / "shared", 0o3775)  # set-group-ID and sticky folder
    (family / "private").mkdir()
    os.chmod(family / "private", 0o750)
    for name, mode in (("rootshell", 0o4755), ("groupshell", 0o2711), ("plain.txt", 0o640)):
        (family / name).write_text("x")
        _ours(family / name)
        os.chmod(family / name, mode)
    (family / "shared" / "deep").write_text("x")
    os.chmod(family / "shared" / "deep", 0o4700)
    sticky = family / "sticky.txt"
    sticky.write_text("x")
    try:  # some systems refuse a sticky file to anyone but root
        os.chmod(sticky, 0o1644)
    except OSError:
        sticky.unlink()
    return family


def test_a_crafted_backup_gives_back_no_set_user_or_group_id_bits(box):
    target = box.storage / "media" / "restored"
    target.mkdir()
    (target / "kept").mkdir()  # was there before: not the restore's
    _ours(target / "kept")
    os.chmod(target / "kept", 0o2775)
    planted = box.outside / "program"
    planted.write_text("x")
    os.chmod(planted, 0o4755)

    def restic(cmd, timeout=0, **_kw):
        family = _crafted(target)
        os.symlink(planted, family / "link")  # never followed
        return 0, ""

    assert _restore(box, str(target), restic) == {"done": True}
    family = target / "tank" / "family"
    assert _mode(target / "tank") == 0o755
    assert _mode(family / "shared") == 0o1775  # a folder keeps its sticky bit
    assert _mode(family / "private") == 0o750
    assert _mode(family / "rootshell") == 0o755 and _mode(family / "groupshell") == 0o711
    assert _mode(family / "plain.txt") == 0o640 and _mode(family / "shared" / "deep") == 0o700
    if (family / "sticky.txt").exists():
        assert _mode(family / "sticky.txt") == 0o644
    assert _mode(planted) == 0o4755 and _mode(target / "kept") == 0o2775
    assert os.lstat(family / "rootshell").st_uid == os.getuid()  # owners stay as restored


def test_bits_are_cleared_even_when_restic_ends_badly(box, caplog):
    target = box.storage / "media" / "half"
    target.mkdir()

    def restic(cmd, timeout=0, **_kw):
        _crafted(target)
        return 3, ""

    _restore(box, str(target), restic)
    assert _mode(target / "tank" / "family" / "rootshell") == 0o755
    assert "bits cleared on" in caplog.text


def test_a_restore_whose_files_cannot_all_be_looked_at_is_not_done(box, monkeypatch):
    def broken(top, inside):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(restore_bits, "clear_restored", broken)
    with pytest.raises(RuntimeError, match="could not all be checked"):
        _restore(box, str(box.storage / "media" / "r"), lambda cmd, timeout=0, **_kw: (0, ""))
    assert box.mounts.held == {}  # the mount goes all the same


def test_kibotos_own_restic_leaves_no_bits_either(tmp_path, monkeypatch):
    repo = {"id": "usb", "location": "/x", "paths": ["/y"]}
    target = tmp_path / "t"
    args = ["restore", "--json", "abc123", "--target", str(target), "--include", "/tank/family"]

    def here(*a, **k):
        raise rd.NotHere("no root service here")

    monkeypatch.setattr(rd, "run", here)
    monkeypatch.setattr(ob, "_run", lambda repo, args, **kw: _crafted(target) and (0, ""))
    ob._restore_all(repo, args, str(target), None)
    assert _mode(target / "tank" / "family" / "rootshell") == 0o755 and _mode(target / "tank") == 0o755

    def fails(repo, args, **kw):
        _crafted(tmp_path / "t2")
        raise ob.ResticError("restic was stopped")

    monkeypatch.setattr(ob, "_run", fails)
    with pytest.raises(ob.ResticError, match="stopped"):
        ob._restore_all(repo, args, str(tmp_path / "t2"), None)
    assert _mode(tmp_path / "t2" / "tank" / "family" / "groupshell") == 0o711


def test_a_folder_put_straight_into_place_is_cleared_with_its_top(tmp_path, monkeypatch):
    monkeypatch.setattr(ob, "get_repo", lambda repo_id: {"id": repo_id, "location": "/x", "paths": []})
    dest = tmp_path / "app-copy"
    dest.mkdir()
    _ours(dest)

    def restic(repo, args, **kw):
        assert args[2] == "abc123:/mnt/storage/appdata/app"
        os.chmod(dest, 0o2755)  # the folder's own metadata from the backup
        _crafted(dest)
        return 0, ""

    monkeypatch.setattr(ob, "_run", restic)
    ob.restore_contents("usb", "abc123", "/mnt/storage/appdata/app", str(dest))
    assert _mode(dest) == 0o755 and _mode(dest / "tank" / "family" / "rootshell") == 0o755

    def unreadable(target, inside):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(restore_bits, "clear_restored_at", unreadable)
    with pytest.raises(ob.ResticError, match="could not all be checked"):
        ob.restore_contents("usb", "abc123", "/mnt/storage/appdata/app", str(dest))


# --- restore_bits on its own -----------------------------------------------------------------------
def _clear(top, inside):
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return restore_bits.clear_restored(fd, inside)
    finally:
        os.close(fd)


def test_plain_mode_drops_only_the_special_bits():
    assert restore_bits.plain_mode(stat.S_IFREG | 0o4755) == 0o755
    assert restore_bits.plain_mode(stat.S_IFREG | 0o1644) == 0o644
    assert restore_bits.plain_mode(stat.S_IFDIR | 0o3775) == 0o1775
    assert restore_bits.plain_mode(stat.S_IFDIR | 0o1777) is None
    assert restore_bits.plain_mode(stat.S_IFREG | 0o644) is None
    assert restore_bits.plain_mode(stat.S_IFLNK | 0o4777) is None


def test_a_pattern_or_a_way_up_looks_at_all_below_its_plain_part(tmp_path):
    _crafted(tmp_path)
    assert _clear(tmp_path, "/tank/fam*/rootshell") >= 3
    assert _mode(tmp_path / "tank" / "family" / "rootshell") == 0o755
    _crafted(tmp_path / "b")
    assert _clear(tmp_path / "b", "/tank/../tank") >= 1  # nothing followed up: all of b looked at
    assert _mode(tmp_path / "b" / "tank" / "family" / "groupshell") == 0o711


def test_one_restored_file_a_missing_path_and_a_file_on_the_way(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "one").write_text("x")
    os.chmod(tmp_path / "a" / "one", 0o4755)
    (tmp_path / "a" / "other").write_text("x")
    os.chmod(tmp_path / "a" / "other", 0o4755)
    assert _clear(tmp_path, "/a/one") == 1
    assert _mode(tmp_path / "a" / "one") == 0o755 and _mode(tmp_path / "a" / "other") == 0o4755
    assert _clear(tmp_path, "/nothing/here") == 0
    assert _clear(tmp_path, "/a/other/below") == 0  # a file where a folder would be: nothing restored
    assert restore_bits.clear_restored_at(str(tmp_path / "gone"), "/a") == 0
    assert restore_bits.clear_restored_at(str(tmp_path), "/a/other") == 1


def test_a_pipe_is_cleared_without_waiting_and_a_vanished_entry_is_skipped(tmp_path, monkeypatch):
    os.mkfifo(tmp_path / "pipe", 0o644)
    os.chmod(tmp_path / "pipe", 0o4644)
    assert _clear(tmp_path, None) == 1 and _mode(tmp_path / "pipe") == 0o644
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert restore_bits._entry(fd, "gone") == 0
        assert restore_bits._open_folder(fd, "gone") is None
        os.symlink("/nowhere", tmp_path / "dangling")
        assert restore_bits._entry(fd, "dangling") == 0  # a link: nothing to run, never followed
    finally:
        os.close(fd)


def test_errors_other_than_a_missing_or_link_entry_are_told(tmp_path, monkeypatch):
    (tmp_path / "f").write_text("x")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    real_open = os.open

    def refuses(path, flags, *a, **kw):
        if path in ("f", "d"):
            raise OSError(5, "Input/output error")
        return real_open(path, flags, *a, **kw)

    monkeypatch.setattr(os, "open", refuses)
    try:
        with pytest.raises(OSError):
            restore_bits._entry(fd, "f")
        with pytest.raises(OSError):
            restore_bits._open_folder(fd, "d")
    finally:
        monkeypatch.undo()
        os.close(fd)


def test_a_folder_that_may_not_be_read_has_only_its_own_bits_cleared(tmp_path, monkeypatch):
    (tmp_path / "locked").mkdir()
    _ours(tmp_path / "locked")
    os.chmod(tmp_path / "locked", 0o2755)
    real = restore_bits._open_folder

    def not_readable(dir_fd, name):
        if name == "locked":
            raise PermissionError(13, "Permission denied")
        return real(dir_fd, name)

    monkeypatch.setattr(restore_bits, "_open_folder", not_readable)
    assert _clear(tmp_path, None) == 1 and _mode(tmp_path / "locked") == 0o755


def test_an_entry_gone_while_the_folder_is_read_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "a").write_text("x")
    (tmp_path / "b").write_text("x")
    os.chmod(tmp_path / "b", 0o4755)

    class Entry:
        def __init__(self, name):
            self.name = name

        def is_dir(self, follow_symlinks=True):
            return False

        def stat(self, follow_symlinks=True):
            if self.name == "a":
                raise FileNotFoundError(self.name)
            return os.lstat(tmp_path / self.name)

    class Listing:
        def __enter__(self):
            return [Entry("a"), Entry("b")]

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(os, "scandir", lambda fd: Listing())
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert restore_bits._listing(fd) == [("b", False, os.lstat(tmp_path / "b").st_mode)]
    finally:
        os.close(fd)


def test_the_door_operation_keeps_its_arguments():
    from backend.services import host_door

    assert host_door.OPERATIONS["offsite.restore"].args == {
        "repo_id": (str,),
        "snapshot_id": (str,),
        "path": (str,),
        "target": (str,),
    }


# --- locked encrypted mountpoint guards & SUID/SGID stripping across restore paths ------------------


def test_target_fits_refuses_locked_zfs_and_gocryptfs_targets(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_registry, system_disk
    from backend.services import encrypted_share_state as est
    from backend.services import folder_zfs_state

    pool = tmp_path / "tank"
    target = pool / "vault" / "restored"
    target.parent.mkdir(parents=True)
    monkeypatch.setattr(pool_registry, "away_pool_of", lambda p: "")
    monkeypatch.setattr(system_disk, "on_it", lambda p: False)
    monkeypatch.setattr(est, "locked_place", lambda p: "")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)
    ob._target_fits(str(target))  # unlocked: passes

    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: os.path.normpath(p) == str(target))
    with pytest.raises(ValueError, match="locked"):
        ob._target_fits(str(target))

    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)
    monkeypatch.setattr(est, "locked_place", lambda p: str(pool / "vault"))
    with pytest.raises(ValueError, match="locked"):
        ob._target_fits(str(target))


def test_fed_restore_back_clears_suid_sgid_even_on_error_and_refuses_locked(tmp_path, monkeypatch):
    from backend.services import encrypted_share_state as est
    from backend.services import fed_restore, folder_zfs_state, shared_folders

    share = tmp_path / "tank" / "family"
    share.mkdir(parents=True)
    monkeypatch.setattr(ob, "_in_storage", lambda p: True)
    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: True)
    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": rid, "location": "/tmp/r", "paths": [str(share)]})
    monkeypatch.setattr(est, "locked_place", lambda p: "")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)

    # Locked gocryptfs share is refused before restic runs
    monkeypatch.setattr(est, "locked_place", lambda p: str(share))
    with pytest.raises(ValueError, match="locked"):
        fed_restore._back("fed-1", "abcd1234", str(share), "job-1")
    monkeypatch.setattr(est, "locked_place", lambda p: "")

    # Locked ZFS share is refused before restic runs (even when mountpoint dir does not exist)
    missing_zfs = tmp_path / "tank" / "zfs_vault"
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: os.path.normpath(p) in {str(share), str(missing_zfs)})
    with pytest.raises(ValueError, match="locked"):
        fed_restore._back("fed-1", "abcd1234", str(share), "job-1")
    with pytest.raises(ValueError, match="locked"):
        fed_restore._back("fed-1", "abcd1234", str(missing_zfs), "job-1")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)

    # Successful restore clears SUID/SGID/file-sticky bits
    def fake_ok(repo, args, **kw):
        f1 = share / "rootshell"
        f2 = share / "sticky.txt"
        f1.write_text("bin")
        f2.write_text("txt")
        _ours(f1)
        _ours(f2)
        os.chmod(f1, 0o4755)
        os.chmod(f2, 0o1644)

    monkeypatch.setattr(ob, "_run", fake_ok)
    assert fed_restore._back("fed-1", "abcd1234", str(share), "job-1") is True
    assert _mode(share / "rootshell") == 0o755
    assert _mode(share / "sticky.txt") == 0o644

    # Partial restore that raises ResticError still clears bits in finally
    def fake_fail(repo, args, **kw):
        f3 = share / "partial_sgid"
        f3.write_text("bin")
        _ours(f3)
        os.chmod(f3, 0o2711)
        raise ob.ResticError("interrupted")

    monkeypatch.setattr(ob, "_run", fake_fail)
    with pytest.raises(ob.ResticError, match="interrupted"):
        fed_restore._back("fed-1", "abcd1234", str(share), "job-1")
    assert _mode(share / "partial_sgid") == 0o711


def test_box_restore_clears_suid_sgid_and_refuses_locked_direct_and_swap(tmp_path, monkeypatch):
    from backend.services import (
        box_restore,
        box_restore_apps,
        box_restore_flag,
        box_restore_swap,
        folder_zfs_state,
    )
    from backend.services import encrypted_share_state as est

    storage = tmp_path / "storage"
    family = storage / "family"
    apps = storage / "apps"
    family.mkdir(parents=True)
    apps.mkdir(parents=True)
    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "flag.json"))
    monkeypatch.setattr(ob, "_in_storage", lambda p: p.startswith(str(storage) + os.sep))
    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": rid, "name": "USB", "location": "/tmp/r", "paths": []})
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "full_id": "a" * 64, "paths": [str(family)]}])
    monkeypatch.setattr(box_restore_apps, "pools_away", lambda paths: "")
    monkeypatch.setattr(box_restore_apps, "holds_apps", lambda: False)
    monkeypatch.setattr(box_restore_apps, "restore_token", lambda: "tok-1")
    monkeypatch.setattr(box_restore_apps, "files_done", lambda tok: None)
    monkeypatch.setattr(ob, "_start", lambda rid, fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(est, "locked_place", lambda p: "")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)

    # _files_plan refuses locked gocryptfs and locked ZFS targets
    monkeypatch.setattr(est, "locked_place", lambda p: str(family))
    with pytest.raises(ValueError, match="locked"):
        box_restore._files_plan("usb", "latest")
    monkeypatch.setattr(est, "locked_place", lambda p: "")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: os.path.normpath(p) == str(family))
    with pytest.raises(ValueError, match="locked"):
        box_restore._files_plan("usb", "latest")
    monkeypatch.setattr(folder_zfs_state, "locked", lambda p: False)

    # Direct restore clears SUID/SGID on success and on failure
    monkeypatch.setattr(box_restore_apps, "overwrite_modes", lambda paths, ov: dict.fromkeys(paths, "never"))

    def fake_direct_ok(repo, args, **kw):
        target = args[args.index("--target") + 1]
        p = os.path.join(target, "suid_direct")
        with open(p, "w") as f:
            f.write("x")
        _ours(p)
        os.chmod(p, 0o4755)

    monkeypatch.setattr(ob, "_run", fake_direct_ok)
    box_restore.start_files_restore("usb", "latest")
    assert _mode(family / "suid_direct") == 0o755

    def fake_direct_fail(repo, args, **kw):
        target = args[args.index("--target") + 1]
        p = os.path.join(target, "sgid_fail")
        with open(p, "w") as f:
            f.write("x")
        _ours(p)
        os.chmod(p, 0o2755)
        raise ob.ResticError("cut off")

    monkeypatch.setattr(ob, "_run", fake_direct_fail)
    with pytest.raises(ob.ResticError, match="cut off"):
        box_restore.start_files_restore("usb", "latest")
    assert _mode(family / "sgid_fail") == 0o755

    # Swap stage restore (--overwrite always) clears SUID/SGID on staged entries BEFORE swap
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "full_id": "a" * 64, "paths": [str(apps)]}])
    monkeypatch.setattr(box_restore_apps, "overwrite_modes", lambda paths, ov: dict.fromkeys(paths, "always"))
    monkeypatch.setattr(box_restore_swap, "kiboto_entries", lambda p: ())
    monkeypatch.setattr(box_restore_swap, "stop_apps_in", lambda p: [])
    monkeypatch.setattr(box_restore_swap, "stop_apps_above", lambda p: [])
    monkeypatch.setattr(box_restore_swap, "start_again", lambda names: [])
    monkeypatch.setattr(box_restore_swap, "_note_replaced", lambda p: None)

    seen_stage_modes = []
    real_swap = box_restore_swap.replace_folder

    def fake_swap_run(repo, args, **kw):
        stage = args[args.index("--target") + 1]
        os.makedirs(os.path.join(stage, "demo"), exist_ok=True)
        p = os.path.join(stage, "demo", "suid_app")
        with open(p, "w") as f:
            f.write("x")
        _ours(p)
        os.chmod(p, 0o4755)

    def check_after_stage(path, restore_into, origin="box_restore"):
        def wrapped(stage):
            restore_into(stage)
            seen_stage_modes.append(_mode(os.path.join(stage, "demo", "suid_app")))

        return real_swap(path, wrapped, origin=origin)

    monkeypatch.setattr(ob, "_run", fake_swap_run)
    monkeypatch.setattr(box_restore_swap, "replace_folder", check_after_stage)
    box_restore.start_files_restore("usb", "latest")
    assert seen_stage_modes == [0o755]
    assert _mode(apps / "demo" / "suid_app") == 0o755
