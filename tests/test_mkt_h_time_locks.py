"""mkt-h: time-locked snapshots. A snapshot taken while its pool or folder has "Lock new snapshots
for" on gets a compliance lock that nobody deletes through Kiboto before its date: every delete
path (the two delete routes, break-glass, the ZFS snapshot list, the retention prune, the backup
job prune, the app guard, pool erase) refuses or skips it with a plain reason, whether a person or
an API key asks. The web process keeps its own record of the lock, so removing the lock file beside
the snapshots unlocks nothing. Storage, btrfs and ZFS are fakes; the clock is frozen."""

import os
import shutil
import time
from types import SimpleNamespace

import pytest

from backend import door
from backend.hardware.pal import worm_locks, zfs_snapshots
from backend.hardware.pal.base import PlatformCapabilityError
from backend.hardware.pal_storage import GenericLinuxStorageAdapter
from backend.services import app_data_guard, backup_engine, pool_alerts, snapshot_locks
from backend.services import snapshot_service as snaps

NOW = 1_800_000_000.0
DAY = 86400
GIB = 1024**3


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    clock = {"now": NOW}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    return clock


@pytest.fixture
def nas(tmp_path, monkeypatch):
    """A btrfs pool "tank" with the share "docs": snapshots are folders, deletes remove them."""
    pool = tmp_path / "tank"
    (pool / "@shares" / "docs").mkdir(parents=True)
    a = GenericLinuxStorageAdapter()
    a._pool_path = str(pool)
    ran = []

    def run(cmd):
        ran.append(cmd)
        if cmd[:3] == ["btrfs", "subvolume", "snapshot"]:
            os.makedirs(cmd[-1])
        elif cmd[:3] == ["btrfs", "subvolume", "delete"]:
            shutil.rmtree(cmd[-1])
        return 0, "", ""

    a._run_cmd = run
    a.ran = ran
    a.pool = pool
    monkeypatch.setattr(a, "list_pools", lambda: [SimpleNamespace(id="tank", name="tank", fs_type="btrfs")])
    monkeypatch.setattr(a, "_pool_fs", lambda pool_id: "btrfs")
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "sched.json"))
    monkeypatch.setattr(snaps, "_set_previous_versions", lambda share, on: None)
    monkeypatch.setattr(snaps, "availability", lambda pal=None: (True, ""))
    monkeypatch.setattr(snaps, "_pal", lambda: a)
    monkeypatch.setattr(snaps, "drives_asleep", lambda share, pal=None: False)
    return a


def _locked(a, name="docs@hold", days=30):
    res = a.create_snapshot("tank", "docs", name, worm_mode="compliance", retention_days=days)
    assert res["status"] == "created"
    return res


# --- the lock and Kiboto's own record of it ---------------------------------------------------


def test_a_lock_nobody_lifts_lasts_90_days_at_most(nas):
    res = _locked(nas, days=3650)
    assert res["retention_until"] == NOW + 90 * DAY
    assert worm_locks.web_lock_for("tank", os.path.realpath(nas.pool), "docs@hold") == {
        "worm_mode": "compliance",
        "retention_until": NOW + 90 * DAY,
    }


def test_delete_says_plainly_until_when(nas):
    _locked(nas)
    with pytest.raises(PlatformCapabilityError) as e:
        nas.delete_snapshot("tank", "docs@hold")
    assert str(e.value) == worm_locks.locked_text("docs@hold", NOW + 30 * DAY)
    assert "administrators included" in str(e.value) and worm_locks.day_of(NOW + 30 * DAY) in str(e.value)
    with pytest.raises(PlatformCapabilityError):  # break-glass lifts only a governance lock
        nas.delete_snapshot("tank", "docs@hold", break_glass=True, reason="I am the admin")
    assert os.path.isdir(nas.pool / "@snapshots" / "docs@hold")


def test_removing_the_lock_file_beside_it_unlocks_nothing(nas):
    _locked(nas)
    os.remove(nas.pool / "@snapshots" / ".docs@hold.worm.json")
    snap = next(s for s in nas.list_snapshots("tank") if s["name"] == "docs@hold")
    assert snap["is_immutable"] and snap["worm_mode"] == "compliance"
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        nas.delete_snapshot("tank", "docs@hold")


