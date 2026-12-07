"""STORAGE-12 (b): drive keys move once to @kiboto-keys, which every copy of the system mounts.

The keys are copied, each is tried on its pool from the new place, and only then do the fstab lines
(the system's and every copy's) and the mount follow; at the next start the old copy in @rootfs goes."""

import os

import pytest

from backend.hardware.pal import pool_encryption, pool_luks, pool_registry
from backend.services import boot_environments, pools_at_boot, shared_keys

UUID = "1111-2222"
RIGHT = {"a": "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA", "b": "BBBB-BBBB-BBBB-BBBB-BBBB-BBBB"}
ROWS = {"a": {"name": "a", "fs_type": "zfs"}, "b": {"name": "b", "fs_type": "btrfs", "luks": True}}
BTRFS = {"root_fs": "btrfs", "root_subvol": "@rootfs", "root_source": "/dev/sda2", "started_from_copy": False}


class Machine:
    """Stands for root's programs: a sealed key is its plain text here; keys open what RIGHT says."""

    def __init__(self, right=None, fail=()):
        self.right = dict(right or RIGHT)
        self.fail = set(fail)
        self.calls = []

    def __call__(self, cmd, feed=None, **_kw):
        self.calls.append(cmd)
        if cmd[0] in self.fail:
            return 1, "", f"{cmd[0]} failed"
        if cmd[:3] == ["btrfs", "subvolume", "create"]:
            os.makedirs(cmd[3])
            return 0, "", ""
        if cmd[:2] == ["systemd-creds", "decrypt"]:
            try:
                with open(cmd[3], encoding="utf-8") as f:
                    return 0, f.read(), ""
            except OSError:
                return 1, "", "no such file"
        if cmd[0] == "blkid":
            return 0, UUID, ""
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\nunavailable", ""
        if cmd[:3] == ["zfs", "load-key", "-n"]:
            return (
                (0, "", "") if (feed or "").strip() == self.right.get(cmd[3]) else (255, "", "Incorrect key provided")
            )
        return 0, "", ""

    def mounts(self):
        return [c for c in self.calls if c[0] == "mount"]


@pytest.fixture
def disk(tmp_path, monkeypatch):
    """The system disk's top level (@rootfs and one copy) and the running system's keys folder."""
    top = tmp_path / "top"
    for sub in ("@rootfs", "@kiboto-pre-update-20261201"):
        (top / sub / "etc").mkdir(parents=True)
        (top / sub / "etc" / "fstab").write_text("UUID=1111-2222 / btrfs defaults,subvol=" + sub + " 0 0\n")
    live = tmp_path / "live-keys"  # /etc/kiboto/keys/pools of the running system (in @rootfs)
    live.mkdir()
    for pool, key in RIGHT.items():
        (live / f"{pool}.cred").write_text(key)
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(live))
    monkeypatch.setattr(boot_environments, "_read_proc_mounts", lambda: "/dev/sda2 / btrfs rw,subvol=/@rootfs 0 0\n")
    monkeypatch.setattr(pool_registry, "find", lambda name: ROWS.get(name))
    monkeypatch.setattr(pool_luks, "check_key", lambda row, key, do: key == RIGHT[row["name"]])
    return top, live


def _shared_now(monkeypatch, live):
    monkeypatch.setattr(
        boot_environments,
        "_read_proc_mounts",
        lambda: f"/dev/sda2 / btrfs rw,subvol=/@rootfs 0 0\n/dev/sda2 {live} btrfs rw,subvol=/@kiboto-keys 0 0\n",
    )


# --- the fstab line -----------------------------------------------------------------------------
def test_the_fstab_gets_one_line_for_the_keys(monkeypatch):
    monkeypatch.setattr(pool_encryption, "KEY_DIR", "/etc/kiboto/keys/pools")
    once = shared_keys.with_keys_line("UUID=x / btrfs subvol=@rootfs 0 0", UUID)
    assert once.endswith(f"UUID={UUID}\t/etc/kiboto/keys/pools\tbtrfs\t{shared_keys.FSTAB_OPTS}\t0\t0\n")
    assert shared_keys.with_keys_line(once, "other") == once
    assert "nofail" in shared_keys.FSTAB_OPTS and "x-systemd.before=kiboto-pools.service" in shared_keys.FSTAB_OPTS
    assert "subvol=@kiboto-keys" in shared_keys.MOUNT_OPTS and "noexec" in shared_keys.MOUNT_OPTS


