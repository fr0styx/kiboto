"""The host door's iSCSI disks, settings-copy look, tier mover and snapshot work (ADR 0006): paths
come from pools the kernel has mounted, never from the web process's records, and what root
reads, writes or hands to another root program is what it opened without following a link.
Root actions (mounts, the unit) are faked."""

import errno
import json
import os
from types import SimpleNamespace

import pytest

from backend import door_places, fd_mounts
from backend.services import iscsi_target, pool_copy, share_quiet, snapshot_held, tier_mover, tiering
from backend.services import snapshot_service as snaps


# --- iSCSI: tgtd opens only the files the door holds ------------------------------------------------
@pytest.fixture
def disks(tmp_path, monkeypatch):
    from backend import config

    root = tmp_path.resolve()
    pool = root / "storage" / "tank"
    (pool / "disks").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(root / "storage"))
    monkeypatch.setattr(iscsi_target, "DATA_DIR", str(root / "data"))
    monkeypatch.setattr(iscsi_target, "ROOT_SETUP", str(root / "etc" / "setup.sh"))
    monkeypatch.setattr(iscsi_target, "BOUND", str(root / "bound"))
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(pool)])
    did = []
    monkeypatch.setattr(fd_mounts, "bind_fd", lambda fd, target: did.append(("bind", os.fstat(fd).st_ino, target)))
    monkeypatch.setattr(fd_mounts, "detach", lambda target: did.append(("detach", target)))
    state = {"active": False}

    def unit(*cmd):
        did.append(cmd)
        if cmd[:2] == ("systemctl", "is-active"):
            return (0, "active") if state["active"] else (3, "inactive")
        if cmd[0] == "systemd-run":
            state["active"] = True
        if cmd[:2] == ("systemctl", "stop"):
            state["active"] = False
        return 0, ""

    monkeypatch.setattr(iscsi_target, "_unit", unit)
    return SimpleNamespace(root=root, pool=pool, did=did)


def _disk(path, name="games"):
    return {
        "iqn": f"{iscsi_target.IQN_PREFIX}:nas:{name}",
        "file": str(path),
        "user": "pc",
        "secret": "a-good-secret",
        "allow": "",
    }


def test_tgtd_is_given_the_files_the_door_holds_mounted_where_only_root_writes(disks):
    f = disks.pool / "disks" / "games.iscsi.img"
    f.write_bytes(b"disk")
    assert iscsi_target.apply_here([_disk(f)]) == {"running": True, "why": ""}
    target = os.path.join(str(disks.root / "bound"), "1" + iscsi_target.FILE_SUFFIX)
    binds = [d for d in disks.did if d[0] == "bind"]
    assert binds == [("bind", f.stat().st_ino, target)]
    script = (disks.root / "etc" / "setup.sh").read_text()
    assert f"--backing-store {target}" in script and str(f) not in script  # never the path in a share
    order = [d[0] if d[0] in ("bind", "systemd-run") else d[:2] for d in disks.did]
    assert order.index(("systemctl", "stop")) < order.index("bind") < order.index("systemd-run")
    assert oct((disks.root / "bound").stat().st_mode & 0o777) == "0o700"


def test_the_same_disks_leave_tgtd_running_and_another_file_starts_it_anew(disks):
    f = disks.pool / "disks" / "games.iscsi.img"
    f.write_bytes(b"disk")
    iscsi_target.apply_here([_disk(f)])
    started = [d for d in disks.did if d[0] == "systemd-run"]
    first = started[-1][started[-1].index("--description") + 1]
    real_unit = iscsi_target._unit
    iscsi_target._unit = lambda *cmd: (0, first) if cmd[:2] == ("systemctl", "show") else real_unit(*cmd)
    try:
        iscsi_target.apply_here([_disk(f)])
        assert len([d for d in disks.did if d[0] == "systemd-run"]) == 1  # left as it runs
        f.rename(disks.pool / "disks" / "old.img")
        f.write_bytes(b"another file at the same path")
        iscsi_target.apply_here([_disk(f)])
    finally:
        iscsi_target._unit = real_unit
    assert len([d for d in disks.did if d[0] == "systemd-run"]) == 2