def test_after_its_date_it_goes_and_leaves_the_record(nas, frozen):
    _locked(nas, days=7)
    frozen["now"] = NOW + 7 * DAY + 1
    assert nas.delete_snapshot("tank", "docs@hold")["status"] == "deleted"
    frozen["now"] = NOW  # back before the date: the record no longer names it
    assert worm_locks.web_lock_for("tank", os.path.realpath(nas.pool), "docs@hold") is None
    assert worm_locks._web_load() == []


def test_the_record_follows_a_renamed_pool(nas, monkeypatch):
    _locked(nas)
    worm_locks.web_rename_pool("tank", "vault", "/mnt/vault")
    assert worm_locks.web_lock_for("vault", "/mnt/vault", "docs@hold")["worm_mode"] == "compliance"
    worm_locks.web_rename_pool("nothing", "x", "")  # a pool with no locks: nothing written
    renamed = {"status": "renamed", "pool_id": "vault", "name": "tank"}
    monkeypatch.setattr(nas, "_rename_pool_here", lambda pool_id, new_name: renamed)
    monkeypatch.setattr("backend.hardware.pal.generic_linux._renamed_pool_folder", lambda a, n, r: "/mnt/tank")
    assert nas.rename_pool("vault", "tank") == renamed
    assert worm_locks.web_lock_for("tank", "/mnt/tank", "docs@hold")["worm_mode"] == "compliance"


def test_the_strongest_reading_wins():
    gov = {"worm_mode": "governance", "retention_until": NOW + 99}
    comp = {"worm_mode": "compliance", "retention_until": NOW + 5}
    later = {"worm_mode": "compliance", "retention_until": NOW + 50}
    assert worm_locks.strongest(None, gov, comp, later) == later
    assert worm_locks.strongest(None, {"worm_mode": "x", "retention_until": 1}) is None


def test_an_unreadable_lock_file_is_said_and_skipped(nas):
    snaps_dir = nas.pool / "@snapshots"
    (snaps_dir / "loose").mkdir(parents=True)
    (snaps_dir / ".loose.worm.json").write_text("{not json")
    snap = next(s for s in nas.list_snapshots("tank") if s["name"] == "loose")
    assert not snap["is_immutable"]


# --- every delete path --------------------------------------------------------------------------


def test_the_retention_prune_keeps_it_and_takes_it_after_its_date(nas, frozen):
    snapshot_locks.set_pool_days("tank", 7)
    snaps.save_schedule("docs", "hourly", keep=1)
    first = snaps.take("docs", pal=nas)
    assert first["ok"]
    frozen["now"] = NOW + 3600
    second = snaps.take("docs", pal=nas)  # keep 1: the first is due to go, but it is locked
    assert second["pruned"] == []
    names = [s["name"] for s in nas.list_snapshots("tank")]
    assert first["name"] in names and second["name"] in names
    frozen["now"] = NOW + 8 * DAY  # the lock ended: Kiboto's own clean-up takes it
    assert snaps.prune("docs", 1, "tank", nas) == [first["name"]]
    left = [s["name"] for s in nas.list_snapshots("tank")]
    assert first["name"] not in left


def test_a_locked_zfs_snapshot_keeps_its_hold_until_its_date(tmp_path, monkeypatch, frozen):
    a = GenericLinuxStorageAdapter()
    a._pool_path = str(tmp_path)
    calls = []
    a._run_cmd = lambda cmd: calls.append(cmd) or (0, "", "")
    zsnap = {"name": "docs@z", "zfs": "tank/docs@docs-z", "path": "/x", "pool_id": "tank"}
    monkeypatch.setattr(a, "_zfs_snapshots", lambda pool_id, roots=None: [dict(zsnap)])
    worm_locks.web_add("tank", os.path.realpath(a.get_pool_path("tank")), "docs@z", "compliance", NOW + DAY)
    with pytest.raises(PlatformCapabilityError, match="docs@z is locked until"):
        a.delete_snapshot("tank", "docs@z")
    assert not [c for c in calls if c[:2] in (["zfs", "release"], ["zfs", "destroy"])]
    frozen["now"] = NOW + 2 * DAY
    assert a.delete_snapshot("tank", "docs@z")["status"] == "deleted"
    assert calls.index(["zfs", "release", "kiboto-worm", "tank/docs@docs-z"]) < calls.index(
        ["zfs", "destroy", "tank/docs@docs-z"]
    )


