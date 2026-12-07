"""Storage re-audit (3 Dec): copies from before a suspected attack stay, bins aren't emptied while
writes are frozen, a failed btrfs copy leaves nothing half-made, prunes go by the time in the name and
count only real deletes, drives of a known pool are never offered for erasing, ZFS system copies are
kept like btrfs ones, an import never deletes what it overwrites, and rclone.conf and sealed keys
are written safely."""

import calendar
import configparser
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import restore_pins


def _utc(stamp: str) -> float:
    return float(calendar.timegm(time.strptime(stamp, "%Y%m%d-%H%M")))


@pytest.fixture
def pins(tmp_path, monkeypatch):
    monkeypatch.setattr(restore_pins, "pins_file", lambda: str(tmp_path / "restore_pins.json"))
    return tmp_path / "restore_pins.json"


# --- 4. the copies from before a freeze ------------------------------------------------------------
def test_the_newest_copy_before_each_freeze_is_kept_until_well_after_it_is_lifted(pins, monkeypatch):
    names = [f"photos@auto-20261201-{h:02d}00" for h in range(10, 16)]
    when = lambda n: restore_pins.stamp_time(n, utc=True)  # noqa: E731
    assert restore_pins.kept_before(names, when) == set()
    restore_pins.record_freeze(_utc("20261201-1230"))
    assert restore_pins.kept_before(names, when) == {"photos@auto-20261201-1200"}
    restore_pins.record_release(at=time.time())
    assert restore_pins.kept_before(names, when) == {"photos@auto-20261201-1200"}  # still, after the lift
    later = time.time() + restore_pins.PIN_DAYS * 86400 + 60
    assert restore_pins.kept_before(names, when, now=later) == set()
    monkeypatch.setattr(restore_pins, "PIN_DAYS", 10_000)  # read at call time
    assert restore_pins.kept_before(names, when, now=later) == {"photos@auto-20261201-1200"}


def test_a_damaged_pins_file_keeps_nothing_extra_and_breaks_nothing(pins):
    pins.write_text("not json")
    assert restore_pins.freeze_times() == []
    restore_pins.record_freeze(1.0)
    assert restore_pins.freeze_times() == [1.0]


class SnapPal:
    def __init__(self, names, refuse=()):
        self.names, self.refuse, self.deleted = list(names), set(refuse), []

    def list_snapshots(self, pool_id):
        return [{"name": n} for n in self.names]

    def delete_snapshot(self, pool_id, name):
        if name in self.refuse:
            return {"status": "error", "message": "busy"}
        self.deleted.append(name)
        return {"status": "deleted"}


def _not_frozen(monkeypatch, frozen=False):
    from backend.services import ransomware_guard

    monkeypatch.setattr(ransomware_guard, "writes_frozen", lambda: frozen)
    monkeypatch.setattr(ransomware_guard, "frozen_on_disk", lambda state_file="": frozen)


def test_snapshot_pruning_keeps_the_copy_from_before_the_freeze_and_counts_only_real_deletes(pins, monkeypatch):
    from backend.services import snapshot_service as snaps

    _not_frozen(monkeypatch)
    names = [f"photos@auto-20261201-{h:02d}00" for h in range(10, 16)]
    restore_pins.record_freeze(_utc("20261201-1130"))
    restore_pins.record_release()
    pal = SnapPal(names, refuse={"photos@auto-20261201-1000"})
    removed = snaps.prune("photos", 2, "tank", pal)
    assert "photos@auto-20261201-1100" not in pal.deleted  # the newest before the freeze
    assert removed == ["photos@auto-20261201-1300", "photos@auto-20261201-1200"]  # 1000 refused: not counted


def test_nothing_is_pruned_while_the_guards_file_says_frozen(monkeypatch):
    from backend.services import ransomware_guard
    from backend.services import snapshot_service as snaps

    monkeypatch.setattr(ransomware_guard, "writes_frozen", lambda: False)  # another process's guard
    monkeypatch.setattr(ransomware_guard, "frozen_on_disk", lambda state_file="": True)
    pal = SnapPal([f"photos@auto-20261201-{h:02d}00" for h in range(10, 16)])
    assert snaps.prune("photos", 1, "tank", pal) == [] and pal.deleted == []


