"""Snapshots and their locks stay with the pool they belong to (Kiboto OS test machine, trial 16):
a snapshot asked of one pool is never taken of another pool's folder of the same name nor of the
storage folder; a lock file is written only for a snapshot that exists; a renamed pool's locks keep
its own folder; the storage folder itself is never taken in as a pool; and a ZFS lock taken in from
a lock file gets its snapshot's guid. Root actions are faked."""

import json
import os
import time
from types import SimpleNamespace

import pytest

from backend import config, door
from backend.hardware.pal import base as pal_base
from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_encryption, pool_registry, worm_locks
from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.hardware.pal_storage import PlatformCapabilityError


# --- which pool a snapshot is taken on -----------------------------------------------------------------
@pytest.fixture
def pools(tmp_path, monkeypatch):
    """Btrfs pools "first" and "second" that both have a folder "data"; "away" (recorded, not mounted);
    the ZFS pool "zp" whose root does not mount, with its dataset zp/docs mounted elsewhere; the
    encrypted ZFS pool "lk", locked: its empty folder is there, nothing is mounted on it."""
    main = tmp_path / "storage"
    rows = [{"name": n, "fs_type": "btrfs", "mountpoint": str(main / n), "ejected": False} for n in ("first", "second")]
    rows.append({"name": "away", "fs_type": "btrfs", "mountpoint": str(main / "away"), "ejected": False})
    rows.append(
        {"name": "zp", "fs_type": "zfs", "mountpoint": str(main / "zp"), "ejected": False, "origin": "imported"}
    )
    rows.append({"name": "lk", "fs_type": "zfs", "mountpoint": str(main / "lk"), "ejected": False})
    for n in ("first", "second"):
        (main / n / "data").mkdir(parents=True)
    (main / "lk").mkdir()
    mounted = {os.path.realpath(main / n) for n in ("first", "second")}
    monkeypatch.setattr(gl, "is_mount_point", lambda p, *a, **_kw: os.path.realpath(p) in mounted)
    zdocs = tmp_path / "elsewhere" / "docs"
    zdocs.mkdir(parents=True)
    monkeypatch.setattr(pool_registry, "load", lambda *a, **_kw: [dict(r) for r in rows])
    monkeypatch.setattr(pool_registry, "find", lambda n, **_kw: next((dict(r) for r in rows if r["name"] == n), None))
    monkeypatch.setattr(gl, "fs_of", lambda p, *a, **_kw: "zfs" if "elsewhere" in str(p) else "btrfs")
    monkeypatch.setattr(
        pal_base, "storage_tools", lambda *a, **_kw: {"btrfs": True, "zfs": True, "zpool": True, "mdadm": False}
    )
    monkeypatch.setattr(gl, "zfs_mounts", lambda *a, **_kw: {"zp/docs": str(zdocs)})
    monkeypatch.setattr(gl, "zfs_dataset_at", lambda p, *a, **_kw: "zp/docs" if str(p) == str(zdocs) else "")
    adapter = GenericLinuxStorageAdapter(pool_path=str(main))
    monkeypatch.setattr(adapter, "list_shares", lambda *a, **_kw: [])
    ran = []

    def run(cmd, *a, **_kw):
        ran.append(cmd)
        if cmd[:3] == ["btrfs", "subvolume", "snapshot"]:
            os.makedirs(cmd[-1], exist_ok=True)
        return 0, "", ""

    monkeypatch.setattr(adapter, "_run_cmd", run)
    return SimpleNamespace(main=main, adapter=adapter, ran=ran, zdocs=zdocs)


def test_the_pool_asked_for_is_snapshotted_when_it_has_the_share_itself(pools):
    a = pools.adapter
    assert a.snapshot_pool_of("data") == "first"  # by name alone: the first pool that has one
    res = a.create_snapshot("second", "data", "data@one")
    assert res["status"] == "created", res
    assert pools.ran[-1][-2:] == [
        str(pools.main / "second" / "data"),
        str(pools.main / "second" / "@snapshots" / "data@one"),
    ]
    assert not (pools.main / "first" / "@snapshots").exists()