def test_the_zfs_snapshot_list_refuses_a_locked_one(monkeypatch):
    listing = "zfs list -t snapshot"

    def do(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return 0, "off\n", ""
        if cmd[:2] == ["zfs", "list"]:
            return 0, "tank/docs@a\t10\t20\t1700000000\t0\n", ""
        raise AssertionError(f"{listing}: nothing else runs, {cmd}")

    monkeypatch.setattr(zfs_snapshots, "lock_ends", lambda pool_id, snap: NOW + DAY)
    with pytest.raises(ValueError, match="tank/docs@a is locked until"):
        zfs_snapshots.destroy_snapshot_here("tank", "tank/docs@a", do=do)


def test_the_zfs_list_reads_the_lock_as_delete_does(monkeypatch):
    seen = []

    def locks(self, pool_id):
        seen.append(pool_id)
        return [{"name": "docs@a", "mode": "compliance", "until": NOW + 5, "zfs": "tank/docs@a"}]

    monkeypatch.setattr(GenericLinuxStorageAdapter, "_locks", locks)
    assert zfs_snapshots.lock_ends("tank", "tank/docs@a") == NOW + 5
    assert zfs_snapshots.lock_ends("tank", "tank/docs@b") == 0
    assert seen == ["tank", "tank"]


def test_the_backup_job_prune_skips_a_locked_one_and_goes_on(monkeypatch):
    deleted = []

    class Pal:
        def list_snapshots(self, pool_id):
            return [{"name": f"docs@job-2026010{i}-0000"} for i in range(1, 5)]

        def delete_snapshot(self, pool_id, name):
            if name.endswith("1-0000"):
                raise PlatformCapabilityError(worm_locks.locked_text(name, NOW + DAY))
            deleted.append(name)
            return {"status": "deleted"}

    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: Pal())
    monkeypatch.setattr(backup_engine, "made_by_a_job", lambda name, subvol: True)
    monkeypatch.setattr(backup_engine, "_job_snapshot_age", lambda s: s["name"])
    monkeypatch.setattr("backend.services.restore_pins.kept_before", lambda names, when: set())
    pruned = backup_engine.prune_job_snapshots("tank", "docs", 1)
    assert pruned == ["docs@job-20260102-0000", "docs@job-20260103-0000"] == deleted


def test_the_app_guard_leaves_a_locked_one_behind():
    class Pal:
        def delete_snapshot(self, pool_id, name):
            raise PlatformCapabilityError("locked")

    app_data_guard.drop_guard({"snapshots": [{"name": "appdata@pre", "pool_id": "tank"}]}, pal=Pal())


def test_erasing_the_pool_is_refused_while_one_is_locked(nas, monkeypatch):
    from backend.hardware.pal import pool_erase

    _locked(nas)
    with pytest.raises(pool_erase.EraseRefused, match="docs@hold"):
        pool_erase.no_compliance_lock({"name": "tank"}, nas.locked_snapshots("tank"))


# --- what locks a new snapshot ------------------------------------------------------------------


def test_choices_round_up_and_stop_at_90():
    assert [snapshot_locks.choice(n) for n in (None, "x", -3, 0, 1, 7, 8, 30, 31, 3650)] == [
        0,
        0,
        0,
        0,
        7,
        7,
        30,
        30,
        90,
        90,
    ]


