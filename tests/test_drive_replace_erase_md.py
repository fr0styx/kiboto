"""Replace a drive: who each drive is, erasing a used one that nothing uses (with its serial typed),
mdadm arrays, and the alert when the rebuild has finished (hardware/pal/drive_replace.py)."""

import json
from types import SimpleNamespace

import pytest

from backend.hardware.pal import drive_replace as dr

DETAIL = """/dev/md0:
           Version : 1.2
        Raid Level : raid1
        Array Size : 1953382400 (1862.89 GiB 2000.26 GB)
     Used Dev Size : 1953382400 (1862.89 GiB 2000.26 GB)
             State : clean, degraded, recovering
    Rebuild Status : 37% complete

    Number   Major   Minor   RaidDevice State
       0       8       17        0      active sync   /dev/sdb1
       -       0        0        1      removed
       2       8       33        -      faulty   /dev/sdc1
       3       8       49        1      spare rebuilding   /dev/sdd1
"""


def test_mdadm_detail_is_read():
    d = dr.md_detail(DETAIL)
    assert d["level"] == "raid1" and d["used_bytes"] == 1953382400 * 1024
    assert [(m["slot"], m["state"], m["path"]) for m in d["members"]] == [
        ("0", "ONLINE", "/dev/sdb1"),
        ("1", "MISSING", ""),
        ("-", "FAULTY", "/dev/sdc1"),
        ("1", "REBUILDING", "/dev/sdd1"),
    ]
    assert d["progress"] == {"running": True, "percent": 37.0}


TREE = {
    "blockdevices": [
        {
            "name": "sda",
            "path": "/dev/sda",
            "size": 500,
            "type": "disk",
            "serial": "SYS1",
            "model": "Boot",
            "children": [
                {
                    "name": "sda1",
                    "path": "/dev/sda1",
                    "size": 400,
                    "type": "part",
                    "fstype": "btrfs",
                    "mountpoint": "/",
                    "uuid": "u-root",
                }
            ],
        },
        {
            "name": "sdb",
            "path": "/dev/sdb",
            "size": 4000,
            "type": "disk",
            "serial": "OLDNAS",
            "model": "WD Red",
            "children": [
                {"name": "sdb1", "path": "/dev/sdb1", "size": 3900, "type": "part", "fstype": "ext4", "uuid": "u-old"}
            ],
        },
        {
            "name": "sdc",
            "path": "/dev/sdc",
            "size": 4000,
            "type": "disk",
            "serial": "MIRROR2",
            "children": [
                {"name": "sdc1", "path": "/dev/sdc1", "size": 3900, "type": "part", "fstype": "btrfs", "uuid": "u-root"}
            ],
        },
        {
            "name": "sdd",
            "path": "/dev/sdd",
            "size": 4000,
            "type": "disk",
            "serial": "INMD",
            "children": [
                {"name": "sdd1", "path": "/dev/sdd1", "size": 3900, "type": "part", "fstype": "linux_raid_member"}
            ],
        },
        {"name": "sde", "path": "/dev/sde", "size": 4000, "type": "disk", "serial": "INZFS", "fstype": "zfs_member"},
        {"name": "sdf", "path": "/dev/sdf", "size": 4000, "type": "disk", "serial": "LVM", "fstype": "LVM2_member"},
        {
            "name": "sdg",
            "path": "/dev/sdg",
            "size": 4000,
            "type": "disk",
            "serial": "",
            "children": [
                {
                    "name": "sdg1",
                    "path": "/dev/sdg1",
                    "size": 3900,
                    "type": "part",
                    "fstype": "crypto_LUKS",
                    "children": [{"name": "c", "path": "/dev/mapper/c", "type": "crypt"}],
                }
            ],
        },
        {"name": "sdh", "path": "/dev/sdh", "size": 4000, "type": "disk", "serial": "", "fstype": "ntfs"},
        {"name": "sdi", "path": "/dev/sdi", "size": 4000, "type": "disk", "serial": "EMPTY"},
    ]
}