def test_a_zfs_pools_own_dataset_is_snapshotted_where_it_is_mounted(pools):
    res = pools.adapter.create_snapshot("zp", "docs", "docs@one")
    assert res["status"] == "created", res
    assert pools.ran[-1][:2] == ["zfs", "snapshot"] and pools.ran[-1][-1].startswith("zp/docs@")


def test_a_pool_that_is_not_mounted_is_never_the_storage_folder(pools):
    res = pools.adapter.create_snapshot("away", "nowhere", "x@1", worm_mode="compliance", retention_days=3)
    assert res["status"] == "error" and "away is not mounted" in res["output"]
    assert not pools.ran and not (pools.main / "@snapshots").exists()


@pytest.mark.parametrize("pool", ["lk", "away"])
def test_a_locked_pool_asked_for_is_refused_never_another_pools_share(pools, pool):
    """VM trial 2b1: with dt25a locked, a snapshot of its "data" was made of dt25b/data instead."""
    if pool == "away":
        (pools.main / "away").mkdir()  # its folder left behind, nothing mounted on it
    res = pools.adapter.create_snapshot(pool, "data", "data@locked", worm_mode="compliance", retention_days=3)
    assert res["status"] == "error" and f"{pool} is not mounted here" in res["output"], res
    assert not pools.ran
    assert not any((pools.main / n / "@snapshots").exists() for n in ("first", "second", "lk", "away"))


def test_a_locked_pool_found_by_the_shares_name_is_refused_too(pools, monkeypatch):
    """No pool named: the share's own pool is the locked one (its share's folder recorded there)."""
    monkeypatch.setattr(pools.adapter, "snapshot_pool_of", lambda share, **_kw: "lk")
    res = pools.adapter.create_snapshot("default", "data", "data@three")
    assert res["status"] == "error" and "lk is not mounted here" in res["output"], res
    assert not pools.ran and not (pools.main / "lk" / "@snapshots").exists()


def test_a_folder_in_a_zfs_root_that_does_not_mount_is_never_snapshotted(pools):
    """zp's root does not mount: a plain folder in zp's own folder is on the system disk."""
    (pools.main / "zp" / "notes").mkdir(parents=True)
    res = pools.adapter.create_snapshot("zp", "notes", "notes@one")
    assert res["status"] == "error" and "zp is not mounted here" in res["output"], res
    assert not pools.ran and not (pools.main / "zp" / "@snapshots").exists()


def test_a_dataset_of_a_root_that_does_not_mount_leaves_nothing_on_the_system_disk(pools):
    """VM trial T25-4: the snapshot made <pool>/@snapshots in the folder on the system disk."""
    res = pools.adapter.create_snapshot("zp", "docs", "docs@two")
    assert res["status"] == "created", res
    assert not (pools.zdocs.parent / "@snapshots").exists()
    locked = pools.adapter.create_snapshot("zp", "docs", "docs@three", worm_mode="compliance", retention_days=3)
    assert locked["status"] == "error" and "not on the pool" in locked["output"], locked
    assert len(pools.ran) == 1 and not (pools.zdocs.parent / "@snapshots").exists()


def test_the_api_answers_409_for_a_locked_pool(pools, monkeypatch):
    from fastapi import HTTPException

    from backend.api import storage as storage_api

    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: pools.adapter)
    req = storage_api.StorageSnapshotCreateRequest(subvolume="data", snapshot_name="data@api")
    with pytest.raises(HTTPException) as e:
        storage_api.create_storage_snapshot("lk", req)
    assert e.value.status_code == 409 and "lk is not mounted here" in str(e.value.detail)
    assert not pools.ran


def test_with_no_pool_named_the_shares_own_pool_is_still_used(pools):
    res = pools.adapter.create_snapshot("default", "data", "data@two")
    assert res["status"] == "created" and str(pools.main / "first" / "data") in pools.ran[-1]