def test_replication_keeps_its_copy_from_before_the_freeze(pins):
    from backend.services import replication_engine as re_

    names = [f"kiboto-repl-abcdef12-20261201-{h:02d}0000" for h in range(10, 16)]
    frozen_at = time.mktime(time.strptime("20261201-113000", "%Y%m%d-%H%M%S"))  # local, as the names
    assert "kiboto-repl-abcdef12-20261201-110000" in re_._prune(names, 2, names[-1])
    restore_pins.record_freeze(frozen_at)
    assert "kiboto-repl-abcdef12-20261201-110000" not in re_._prune(names, 2, names[-1])


def test_the_bins_are_not_emptied_while_writes_are_frozen(tmp_path, monkeypatch):
    from backend.services import ransomware_guard
    from backend.services import recycle_bin as rb

    state = tmp_path / "guard.json"
    state.write_text(json.dumps({"frozen": True}))
    monkeypatch.setattr(ransomware_guard, "STATE_FILE", str(state))
    emptied = []
    monkeypatch.setattr(rb, "_index", lambda: {"bins": {str(tmp_path / ".RecycleBin"): {}}})
    monkeypatch.setattr(rb, "asleep", lambda d: False)
    monkeypatch.setattr(rb, "plain_bin", lambda d: True)
    monkeypatch.setattr(rb, "auto_empty", lambda d: emptied.append(d) or 1)
    (tmp_path / ".RecycleBin").mkdir()
    assert rb.sweep([]) == 0 and emptied == []
    state.write_text(json.dumps({"frozen": False}))
    assert rb.sweep([]) >= 1


def test_a_lockdown_notes_the_freeze_and_the_lift_starts_the_grace(pins, monkeypatch):
    from backend.services import ransomware_guard as rg

    guard = rg.RansomwareGuard(state_file=str(pins.parent / "guard.json"))
    for name in ("_apply_share_freeze", "_snapshot_pools"):
        monkeypatch.setattr(rg, name, lambda *a: [])
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: None)
    guard._lockdown("canary changed", {})
    [row] = json.loads(pins.read_text())
    assert row["released_at"] is None and abs(row["frozen_at"] - guard.state["frozen_at"]) < 1
    guard.unfreeze("ana")
    assert json.loads(pins.read_text())[0]["released_at"] is not None


# --- 8. a failed btrfs copy ------------------------------------------------------------------------
def test_a_btrfs_copy_that_stops_half_way_leaves_nothing_behind(tmp_path, monkeypatch):
    import sys

    from backend.services import replication_engine as re_
    from tests import test_b12b_replication as t

    bindir = tmp_path / "bin"
    bindir.mkdir()
    half = t.FAKE_BTRFS.replace(
        '    os.makedirs(os.path.join(args[-1], head["name"]))',
        '    os.makedirs(os.path.join(args[-1], head["name"]))\n'
        '    if os.environ.get("FAKE_RECV_HALF"):\n'
        '        sys.exit("cannot receive: out of space")',
    )
    assert half != t.FAKE_BTRFS
    (bindir / "btrfs").write_text(f"#!{sys.executable}\n{half}")
    (bindir / "btrfs").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    monkeypatch.setenv("FAKE_RECV_HALF", "1")
    monkeypatch.setenv("FAKE_STATE", str(tmp_path / "state"))  # the stand-in keeps its subvolume ids there
    (tmp_path / "state").mkdir()
    from backend import held_subvolume

    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256)  # the stand-in's folders are subvolumes
    monkeypatch.setattr(re_, "_stamp", lambda: "20261201-100000")
    (tmp_path / "pools" / "data" / "photos").mkdir(parents=True)
    job = t._job(source_pool="data", source_dataset="photos", target_pool="usb", target_dataset="replica")
    with pytest.raises(re_.ReplicationError, match="out of space"):
        re_.replicate(job, t.Adapter(str(tmp_path / "pools")))
    replica = tmp_path / "pools" / "usb" / "replica"
    assert os.listdir(replica) == []  # the half-made copy went: it never counts as one
    assert os.listdir(tmp_path / "pools" / "data" / ".kiboto-repl" / "abcdef12") == []


