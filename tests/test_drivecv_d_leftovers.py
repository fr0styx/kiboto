"""Drive Health leftovers (drivecv-d): the SSD limits the household sets (life left, data written),
a daily summary kept for a year's charts, and the replacement guide's take-out steps and rebuild
time. Nothing here reads or wakes a drive: sysfs is a folder of the test's own, the readings are
stored ones."""

import os
import time

import pytest

from backend import db, drive_wear_limits
from backend.hardware.pal.base import PoolMember, StoragePool
from backend.services import drive_check as dc
from backend.services import drive_health as dh
from backend.services import drive_replace_guide as rg
from tests.test_drive_health import NOW, RECENT_TEST, ata, nvme

DAY = 86400
FROZEN = 1_797_200_000  # a fixed "now" (December 2026), so no two clock reads differ


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return tmp_path


def judge(doc, wear=None):
    return dh.findings_for(dh.read_smartctl(doc), {}, RECENT_TEST, NOW, False, wear)


def codes(findings):
    return [f["code"] for f in findings]


# --- (1) SSD limits ------------------------------------------------------------------------------


def test_the_limits_default_to_what_drive_health_always_did(data_dir):
    assert drive_wear_limits.limits() == {"life_warn_pct": 20, "written_tb_warn": None}
    # NVMe from 80 % used, a SATA SSD at 20 % left: as before
    assert "nvme_wear" not in codes(judge(nvme(percentage_used=79)))
    assert "nvme_wear" in codes(judge(nvme(percentage_used=80)))
    assert "ssd_wear" in codes(judge(ata({231: ("SSD_Life_Left", 0, 20)}, rpm=0)))
    assert "ssd_wear" not in codes(judge(ata({231: ("SSD_Life_Left", 0, 21)}, rpm=0)))
    # no written-data warning unless one is set, however much was written
    assert "ssd_written" not in codes(judge(nvme(data_units_written=4_000_000_000)))


def test_saved_limits_are_kept_and_checked(data_dir):
    assert drive_wear_limits.save(30, 150) == {"life_warn_pct": 30, "written_tb_warn": 150}
    assert drive_wear_limits.limits() == {"life_warn_pct": 30, "written_tb_warn": 150}
    assert (data_dir / "drive_ssd_limits.json").exists()
    for life, tb in ((9, None), (51, None), (True, None), ("20", None), (20, 0), (20, 100_001), (20, 2.5)):
        with pytest.raises(ValueError):
            drive_wear_limits.save(life, tb)
    assert drive_wear_limits.save(10, None) == {"life_warn_pct": 10, "written_tb_warn": None}
    # a file with nonsense in it reads as the defaults, field by field
    (data_dir / "drive_ssd_limits.json").write_text('{"life_warn_pct": 99, "written_tb_warn": 500}')
    assert drive_wear_limits.limits() == {"life_warn_pct": 20, "written_tb_warn": 500}
    (data_dir / "drive_ssd_limits.json").write_text("[1, 2]")
    assert drive_wear_limits.limits() == drive_wear_limits.DEFAULTS


def test_an_unreadable_file_reads_as_the_defaults(data_dir, monkeypatch):
    def broken(*_a, **_kw):
        raise OSError("gone")

    monkeypatch.setattr(drive_wear_limits, "read_json", broken)
    assert drive_wear_limits.limits() == drive_wear_limits.DEFAULTS


def test_the_life_left_warning_follows_the_limit(data_dir):
    wear = {"life_warn_pct": 30, "written_tb_warn": None}
    worn = judge(nvme(percentage_used=72), wear)
    assert "nvme_wear" in codes(worn) and next(f for f in worn if f["code"] == "nvme_wear")["severity"] == "watch"
    assert "nvme_wear" not in codes(judge(nvme(percentage_used=69), wear))
    assert "ssd_wear" in codes(judge(ata({231: ("SSD_Life_Left", 0, 28)}, rpm=0), wear))
    # "Replace soon" stays where it was: past the rated life, or 10 % left on a SATA SSD
    assert judge(nvme(percentage_used=100), wear)[0]["severity"] == "soon"
    assert judge(ata({231: ("SSD_Life_Left", 0, 9)}, rpm=0), wear)[0]["severity"] == "soon"
    # assess() reads the saved limits by itself
    drive_wear_limits.save(30, None)
    v = dh.assess(dh.read_smartctl(nvme(percentage_used=72)), [], RECENT_TEST, now=NOW, careful=False)
    assert v["verdict"] == "watch"


