"""WORM-ERASE: erasing a pool is refused while any snapshot on it holds a compliance lock (each named
with its date); governance locks only warn in the confirm dialog. zpool and the snapshots are fakes."""

import time
from unittest.mock import MagicMock, patch

import pytest

from backend import door
from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_erase, worm_locks
from backend.hardware.pal.base import StoragePool
from backend.hardware.pal_storage import GenericLinuxStorageAdapter

NOW = 1_800_000_000.0  # frozen: the locks are judged against this


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)


def _snap(name, mode=None, until=None):
    return {"name": name, "pool_id": "tank", "path": f"/x/{name}", "worm_mode": mode, "retention_until": until}


SNAPS = [
    _snap("plain"),
    _snap("weekly", "governance", NOW + 86400),
    _snap("old", "compliance", NOW - 1),  # ran out: no lock now
    _snap("monthly", "compliance", NOW + 30 * 86400),
]


@pytest.fixture
def nas(tmp_path):
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    ran = []
    adapter._run_cmd = lambda cmd: ran.append(cmd) or (0, "", "")
    adapter.list_snapshots = lambda pool_id: [dict(s) for s in SNAPS]
    adapter.ran = ran
    return adapter


def test_the_locks_that_still_run_compliance_first(nas):
    assert nas.locked_snapshots("tank") == [
        {"name": "monthly", "mode": "compliance", "until": NOW + 30 * 86400},
        {"name": "weekly", "mode": "governance", "until": NOW + 86400},
    ]


def test_in_the_door_roots_own_record_counts_without_a_lock_file(nas, monkeypatch):
    monkeypatch.setattr(door, "inside", lambda: True)
    nas.list_snapshots = lambda pool_id: [_snap("renamed")]
    seen = []

    def in_door(pool_id, pool_path, name, meta, ident="", run=None, zfs=None):
        seen.append(name)
        return {"worm_mode": "compliance", "retention_until": NOW + 60}

    monkeypatch.setattr(worm_locks, "in_door", in_door)
    assert nas.locked_snapshots("tank") == [{"name": "renamed", "mode": "compliance", "until": NOW + 60}]
    assert seen == ["renamed"]


def test_a_compliance_lock_refuses_the_erase_naming_each_snapshot_and_date():
    p = {"name": "tank"}
    pool_erase.no_compliance_lock(p, [{"name": "weekly", "mode": "governance", "until": NOW}])  # warns only
    day = time.strftime("%Y-%m-%d", time.localtime(NOW + 30 * 86400))
    with pytest.raises(pool_erase.EraseRefused, match=rf"compliance lock: monthly \(until {day}\)"):
        pool_erase.no_compliance_lock(p, [{"name": "monthly", "mode": "compliance", "until": NOW + 30 * 86400}])


def _plannable(nas, monkeypatch):
    pool = StoragePool(id="tank", name="tank", pool_type="zfs_pool", fs_type="zfs", mountpoint="/x")
    nas.resolve_pool = lambda pid: pool
    nas._no_merged_folder = lambda pool: None
    plan = {"pool": "tank", "name": "tank", "kind": "zfs", "drives": ["/dev/sdb1"], "mountpoint": "/x"}
    monkeypatch.setattr(pool_erase, "plan", lambda pool, run: dict(plan))
    monkeypatch.setattr(pool_erase, "holders", lambda *a, **_kw: None)
    monkeypatch.setattr(gl, "_running_containers", lambda: [])


def test_the_erase_stops_before_anything_is_erased(nas, monkeypatch):
    _plannable(nas, monkeypatch)
    erased = []
    monkeypatch.setattr(pool_erase, "execute", lambda p, run: erased.append(p) or [])
    with pytest.raises(RuntimeError, match="monthly"):
        nas.erase_pool("tank")
    assert erased == [] and not [c for c in nas.ran if c[:2] == ["zpool", "destroy"]]
    nas.list_snapshots = lambda pool_id: [_snap("weekly", "governance", NOW + 86400)]
    assert nas.erase_pool("tank")["status"] == "erased"  # governance only: it goes ahead
    assert len(erased) == 1


def test_the_plan_carries_the_locks_for_the_dialog(nas, monkeypatch):
    _plannable(nas, monkeypatch)
    assert [x["name"] for x in nas.erase_plan("tank")["locks"]] == ["monthly", "weekly"]


def test_the_plan_route_refuses_a_compliance_lock_and_passes_governance(client, auth_headers):
    platform = MagicMock()
    platform.list_shares.return_value = []
    monthly = {"name": "monthly", "mode": "compliance", "until": NOW + 60}
    weekly = {"name": "weekly", "mode": "governance", "until": NOW + 60}
    platform.erase_plan.return_value = {
        "pool": "tank",
        "name": "tank",
        "drives": ["/dev/sdb1"],
        "locks": [monthly, weekly],
    }
    with patch("backend.api.storage.get_storage_platform", return_value=platform):
        res = client.get("/api/storage/pools/tank/erase-plan", headers=auth_headers)
        assert res.status_code == 409
        assert res.json()["error"] == "pool_locked" and res.json()["locks"] == [monthly]
        platform.erase_plan.return_value = {"pool": "tank", "name": "tank", "drives": ["/dev/sdb1"], "locks": [weekly]}
        res = client.get("/api/storage/pools/tank/erase-plan", headers=auth_headers)
        assert res.status_code == 200 and res.json()["locks"] == [weekly]