# --- 6. backup job snapshots ---------------------------------------------------------------------
def test_job_snapshots_are_pruned_by_the_time_in_their_names(monkeypatch):
    from backend.services import backup_engine as be

    snaps = [
        {"name": "photos@backup-20261203-010000", "created_at": "2026-12-03"},  # a string here
        {"name": "photos_20261101_010000", "created_at": 1},  # the old name, a number there
        {"name": "photos@backup-20261202-010000", "created_at": 9e9},  # a folder's time: misleading
        {"name": "photos@backup-20261201-010000"},
    ]
    pal = SnapPal([s["name"] for s in snaps])
    pal.list_snapshots = lambda pool_id: snaps
    monkeypatch.setattr(be, "get_storage_platform", lambda: pal)
    assert be.prune_job_snapshots("tank", "photos", 2) == ["photos_20261101_010000", "photos@backup-20261201-010000"]


# --- 7. drives of a known pool -------------------------------------------------------------------
def test_a_drive_of_a_recorded_pool_that_is_not_mounted_is_never_offered(monkeypatch):
    from backend.hardware.pal import drive_replace as dr
    from backend.hardware.pal import pool_registry

    tree = {
        "blockdevices": [
            {"name": "sdb", "path": "/dev/sdb", "size": 4000, "type": "disk", "serial": "EJECTED",
             "children": [{"name": "sdb1", "path": "/dev/sdb1", "size": 3900, "type": "part",
                           "fstype": "btrfs", "uuid": "AB12-CD34"}]},
            {"name": "sdc", "path": "/dev/sdc", "size": 4000, "type": "disk", "serial": "ZFSOFF",
             "fstype": "zfs_member", "uuid": "1234567890123456789"},
            {"name": "sdd", "path": "/dev/sdd", "size": 4000, "type": "disk", "serial": "OLDNAS",
             "children": [{"name": "sdd1", "path": "/dev/sdd1", "size": 3900, "type": "part",
                           "fstype": "ext4", "uuid": "u-old"}]},
        ]
    }  # fmt: skip

    def run(cmd):
        return (0, json.dumps(tree), "") if cmd[0] == "lsblk" else (0, "", "")

    monkeypatch.setattr(dr, "_in_use_names", lambda run: (set(), set()))
    monkeypatch.setattr(pool_registry, "load", lambda: [
        {"name": "media", "uuid": "ab12-cd34", "ejected": True},  # btrfs, ejected
        {"name": "tank", "uuid": "1234567890123456789"},  # ZFS that failed to import
    ])  # fmt: skip
    assert [d["path"] for d in dr.used_drives(run)] == ["/dev/sdd"]


# --- 9. ZFS system copies --------------------------------------------------------------------------
def test_zfs_system_copies_keep_the_one_from_before_a_kiboto_update(monkeypatch):
    import subprocess

    from backend.services import boot_environments as be

    snaps = {"kiboto-pre-2.1.2-20261120-100000": 1}
    snaps.update({f"kiboto-pre-packages-202611{d:02d}-100000": 1 for d in range(21, 27)})
    calls = []

    def run(cmd):
        calls.append(cmd)
        if cmd[1] == "list":
            out = "\n".join(f"rpool/ROOT/debian@{n}\t0" for n in snaps)
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if cmd[1] == "snapshot":
            snaps[cmd[2].split("@", 1)[1]] = 1
        if cmd[1] == "destroy":
            snaps.pop(cmd[2].split("@", 1)[1])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    layout = {"root_fs": "zfs", "root_source": "rpool/ROOT/debian"}
    now = calendar.timegm(time.strptime("20261127-100000", "%Y%m%d-%H%M%S"))
    res = be.create_pre_upgrade_snapshot("packages", kind="apt", layout=layout, run_fn=run, now=now)
    assert res["ok"] and "kiboto-pre-2.1.2-20261120-100000" in snaps and len(snaps) == be.MAX_BOOT_ENVS
    again = be.create_pre_upgrade_snapshot("packages", kind="apt", layout=layout, run_fn=run, now=now + 3600)
    assert again["skipped"] and again["reason"] == "recent_copy"  # apt's hook: one in 12 hours


