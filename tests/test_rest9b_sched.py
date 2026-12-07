"""Snapshot schedules for a folder made as a ZFS dataset with no share record: found under its ZFS
pool, never guessed as a btrfs folder elsewhere; and "Run now" stores its result on the schedule."""

import os
from types import SimpleNamespace

import pytest

from backend.hardware.pal import base as pal_base
from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_registry
from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.services import snapshot_service as snaps


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A recorded btrfs pool "fast" and a ZFS pool "tank" Kiboto has no record of, both inside the
    main storage folder; tank/upgtry is a dataset with no SMB or NFS export."""
    main = tmp_path / "storage"
    (main / "fast").mkdir(parents=True)
    (main / "tank" / "upgtry").mkdir(parents=True)
    rows = [{"name": "fast", "fs_type": "btrfs", "mountpoint": str(main / "fast"), "ejected": False}]
    monkeypatch.setattr(pool_registry, "load", lambda *a, **_kw: [dict(r) for r in rows])
    monkeypatch.setattr(pool_registry, "find", lambda n, **_kw: next((dict(r) for r in rows if r["name"] == n), None))
    mounts = {"tank": str(main / "tank"), "tank/upgtry": str(main / "tank" / "upgtry")}
    monkeypatch.setattr(gl, "zfs_mounts", lambda *a, **_kw: dict(mounts))
    monkeypatch.setattr(gl, "zfs_dataset_at", lambda p, *a, **_kw: next((d for d, m in mounts.items() if m == p), ""))
    monkeypatch.setattr(gl, "fs_of", lambda p, *a, **_kw: "zfs" if "/tank" in str(p) else "btrfs")
    monkeypatch.setattr(gl, "is_mount_point", lambda p, *a, **_kw: True)  # "fast" is mounted
    monkeypatch.setattr(pal_base, "storage_tools", lambda *a, **_kw: {"btrfs": True, "zfs": True, "zpool": True})
    adapter = GenericLinuxStorageAdapter(pool_path=str(main))
    monkeypatch.setattr(adapter, "list_shares", lambda *a, **_kw: [])  # no file server lists it
    ran = []

    def run(cmd, *a, **_kw):
        ran.append(cmd)
        return 0, "", ""

    monkeypatch.setattr(adapter, "_run_cmd", run)
    return SimpleNamespace(main=main, adapter=adapter, ran=ran, mounts=mounts)


def test_a_dataset_with_no_share_is_found_under_its_zfs_pool(box):
    a = box.adapter
    assert a.snapshot_pool_of("upgtry") == "tank"
    res = a.create_snapshot("fast", "upgtry", "upgtry@auto-20261205-1200")  # the pool asked for is the first one
    assert res["status"] == "created", res
    assert (
        box.ran[-1][:2] == ["zfs", "snapshot"]
        and box.ran[-1][-1] == f"tank/upgtry@{gl.zfs_snapshot_part('upgtry@auto-20261205-1200')}"
    )
    assert not any(c[:2] == ["btrfs", "subvolume"] for c in box.ran)


def test_only_one_pool_and_only_its_direct_dataset_count(box):
    a = box.adapter
    box.mounts["other/upgtry"] = str(box.main / "other" / "upgtry")
    assert a.snapshot_pool_of("upgtry") == ""  # two pools have one: no guess
    del box.mounts["other/upgtry"]
    box.mounts["tank/deep/notes"] = str(box.main / "tank" / "deep" / "notes")
    assert a.snapshot_pool_of("notes") == "" and a.snapshot_pool_of("a/b") == ""


def test_a_share_with_a_record_on_an_unrecorded_zfs_pool(box, monkeypatch):
    a = box.adapter
    where = str(box.main / "tank" / "upgtry")
    monkeypatch.setattr(a, "list_shares", lambda *a, **_kw: [SimpleNamespace(name="upgtry", mountpoint=where)])
    assert a.snapshot_pool_of("upgtry") == "tank"
    # a share whose own folder is somewhere else is not taken for a dataset of the same name
    (box.main / "fast" / "upgtry").mkdir()
    other = str(box.main / "fast" / "upgtry")
    monkeypatch.setattr(a, "list_shares", lambda *a, **_kw: [SimpleNamespace(name="upgtry", mountpoint=other)])
    assert a.snapshot_pool_of("upgtry") == "fast"


def test_a_folder_that_is_nowhere_is_said_plainly_not_statfs(box):
    res = box.adapter.create_snapshot("fast", "missing", "missing@auto-1")
    assert res["status"] == "error" and "No folder or ZFS dataset named missing" in res["output"]
    assert box.ran == []


@pytest.fixture
def schedules(tmp_path, monkeypatch):
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "schedules.json"))
    old = {"share": "upgtry", "every": "hourly", "keep": 5, "last_run": 1000.0, "last_result": "failed: was a folder"}
    snaps.atomic_write_json(snaps.SCHEDULES_FILE, {"schedules": {"upgtry": old}})


def _row():
    return next(s for s in snaps.list_schedules() if s["share"] == "upgtry")


def test_run_now_clears_the_last_error_and_keeps_the_time(schedules, monkeypatch):
    monkeypatch.setattr(snaps, "take", lambda share, schedule=None, pal=None, **_kw: {"share": share, "ok": True})
    assert snaps.take_now("upgtry")["ok"] is True
    assert _row()["last_result"] == "ok" and _row()["last_run"] == 1000.0
    monkeypatch.setattr(
        snaps, "take", lambda share, schedule=None, pal=None, **_kw: {"share": share, "ok": False, "detail": "full"}
    )
    snaps.take_now("upgtry")
    assert _row()["last_result"] == "failed: full"


def test_run_now_that_raises_is_stored_too(schedules, monkeypatch):
    def broken(share, schedule=None, pal=None, **_kw):
        raise RuntimeError("the pool is gone")

    monkeypatch.setattr(snaps, "take", broken)
    with pytest.raises(RuntimeError):
        snaps.take_now("upgtry")
    assert _row()["last_result"] == "failed: the pool is gone"


def test_run_now_route_stores_the_result(client, auth_headers, schedules, monkeypatch):
    monkeypatch.setattr(snaps, "take", lambda share, schedule=None, pal=None, **_kw: {"share": share, "ok": True})
    r = client.post("/api/snapshots/schedules/upgtry/run", json={}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert _row()["last_result"] == "ok"


def test_a_scheduled_run_still_moves_the_time(schedules, monkeypatch):
    monkeypatch.setattr(snaps, "drives_asleep", lambda share, pal=None, **_kw: False)
    monkeypatch.setattr(snaps, "take", lambda share, schedule=None, pal=None, **_kw: {"share": share, "ok": True})
    snaps.run_due(now=1000.0 + 7200)
    assert _row()["last_run"] == 8200.0 and _row()["last_result"] == "ok"


def test_run_now_answers_the_name_the_snapshot_is_listed_and_browsed_by(box, monkeypatch, tmp_path):
    """ZFS keeps the snapshot as tank/upgtry@upgtry-auto-…; Kiboto lists, browses and restores it by
    the name it gave (stored in the snapshot's own property), which is the name Run now answers."""
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "s.json"))
    monkeypatch.setattr(snaps, "snapshot_name", lambda share, now=None: f"{share}@auto-20261205-1200")
    monkeypatch.setattr(snaps, "prune", lambda *a, **_kw: [])
    res = snaps.take("upgtry", {"keep": 3}, pal=box.adapter)
    assert res["ok"] is True and res["name"] == "upgtry@auto-20261205-1200"
    stored = box.ran[-1][-1]
    assert stored == f"tank/upgtry@{gl.zfs_snapshot_part(res['name'])}"  # what ZFS calls it

    def run(cmd, *a, **_kw):
        if cmd[:3] == ["zfs", "list", "-H"]:
            return 0, f"{stored}\t1700000000\t{res['name']}\t-\n", ""
        return 0, "", ""

    monkeypatch.setattr(box.adapter, "_run_cmd", run)
    monkeypatch.setattr(box.adapter, "readable_snapshot_path", lambda snap, **_kw: snap["path"])  # no view mount
    snap = snaps._snapshot(res["name"], box.adapter, "tank")  # what browse and restore look up
    part = gl.zfs_snapshot_part(res["name"])
    assert snap["zfs"] == stored
    assert os.path.realpath(snap["path"]) == os.path.realpath(
        os.path.join(box.mounts["tank/upgtry"], ".zfs", "snapshot", part)
    )