def test_no_disk_left_stops_tgtd_and_takes_the_mounts_away(disks):
    bound = disks.root / "bound"
    bound.mkdir()
    (bound / "1.iscsi.img").write_bytes(b"")
    assert iscsi_target.apply_here([]) == {"running": False, "why": ""}
    assert ("detach", str(bound / "1.iscsi.img")) in disks.did and os.listdir(bound) == []


@pytest.mark.parametrize("why", ["not_live", "missing", "second_name", "link_on_the_way", "folder"])
def test_a_disk_file_the_door_cannot_hold_is_refused_and_nothing_starts(disks, monkeypatch, why):
    f = disks.pool / "disks" / "games.iscsi.img"
    if why != "missing":
        f.write_bytes(b"disk")
    if why == "not_live":
        monkeypatch.setattr(door_places, "live_pools", lambda: [str(disks.root / "storage" / "other")])
    if why == "second_name":
        os.link(f, disks.pool / "disks" / "twin")
    if why == "folder":
        f.mkdir() if not f.exists() else (f.unlink(), f.mkdir())
    if why == "link_on_the_way":
        elsewhere = disks.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "games.iscsi.img").write_bytes(b"system disk")
        real_check = iscsi_target.disk_file

        def check_then_swap(path):
            checked = real_check(path)
            os.rename(disks.pool / "disks", disks.pool / "disks.old")
            os.symlink(elsewhere, disks.pool / "disks")
            return checked

        monkeypatch.setattr(iscsi_target, "disk_file", check_then_swap)
    with pytest.raises(ValueError):
        iscsi_target.apply_here([_disk(f)])
    assert not [d for d in disks.did if d[0] in ("bind", "systemd-run")]


def test_the_mounts_are_made_by_the_kernel_from_the_open_file(monkeypatch):
    calls = []

    class Libc:
        def mount(self, src, target, fstype, flags, data):
            calls.append(("mount", src, target, flags))
            return 0

        def umount2(self, target, flags):
            calls.append(("umount2", target, flags))
            return -1

    monkeypatch.setattr(fd_mounts, "_libc", lambda: Libc())
    monkeypatch.setattr(fd_mounts.ctypes, "get_errno", lambda: errno.EINVAL)
    fd_mounts.bind_fd(7, "/run/x")
    fd_mounts.detach("/run/x")  # nothing mounted there: fine
    assert calls == [
        ("mount", b"/proc/self/fd/7", b"/run/x", fd_mounts.MS_BIND),
        ("umount2", b"/run/x", fd_mounts.MNT_DETACH | fd_mounts.UMOUNT_NOFOLLOW),
    ]
    monkeypatch.setattr(fd_mounts.ctypes, "get_errno", lambda: errno.EPERM)
    with pytest.raises(OSError):
        fd_mounts.detach("/run/x")


# --- pools.look: a copy is read from the file that was opened -----------------------------------
def _a_copy(folder, install="feedfacefeedface"):
    folder.mkdir(parents=True)
    (folder / "about.json").write_text(json.dumps({"install": install, "name": "attic"}))
    (folder / "settings.kbak").write_bytes(b"the archive")
    (folder / "data-key.recovery").write_text('{"v": 1}')