def test_shared_and_missing_are_read_from_the_mounts(monkeypatch):
    monkeypatch.setattr(pool_encryption, "KEY_DIR", "/etc/kiboto/keys/pools")
    mounted = "/dev/sda2 /etc/kiboto/keys/pools btrfs rw,noexec,subvol=/@kiboto-keys 0 0\n"
    assert shared_keys.is_shared(mounted)
    assert not shared_keys.is_shared("/dev/sda2 / btrfs rw,subvol=/@rootfs 0 0\n")
    fstab = shared_keys.with_keys_line("", UUID)
    assert shared_keys.mount_missing(fstab, "") and not shared_keys.mount_missing(fstab, mounted)
    assert not shared_keys.mount_missing("UUID=x / btrfs defaults 0 0\n", "")


# --- when nothing moves -------------------------------------------------------------------------
@pytest.mark.parametrize(
    "layout",
    [
        {"root_fs": "ext4"},
        {"root_fs": "zfs", "root_subvol": ""},
        {"root_fs": "btrfs", "root_subvol": ""},
        {**BTRFS, "started_from_copy": True, "root_subvol": "@kiboto-pre-x"},
    ],
)
def test_no_copies_to_start_from_or_a_copy_moves_nothing(disk, layout):
    top, _ = disk
    do = Machine()
    assert shared_keys.move(do, layout, str(top))["status"] == "not_needed"
    assert do.calls == []


def test_once_done_nothing_is_mounted_again(disk, monkeypatch):
    top, live = disk
    _shared_now(monkeypatch, live)
    (live / shared_keys.DONE_MARK).write_text("1\n")
    do = Machine()
    assert shared_keys.move(do, BTRFS, str(top))["status"] == "done"
    assert do.calls == []


# --- the first step -----------------------------------------------------------------------------
def test_the_keys_move_once_each_opens_its_pool_from_the_new_place(disk):
    top, live = disk
    do = Machine()
    res = shared_keys.move(do, BTRFS, str(top))
    assert res == {"status": "shared", "copies": ["@kiboto-pre-update-20261201"]}
    new = top / shared_keys.SUBVOL
    for pool, key in RIGHT.items():
        assert (new / f"{pool}.cred").read_text() == key
        assert oct((new / f"{pool}.cred").stat().st_mode & 0o777) == "0o600"
    assert ["zfs", "load-key", "-n", "a"] in do.calls  # tried without opening anything
    # the system and every copy mount it, at the same path as before
    for sub in ("@rootfs", "@kiboto-pre-update-20261201"):
        assert shared_keys.fstab_line(UUID) in (top / sub / "etc" / "fstab").read_text()
    assert (top / "@kiboto-pre-update-20261201" / str(live).lstrip("/")).is_dir()
    assert ["mount", "-o", shared_keys.MOUNT_OPTS, "/dev/sda2", str(live)] in do.calls
    assert do.calls[-1] == ["umount", str(top)]
    # the old copy stays until the next start proves the new place
    assert sorted(os.listdir(live)) == ["a.cred", "b.cred"]


def test_a_key_that_does_not_open_its_pool_holds_the_move(disk):
    top, live = disk
    do = Machine(right={**RIGHT, "a": "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ"})
    res = shared_keys.move(do, BTRFS, str(top))
    assert res["status"] == "waiting" and list(res["waiting"]) == ["a"]
    assert "Incorrect key" in res["waiting"]["a"]
    assert shared_keys.FSTAB_NOTE not in (top / "@rootfs" / "etc" / "fstab").read_text()
    assert [m for m in do.mounts() if "-o" in m and m[2] == shared_keys.MOUNT_OPTS] == []
    assert sorted(os.listdir(live)) == ["a.cred", "b.cred"]


