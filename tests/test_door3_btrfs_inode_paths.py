"""feat-btrfs-path (door3-1): a btrfs file the kernel names only by its subvolume id and inode number
(a read whose checksum failed on every copy, or a check's report it could not resolve) is named
through the host door's storage.btrfs_inode_paths, on an administrator's listing of a pool whose
drives are awake. The door looks up the pool and the subvolume itself; nothing real is run here."""

import time

import pytest

from backend.hardware.pal import base, btrfs_subvolumes
from backend.services import damaged_files, host_door, pool_alerts

LIST = (
    "ID 257 gen 9 parent 5 top level 5 parent_uuid - received_uuid - uuid 1111 path @shares/Documents\n"
    "ID 300 gen 9 parent 5 top level 5 parent_uuid - received_uuid - uuid 2222 path ../escape\n"
)
WHEN = "Mon Dec 21 10:00:00 2026"
AT = time.mktime(time.strptime(WHEN, "%a %b %d %H:%M:%S %Y"))
CSUM = "[{w}] BTRFS warning (device sdb1): csum failed root {r} ino {i} off {o} csum 0x1 expected csum 0x2 mirror {m}"
UNNAMED = (
    "[{w}] BTRFS warning (device sdb1): checksum error at logical 4096 on dev /dev/sdb1, physical 4096, "
    "root {r}, inode {i}, offset 0: path resolving failed with ret=-75"
)


def _runner(answers):
    asked = []

    def do(cmd):
        asked.append(cmd)
        for start, answer in answers.items():
            if cmd[: len(start)] == list(start):
                return answer
        return 1, "", "no"

    return do, asked


def test_the_door_names_a_file_in_the_top_subvolume():
    do, asked = _runner({("btrfs", "inspect-internal"): (0, "/mnt/pool1/Photos/a.jpg\n/mnt/pool1/Photos/b.jpg\n", "")})
    got = btrfs_subvolumes.inode_paths_here("pool1", 5, 257, do=do, resolver=lambda _p: "/mnt/pool1")
    assert got == {"pool_id": "pool1", "paths": ["/mnt/pool1/Photos/a.jpg", "/mnt/pool1/Photos/b.jpg"]}
    assert asked == [["btrfs", "inspect-internal", "inode-resolve", "257", "/mnt/pool1"]]


def test_a_subvolume_is_placed_from_the_pools_own_list():
    found = "/mnt/pool1/@shares/Documents/tax 2025.pdf\n/etc/shadow\nnot a path\n"
    do, asked = _runner({("btrfs", "subvolume"): (0, LIST, ""), ("btrfs", "inspect-internal"): (0, found, "")})
    got = btrfs_subvolumes.inode_paths_here("pool1", 257, 12345, do=do, resolver=lambda _p: "/mnt/pool1/")
    assert got["paths"] == ["/mnt/pool1/@shares/Documents/tax 2025.pdf"]  # nothing outside the pool comes back
    assert asked[-1] == ["btrfs", "inspect-internal", "inode-resolve", "12345", "/mnt/pool1/@shares/Documents"]
    # a subvolume the list does not hold, or one whose place leads out of the pool: nothing is asked
    for root in (999, 300):
        do, asked = _runner({("btrfs", "subvolume"): (0, LIST, "")})
        assert (
            btrfs_subvolumes.inode_paths_here("pool1", root, 12345, do=do, resolver=lambda _p: "/mnt/pool1")["paths"]
            == []
        )
        assert len(asked) == 1
    do, _ = _runner({})
    with pytest.raises(RuntimeError):
        btrfs_subvolumes.inode_paths_here("pool1", 257, 12345, do=do, resolver=lambda _p: "/mnt/pool1")
    # a file that is gone: btrfs says so with an error, and there is no name
    do, _ = _runner({("btrfs", "inspect-internal"): (2, "", "ERROR: ino paths ioctl: No such file or directory")})
    assert btrfs_subvolumes.inode_paths_here("pool1", 5, 300, do=do, resolver=lambda _p: "/mnt/pool1")["paths"] == []


@pytest.mark.parametrize(
    ("pool_id", "root", "inode"),
    [("../etc", 5, 257), ("/mnt/x", 5, 257), ("p", 4, 257), ("p", 5, 3), ("p", 5, 2**63), ("p", True, 257)],
)
def test_the_door_refuses_what_is_not_a_pool_a_subvolume_and_a_file(pool_id, root, inode):
    with pytest.raises(ValueError):
        btrfs_subvolumes.inode_paths_here(pool_id, root, inode, do=lambda c: (0, "", ""), resolver=lambda _p: "/mnt")