def test_a_part_swapped_for_a_link_after_it_was_opened_is_still_the_file_read(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(pool_copy, "FOUND", str(root / "found"))
    _a_copy(root / "tank" / ".kiboto")
    (root / "secret").write_text("root only")
    real_plain = pool_copy._plain

    def open_then_swap(fd, name, limit):
        got = real_plain(fd, name, limit)
        if name == "data-key.recovery":
            os.unlink(name, dir_fd=fd)
            os.symlink(root / "secret", name, dir_fd=fd)
        return got

    monkeypatch.setattr(pool_copy, "_plain", open_then_swap)
    keys = pool_copy._take(str(root / "tank"), "tank", "mine")
    assert keys == ["feedfacefeedface-tank"]
    assert (root / "found" / keys[0] / "data-key.recovery").read_text() == '{"v": 1}'


def test_links_and_oversized_parts_are_no_copies(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(pool_copy, "FOUND", str(root / "found"))
    _a_copy(root / "elsewhere" / ".kiboto")
    os.symlink(root / "elsewhere", root / "linked")
    assert pool_copy._take(str(root / "linked"), "x", "mine") == []  # a link on the way to the pool
    _a_copy(root / "tank" / ".kiboto")
    monkeypatch.setattr(pool_copy, "MAX_ARCHIVE", 3)
    assert pool_copy._take(str(root / "tank"), "tank", "mine") == []
    assert pool_copy._take(str(root / "nowhere"), "x", "mine") == []


def test_the_doors_look_takes_only_pools_the_kernel_has_mounted(tmp_path, monkeypatch):
    from backend import runtime

    root = tmp_path.resolve()
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(pool_copy, "FOUND", str(root / "found"))
    rows = [{"name": "tank", "mountpoint": str(root / "tank")}, {"name": "fake", "mountpoint": str(root / "etc")}]
    monkeypatch.setattr(pool_copy, "pools", lambda: rows)
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(root / "tank")])
    monkeypatch.setattr("backend.hardware.pal.pool_probe.candidates", lambda run: [])
    _a_copy(root / "tank" / ".kiboto", install="aaaa")
    _a_copy(root / "etc" / ".kiboto", install="bbbb")
    got = pool_copy.look(run=lambda cmd: (0, "", ""), live_only=True)
    assert [g["install"] for g in got] == ["aaaa"]
    assert sorted(g["install"] for g in pool_copy.look(run=lambda cmd: (0, "", ""))) == ["aaaa", "bbbb"]


# --- tier.move: both sides on mounted pools, reached through no link -----------------------------
def test_the_door_moves_only_between_sides_on_pools_mounted_now(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / "fast").mkdir()
    (root / "slow").mkdir()
    os.symlink(root / "slow", root / "linked")
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(root)])
    tiering._on_live_pools(str(root / "fast"), str(root / "slow"))
    for sides in ((str(root / "fast"), str(root / "linked")), (str(root / "fast"), "/etc")):
        with pytest.raises(ValueError):
            tiering._on_live_pools(*sides)
    monkeypatch.setattr(tiering.tier_merge, "door_merges", lambda: [{"fast": "/f", "slow": "/s"}])
    with pytest.raises(ValueError, match="mounted now"):
        tiering.move_here("/f", "/s", 64, ["a"])


def test_a_slow_side_swapped_for_a_link_is_never_followed(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    fast, elsewhere = root / "fast", root / "elsewhere"
    fast.mkdir()
    elsewhere.mkdir()
    (fast / "a.txt").write_text("a")
    os.symlink(elsewhere, root / "slow")
    owners = []
    monkeypatch.setattr(tier_mover.os, "fchown", lambda fd, u, g: owners.append(fd))
    done = tier_mover.run({"fast": str(fast), "slow": str(root / "slow"), "files": ["a.txt"]})
    assert done["counts"] == {"error": 1} and os.listdir(elsewhere) == [] and owners == []
    assert (fast / "a.txt").exists()


def test_the_slow_side_made_for_a_run_belongs_to_who_the_folder_does(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / "fast").mkdir()
    (root / "slow").mkdir(mode=0o700)
    real_fstat, seen, owners = os.fstat, [], []

    def fstat(fd):  # each side a different owner
        st = list(real_fstat(fd))
        seen.append(fd)
        st[4] += len(seen)
        return os.stat_result(st)

    with monkeypatch.context() as m:
        m.setattr(tier_mover.os, "fstat", fstat)
        m.setattr(tier_mover.os, "fchown", lambda fd, u, g: owners.append(u))
        tier_mover._like_fast(str(root / "fast"), str(root / "slow"))
    assert owners == [os.getuid() + 1]  # the fast side's owner, set on the open slow folder
    assert oct((root / "slow").stat().st_mode & 0o777) == oct((root / "fast").stat().st_mode & 0o777)
    with monkeypatch.context() as m:
        m.setattr(tier_mover.os, "fchown", lambda fd, u, g: owners.append(u))
        tier_mover._like_fast(str(root / "gone"), str(root / "slow"))  # a side missing: nothing changes
    assert len(owners) == 1


# --- snapshots: roots on mounted pools, read and written through held folders ----------------------
SNAP = "photos@auto-20261027-1000"


class Pal:
    def __init__(self, pool):
        self.pool, self.live, self.snapdir = pool, pool / "photos", pool / "@snapshots"
        self.live.mkdir(parents=True)
        self.snapdir.mkdir()
        self.share_at = str(self.live)

    def get_pool_path(self, pool_id):
        return str(self.pool)

    def list_shares(self):
        return [SimpleNamespace(name="photos", mountpoint=self.share_at)]

    def list_snapshots(self, pool_id):
        return [{"name": p.name, "path": str(p)} for p in self.snapdir.iterdir()]

    def create_snapshot(self, pool_id, share, name, **kw):
        import shutil

        shutil.copytree(self.live, self.snapdir / name)
        return {"status": "created"}


@pytest.fixture
def door_pal(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    pal = Pal(root / "storage" / "tank")
    (pal.live / "album").mkdir()
    (pal.live / "album" / "a.jpg").write_text("old a")
    pal.create_snapshot("tank", "photos", SNAP)
    (pal.live / "album" / "a.jpg").write_text("new a")
    monkeypatch.setattr(snaps, "_pal", lambda: pal)
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(pal.pool)])
    monkeypatch.setattr(door_places, "recorded", lambda kind: "")
    monkeypatch.setattr(snapshot_held, "_web_uid", lambda: -1)
    monkeypatch.setattr("backend.services.encrypted_folders.listing", lambda: [])
    monkeypatch.setattr(share_quiet, "apps_on", lambda root: [])
    monkeypatch.setattr("backend.hardware.pal.generic_linux.is_mount_point", lambda p, *a: False)
    monkeypatch.setattr("backend.config.ALLOWED_BROWSE_ROOTS", [str(pal.pool)])  # a replace has its bin
    pal.root = root
    return pal