def test_a_key_that_did_not_copy_well_holds_the_move(disk, monkeypatch):
    top, live = disk
    real = shared_keys._copy_in

    def bad_copy(src, dst):
        real(src, dst)
        with open(os.path.join(dst, "b.cred"), "w") as f:
            f.write("GARBLED-GARBLED-GARBLED")

    monkeypatch.setattr(shared_keys, "_copy_in", bad_copy)
    res = shared_keys.move(Machine(), BTRFS, str(top))
    assert res["status"] == "waiting" and "not the one it had" in res["waiting"]["b"]


def test_a_key_left_from_a_pool_that_is_gone_holds_nothing_up(disk):
    top, live = disk
    (live / "gone.cred").write_text("GONE-GONE-GONE-GONE-GONE-GONE")
    res = shared_keys.move(Machine(), BTRFS, str(top))
    assert res["status"] == "shared"
    assert (top / shared_keys.SUBVOL / "gone.cred").exists()  # moved with the rest


def test_a_pool_that_is_open_already_waits_for_a_start(disk, monkeypatch):
    top, _ = disk
    monkeypatch.setattr(pool_encryption, "zfs_encryption_status", lambda pool_id, do=None: (True, False))
    res = shared_keys.move(Machine(), BTRFS, str(top))
    assert res["status"] == "waiting" and "open already" in res["waiting"]["a"]


def test_a_try_left_half_done_starts_again_cleanly(disk):
    top, live = disk
    new = top / shared_keys.SUBVOL
    new.mkdir()
    (new / "old-pool.cred").write_text("stale")
    (new / "a.cred").write_text("stale")
    (new / "b.cred.part").write_text("half")
    assert shared_keys.move(Machine(), BTRFS, str(top))["status"] == "shared"
    assert sorted(os.listdir(new)) == ["a.cred", "b.cred", "old-pool.cred"]  # a key is never removed
    assert (new / "a.cred").read_text() == RIGHT["a"]


def _broken_start(top, live, finished):
    """An earlier start moved the keys; at this one the place did not mount, so the keys' path shows
    the system's own folder (empty once the move finished, the old copy before that)."""
    assert shared_keys.move(Machine(), BTRFS, str(top))["status"] == "shared"
    new = top / shared_keys.SUBVOL
    (new / "a.cred").write_text("ROTATED-SINCE")  # a key renewed in the shared place after the move
    if finished:
        (new / shared_keys.DONE_MARK).write_text("1\n")
        for name in os.listdir(live):
            os.remove(live / name)
    return new


@pytest.mark.parametrize("finished", [True, False])
def test_a_place_that_did_not_mount_keeps_every_key_it_holds(disk, finished):
    top, live = disk
    new = _broken_start(top, live, finished)
    before = {n: (new / n).read_text() for n in os.listdir(new)}
    do = Machine()
    assert shared_keys.move(do, BTRFS, str(top)) == {"status": "place_missing"}
    assert {n: (new / n).read_text() for n in os.listdir(new)} == before
    assert [c for c in do.mounts() if c[-1] == str(live)] == []
    assert not any(c[:3] == ["btrfs", "subvolume", "create"] for c in do.calls)


def test_a_copy_never_removes_a_key(tmp_path, monkeypatch):
    monkeypatch.setattr(pool_encryption, "_fsync_path", lambda _p: None)
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (dst / "kept.cred").write_text("only here")
    (dst / "gone.cred.part").write_text("half")
    shared_keys._copy_in(str(src), str(dst))
    assert sorted(os.listdir(dst)) == ["kept.cred"]


def test_an_unmountable_disk_is_said_and_never_raises(disk):
    top, _ = disk
    res = shared_keys.move(Machine(fail={"mount"}), BTRFS, str(top))
    assert res["status"] == "error" and "top level" in res["error"]