def test_the_longer_of_pool_and_folder_and_never_private_folders(nas):
    assert snapshot_locks.set_pool_days("tank", 30) == 0
    assert snapshot_locks.days_for("tank", "docs", {"time_lock_days": 7}) == 30
    assert snapshot_locks.days_for("tank", "docs", {"time_lock_days": 60}) == 90
    assert snapshot_locks.days_for("tank", "homes.sam", {"time_lock_days": 90}) == 0
    assert snapshot_locks.days_for("tank", "docs", {"immutable_days": 365}) == 30  # an older lock is no choice
    assert snapshot_locks.lock_args(nas, "tank", "docs") == {"worm_mode": "compliance", "retention_days": 30}
    assert snapshot_locks.set_pool_days("tank", 0) == 30
    assert snapshot_locks.pool_settings() == {}
    with pytest.raises(ValueError):
        snapshot_locks.set_pool_days("tank", 14)
    with pytest.raises(ValueError):
        snapshot_locks.set_pool_days("../x", 7)


def test_a_host_that_keeps_its_own_snapshots_gets_no_lock(nas):
    snapshot_locks.set_pool_days("tank", 7)
    host = SimpleNamespace(can_time_lock=lambda: False)
    assert snapshot_locks.lock_args(host, "tank", "docs") == {}
    assert snapshot_locks.can_lock(nas) and snapshot_locks.can_lock(object())


def test_a_scheduled_snapshot_is_locked_and_a_shorter_setting_keeps_old_locks(nas, frozen):
    snaps.save_schedule("docs", "daily", keep=5, time_lock_days=14)  # a number between: the next choice up
    assert next(s for s in snaps.list_schedules())["time_lock_days"] == 30
    first = snaps.take("docs", pal=nas)
    snaps.save_schedule("docs", "daily", keep=5, time_lock_days=0)
    frozen["now"] = NOW + DAY
    second = snaps.take("docs", pal=nas)
    by = {s["name"]: s for s in nas.list_snapshots("tank")}
    assert by[first["name"]]["worm_mode"] == "compliance"
    assert by[first["name"]]["retention_until"] == NOW + 30 * DAY  # not shortened
    assert not by[second["name"]]["is_immutable"]


def test_a_snapshot_by_hand_gets_the_pools_lock(nas, monkeypatch):
    snapshot_locks.set_pool_days("tank", 7)
    monkeypatch.setattr(nas, "snapshot_pool_of", lambda share: "tank")
    assert snaps.lock_for_new(nas, "default", "docs") == {"worm_mode": "compliance", "retention_days": 7}
    assert snaps.lock_for_new(nas, "tank", "homes.sam") == {}


# --- space and the notice -----------------------------------------------------------------------


def test_what_they_hold_is_measured_and_a_full_pool_says_so(nas, monkeypatch, frozen):
    _locked(nas, "docs@a", days=7)
    _locked(nas, "docs@b", days=30)
    monkeypatch.setattr(nas, "snapshot_sizes", lambda pool_id, names: {"docs@a": 40 * GIB, "docs@b": 80 * GIB})
    snapshot_locks.measure(nas)
    held = snapshot_locks.held("tank")
    assert held == {"count": 2, "bytes": 120 * GIB, "known": True, "until": NOW + 30 * DAY}
    pool = SimpleNamespace(id="tank", name="tank", used_pct=90.0, total_bytes=1000 * GIB, status="HEALTHY")
    items = pool_alerts.problems([pool], now=NOW)
    locked = next(i for i in items if i["kind"] == "locked_snapshots")
    assert locked["detail"] == "120 GB" and locked["until"] == worm_locks.day_of(NOW + 30 * DAY)
    assert "Locked snapshots hold 120 GB of tank until" in pool_alerts._text(locked)[0]
    pool.used_pct = 80.0  # not full enough: no notice
    assert not [i for i in pool_alerts.problems([pool], now=NOW) if i["kind"] == "locked_snapshots"]
    pool.used_pct, pool.total_bytes = 90.0, 5000 * GIB  # a small share of the pool: no notice
    assert not [i for i in pool_alerts.problems([pool], now=NOW) if i["kind"] == "locked_snapshots"]
    frozen["now"] = NOW + 8 * DAY  # docs@a's lock ended: only docs@b counts
    assert snapshot_locks.held("tank")["bytes"] == 80 * GIB
    assert snapshot_locks.overview(nas)["pools"][0]["count"] == 1