# --- 10. an import never deletes what it overwrites, sealed keys reach the disk -------------------
def test_a_file_an_import_overwrites_goes_to_the_bin_or_stays_beside_it(tmp_path, monkeypatch):
    from backend.services import copy_engine as ce
    from backend.services import recycle_bin

    dst = tmp_path / "DCIM" / "IMG_0001.JPG"
    dst.parent.mkdir()
    dst.write_text("the photo already there")
    binned = []
    monkeypatch.setattr(recycle_bin, "move_to_bin", lambda p, **kw: binned.append(p) or "IMG_0001.JPG")
    assert ce._keep_replaced(str(dst)) == "bin" and binned == [str(dst)]
    monkeypatch.setattr(recycle_bin, "move_to_bin", lambda p, **kw: None)  # no bin there
    aside = ce._keep_replaced(str(dst))
    assert "(before import " in aside and Path(aside).read_text() == "the photo already there"


def test_the_sealed_key_and_its_folder_reach_the_disk(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_encryption as pe

    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path / "keys"))
    synced, real_fsync = [], os.fsync

    def fsync(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)

    monkeypatch.setattr(pe.os, "fsync", fsync)

    def do(cmd, feed=None):
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text("SEALED")
        return (1, "", "") if cmd[:2] == ["systemd-analyze", "has-tpm2"] else (0, "", "")

    pe.seal_key("vault", "x" * 32, do=do)
    assert synced == [False, True]  # the file before the rename, its folder after


# --- 5. rclone.conf ------------------------------------------------------------------------------
@pytest.fixture
def conf(tmp_path, monkeypatch):
    from backend.services import box_restore
    from backend.services import rclone_engine as re_mod

    path = tmp_path / "rclone" / "rclone.conf"
    path.parent.mkdir()
    path.write_text("[b2]\ntype = b2\naccount = 1\n")
    monkeypatch.setattr(re_mod.config, "RCLONE_CONFIG_FILE", str(path))
    monkeypatch.setattr(re_mod.config, "RCLONE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(re_mod.config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setattr(box_restore, "RCLONE_CONFIG_FILE", str(path))
    e = re_mod.RcloneEngine()
    monkeypatch.setattr(e, "_check_is_mounted", lambda *a: False)
    return SimpleNamespace(path=path, engine=e)


def _unreadable(monkeypatch, path):
    import builtins

    real = builtins.open

    def refuse(p, *a, **kw):
        if str(p) == str(path):
            raise PermissionError(13, "Permission denied", str(p))
        return real(p, *a, **kw)

    monkeypatch.setattr(builtins, "open", refuse)


def test_a_saved_remote_keeps_the_others_and_is_written_0600(conf):
    conf.engine.create_remote("dav1", "webdav", {"url": "https://dav.example", "user": "me"})
    cfg = configparser.RawConfigParser()
    cfg.read(conf.path)
    assert cfg.has_section("b2") and cfg.has_section("dav1")
    assert stat.S_IMODE(os.stat(conf.path).st_mode) == 0o600
    conf.engine.delete_remote("dav1")
    assert "[b2]" in conf.path.read_text() and "[dav1]" not in conf.path.read_text()


def test_an_unreadable_rclone_conf_is_never_written_over(conf, monkeypatch):
    from backend.services import box_restore
    from backend.services.rclone_conf import ConfError

    before = conf.path.read_text()
    _unreadable(monkeypatch, conf.path)
    with pytest.raises(ConfError, match="not changed"):
        conf.engine.create_remote("dav1", "webdav", {"url": "https://dav.example", "user": "me"})
    with pytest.raises(ConfError, match="not changed"):
        conf.engine.delete_remote("b2")
    with pytest.raises(box_restore.KitError, match="not changed"):
        box_restore._add_rclone_remote("[s3]\ntype = s3", "rclone:s3:bucket")
    monkeypatch.undo()
    assert conf.path.read_text() == before