def test_a_subvolume_that_cannot_be_made_is_said(disk):
    top, _ = disk
    res = shared_keys.move(Machine(fail={"btrfs"}), BTRFS, str(top))
    assert res["status"] == "error" and "subvolume" in res["error"]


# --- the second step ----------------------------------------------------------------------------
def _next_start(top, live, keys):
    """fstab mounts the new place at the keys' path; @rootfs still holds the old copy under it."""
    old = top / "@rootfs" / str(live).lstrip("/")
    old.mkdir(parents=True)
    for name in os.listdir(live):
        os.replace(live / name, old / name)
    for pool, key in keys.items():
        (live / f"{pool}.cred").write_text(key)
    return old


def test_at_the_next_start_the_old_copy_goes(disk, monkeypatch):
    top, live = disk
    assert shared_keys.move(Machine(), BTRFS, str(top))["status"] == "shared"
    old = _next_start(top, live, RIGHT)
    _shared_now(monkeypatch, live)
    res = shared_keys.move(Machine(), BTRFS, str(top))
    assert res == {"status": "finished"}
    assert os.listdir(old) == []
    assert (live / shared_keys.DONE_MARK).exists()
    assert shared_keys.move(Machine(), BTRFS, str(top))["status"] == "done"


def test_the_old_copy_stays_while_the_new_place_does_not_open_a_pool(disk, monkeypatch):
    top, live = disk
    old = _next_start(top, live, {**RIGHT, "a": "WRONG-WRONG-WRONG-WRONG-WRONG"})
    _shared_now(monkeypatch, live)
    res = shared_keys.move(Machine(), BTRFS, str(top))
    assert res["status"] == "waiting" and list(res["waiting"]) == ["a"]
    assert sorted(os.listdir(old)) == ["a.cred", "b.cred"]
    assert not (live / shared_keys.DONE_MARK).exists()


# --- rotate, renew and replace write where every copy reads ------------------------------------
def test_a_new_key_is_sealed_into_the_shared_place(disk, monkeypatch):
    top, live = disk
    shared_keys.move(Machine(), BTRFS, str(top))
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(top / shared_keys.SUBVOL))  # mounted there

    def seal(cmd, feed=None, **_kw):
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            with open(cmd[-1], "w") as f:
                f.write(feed)
            return 0, "", ""
        return Machine()(cmd, feed=feed)

    monkeypatch.setattr(pool_encryption.machine_key, "has_chip", lambda do=None: False)
    pool_encryption.seal_key("a", "NEWW-NEWW-NEWW-NEWW-NEWW-NEWW", do=seal)
    assert (top / shared_keys.SUBVOL / "a.cred").read_text() == "NEWW-NEWW-NEWW-NEWW-NEWW-NEWW"
    assert pool_encryption.unseal_key("a", do=Machine()) == "NEWW-NEWW-NEWW-NEWW-NEWW-NEWW"


# --- the boot unit says where the keys are -----------------------------------------------------
@pytest.mark.parametrize(
    ("moved", "said"),
    [
        ({"status": "not_needed"}, "kept in the system"),
        ({"status": "done"}, "in the shared place"),
        ({"status": "shared"}, "the old copy goes at the next start"),
        ({"status": "finished"}, "the old copy is removed"),
        ({"status": "place_missing"}, "nothing copied over them"),
        ({"status": "waiting", "waiting": {"tank": "the pool is not here"}}, "NOT moved yet"),
        ({"status": "error", "error": "no disk"}, "(no disk)"),
    ],
)
def test_the_boot_unit_says_where_the_keys_are(monkeypatch, moved, said):
    monkeypatch.setattr(shared_keys, "move", lambda *a, **kw: moved)
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **kw: False)
    assert said in pools_at_boot._keys_said()


def test_a_shared_place_that_did_not_mount_is_said(monkeypatch):
    monkeypatch.setattr(shared_keys, "move", lambda *a, **kw: {"status": "done"})
    monkeypatch.setattr(shared_keys, "mount_missing", lambda *a, **kw: True)
    assert "NOT mounted" in pools_at_boot._keys_said()