def test_the_door_restores_through_held_folders(door_pal):
    with snapshot_held.in_door():
        got = snaps.restore_here(SNAP, "album/a.jpg", pool_id="tank")
        assert got["restored"].startswith("album/a (restored ")
        assert snaps.restore_here(SNAP, "album/a.jpg", overwrite=True, pool_id="tank")["overwrote"] is True
        listed = snaps.listing_here(SNAP, "album", pool_id="tank")
    assert (door_pal.live / "album" / "a.jpg").read_text() == "old a"
    assert [e["name"] for e in listed["entries"]] == ["a.jpg"]
    assert not [n for n in os.listdir(door_pal.live / "album") if n.startswith(".kiboto-restore-")]


def test_a_missing_folder_comes_back_on_the_way(door_pal):
    import shutil

    shutil.rmtree(door_pal.live / "album")
    with snapshot_held.in_door():
        snaps.restore_here(SNAP, "album/a.jpg", pool_id="tank")
    assert (door_pal.live / "album" / "a.jpg").read_text() == "old a"


def test_a_share_a_record_puts_outside_the_mounted_pools_is_refused(door_pal):
    outside = door_pal.root / "etc"
    (outside / "album").mkdir(parents=True)
    door_pal.share_at = str(outside)
    with snapshot_held.in_door(), pytest.raises(ValueError, match="mounted now"):
        snaps.restore_here(SNAP, "album/a.jpg", pool_id="tank")
    assert os.listdir(outside / "album") == []
    with snapshot_held.in_door(), pytest.raises(ValueError, match="mounted now"):
        snaps.rollback(SNAP, pal=door_pal, pool_id="tank")
    snaps.restore_here(SNAP, "album/a.jpg", pool_id="tank", pal=door_pal)  # outside the door: as before
    assert len(os.listdir(outside / "album")) == 1


def test_a_fake_snapshot_is_never_read(door_pal, monkeypatch):
    secret = door_pal.pool / "homes" / "someone"
    (secret / "album").mkdir(parents=True)
    (secret / "album" / "a.jpg").write_text("private")
    os.symlink(secret, door_pal.snapdir / "photos@fake")  # a link the web user put among the snapshots
    with snapshot_held.in_door(), pytest.raises(ValueError, match="snapshots"):
        snaps.listing_here("photos@fake", "album", pool_id="tank")
    monkeypatch.setattr(snapshot_held, "_web_uid", lambda: os.getuid())  # one it made itself
    with snapshot_held.in_door(), pytest.raises(ValueError, match="took"):
        snaps.listing_here(SNAP, "album", pool_id="tank")