def _run(calls=None, zpool="  /dev/sde  ONLINE"):
    calls = [] if calls is None else calls

    def run(cmd):
        calls.append(cmd)
        if cmd[0] == "lsblk":
            return 0, json.dumps(TREE), ""
        if cmd[:2] == ["zpool", "status"]:
            return 0, zpool, ""
        return 0, "", ""

    return run, calls


def test_only_drives_nothing_uses_are_offered_for_erasing(monkeypatch):
    real_open = open

    def fake_open(path, *a, **k):
        if path == "/proc/mdstat":
            from io import StringIO

            return StringIO("md0 : active raid1 sdd1[1] sdx1[0]\n")
        if path == "/proc/swaps":
            from io import StringIO

            return StringIO("Filename Type\n")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", fake_open)
    run, _ = _run()
    used = {d["path"]: d for d in dr.used_drives(run)}
    # the system disk (mounted), a member of the mounted btrfs pool, an array member, a ZFS member,
    # LVM, an unlocked encrypted drive and an empty drive are never offered
    assert set(used) == {"/dev/sdb", "/dev/sdh"}
    assert used["/dev/sdb"]["confirm"] == "OLDNAS" and used["/dev/sdb"]["holds"] == ["ext4"]
    assert used["/dev/sdh"]["confirm"] == "sdh"  # no serial: its name


def test_erase_needs_the_serial_typed_and_wipes_partitions_then_the_drive(monkeypatch):
    monkeypatch.setattr(dr, "_in_use_names", lambda run: (set(), set()))
    run, calls = _run()
    with pytest.raises(dr.ReplaceError) as e:
        dr.erase("/dev/sdb", "oldnas", run)
    assert e.value.key == "confirm"
    with pytest.raises(dr.ReplaceError) as e:
        dr.erase("/dev/sda", "SYS1", run)  # the system disk: in use
    assert e.value.key == "not_erasable"
    calls.clear()
    assert dr.erase("/dev/sdb", " OLDNAS ", run) == {"erased": True, "path": "/dev/sdb"}
    wipes = [c for c in calls if c[0] == "wipefs"]
    assert wipes == [["wipefs", "-a", "/dev/sdb1"], ["wipefs", "-a", "/dev/sdb"]]


def test_a_refused_wipe_is_said(monkeypatch):
    monkeypatch.setattr(dr, "_in_use_names", lambda run: (set(), set()))
    base, _ = _run()

    def run(cmd):
        if cmd[:2] == ["wipefs", "-a"] and cmd[2] == "/dev/sdh":
            return 1, "", "wipefs: error: /dev/sdh: probing initialization failed: Device or resource busy"
        return base(cmd)

    with pytest.raises(dr.ReplaceError) as e:
        dr.erase("/dev/sdh", "sdh", run)
    assert "busy" in str(e.value)


def _md_run(detail=DETAIL, calls=None):
    calls = [] if calls is None else calls

    def run(cmd):
        calls.append(cmd)
        if cmd[:2] == ["mdadm", "--detail"]:
            return 0, detail, ""
        if cmd[0] == "lsblk":
            return (
                0,
                json.dumps(
                    {
                        "blockdevices": [
                            {
                                "name": "sdb",
                                "path": "/dev/sdb",
                                "size": 2_100_000_000_000,
                                "type": "disk",
                                "serial": "A1",
                                "model": "Red",
                                "children": [
                                    {
                                        "name": "sdb1",
                                        "path": "/dev/sdb1",
                                        "size": 2_000_000_000_000,
                                        "type": "part",
                                        "fstype": "linux_raid_member",
                                        "uuid": "md",
                                    }
                                ],
                            },
                            {
                                "name": "sdz",
                                "path": "/dev/sdz",
                                "size": 2_100_000_000_000,
                                "type": "disk",
                                "serial": "NEW",
                            },
                        ]
                    }
                ),
                "",
            )
        return 0, "", ""

    return run, calls