def test_the_written_data_warning(data_dir):
    wear = {"life_warn_pct": 20, "written_tb_warn": 150}
    f = judge(nvme(data_units_written=400_000_000), wear)  # 204.8 TB
    hit = next(x for x in f if x["code"] == "ssd_written")
    assert hit["severity"] == "watch" and hit["params"] == {"tb": 204, "limit": 150}
    assert hit["detail"] == "204 TB written; your warning is at 150 TB."
    assert "ssd_written" not in codes(judge(nvme(data_units_written=200_000_000), wear))  # 102.4 TB
    # a SATA SSD counts its LBAs in attribute 241; a hard drive is never warned for what it wrote
    lbas = {241: ("Total_LBAs_Written", 400_000_000_000, 100)}  # 204.8 TB
    assert "ssd_written" in codes(judge(ata(lbas, rpm=0), wear))
    assert "ssd_written" not in codes(judge(ata(lbas, rpm=7200), wear))
    other_unit = {241: ("Host_Writes_32MiB", 400_000_000_000, 100)}
    assert "ssd_written" not in codes(judge(ata(other_unit, rpm=0), wear))
    assert dh.written_tb({"protocol": "ata", "rotation_rpm": 0}) is None


def test_the_limits_over_the_api(client, auth_headers, data_dir, monkeypatch):
    from backend.api import drives
    from backend.hardware import disks

    forgotten = []
    monkeypatch.setattr(drives, "_discover_disks", lambda: [{"dev": "sda"}, {"dev": "nvme0n1"}])
    monkeypatch.setattr(disks, "forget_smart_detail", forgotten.append)
    r = client.get("/api/drives/ssd-limits", headers=auth_headers)
    assert r.status_code == 200
    assert r.json() == {
        "life_warn_pct": 20,
        "written_tb_warn": None,
        "defaults": {"life_warn_pct": 20, "written_tb_warn": None},
    }
    r = client.put("/api/drives/ssd-limits", json={"life_warn_pct": 25, "written_tb_warn": 600}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["written_tb_warn"] == 600
    assert drive_wear_limits.limits() == {"life_warn_pct": 25, "written_tb_warn": 600}
    assert forgotten == ["sda", "nvme0n1"]  # every drive is judged again
    for bad in ({"life_warn_pct": 5}, {"life_warn_pct": 20, "written_tb_warn": 0}, {"written_tb_warn": 5}):
        assert client.put("/api/drives/ssd-limits", json=bad, headers=auth_headers).status_code == 422
    # the module's own check stands behind the model's
    monkeypatch.setattr(drive_wear_limits, "save", lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("no")))
    r = client.put("/api/drives/ssd-limits", json={"life_warn_pct": 20}, headers=auth_headers)
    assert r.status_code == 400


def test_only_a_storage_admin_may_change_the_limits(client):
    from backend.api import drives

    assert client.get("/api/drives/ssd-limits").status_code in (401, 403)
    assert client.put("/api/drives/ssd-limits", json={"life_warn_pct": 20}).status_code in (401, 403)
    scopes = {}
    for route in drives.router.routes:
        if getattr(route, "path", "") == "/drives/ssd-limits":
            for dep in route.dependant.dependencies:
                req = getattr(dep.call, "required_scopes", None)
                if req:
                    scopes[next(iter(route.methods))] = set(req)
    assert scopes == {"GET": {"storage:read", "system:view"}, "PUT": {"storage:admin"}}


# --- (2) a daily summary for a year ---------------------------------------------------------------


@pytest.fixture
def history_db(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: float(FROZEN))  # one clock for the test and the store
    db.init_db()
    monkeypatch.setattr(db, "_SMART_STORED", {})
    monkeypatch.setattr(db, "_SMART_PRUNED", {})
    monkeypatch.setattr(db, "_SERIAL_AT", {})
    monkeypatch.setattr(db, "_ATTRS_STORED", {})