def test_a_pool_that_cant_be_read_keeps_what_was_known(nas, monkeypatch):
    _locked(nas)
    monkeypatch.setattr(nas, "snapshot_sizes", lambda pool_id, names: dict.fromkeys(names))
    monkeypatch.setattr(snapshot_locks, "_btrfs_sizes", lambda pool_id, names: {})  # no quotas
    snapshot_locks.measure(nas)
    assert snapshot_locks.held("tank")["known"] is False

    def broken(pool_id):
        raise OSError("asleep")

    monkeypatch.setattr(nas, "locked_snapshots", broken)
    assert snapshot_locks.measure(nas)["tank"][0]["name"] == "docs@hold"
    assert snapshot_locks.measure(SimpleNamespace(list_pools=list)) == {}


def test_the_sizes_come_from_zfs_and_btrfs(nas, monkeypatch):
    _locked(nas, "docs@a")
    _locked(nas, "docs@c")
    zsnap = {"name": "docs@z", "zfs": "tank/docs@docs-z", "path": "/x", "pool_id": "tank"}
    monkeypatch.setattr(nas, "_zfs_snapshots", lambda pool_id, roots=None: [dict(zsnap)])
    nas._run_cmd = lambda cmd: (0, "tank/docs@docs-z\t4096\n", "") if cmd[:2] == ["zfs", "list"] else (0, "", "")
    assert nas.snapshot_sizes("tank", ["docs@a", "docs@z"]) == {"docs@a": None, "docs@z": 4096}
    from backend.hardware.pal import btrfs_subvolumes

    monkeypatch.setattr(
        btrfs_subvolumes,
        "list_subvolumes",
        lambda pool_id: {"subvolumes": [{"path": "@snapshots/docs@a", "exclusive_bytes": 2048}]},
    )
    snapshot_locks.measure(nas)
    assert snapshot_locks.held("tank") == {"count": 2, "bytes": 2048, "known": False, "until": NOW + 30 * DAY}


def test_the_hourly_run_measures_once_something_was_taken(nas, monkeypatch):
    measured = []
    monkeypatch.setattr(snapshot_locks, "measure", lambda pal: measured.append(pal))
    snaps.save_schedule("docs", "hourly", keep=3)
    snaps.run_due(now=NOW, pal=nas)
    assert measured == [nas]


# --- the routes: a person, an API key, a backup manager -----------------------------------------


def _token(client, auth_headers, scopes):
    r = client.post("/api/tokens", headers=auth_headers, json={"name": "lock-test", "scopes": scopes})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _confirmed(client, headers, action, target):
    r = client.post("/api/confirmations", json={"action": action, "target": target}, headers=headers)
    assert r.status_code == 200, r.text
    return {**headers, "X-Confirm-Token": r.json()["token"]}


def test_both_delete_routes_refuse_a_person_and_an_api_key(client, auth_headers, nas, monkeypatch):
    _locked(nas)
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: nas)
    monkeypatch.setattr("backend.api.backup.get_storage_platform", lambda: nas)
    key = _token(client, auth_headers, ["storage:admin", "backup:manage"])
    for who in (auth_headers, key):
        h = _confirmed(client, who, "storage.snapshot.delete", "tank/docs@hold")
        r = client.delete("/api/storage/pools/tank/snapshots/docs@hold", headers=h)
        assert r.status_code == 403 and "is locked until" in r.text
        h = _confirmed(client, who, "storage.snapshot.delete", "tank/docs@hold")
        r = client.delete("/api/backup/snapshots/tank/docs@hold", headers=h)
        assert r.status_code == 400 and "administrators included" in r.text
        r = client.post(
            "/api/storage/pools/tank/snapshots/break-glass-delete",
            json={"snapshot_name": "docs@hold", "reason": "ransomware drill"},
            headers=who,
        )
        assert r.status_code == 403 and "is locked until" in r.text
    assert os.path.isdir(nas.pool / "@snapshots" / "docs@hold")