def test_an_mdadm_mirror_offers_a_rebuild_with_who_each_drive_is(monkeypatch):
    monkeypatch.setattr(dr, "_in_use_names", lambda run: (set(), set()))
    calm = (
        DETAIL.replace("    Rebuild Status : 37% complete\n", "")
        .replace("clean, degraded, recovering", "clean, degraded")
        .replace("       3       8       49        1      spare rebuilding   /dev/sdd1\n", "")
    )
    run, _ = _md_run(calm)
    pool = SimpleNamespace(id="md0", pool_type="md_raid1", fs_type="ext4", mountpoint="/mnt/md0")
    p = dr.plan(pool, run)
    assert p["fs"] == "md" and p["can"] is True and p["progress"]["running"] is False
    assert not p["rebuilt"]
    repaired = calm.replace("clean, degraded", "clean").replace("removed", "active sync /dev/sdz")
    assert dr.plan(pool, _md_run(repaired)[0])["rebuilt"]
    first = p["members"][0]
    assert first["id"] == "/dev/sdb1" and first["serial"] == "A1" and first["model"] == "Red"
    # spares and a failed drive with no slot are not members to replace
    assert [m["state"] for m in p["members"]] == ["ONLINE", "MISSING"]
    assert [d["path"] for d in p["drives"]] == ["/dev/sdz"]


def test_mdadm_start_copies_a_working_drive_and_removes_a_failed_one(monkeypatch):
    monkeypatch.setattr(dr, "by_id", lambda path, root="/dev/disk/by-id": path)
    for state, want in (
        (
            "ONLINE",
            [
                ["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdz"],
                ["mdadm", "--manage", "/dev/md0", "--replace", "/dev/sdb1", "--with", "/dev/sdz"],
            ],
        ),
        (
            "FAULTY",
            [
                ["mdadm", "--manage", "/dev/md0", "--remove", "/dev/sdb1"],
                ["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdz"],
            ],
        ),
        ("MISSING", [["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdz"]]),
    ):
        calls = []
        dr._md_start(
            "/dev/md0",
            {"id": "/dev/sdb1", "state": state},
            "/dev/sdz",
            lambda c, calls=calls: calls.append(c) or (0, "", ""),
        )
        assert calls == want, state


def test_a_refused_mdadm_step_is_said():
    with pytest.raises(dr.ReplaceError) as e:
        dr._md_start(
            "/dev/md0",
            {"id": "slot:1", "state": "MISSING"},
            "/dev/sdz",
            lambda c: (1, "", "mdadm: add new device failed"),
        )
    assert "add new device failed" in str(e.value)


def test_md_names_and_one_level_arrays():
    assert dr._md_device(SimpleNamespace(id="md127", pool_type="md_raid5")) == "/dev/md127"
    assert dr._md_device(SimpleNamespace(id="md0;rm", pool_type="md_raid1")) == ""
    assert dr._md_device(SimpleNamespace(id="tank", pool_type="zfs_mirror")) == ""
    run, _ = _md_run(DETAIL.replace("raid1", "raid0"))
    p = dr.plan(SimpleNamespace(id="md0", pool_type="md_raid0", fs_type="ext4", mountpoint="/m"), run)
    assert p["why"] == "no_copy" and p["can"] is False