def test_the_operation_takes_exactly_a_pool_and_two_numbers(monkeypatch):
    seen = []
    monkeypatch.setattr(btrfs_subvolumes, "inode_paths_here", lambda *a: seen.append(a) or {"paths": []})
    monkeypatch.setattr(host_door, "_audit", lambda *a: None)
    ok = host_door.handle({"op": "storage.btrfs_inode_paths", "args": {"pool_id": "p", "root": 5, "inode": 257}}, 0)
    assert ok == {"ok": True, "result": {"paths": []}} and seen == [("p", 5, 257)]
    for args in (
        {"pool_id": "p", "root": "5", "inode": 257},
        {"pool_id": "p", "root": 5, "inode": 257, "path": "/etc"},
        {"pool_id": "p", "root": 5},
    ):
        assert host_door.handle({"op": "storage.btrfs_inode_paths", "args": args}, 0)["ok"] is False
    assert len(seen) == 1


def test_the_web_side_asks_the_door(door_fake):
    fake = door_fake({"pool_id": "p", "paths": ["/mnt/p/a"]})
    assert btrfs_subvolumes.inode_paths("p", 5, 257)["paths"] == ["/mnt/p/a"]
    assert fake.calls == [("storage.btrfs_inode_paths", {"pool_id": "p", "root": 5, "inode": 257})]
    with pytest.raises(ValueError):
        btrfs_subvolumes.inode_paths("p", 5, 1)
    assert len(fake.calls) == 1


def test_read_errors_count_only_when_every_copy_failed():
    lines = [
        CSUM.format(w=WHEN, r=5, i=257, o=0, m=1),
        CSUM.format(w=WHEN, r=5, i=257, o=0, m=1),  # the same copy again
        CSUM.format(w=WHEN, r=5, i=300, o=0, m=1),
        CSUM.format(w=WHEN, r=5, i=300, o=0, m=2),
        CSUM.format(w=WHEN, r=257, i=12, o=4096, m=1),
        UNNAMED.format(w=WHEN, r=257, i=99),
        "[Mon Dec 21 10:00:01 2026] BTRFS error (device sdb1): fixed up error at logical 4096 on dev /dev/sdb1",
        UNNAMED.format(w=WHEN, r=5, i=77).replace("logical 4096", "logical 8192"),
    ]
    rows = damaged_files.parse_btrfs_unnamed(lines)
    shown = sorted((r["root"], r["inode"], r["scrub"], r.get("mirrors")) for r in rows)
    assert shown == [(5, 77, True, None), (5, 257, False, 1), (5, 300, False, 2), (257, 12, False, 1)]
    assert all(r["found_at"] == AT for r in rows)


def _check(**more):
    return {
        "id": "pool1",
        "name": "pool1",
        "fs_type": "btrfs",
        "mountpoint": "/mnt/pool1",
        "devices": ["sdb1", "sdc1"],
        "errors": 0,
        "member_errors": 3,
        "finished_at": AT - 3600,
        "damaged": {},
        **more,
    }


def test_a_read_error_is_named_on_an_administrators_listing(monkeypatch):
    lines = [
        CSUM.format(w=WHEN, r=5, i=257, o=0, m=1),
        CSUM.format(w=WHEN, r=5, i=257, o=0, m=2),
        CSUM.format(w=WHEN, r=5, i=258, o=0, m=1),  # repaired from the other copy
        UNNAMED.format(w=WHEN, r=257, i=12),
    ]
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: lines)
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [_check()])
    monkeypatch.setattr(base, "btrfs_data_profiles", lambda dev, sys_roots=None: ["raid1"])
    monkeypatch.setattr(damaged_files, "_pool_asleep", lambda mount: False)
    asked = []
    names = {257: ["/mnt/pool1/Photos/a.jpg"], 12: []}
    monkeypatch.setattr(
        btrfs_subvolumes,
        "inode_paths",
        lambda pid, root, inode: asked.append((pid, root, inode)) or {"paths": names[inode]},
    )
    plain, _ = damaged_files.entries()  # nobody asked for names: nothing is looked up
    assert asked == [] and {(e["kind"], e["path"]) for e in plain} == {("unreachable", "")}
    found, _ = damaged_files.entries(look_up=True)
    assert sorted(asked) == [("pool1", 5, 257), ("pool1", 257, 12)]
    by_inode = {e["inode"]: e for e in found}
    assert sorted(by_inode) == [12, 257]
    assert by_inode[257]["kind"] == "file" and by_inode[257]["path"] == "/mnt/pool1/Photos/a.jpg"
    assert by_inode[12]["kind"] == "unreachable" and by_inode[12]["raw"] == "root 257 inode 12"
    # the id is the same named or not: a mark made before the name was known stays on it
    assert {e["id"] for e in found} == {e["id"] for e in plain}
    assert damaged_files.find(by_inode[257]["id"])["path"] == ""
    assert damaged_files.find(by_inode[257]["id"], look_up=True)["path"] == "/mnt/pool1/Photos/a.jpg"


