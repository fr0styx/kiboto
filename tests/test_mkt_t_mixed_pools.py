"""Drives of different sizes (mkt-t): the guided path makes a btrfs pool keeping two copies of every file
(data and metadata RAID1) with Kiboto's usual pool creation and the host door's existing operation, which
already takes any sizes; drives in use or holding the system are refused, as for any new pool. Adding a
drive later says the pool's drive sizes (for the space line) and the balance shows in Jobs."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from backend import config
from backend.hardware import disk_safety, pal_storage
from backend.hardware.pal import pool_grow as pg
from backend.hardware.pal_storage import GenericLinuxStorageAdapter
from backend.services import host_door, jobs_more

TB = 10**12
UUID = "0b5c1e2a-1111-4222-8333-944455556666"
DRIVES = {"/dev/zzb": 12 * TB, "/dev/zzc": 4 * TB, "/dev/zzd": 6 * TB}


# --- the pool is made with the usual creation, any sizes -----------------------------------------
def test_mixed_drives_make_a_btrfs_pool_with_two_copies_of_data_and_metadata(tmp_path, monkeypatch):
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))
    ran = []
    monkeypatch.setattr(adapter, "_run_cmd", lambda cmd, **kw: ran.append(cmd) or (0, "", ""))
    monkeypatch.setattr(adapter, "_resolve_disk_path", lambda d: d)
    made = adapter.create_pool("vault", "btrfs", "raid1", list(DRIVES), str(tmp_path / "vault"))
    assert made["status"] == "provisioned" and made["profile"] == "raid1"
    mkfs = next(c for c in ran if c[0] == "mkfs.btrfs")
    assert mkfs == ["mkfs.btrfs", "-f", "-L", "vault", "-m", "raid1", "-d", "raid1", *DRIVES]


@pytest.fixture
def host(tmp_path, monkeypatch):
    """Stand-in drives: zzb, zzc, zzd empty; zzs holds the system (its partition mounted at /); zzp is a
    second drive of a pool in use (an md array holds it)."""
    sys_dir, proc_dir = tmp_path / "sys", tmp_path / "proc"
    for disk in ("zzb", "zzc", "zzd", "zzs", "zzp"):
        (sys_dir / "block" / disk / "holders").mkdir(parents=True)
    (sys_dir / "block" / "zzs" / "zzs1" / "holders").mkdir(parents=True)
    (sys_dir / "block" / "zzp" / "holders" / "md7").mkdir(parents=True)
    (proc_dir / "1").mkdir(parents=True)
    (proc_dir / "1" / "mounts").write_text("/dev/zzs1 / ext4 rw 0 0\n")
    (proc_dir / "swaps").write_text("Filename Type Size Used Priority\n")
    monkeypatch.setattr(disk_safety, "HOST_SYS", str(sys_dir))
    monkeypatch.setattr(disk_safety, "HOST_PROC", str(proc_dir))
    monkeypatch.setattr(disk_safety, "_is_block", lambda p: p.startswith("/dev/zz"))
    monkeypatch.setattr(disk_safety, "_signature", lambda p: "")
    monkeypatch.setattr(disk_safety, "_zfs_members", lambda: {})
    monkeypatch.setattr(disk_safety, "_same_filesystem_as_mounted", lambda mounts: {})
    return tmp_path


class Adapter:
    """Records what the door asks of the storage platform."""

    def __init__(self):
        self.made = []

    def _resolve_disk_path(self, d):
        return d if d.startswith("/") else f"/dev/{d}"

    def create_pool(self, **kw):
        self.made.append(kw)
        return {"status": "provisioned"}


def test_the_doors_create_operation_takes_mixed_drives_as_they_are(host, monkeypatch, tmp_path):
    """No new operation and no new argument: storage.create_pool with btrfs and raid1."""
    adapter = Adapter()
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "pools"))
    os.makedirs(tmp_path / "pools", mode=0o755)
    op = host_door.OPERATIONS["storage.create_pool"]
    assert set(op.args) == {"name", "fs_type", "profile", "disks", "mountpoint", "encrypt", "auto_unlock"}
    args = {
        "name": "vault",
        "fs_type": "btrfs",
        "profile": "raid1",
        "disks": ["zzb", "zzc", "zzd"],
        "mountpoint": "",
        "encrypt": False,
        "auto_unlock": True,
    }
    reply = host_door.handle({"op": "storage.create_pool", "args": args}, 0)
    assert reply["ok"] is True, reply
    assert adapter.made[-1]["profile"] == "raid1" and adapter.made[-1]["disks"] == ["zzb", "zzc", "zzd"]
    for disks, why in (
        (["zzb"], "RAID1 requires at least 2"),
        (["zzb", "zzs"], "mounted at /"),
        (["zzb", "zzp"], "md7"),
    ):
        reply = host_door.handle({"op": "storage.create_pool", "args": {**args, "disks": disks}}, 0)
        assert reply["ok"] is False and why in reply["error"], (disks, reply)
    assert len(adapter.made) == 1


def _route_body(disks):
    return {
        "name": "vault",
        "fs_type": "btrfs",
        "profile": "raid1",
        "disks": disks,
        "confirm_name": "vault",
        "current_password": "admin",
    }


@pytest.fixture
def route_adapter(monkeypatch, tmp_path):
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))
    made = []
    monkeypatch.setattr(adapter, "create_pool", lambda **kw: made.append(kw) or {"status": "provisioned", **kw})
    monkeypatch.setattr(adapter, "_resolve_disk_path", lambda d: d if d.startswith("/") else f"/dev/{d}")
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: adapter)
    monkeypatch.setattr("backend.api.storage._first_share_on_the_pool", lambda a: None)
    monkeypatch.setattr("backend.api.storage._checked_now", lambda paths: [])
    return made


def test_the_route_makes_the_mixed_pool_and_refuses_fewer_than_two(client, auth_headers, host, route_adapter):
    r = client.post("/api/storage/pools", json=_route_body(["zzb", "zzc", "zzd"]), headers=auth_headers)
    assert r.status_code == 200, r.text
    assert route_adapter[-1]["fs_type"] == "btrfs" and route_adapter[-1]["profile"] == "raid1"
    assert route_adapter[-1]["disks"] == ["zzb", "zzc", "zzd"]
    r = client.post("/api/storage/pools", json=_route_body(["zzb"]), headers=auth_headers)
    assert r.status_code == 400 and "RAID1 requires at least 2" in r.json()["detail"]
    assert len(route_adapter) == 1


def test_the_route_refuses_drives_in_use_or_holding_the_system(client, auth_headers, host, route_adapter):
    for disks, why in ((["zzb", "zzs"], "mounted at /"), (["zzc", "zzp"], "md7")):
        r = client.post("/api/storage/pools", json=_route_body(disks), headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "disks_not_safe", r.text
        assert why in r.text
    assert route_adapter == []


# --- adding a drive later -------------------------------------------------------------------------
SHOW = (
    "Label: 'vault'\n"
    f"\tdevid    1 size {4 * TB} used 1 path /dev/zzc\n"
    f"\tdevid    2 size {6 * TB} used 1 path /dev/zzd\n"
)


def _run(cmd):
    if cmd[:3] == ["btrfs", "filesystem", "show"]:
        return 0, SHOW, ""
    if cmd[:3] == ["btrfs", "filesystem", "df"]:
        return 0, "Data, RAID1: total=1, used=1\nMetadata, RAID1: total=1\nSystem, RAID1: total=1\n", ""
    if cmd[:3] == ["btrfs", "balance", "status"]:
        return 0, "No balance found", ""
    if cmd[:3] == ["btrfs", "replace", "status"]:
        return 0, "Never started", ""
    if cmd[:2] == ["lsblk", "-J"]:
        return 0, json.dumps({"blockdevices": []}), ""
    return 0, "", ""


def test_adding_a_drive_gives_the_page_the_pools_drive_sizes():
    pool = SimpleNamespace(id="vault", fs_type="btrfs", mountpoint="/mnt/storage/vault", read_only=False)
    ways = pg.plan(pool, _run)["ways"]
    assert ways == [
        {"way": "add", "to": "", "label": "", "count": 1, "min": 1, "profile": "raid1", "sizes": [4 * TB, 6 * TB]}
    ]


# --- the balance in Jobs --------------------------------------------------------------------------
def _sysfs(tmp_path, said):
    folder = tmp_path / "fs" / "btrfs" / UUID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "exclusive_operation").write_text(said + "\n")
    return str(tmp_path)


@pytest.mark.parametrize(
    ("said", "state"), [("balance", "balance"), ("balance paused", "balance paused"), ("none", ""), ("replace", "")]
)
def test_the_kernel_says_whether_a_pool_spreads_its_files(tmp_path, said, state):
    assert pg.balance_state(UUID, _sysfs(tmp_path, said)) == state


def test_no_answer_for_a_pool_not_mounted_or_a_name_that_is_not_a_uuid(tmp_path):
    root = _sysfs(tmp_path, "balance")
    assert pg.balance_state("0b5c1e2a-0000-4222-8333-944455556666", root) == ""
    assert pg.balance_state("../../etc", root) == ""
    assert pg.balance_state("", root) == ""


def test_a_running_balance_is_a_job_of_its_own_and_not_pausable(tmp_path, monkeypatch):
    root = _sysfs(tmp_path, "balance")
    monkeypatch.setattr(config, "HOST_SYS", root)
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    adapter = SimpleNamespace(_run_cmd=lambda cmd: (1, "", ""))
    rows = [
        {"name": "vault", "fs_type": "btrfs", "uuid": UUID, "ejected": False},
        {"name": "old", "fs_type": "btrfs", "uuid": UUID, "ejected": True},
        {"name": "tank", "fs_type": "zfs", "uuid": UUID},
    ]
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: rows)
    jobs = jobs_more._pool_checks(adapter, now=5000.0)
    assert [j.id for j in jobs] == ["storage:balance:vault"]
    job = jobs[0]
    assert job.title_id == "jobs.t.balance_pool" and job.title_params == {"pool": "vault"}
    assert job.status == "running" and job.can_pause is False and job.detail_id == "jobs.d.balance"
    assert jobs_more._pause_check("balance:vault", True) is False

    _sysfs(tmp_path, "balance paused")
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    assert jobs_more._pool_checks(adapter, now=6000.0)[0].status == "paused"


def test_without_a_balance_the_scrub_is_looked_at_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOST_SYS", _sysfs(tmp_path, "none"))
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    asked = []
    adapter = SimpleNamespace(
        _run_cmd=lambda cmd: (1, "", ""),
        scrub_result_of=lambda name: asked.append(name) or {"state": "finished"},
    )
    rows = [{"name": "vault", "fs_type": "btrfs", "uuid": UUID, "ejected": False}]
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: rows)
    assert jobs_more._pool_checks(adapter, now=7000.0) == [] and asked == ["vault"]