# --- locks ---------------------------------------------------------------------------------------------
@pytest.fixture
def locked(tmp_path, monkeypatch):
    pool = tmp_path / "tank"
    (pool / "@shares" / "docs").mkdir(parents=True)
    monkeypatch.setattr(worm_locks, "FOLDER", str(tmp_path / "door-worm"))
    monkeypatch.setattr(worm_locks, "PATH", str(tmp_path / "door-worm" / "locks.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))
    monkeypatch.setenv(door.IN_DOOR, "1")
    adapter = GenericLinuxStorageAdapter()
    adapter._pool_path = str(pool)
    calls = []

    def run(cmd, **_kw):
        calls.append(cmd)
        if cmd[:2] == ["zfs", "get"] and "guid" in cmd:
            return 0, "555\n", ""
        if "snapshot" in cmd:
            os.makedirs(cmd[-1], exist_ok=True)
        return 0, "", ""

    adapter._run_cmd = run
    return SimpleNamespace(adapter=adapter, pool=pool, calls=calls, root=tmp_path)


def _record(path):
    with open(path) as f:
        return json.load(f)


def test_a_failed_locked_snapshot_writes_no_lock(locked):
    res = locked.adapter._create_snapshot_here("tank", "missing", "keep", worm_mode="compliance", retention_days=3)
    assert res["status"] == "error"
    assert not (locked.pool / "@snapshots" / ".keep.worm.json").exists()
    assert worm_locks.lock_for("tank", str(locked.pool), "keep") is None


def _rename(locked, monkeypatch, res, zfs_answer):
    a = locked.adapter
    a._pool_path = str(locked.root)
    monkeypatch.setattr(a, "_rename_pool", lambda pool_id, new_name, **_kw: {"status": "renamed", **res})
    monkeypatch.setattr(pool_registry, "rename", lambda old, new, **_kw: None)
    monkeypatch.setattr(pool_registry, "find", lambda name, **_kw: None)
    monkeypatch.setattr(pool_encryption, "move_key", lambda old, new, **_kw: None)
    monkeypatch.setattr(gl, "_not_for_luks", lambda *a, **_kw: None)
    base = a._run_cmd
    a._run_cmd = lambda cmd, **_kw: zfs_answer if cmd[:2] == ["zfs", "get"] and "mountpoint" in cmd else base(cmd)
    a._rename_pool_here("tank", "vault")
    return worm_locks._load()[0]


def test_a_renamed_zfs_pools_locks_keep_its_own_folder_while_it_is_locked(locked, monkeypatch):
    """A ZFS rename exports and imports: an encrypted pool comes back locked, its folder not there."""
    worm_locks.add("tank", str(locked.pool), "keep", "compliance", time.time() + 600, ident="1234")
    kept = locked.root / "tank-folder"  # where its root dataset mounts (not mounted now)
    lock = _rename(locked, monkeypatch, {"name": "vault", "fs_type": "zfs"}, (0, f"{kept}\n", ""))
    assert lock["pool_id"] == "vault" and lock["pool_path"] == os.path.realpath(kept)


@pytest.mark.parametrize("answer", [(1, "", "no such pool"), "root", (0, "legacy\n", "")])
def test_a_renamed_pool_never_gets_the_storage_folder(locked, monkeypatch, answer):
    worm_locks.add("tank", str(locked.pool), "keep", "compliance", time.time() + 600)
    if answer == "root":
        answer = (0, f"{locked.root}\n", "")
    lock = _rename(locked, monkeypatch, {"name": "vault", "fs_type": "zfs"}, answer)
    assert lock["pool_id"] == "vault" and lock["pool_path"] == str(locked.pool)  # the folder it had


def test_the_storage_folder_itself_is_never_taken_in_as_a_pool(locked):
    snaps = locked.root / "@snapshots"
    snaps.mkdir()
    meta = {"snapshot_name": "stray", "worm_mode": "compliance", "retention_until": time.time() + 600}
    (snaps / ".stray.worm.json").write_text(json.dumps(meta))
    held = worm_locks.in_door("storage", str(locked.root), "stray", str(snaps / ".stray.worm.json"))
    assert held and held["worm_mode"] == "compliance"  # the file still counts for this delete
    assert worm_locks.adopt_at_start([str(locked.root), "/elsewhere"]) == 0
    doc = _record(worm_locks.PATH) if os.path.exists(worm_locks.PATH) else {}
    assert not doc.get("locks") and str(locked.root) not in doc.get("pools", [])
    assert not worm_locks.pool_top(str(locked.root)) and worm_locks.pool_top(str(locked.pool))


def test_a_zfs_lock_taken_in_at_a_delete_gets_its_snapshots_guid(locked, monkeypatch):
    a, snaps = locked.adapter, locked.pool / "@snapshots"
    snaps.mkdir()
    meta = {"snapshot_name": "z1", "worm_mode": "compliance", "retention_until": time.time() + 600}
    (snaps / ".z1.worm.json").write_text(json.dumps(meta))
    monkeypatch.setattr(
        a, "_zfs_snapshots", lambda *x, **_kw: [{"name": "z1", "zfs": "tank/docs@z1", "path": "/x", "pool_id": "tank"}]
    )
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        a._delete_snapshot_here("tank", "z1")
    assert worm_locks.lock_for("tank", str(locked.pool), "z1")["ident"] == "555"
    assert worm_locks.lock_for("vault", "/none", "renamed", ident="555")  # by its guid alone


def test_at_the_doors_start_zfs_locks_get_their_guids(locked, monkeypatch):
    a = locked.adapter
    monkeypatch.setattr(gl, "zfs_mounts", lambda *x, **_kw: {"tank/docs": str(locked.pool / "docs"), "o/x": "/o"})
    monkeypatch.setattr(pal_base, "storage_tools", lambda *x, **_kw: {"btrfs": True, "zfs": True, "zpool": True})
    base = a._run_cmd
    listing = "tank/docs@k1\t1700000000\tz1\t-\no/x@b\t1700000000\t-\t-\n"
    a._run_cmd = lambda cmd, **_kw: (0, listing, "") if cmd[:3] == ["zfs", "list", "-H"] else base(cmd)
    found = gl.zfs_names_by_folder(a, [str(locked.pool)])
    assert found == {str(locked.pool): {"z1": "tank/docs@k1"}}
    worm_locks._save(
        [
            {
                "pool_id": "tank",
                "pool_path": str(locked.pool),
                "name": "z1",
                "mode": "compliance",
                "retention_until": time.time() + 600,
            }
        ],
        [str(locked.pool)],
    )  # from before: no identity
    worm_locks.adopt_at_start([str(locked.pool)], run=a._run_cmd, zfs=found)
    assert worm_locks.lock_for("tank", str(locked.pool), "z1")["ident"] == "555"


def test_the_door_start_hands_the_zfs_names_over(locked, monkeypatch):
    from backend import door_places, runtime
    from backend.services import host_door

    seen = {}
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: locked.adapter)
    monkeypatch.setattr(gl, "zfs_names_by_folder", lambda adapter, tops: {"t": {"a": "p/d@a"}})
    monkeypatch.setattr(door_places, "live_pools", lambda mountinfo="": [str(locked.pool)])
    monkeypatch.setattr(runtime, "native", lambda: True)
    monkeypatch.setattr(worm_locks, "adopt_at_start", lambda tops, **kw: seen.update(tops=tops, **kw) or 0)
    host_door._worm_at_start()
    assert seen["tops"] == [str(locked.pool)] and seen["zfs"] == {"t": {"a": "p/d@a"}}
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: SimpleNamespace(_run_cmd=None))
    host_door._worm_at_start()  # another kind of host: no ZFS names asked of it
    assert seen["zfs"] is None