def test_a_folder_in_the_share_swapped_for_a_link_is_never_written_through(door_pal, monkeypatch):
    elsewhere = door_pal.root / "elsewhere"
    elsewhere.mkdir()
    real_pin = snapshot_held.pin

    def pin_then_swap(path, snapshot=False):
        fd = real_pin(path, snapshot)
        if not snapshot:
            os.rename(door_pal.live / "album", door_pal.live / "album.old")
            os.symlink(elsewhere, door_pal.live / "album")
        return fd

    monkeypatch.setattr(snapshot_held, "pin", pin_then_swap)
    with snapshot_held.in_door(), pytest.raises(OSError):
        snaps.restore_here(SNAP, "album/a.jpg", pool_id="tank")
    assert os.listdir(elsewhere) == []


def test_the_door_rolls_back_by_held_renames(door_pal):
    (door_pal.live / "added.jpg").write_text("added later")
    (door_pal.live / ".RecycleBin").mkdir()
    with snapshot_held.in_door():
        res = snaps.rollback(SNAP, pal=door_pal, pool_id="tank")
    assert (door_pal.live / "album" / "a.jpg").read_text() == "old a" and not (door_pal.live / "added.jpg").exists()
    assert (door_pal.live / ".RecycleBin").is_dir()
    assert os.path.dirname(res["kept"]) == str(door_pal.pool) and ".before-rollback-" in res["kept"]
    with open(os.path.join(res["kept"], "added.jpg")) as f:
        assert f.read() == "added later"
    assert not [n for n in os.listdir(door_pal.pool) if ".rollback-" in n]


def test_a_share_mounted_on_its_own_is_rolled_back_inside_through_its_held_folder(door_pal, monkeypatch):
    monkeypatch.setattr("backend.hardware.pal.generic_linux.is_mount_point", lambda p, *a: True)
    (door_pal.live / "added.jpg").write_text("added later")
    inode = os.stat(door_pal.live).st_ino
    with snapshot_held.in_door():
        res = snaps.rollback(SNAP, pal=door_pal, pool_id="tank")
    assert os.stat(door_pal.live).st_ino == inode and (door_pal.live / "album" / "a.jpg").read_text() == "old a"
    assert os.path.dirname(res["kept"]) == str(door_pal.live)
    with open(os.path.join(res["kept"], "added.jpg")) as f:
        assert f.read() == "added later"
    assert not [n for n in os.listdir(door_pal.live) if ".rollback-" in n]


def test_a_rename_that_fails_in_the_door_puts_everything_back(door_pal, monkeypatch):
    (door_pal.live / ".RecycleBin").mkdir()
    (door_pal.live / ".RecycleBin" / "x").write_text("keep me")
    real = os.rename

    def rename(src, dst, *a, **kw):
        if str(src).startswith(".photos.rollback-"):
            raise OSError(16, "Device or resource busy")
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(snaps.os, "rename", rename)
    with snapshot_held.in_door(), pytest.raises(OSError, match="busy"):
        snaps.rollback(SNAP, pal=door_pal, pool_id="tank")
    assert (door_pal.live / "album" / "a.jpg").read_text() == "new a"
    assert (door_pal.live / ".RecycleBin" / "x").read_text() == "keep me"
    assert not [n for n in os.listdir(door_pal.pool) if ".rollback-" in n or ".before-rollback-" in n]


def test_the_door_converts_only_shares_on_mounted_pools(door_pal):
    door_pal.share_at = str(door_pal.root / "etc")
    os.makedirs(door_pal.share_at)
    with snapshot_held.in_door(), pytest.raises(ValueError, match="mounted now"):
        snaps.convert_here("photos")


def test_the_doors_snapshot_operations_run_held(monkeypatch):
    from backend.services import host_door

    seen = []
    monkeypatch.setattr(snaps, "listing_here", lambda **kw: seen.append(snapshot_held.active()) or {})
    host_door.OPERATIONS["snapshots.list"].run(name=SNAP, rel="", pool_id="")
    assert seen == [True] and snapshot_held.active() is False