def test_nothing_is_looked_up_on_a_sleeping_pool_or_past_the_limit(monkeypatch):
    lines = [UNNAMED.format(w=WHEN, r=5, i=n) for n in range(300, 400)]
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: lines)
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [_check(errors=100)])
    asked = []
    monkeypatch.setattr(
        btrfs_subvolumes, "inode_paths", lambda pid, r, i: asked.append(i) or {"paths": [f"/mnt/pool1/{i}"]}
    )
    monkeypatch.setattr(damaged_files, "_pool_asleep", lambda mount: True)
    found, _ = damaged_files.entries(look_up=True)
    assert asked == [] and len(found) == 100
    monkeypatch.setattr(damaged_files, "_pool_asleep", lambda mount: False)
    found, _ = damaged_files.entries(look_up=True)
    assert len(asked) == damaged_files.LOOKUPS and sum(1 for e in found if e["path"]) == damaged_files.LOOKUPS

    def broken(pid, r, i):
        raise RuntimeError("btrfs is not there")

    monkeypatch.setattr(btrfs_subvolumes, "inode_paths", broken)
    assert not any(e["path"] for e in damaged_files.entries(look_up=True)[0])


def test_read_errors_wait_for_a_known_profile_and_the_last_check(monkeypatch):
    check = _check(started_at=AT + 60)
    reports = damaged_files.parse_btrfs_unnamed([CSUM.format(w=WHEN, r=5, i=257, o=0, m=1)])
    monkeypatch.setattr(base, "btrfs_data_profiles", lambda dev, sys_roots=None: ["single"])
    assert damaged_files.btrfs_unnamed_entries(check, reports, True) == []  # the check after it saw it
    check.pop("started_at")
    assert len(damaged_files.btrfs_unnamed_entries(check, reports, True)) == 1  # one copy, and it failed
    for profiles in ([], ["raid5"], ["raid1", "raid1c3"]):
        monkeypatch.setattr(base, "btrfs_data_profiles", lambda dev, sys_roots=None, p=profiles: p)
        assert damaged_files.btrfs_unnamed_entries(check, reports, True) == []
    assert damaged_files._copies({"devices": []}) is None


def test_a_scrub_path_and_a_read_error_of_one_file_are_listed_once(monkeypatch):
    named = (
        f"[{WHEN}] BTRFS warning (device sdb1): checksum error at logical 30408704 on dev /dev/sdb1, "
        "physical 30408704, root 5, inode 257, offset 0, length 4096, links 1 (path: Photos/a.jpg)"
    )
    lines = [named, CSUM.format(w=WHEN, r=5, i=257, o=0, m=1), CSUM.format(w=WHEN, r=5, i=257, o=0, m=2)]
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: lines)
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [_check(errors=1)])
    monkeypatch.setattr(base, "btrfs_data_profiles", lambda dev, sys_roots=None: ["raid1"])
    found, _ = damaged_files.entries()
    assert [(e["inode"], e["path"]) for e in found] == [(257, "/mnt/pool1/Photos/a.jpg")]


def test_the_pools_check_carries_what_its_drives_count():
    class Member:
        device, num_errors = "/dev/sdb1", 4

    class Pool:
        id, name, fs_type, mountpoint, members = "p", "p", "btrfs", "/mnt/p", [Member(), Member()]

    (row,) = pool_alerts._checked([Pool()], {})
    assert row["member_errors"] == 8 and row["errors"] == 0