def test_each_day_keeps_its_lowest_and_highest_reading(history_db):
    now = int(time.time())
    day0 = now // DAY * DAY - 3 * DAY  # three days ago, from midnight UTC
    for i, temp in enumerate((36.0, 41.5, 33.0, 39.0)):
        db.log_smart_metrics(day0 + 3600 + i * 700, "dcvd0", temp, {"nvme_used": 7, "tbw_tb": 41.2 + i})
    db.log_smart_metrics(day0 + DAY + 600, "dcvd0", None, {"nvme_used": 8})  # no temperature that day
    rows = db.get_smart_daily("dcvd0", 365)
    assert [r["ts"] for r in rows] == [day0 + DAY // 2, day0 + DAY + DAY // 2]
    assert (rows[0]["temp_min"], rows[0]["temp_max"], rows[0]["wear"], rows[0]["written_tb"]) == (33.0, 41.5, 7, 44.2)
    assert (rows[1]["temp_min"], rows[1]["temp_max"], rows[1]["wear"]) == (None, None, 8)
    assert db.get_smart_daily("nothing-here", 365) == []


def test_the_summary_is_kept_400_days_and_follows_the_drive(history_db):
    now = int(time.time())
    db.log_smart_metrics(now - 420 * DAY, "dcvd1", 30.0, {}, serial="DCVD-ONE")
    db.log_smart_metrics(now - 200 * DAY, "dcvd1", 31.0, {}, serial="DCVD-ONE")
    assert len(db.get_smart_daily("dcvd1", 500)) == 2
    db._SMART_PRUNED.clear()
    db.log_smart_metrics(now, "dcvd1", 32.0, {}, serial="DCVD-ONE")  # the hourly prune runs
    assert [r["temp_max"] for r in db.get_smart_daily("dcvd1", 500)] == [31.0, 32.0]
    # the drive comes back under another device name: its year comes with it
    db.log_smart_metrics(now + 60, "dcvd2", 40.0, {}, serial="DCVD-ONE")
    assert [r["temp_max"] for r in db.get_smart_daily("dcvd2", 365)] == [31.0, 40.0]
    assert db.get_smart_daily("dcvd1", 365) == []


def test_a_sata_ssd_wear_comes_from_its_life_left_value(history_db):
    now = int(time.time())
    db.log_smart_metrics(now, "dcvd3", 30.0, {}, serial="DCVD-SATA")
    rows = [{"attr": "5", "raw": 0, "value": 100}, {"attr": "231", "raw": 0, "value": 83}]
    assert db.log_smart_attributes(now, "DCVD-SATA", rows)
    assert db.get_smart_daily("dcvd3", 365)[-1]["wear"] == 17
    # a drive without a life-left value, or not known by its serial, changes nothing
    assert db._life_left([{"attr": "5", "value": 100}]) is None
    db.note_daily_wear(now, "NOBODY", 50)
    db.note_daily_wear(now, "", 50)
    assert db.get_smart_daily("dcvd3", 365)[-1]["wear"] == 17


def test_a_failed_store_is_only_logged(history_db, monkeypatch):
    def broken():
        raise db.sqlite3.Error("locked")

    monkeypatch.setattr(db, "history_session", broken)
    db.note_daily_wear(int(time.time()), "DCVD-SATA", 20)
    assert db.get_smart_daily("dcvd3", 365) == []


def test_daily_view_draws_highs_lows_wear_and_written():
    daily = [
        {"ts": NOW - 2 * DAY, "temp_min": 30.0, "temp_max": 40.0, "wear": 5, "written_tb": 10.0},
        {"ts": NOW - DAY, "temp_min": 32.0, "temp_max": 44.0, "wear": 6, "written_tb": None},
        {"ts": NOW, "temp_min": None, "temp_max": None, "wear": None, "written_tb": 11.0},
    ]
    recent = {"counters": {"crc_errors": {"points": [(NOW, 2)], "first": 0, "last": 2}}}
    v = dh.daily_view(daily, recent)
    assert v["daily"] is True and v["samples"] == 3 and v["days"] == 2.0
    assert v["temp"]["points"] == [(NOW - 2 * DAY, 40.0), (NOW - DAY, 44.0)]
    assert v["temp"]["low"] == [(NOW - 2 * DAY, 30.0), (NOW - DAY, 32.0)]
    assert (v["temp"]["min"], v["temp"]["max"], v["temp"]["avg"], v["temp"]["now"]) == (30.0, 44.0, 36.5, 44.0)
    assert v["wear"] == [(NOW - 2 * DAY, 5), (NOW - DAY, 6)] and v["written"] == [(NOW - 2 * DAY, 10.0), (NOW, 11.0)]
    assert v["counters"] == recent["counters"]
    assert dh.daily_view([], {})["temp"] is None


def test_the_history_route_answers_a_year_from_the_summary(client, auth_headers, monkeypatch):
    import backend.db as dbm

    asked = {}

    def daily(dev, days):
        asked["daily"] = (dev, days)
        return [{"ts": NOW, "temp_min": 30.0, "temp_max": 41.0, "wear": None, "written_tb": None}]

    def samples(dev, days=45, bucket_secs=0):
        asked.setdefault("samples", []).append(days)
        return []

    monkeypatch.setattr(dbm, "get_smart_daily", daily)
    monkeypatch.setattr(dbm, "get_smart_history_samples", samples)
    r = client.get("/api/drives/history?dev=sda&days=365", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["days"] == 365 and body["history"]["daily"] is True and body["history"]["temp"]["max"] == 41.0
    assert asked == {"daily": ("sda", 365), "samples": [90]}
    # more than a year is a year; 90 days or less stays on the full readings
    assert client.get("/api/drives/history?dev=sda&days=900", headers=auth_headers).json()["days"] == 365
    r = client.get("/api/drives/history?dev=sda&days=90", headers=auth_headers).json()
    assert "daily" not in r["history"]


# --- (3) the replacement guide: taking it out, and the rebuild's time ------------------------------


@pytest.fixture
def sysfs(tmp_path, monkeypatch):
    """/sys of the test's own: block/<dev> links into devices/, where each port says removable or fixed."""
    root = tmp_path / "sys"
    devices = root / "devices" / "pci0000:00"
    (root / "block").mkdir(parents=True)

    def drive(name, port_word=None, rotational="1", size_sectors=15625000000):
        port = devices / f"port-{name}"
        dev = port / "host" / "target" / "block" / name
        (dev / "queue").mkdir(parents=True)
        (dev / "queue" / "rotational").write_text(rotational)
        (dev / "size").write_text(str(size_sectors))
        if port_word:
            (port / "removable").write_text(port_word + "\n")
        (devices / "removable").write_text("unknown\n")
        os.symlink(dev, root / "block" / name)

    monkeypatch.setattr(dc, "HOST_SYS", str(root))
    return drive


def test_hot_swap_only_where_the_host_says_so(sysfs):
    sysfs("sda", "removable")
    sysfs("sdb", "fixed")
    sysfs("sdc")
    sysfs("nvme0n1", "removable", rotational="0")
    assert rg.hot_swap_said("sda") is True
    assert rg.hot_swap_said("sdb") is False
    assert rg.hot_swap_said("sdc") is None
    assert rg.hot_swap_said("sdz") is None  # not there: nothing said
    bay = {"kind": "bay", "slot": 2}
    assert rg.take_out("sda", bay) == {"how": "hot_swap", "host_says": True}
    assert rg.take_out("sdb", bay) == {"how": "power_off", "host_says": False}
    assert rg.take_out("sdc", None) == {"how": "power_off", "host_says": None}
    # an M.2 drive comes out after a shutdown, whatever its slot says
    assert rg.take_out("nvme0n1", {"kind": "m2", "slot": 1}) == {"how": "power_off", "host_says": True}


def _pool(profile, kind="zfs_pool", fs="zfs", devices=("sda", "sdb"), used=0):
    return StoragePool(
        id="tank",
        name="Tank",
        pool_type=kind,
        fs_type=fs,
        fs_profile=profile,
        used_bytes=used,
        members=[PoolMember(name=d, device=d) for d in devices],
    )


@pytest.fixture
def no_tests(monkeypatch):
    import backend.db as dbm

    runs = {}
    monkeypatch.setattr(dbm, "get_smart_test_history", lambda dev=None, limit=20: runs.get(dev, []))
    monkeypatch.setattr(dc, "drives", lambda: [{"dev": d, "role": "data"} for d in ("sda", "sdb", "sdc", "sdd")])
    return runs


def test_what_the_new_drive_is_filled_with():
    size = 8_000_000_000_000
    assert rg._rebuild_bytes(_pool("mirror", used=5_000_000_000_000), size) == 5_000_000_000_000
    # btrfs raid1 over four drives: every block twice, so each drive holds half the used space
    four = ("sda", "sdb", "sdc", "sdd")
    assert rg._rebuild_bytes(_pool("raid1", "btrfs_raid", "btrfs", four, 6e12), size) == 3_000_000_000_000
    # raidz1 over four drives: the data over the three that are not parity
    assert rg._rebuild_bytes(_pool("raidz1", devices=four, used=9e12), size) == 3_000_000_000_000
    # an md array or an Unraid parity array copies every sector; an unknown fill counts the whole drive
    assert rg._rebuild_bytes(_pool("raid1", "md_raid1", "xfs", used=1e12), size) == size
    assert rg._rebuild_bytes(_pool("parity-1", "unraid_array", "xfs", four, 1e12), size) == size
    assert rg._rebuild_bytes(_pool("mirror", used=0), size) == size
    assert rg._rebuild_bytes(_pool("mirror", used=12e12), size) == size  # never more than the drive


def test_the_rebuild_time_from_the_last_timed_full_check(sysfs, no_tests, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: float(FROZEN))
    sysfs("sda")
    sysfs("sdb")
    now = time.time()
    # sdb (8 TB) read whole in 12.5 h: 177.8 MB/s
    no_tests["sdb"] = [
        {"test_type": "long", "passed": True, "duration_sec": 45000, "ts": now - 30 * DAY},
        {"test_type": "short", "passed": True, "duration_sec": 120, "ts": now - DAY},
        {"test_type": "long", "passed": False, "duration_sec": 90000, "ts": now - 2 * DAY},
        {"test_type": "long", "passed": True, "duration_sec": 100, "ts": now - 3 * DAY},  # too short to say
    ]
    no_tests["sda"] = [{"test_type": "extended", "passed": True, "duration_sec": 60000, "ts": now - 400 * DAY}]
    est = rg.rebuild_estimate(_pool("mirror", used=4e12), "sda", 8_000_000_000_000)
    assert est["basis"] == "check" and est["bytes"] == 4_000_000_000_000
    assert est["low_s"] == 22500 and est["high_s"] == 45000  # 6.25 h to 12.5 h


def test_the_rebuild_time_from_the_usual_speed(sysfs, no_tests):
    sysfs("sda")
    sysfs("sdf", rotational="0")
    sysfs("nvme0n1", rotational="0")
    hdd = rg.rebuild_estimate(_pool("mirror", used=4e12), "sda", 8_000_000_000_000)
    assert hdd == {"low_s": 20000, "high_s": 50000, "bytes": 4_000_000_000_000, "basis": "usual"}
    ssd = rg.rebuild_estimate(_pool("mirror", devices=("sdf", "sdg"), used=9e11), "sdf", 2_000_000_000_000)
    assert (ssd["low_s"], ssd["high_s"]) == (2000, 4500)
    nv = rg.rebuild_estimate(_pool("raid1", "btrfs_raid", "btrfs", ("nvme0n1", "nvme1n1"), 3e12), "nvme0n1", 4e12)
    assert (nv["low_s"], nv["high_s"]) == (2000, 7500)
    # nothing to rebuild from: no estimate
    assert rg.rebuild_estimate(None, "sda", 8e12) is None
    assert rg.rebuild_estimate(_pool("single", "single", devices=("sda",), used=1e12), "sda", 8e12) is None
    assert rg.rebuild_estimate(_pool("raid1", "md_raid1", "xfs", used=1e12), "sda", 0) is None


def test_the_guide_carries_both(monkeypatch):
    """build() adds the take-out and the estimate to what it already says (the rest is test_drive_replace_guide's)."""
    import types

    from backend.hardware import pal_storage
    from backend.hardware.pal.base import PlatformType

    pool = _pool("mirror", used=4e12)
    adapter = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False
        ),
        list_pools=lambda: [pool],
        replace_plan=lambda _pid: {"drives": [], "progress": {}, "used": []},
    )
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(dc, "kernel_name", lambda dev, *_a, **_kw: dev)
    monkeypatch.setattr(dc, "size_bytes", lambda dev: 8_000_000_000_000)
    monkeypatch.setattr(dc, "in_use", lambda dev: "pool")
    monkeypatch.setattr(dc, "parts", lambda dev: [dev])
    monkeypatch.setattr(dc, "drives", lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdb", "role": "data"}])
    monkeypatch.setattr(rg.drive_write_pass, "identity", lambda dev: {"serial": "S-A", "model": "Old"})
    monkeypatch.setattr(rg, "bay_of", lambda dev: {"kind": "bay", "slot": 2, "label": "", "mapped": True})
    monkeypatch.setattr(rg, "hot_swap_said", lambda dev: True)
    monkeypatch.setattr(rg, "_measured_rate", lambda devs: None)
    monkeypatch.setattr(rg, "_kind", lambda name: "hdd")
    guide = rg.build("sda")
    assert guide["take_out"] == {"how": "hot_swap", "host_says": True}
    assert guide["rebuild"]["basis"] == "usual" and guide["rebuild"]["high_s"] == 50000
