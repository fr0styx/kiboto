"""A11-QA-8: an mdadm drive taken out of use (mdadm --fail, then --remove) leaves /proc/mdstat, so it
is never an OFFLINE member. Its guide record still makes it the "out of use" warning (bay, model,
since) and the pool's alert still says a drive was taken out on purpose."""

import time

from backend.hardware.pal.base import PoolMember, StoragePool

SINCE = 1_800_000_000.0
AT = time.strftime("%H:%M", time.localtime(SINCE))
WHERE = {"sdb": {"bay": 2, "m2": False, "model": "WDC WD40EFRX"}}


def _md(*members, status="DEGRADED", each="OK"):
    parts = [PoolMember(name=f"{dev}1", device=dev, id=serial, status=each) for dev, serial in members]
    return StoragePool(
        id="md0", name="Primary Storage Array (RAID1)", pool_type="md_raid1", status=status, members=parts
    )


def _items(pool, records):
    from backend.services import pool_alerts

    return pool_alerts.problems([pool], {}, records, lambda dev: WHERE.get(dev), SINCE + 600)


def test_a_removed_md_member_with_a_record_is_the_out_of_use_warning(monkeypatch):
    from backend.services import pool_alerts, status_summary

    records = {"SB": {"pool": "md0", "dev": "sdb", "since": SINCE}}
    items = _items(_md(("sda", "SA")), records)
    by_kind = {i["kind"]: i for i in items}
    assert sorted((i["kind"], i["level"]) for i in items) == [
        ("drive_out_of_use", "warning"),
        ("pool_degraded", "critical"),
    ]
    out = by_kind["drive_out_of_use"]
    assert (out["subject"], out["detail"], out["dev"], out["serial"], out["bay"]) == (
        "Bay 2 (WDC WD40EFRX)",
        AT,
        "sdb",
        "SB",
        2,
    )
    assert by_kind["pool_degraded"]["because"] == "out_of_use"
    assert pool_alerts._text(by_kind["pool_degraded"])[0].endswith("because a drive was taken out of use")
    # its Open link goes to the guide, as for a ZFS drive taken out of use
    monkeypatch.setattr(pool_alerts, "current", lambda max_age=0, now=None, **_kw: items)
    assert {i["kind"]: i["open"] for i in status_summary._pools()}["drive_out_of_use"] == "drives/out"


def test_a_record_whose_drive_is_still_a_member_or_another_pools_is_not_out_of_use():
    still_there = _items(_md(("sda", "SA"), ("sdb", "SB")), {"SB": {"pool": "md0", "dev": "sdb", "since": SINCE}})
    assert [i["kind"] for i in still_there] == ["pool_degraded"]
    assert "because" not in still_there[0]
    other_pool = _items(_md(("sda", "SA")), {"SB": {"pool": "md1", "dev": "sdb", "since": SINCE}})
    assert [i["kind"] for i in other_pool] == ["pool_degraded"]


def test_drives_left_in_the_array_are_not_called_failed_for_its_state():
    """A member the drive list doesn't know carries the array's "DEGRADED": with the gap explained
    by the record it is no failed drive; without a record it stays today's critical alert."""
    records = {"SB": {"pool": "md0", "dev": "sdb", "since": SINCE}}
    explained = _items(_md(("sda", "SA"), each="DEGRADED"), records)
    assert sorted(i["kind"] for i in explained) == ["drive_out_of_use", "pool_degraded"]
    unexplained = _items(_md(("sda", "SA"), each="DEGRADED"), {})
    assert sorted(i["kind"] for i in unexplained) == ["disk_disabled", "pool_degraded"]


def test_a_healthy_md_pool_with_an_old_record_says_nothing():
    """The replacement went in and the array rebuilt: no warning about a drive no longer missing."""
    items = _items(_md(("sda", "SA"), ("sdc", "SC"), status="HEALTHY"), {"SB": {"pool": "md0", "dev": "sdb"}})
    assert items == []


def test_a_zfs_pool_missing_the_recorded_member_keeps_todays_alerts():
    """Only mdadm removes the member: on ZFS a record without its OFFLINE member says nothing new."""
    pool = StoragePool(
        id="tank",
        name="tank",
        pool_type="zfs_pool",
        fs_type="zfs",
        status="DEGRADED",
        members=[PoolMember(name="sda", device="sda", id="SA", status="ONLINE")],
    )
    items = _items(pool, {"SB": {"pool": "tank", "dev": "sdb", "since": SINCE}})
    assert [i["kind"] for i in items] == ["pool_degraded"]