def test_the_lock_setting_is_for_an_administrator_signed_in(client, auth_headers, nas, monkeypatch):
    monkeypatch.setattr("backend.api.snapshots.get_storage_platform", lambda: nas)
    r = client.put("/api/snapshots/locks", json={"pool_id": "tank", "days": 30}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"pool_id": "tank", "days": 30, "was": 0}
    got = client.get("/api/snapshots/locks", headers=auth_headers).json()
    assert got["available"] and got["can_change"] and got["choices"] == [0, 7, 30, 90]
    assert got["pools"][0]["id"] == "tank" and got["pools"][0]["days"] == 30
    key = _token(client, auth_headers, ["storage:admin", "backup:manage", "storage:read"])
    r = client.put("/api/snapshots/locks", json={"pool_id": "tank", "days": 0}, headers=key)
    assert r.status_code == 403 and snapshot_locks.pool_settings() == {"tank": 30}
    assert client.get("/api/snapshots/locks", headers=key).json()["can_change"] is False
    assert (
        client.put("/api/snapshots/locks", json={"pool_id": "tank", "days": 14}, headers=auth_headers).status_code
        == 422
    )
    assert (
        client.put("/api/snapshots/locks", json={"pool_id": "nope", "days": 7}, headers=auth_headers).status_code == 404
    )
    monkeypatch.setattr(nas, "can_time_lock", lambda: False)
    assert (
        client.put("/api/snapshots/locks", json={"pool_id": "tank", "days": 7}, headers=auth_headers).status_code == 409
    )


def test_a_folders_lock_is_changed_by_an_administrator_only(client, auth_headers, nas):
    body = {"share": "docs", "every": "daily", "keep": 5, "time_lock_days": 30}
    key = _token(client, auth_headers, ["backup:manage"])
    assert client.put("/api/snapshots/schedules", json=body, headers=key).status_code == 403
    assert client.put("/api/snapshots/schedules", json=body, headers=auth_headers).status_code == 200
    # the same lock sent back with another change: a backup manager may save it
    assert client.put("/api/snapshots/schedules", json={**body, "keep": 9}, headers=key).status_code == 200
    assert client.put("/api/snapshots/schedules", json={**body, "time_lock_days": 0}, headers=key).status_code == 403
    assert (
        client.put("/api/snapshots/schedules", json={**body, "time_lock_days": 14}, headers=auth_headers).status_code
        == 422
    )


# --- an older lock (a schedule's immutable_days from before the choices) keeps its meaning --------


def _older_schedule(days):
    """A folder's schedule as saved before time locks: immutable_days, a governance lock."""
    import json

    with open(snaps.SCHEDULES_FILE, "w", encoding="utf-8") as fh:
        json.dump({"schedules": {"docs": {"share": "docs", "every": "daily", "keep": 5, "immutable_days": days}}}, fh)


def test_an_older_lock_still_makes_governance_locks_of_its_days(nas):
    _older_schedule(30)
    first = snaps.take("docs", pal=nas)
    snap = next(s for s in nas.list_snapshots("tank") if s["name"] == first["name"])
    assert snap["worm_mode"] == "governance" and snap["retention_until"] == NOW + 30 * DAY
    kept = worm_locks.web_lock_for("tank", os.path.realpath(nas.pool), first["name"])
    assert kept == {"worm_mode": "governance", "retention_until": NOW + 30 * DAY}  # no time lock
    _older_schedule(365)  # no rounding, no 90-day cap: as it always was
    second = snaps.take("docs", pal=nas)
    snap = next(s for s in nas.list_snapshots("tank") if s["name"] == second["name"])
    assert snap["worm_mode"] == "governance" and snap["retention_until"] == NOW + 365 * DAY
    assert snaps.lock_for_new(nas, "tank", "docs") == {}  # it never applied to snapshots by hand