def test_the_end_of_a_rebuild_is_told_once(monkeypatch):
    sent = []
    plans = iter([{"progress": {"running": True}}, {"progress": {"running": False}, "rebuilt": True}])

    class Now:
        def __init__(self, target, name, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(dr.threading, "Thread", Now)
    dr.tell_when_rebuilt("tank", lambda: next(plans), sent.append, sleep=lambda s: None)
    assert sent == ["tank"]
    failing = []

    def broken():
        raise OSError("door gone")

    dr.tell_when_rebuilt("tank", broken, failing.append, sleep=lambda s: None)
    for stopped in ({"why": "no_status"}, {"progress": {"running": False}, "rebuilt": False}):
        dr.tell_when_rebuilt("tank", lambda plan=stopped: plan, failing.append, sleep=lambda s: None)

    def gone():
        raise LookupError("pool removed")

    dr.tell_when_rebuilt("tank", gone, failing.append, sleep=lambda s: None)
    monkeypatch.setattr(dr, "_in_use_names", lambda run: (set(), set()))
    pool = SimpleNamespace(id="md0", pool_type="md_raid1", fs_type="ext4", mountpoint="/mnt/md0")
    old = (
        DETAIL.replace("    Rebuild Status : 37% complete\n", "")
        .replace("clean, degraded, recovering", "clean")
        .replace("removed", "active sync /dev/sdx")
        .replace("1      spare rebuilding   /dev/sdd1", "-      spare   /dev/sdz")
    )
    spare = dr.plan(pool, _md_run(old)[0])
    assert spare["rebuilt"] and spare["spares"] == ["/dev/sdz"]
    active = dr.plan(
        pool, _md_run(old.replace("/dev/sdx", "/dev/sdz").replace("spare   /dev/sdz", "spare   /dev/sdx"))[0]
    )
    for final, expected_notifications in [({"why": "no_status"}, []), (active, ["md0"])]:
        reports = iter([spare, final])
        notices = []
        dr.tell_when_rebuilt("md0", reports.__next__, notices.append, sleep=lambda _: None, expected="/dev/sdz")
        assert notices == expected_notifications
    assert failing == []  # no answer or no positive evidence: nothing told


def test_the_route_tells_through_notifications(monkeypatch):
    from backend.api import storage as api
    from backend.hardware.pal import drive_replace

    seen = {}
    monkeypatch.setattr(
        drive_replace,
        "tell_when_rebuilt",
        lambda pool, plan_of, tell, expected: seen.update(tell=tell, pool=pool, expected=expected),
    )
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **k: seen.update(text=k["text"]))
    api._tell_when_rebuilt("tank", "/dev/sdz")
    assert seen["expected"] == "/dev/sdz"
    seen["tell"]("tank")
    assert seen["pool"] == "tank" and seen["text"]["title_key"] == "alert.rebuild_done.title"


def test_the_erase_route_says_why_and_logs_success(monkeypatch):
    from fastapi import HTTPException

    from backend.api import storage as api

    class Plat:
        def __init__(self, res):
            self.res = res

        def erase_drive(self, path, confirm):
            return self.res

    logged = []
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **k: logged.append(a[0]))
    who = SimpleNamespace(user_id=1, username="admin")
    req = SimpleNamespace(client=SimpleNamespace(host="192.0.2.5"))
    monkeypatch.setattr(api, "get_storage_platform", lambda: Plat({"erased": False, "message": "in use"}))
    with pytest.raises(HTTPException) as e:
        api.erase_drive(api.DriveEraseRequest(path="/dev/sdb", confirm="X"), req, who)
    assert e.value.status_code == 409 and "in use" in e.value.detail
    monkeypatch.setattr(api, "get_storage_platform", lambda: Plat({"erased": True, "path": "/dev/sdb"}))
    assert api.erase_drive(api.DriveEraseRequest(path="/dev/sdb", confirm="X"), req, who)["erased"] is True
    assert logged == ["storage.drive_erase"]


def test_the_door_takes_only_a_drive_path():
    from backend.services import host_door

    host_door._a_whole_drive({"path": "/dev/sdb"})
    for bad in ("/etc/passwd", "/dev/../etc/shadow", "-rf", "/dev/sdb;ls"):
        with pytest.raises(ValueError):
            host_door._a_whole_drive({"path": bad})
    assert host_door.OPERATIONS["storage.erase_drive"].args == {"path": host_door.TEXT, "confirm": host_door.TEXT}


def test_a_spare_in_a_degraded_array_is_a_rebuild_about_to_start():
    added = """        Raid Level : raid1
     Used Dev Size : 613376 (599.00 MiB 628.10 MB)
             State : clean, degraded

    Number   Major   Minor   RaidDevice State
       0       7        0        0      active sync   /dev/loop0
       -       0        0        1      removed
       2       7        2        -      spare   /dev/loop2
"""
    assert dr.md_detail(added)["progress"] == {"running": True, "percent": None}
    done = (
        added.replace("clean, degraded", "clean")
        .replace("removed", "active sync   /dev/loop2")
        .replace("       2       7        2        -      spare   /dev/loop2\n", "")
    )
    assert dr.md_detail(done)["progress"]["running"] is False