def test_an_administrator_still_deletes_one_with_a_reason(nas, client, auth_headers, monkeypatch):
    _older_schedule(30)
    name = snaps.take("docs", pal=nas)["name"]
    with pytest.raises(PlatformCapabilityError, match="(?i)governance"):
        nas.delete_snapshot("tank", name)
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: nas)
    r = client.post(
        "/api/storage/pools/tank/snapshots/break-glass-delete",
        json={"snapshot_name": name, "reason": "the older lock, lifted on purpose"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert not os.path.isdir(nas.pool / "@snapshots" / name)


def test_saving_the_folder_otherwise_keeps_the_older_lock(client, auth_headers, nas):
    _older_schedule(45)
    key = _token(client, auth_headers, ["backup:manage"])
    body = {"share": "docs", "every": "hourly", "keep": 9}
    assert client.put("/api/snapshots/schedules", json=body, headers=key).status_code == 200
    saved = next(s for s in snaps.list_schedules() if s["share"] == "docs")
    assert saved["immutable_days"] == 45 and "time_lock_days" not in saved
    # a backup manager can't replace it, not even with Off
    assert client.put("/api/snapshots/schedules", json={**body, "time_lock_days": 0}, headers=key).status_code == 403


def test_picking_a_choice_replaces_it_with_a_time_lock(client, auth_headers, nas):
    _older_schedule(30)
    body = {"share": "docs", "every": "daily", "keep": 5, "time_lock_days": 30}
    assert client.put("/api/snapshots/schedules", json=body, headers=auth_headers).status_code == 200
    saved = next(s for s in snaps.list_schedules() if s["share"] == "docs")
    assert saved["immutable_days"] == 0 and saved["time_lock_days"] == 30
    name = snaps.take("docs", pal=nas)["name"]
    snap = next(s for s in nas.list_snapshots("tank") if s["name"] == name)
    assert snap["worm_mode"] == "compliance" and snap["retention_until"] == NOW + 30 * DAY
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        nas.delete_snapshot("tank", name, break_glass=True, reason="no")


def test_a_lock_asked_for_by_hand(client, auth_headers, nas, monkeypatch):
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: nas)
    url = "/api/storage/pools/tank/snapshots"
    key = _token(client, auth_headers, ["storage:admin"])
    lock = {"subvolume": "docs", "snapshot_name": "docs@by-hand", "worm_mode": "compliance", "retention_days": 30}
    assert client.post(url, json=lock, headers=key).status_code == 403  # an API key never asks for one
    assert client.post(url, json={**lock, "retention_days": 91}, headers=auth_headers).status_code == 400
    assert client.post(url, json={**lock, "worm_mode": "forever"}, headers=auth_headers).status_code == 400
    r = client.post(url, json=lock, headers=auth_headers)
    assert r.status_code == 200 and r.json()["worm_mode"] == "compliance"
    snapshot_locks.set_pool_days("tank", 7)  # none asked for: the pool's own setting
    r = client.post(url, json={"subvolume": "docs", "snapshot_name": "docs@plain"}, headers=key)
    assert r.status_code == 200 and r.json()["retention_until"] == NOW + 7 * DAY
    gov = {**lock, "snapshot_name": "docs@gov", "worm_mode": "governance", "retention_days": 5}
    assert client.post(url, json=gov, headers=key).json()["worm_mode"] == "governance"


def test_take_a_snapshot_gets_the_lock_too(client, auth_headers, nas, monkeypatch):
    monkeypatch.setattr("backend.api.backup.get_storage_platform", lambda: nas)
    monkeypatch.setattr(nas, "snapshot_pool_of", lambda share: "tank")
    snapshot_locks.set_pool_days("tank", 90)
    r = client.post(
        "/api/backup/snapshots", json={"subvol_name": "docs", "snapshot_name": "docs@m"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["result"]["retention_until"] == NOW + 90 * DAY


def test_outside_the_door_nothing_is_asked_of_it(nas, monkeypatch):
    calls = []
    monkeypatch.setattr(door, "inside", lambda: calls.append(1) or False)
    _locked(nas)
    assert calls  # the record is written by the web process itself
