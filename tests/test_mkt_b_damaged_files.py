"""mkt-b: the files a pool error damaged, one by one, each with "Put back an earlier version".

The checks are faked (zpool status -v lines, btrfs scrub lines of the kernel's log); the snapshots
are ZFS-style .zfs/snapshot folders in a shared folder under the test pool; a copy that is damaged
too fails its read with EIO, as ZFS and btrfs answer a block whose checksum does not match."""

import errno
import hashlib
import os
import shutil
import time
import uuid

import pytest

from backend import places
from backend.api.files import browse
from backend.config import POOL_PATH
from backend.services import damaged_files, file_versions, jobs, pool_alerts, share_access, shared_folders
from backend.users_db import create_user

PW = "GoodPass123!"
REAL_BACKUP_SOURCES = damaged_files._backup_sources
FOUND = 1_797_000_000.0  # the check that found the damage (12 Dec 2026)


def _write(path, text, mtime):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.utime(path, (mtime, mtime))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@pytest.fixture
def place(monkeypatch):
    """The shared folder "Photos" and Sam's private folder on a ZFS-style pool, each file with two
    snapshots: the newer one shares the damaged file's blocks (its read fails), the older reads."""
    mark = uuid.uuid4().hex[:6]
    top = os.path.realpath(os.path.join(POOL_PATH, f"mkb-{mark}"))
    share = os.path.join(top, "Photos")
    homes = os.path.join(top, "homes")
    names = {"sam": f"sam{mark}", "alex": f"alex{mark}", "kim": f"kim{mark}", "gus": f"gus{mark}"}
    home = os.path.join(homes, names["sam"])
    bad: set[str] = set()
    for root in (share, home):
        _write(os.path.join(root, "2024", "Café day.jpg"), "today, damaged", 3000)
        new = os.path.join(root, ".zfs", "snapshot", "auto-20261212-0300")
        old = os.path.join(root, ".zfs", "snapshot", "auto-20261201-0300")
        _write(os.path.join(new, "2024", "Café day.jpg"), "same damaged blocks", 3000)
        _write(os.path.join(old, "2024", "Café day.jpg"), "good copy of 1 Dec", 1000)
        os.utime(new, (2000, 2000))
        os.utime(old, (1500, 1500))
        bad.add(os.path.join(new, "2024", "Café day.jpg"))
    real_copy = file_versions._copy_file

    def copy(src, dst):
        if src in bad:
            raise OSError(errno.EIO, "Input/output error", src)
        real_copy(src, dst)

    monkeypatch.setattr(file_versions, "_copy_file", copy)

    def level_for(user, path):
        if path == home or path.startswith(home + os.sep):
            return "write" if user == names["sam"] else "none"
        if path == share or path.startswith(share + os.sep):
            return {names["sam"]: "write", names["alex"]: "read", names["kim"]: "read"}.get(user, "none")
        return "list" if share.startswith(path.rstrip("/") + "/") else "none"

    monkeypatch.setattr(share_access, "level_for", level_for)
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [homes])
    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: os.path.realpath(p).startswith(share))
    monkeypatch.setattr(browse, "folder_asleep", lambda p: False)
    monkeypatch.setattr(damaged_files, "_shares", lambda: {"Photos": share})
    monkeypatch.setattr(damaged_files, "_pool_asleep", lambda mp: False)
    monkeypatch.setattr(damaged_files, "_backup_sources", lambda path: [])
    yield {"top": top, "share": share, "home": home, "homes": homes, "names": names, "bad": bad}
    shutil.rmtree(top, ignore_errors=True)


def _zfs_check(place, extra=(), unnamed=("<metadata>:<0x1a>",)):
    files = [os.path.join(place["share"], "2024", "Café day.jpg"), os.path.join(place["home"], "2024", "Café day.jpg")]
    files += list(extra)
    damaged = {"files": files, "count": len(files), "other": len(unnamed), "unnamed": list(unnamed)}
    return {
        "id": "tank",
        "name": "tank",
        "fs_type": "zfs",
        "mountpoint": place["top"],
        "devices": ["sda"],
        "state": "finished",
        "errors": 3,
        "finished_at": FOUND,
        "damaged": damaged,
    }


@pytest.fixture
def checked(monkeypatch, place):
    """What the pools' last checks say: box[0], which a test may change."""
    box = [[_zfs_check(place)]]
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [dict(c) for c in box[0]])
    return box


def _login(client, place, who, role):
    username = place["names"][who]
    create_user(username, username, PW, role_id=role)
    r = client.post("/api/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _list(client, headers, **params):
    r = client.get("/api/storage/damaged-files/list", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


# --- what the checks say ---------------------------------------------------------------------------
def test_every_kind_of_zfs_line_becomes_an_entry():
    damaged = {
        "files": [
            "/mnt/tank/Photos/a b/Ünïcode 写真.jpg",
            "tank/data@auto-20261212-0300:/old/report.pdf",
            "tank/vm:/disk.img",
        ],
        "count": 3,
        "unnamed": ["<metadata>:<0x1a>", "tank/data:<0x8>"],
    }
    out = damaged_files.zfs_entries({"id": "tank", "name": "tank", "finished_at": FOUND, "damaged": damaged})
    assert [e["kind"] for e in out] == ["file", "snapshot_copy", "unreachable", "metadata", "object"]
    assert out[0]["path"] == "/mnt/tank/Photos/a b/Ünïcode 写真.jpg" and out[0]["found_at"] == FOUND
    assert out[1]["snapshot"] == "auto-20261212-0300" and out[1]["rel"] == "old/report.pdf"
    assert len({e["id"] for e in out}) == 5  # each its own id
    again = damaged_files.zfs_entries({"id": "tank", "name": "tank", "damaged": damaged})
    assert [e["id"] for e in again] == [e["id"] for e in out]  # the same from one check to the next


KERNEL = [
    "[Sat Dec 12 03:10:12 2026] BTRFS warning (device sdb1): checksum error at logical 30408704 on dev /dev/sdb1, "
    "physical 30408704, root 5, inode 257, offset 0, length 4096, links 1 (path: Photos/Ünïcode day.jpg)",
    "[Sat Dec 12 03:10:12 2026] BTRFS error (device sdb1): unable to fixup (regular) error at logical 30408704 on dev /dev/sdb1",
    "[Sat Dec 12 03:11:00 2026] BTRFS warning (device sdb1): checksum error at logical 40960 on dev /dev/sdc1, "
    "physical 1234, root 5, inode 300, offset 0, length 4096, links 1 (path: Photos/fixed.jpg)",
    "[Sat Dec 12 03:11:00 2026] BTRFS error (device sdb1): fixed up error at logical 40960 on dev /dev/sdc1",
    "[Sat Dec 12 03:12:00 2026] BTRFS warning (device sdb1): checksum error at logical 81920 on dev /dev/sdb1, "
    "physical 81920, root 257, inode 12, offset 0, length 4096, links 1 (path: docs/tax 2025.pdf)",
    "[12345.678] BTRFS warning (device sdd): checksum error at logical 5 on dev /dev/sdd, physical 5, root 5, "
    "inode 2, offset 0, length 4096, links 1 (path: other.bin)",
    "[Sat Dec 12 03:13:00 2026] usb 1-1: new high-speed USB device",
]


def test_btrfs_scrub_lines_name_the_files_it_could_not_repair(monkeypatch):
    found = damaged_files.parse_btrfs_kernel(KERNEL)
    assert [(e["root"], e["path"]) for e in found] == [
        (5, "Photos/Ünïcode day.jpg"),
        (257, "docs/tax 2025.pdf"),
        (5, "other.bin"),
    ]
    assert found[0]["found_at"] == time.mktime(time.strptime("Sat Dec 12 03:10:12 2026", "%a %b %d %H:%M:%S %Y"))
    assert found[2]["found_at"] is None  # dmesg without -T: the check's own time is used
    from backend.hardware.pal import btrfs_subvolumes

    asked = []
    monkeypatch.setattr(
        btrfs_subvolumes,
        "list_subvolumes",
        lambda pid, **_kw: asked.append(pid) or {"items": [{"id": 257, "path": "@shares/Documents"}]},
    )
    check = {
        "id": "pool1",
        "name": "pool1",
        "fs_type": "btrfs",
        "mountpoint": "/mnt/pool1",
        "devices": ["sdb1", "sdc1"],
        "finished_at": FOUND,
    }
    out = damaged_files.btrfs_entries(check, found, only=False)
    assert asked == ["pool1"]
    assert [e["path"] for e in out] == [
        "/mnt/pool1/Photos/Ünïcode day.jpg",
        "/mnt/pool1/@shares/Documents/docs/tax 2025.pdf",
    ]
    assert out[1]["found_at"] == time.mktime(time.strptime("Sat Dec 12 03:12:00 2026", "%a %b %d %H:%M:%S %Y"))
    # a subvolume that can't be placed: listed, nothing to put back
    monkeypatch.setattr(btrfs_subvolumes, "list_subvolumes", lambda pid, **_kw: {"items": []})
    assert [e["kind"] for e in damaged_files.btrfs_entries(check, found, only=False)] == ["file", "unreachable"]
    lone = {**check, "devices": []}  # the only btrfs pool with errors and no drives known: every line is its
    assert len(damaged_files.btrfs_entries(lone, found, only=True)) == 3


def test_btrfs_is_read_only_when_its_check_found_errors(monkeypatch):
    read = []
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: read.append(1) or KERNEL)
    clean = {
        "id": "p",
        "name": "p",
        "fs_type": "btrfs",
        "mountpoint": "/mnt/p",
        "devices": ["sdb1"],
        "errors": 0,
        "damaged": {},
    }
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [clean])
    assert damaged_files.entries()[0] == [] and read == []
    from backend.hardware.pal import btrfs_subvolumes

    monkeypatch.setattr(btrfs_subvolumes, "list_subvolumes", lambda pid, **_kw: {"items": []})
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [{**clean, "errors": 2}])
    found, _ = damaged_files.entries()
    assert read == [1] and [(e["kind"], e["path"]) for e in found] == [
        ("file", "/mnt/p/Photos/Ünïcode day.jpg"),
        ("unreachable", ""),
    ]


def test_the_kernel_log_is_read_through_the_diagnostics(monkeypatch):
    from backend.hardware import kernel_telemetry

    monkeypatch.setattr(kernel_telemetry, "get_categorized_dmesg", lambda max_lines=300: {"recent_lines": KERNEL[:2]})
    assert damaged_files._kernel_lines() == KERNEL[:2]
    monkeypatch.setattr(kernel_telemetry, "get_categorized_dmesg", lambda max_lines=300: None)
    assert damaged_files._kernel_lines() == []


def test_pool_alerts_keep_each_pools_last_check(monkeypatch):
    from types import SimpleNamespace

    from backend.hardware.pal.scrub_parse import parse_zpool_damaged
    from tests.test_damaged_files import DAMAGED

    member = SimpleNamespace(device="/dev/sda", status="ONLINE", num_errors=0)
    pool = SimpleNamespace(
        id="tank",
        name="tank",
        fs_type="zfs",
        mountpoint="/mnt/tank",
        status="HEALTHY",
        members=[member],
        used_pct=1,
        total_bytes=1,
    )
    scrub = {"state": "finished", "errors": 3, "finished_at": FOUND, "damaged": parse_zpool_damaged(DAMAGED)}
    monkeypatch.setattr(pool_alerts, "_cache", {"at": 0.0, "items": [], "ok": True, "failures": 0})
    monkeypatch.setattr(pool_alerts, "_read", lambda: ([pool], {"tank": scrub}))
    monkeypatch.setattr(pool_alerts, "_out_of_use", lambda: {})
    (c,) = pool_alerts.checks(max_age=0, now=FOUND + 10)
    assert (
        c["devices"] == ["sda"]
        and c["finished_at"] == FOUND
        and c["damaged"]["unnamed"] == ["<metadata>:<0x1a>", "tank/vm:<0x8>"]
    )

    def broken():
        raise OSError("zpool is not answering")

    monkeypatch.setattr(pool_alerts, "_read", broken)
    assert pool_alerts.checks(max_age=0, now=FOUND + 20) == [c]  # a failed read keeps what was known


def test_the_alert_and_the_overview_lead_to_the_list(monkeypatch):
    sent = []
    item = {
        "id": "pool:tank:damaged",
        "level": "critical",
        "kind": "damaged_files",
        "subject": "tank",
        "detail": "2",
        "files": "a.jpg, b.jpg",
    }
    other = {"id": "pool:tank:full", "level": "warning", "kind": "pool_full", "subject": "tank", "detail": "90%"}
    monkeypatch.setattr(pool_alerts, "current", lambda max_age=0, now=None: [item, other])
    monkeypatch.setattr(pool_alerts, "_cache", {"at": 0.0, "items": [], "ok": True, "failures": 0})
    monkeypatch.setattr(pool_alerts, "_last_check", {"at": 0.0})
    pool_alerts.check_and_alert(now=FOUND, send=lambda **kw: sent.append(kw))
    by = {s["dedup_key"]: s for s in sent}
    # what makes one card, and one silence: the kind and the pool. Only the damaged files have a page of their own
    assert by["pool:tank:damaged"]["text"] == {
        "link": "drives/damaged",
        "kind": "pool.damaged_files",
        "params": {"pool": "tank", "id": "pool:tank:damaged"},
    }
    assert by["pool:tank:full"]["text"] == {
        "kind": "pool.pool_full",
        "params": {"pool": "tank", "id": "pool:tank:full"},
    }
    from backend.services import status_summary

    opens = {i["kind"]: i["open"] for i in status_summary._pools()}
    assert opens == {"damaged_files": "drives/damaged", "pool_full": "storage"}
    from backend import event_store

    assert event_store.link_of("", {"link": "drives/damaged", "alert": "storage"}) == "drives/damaged"


# --- who sees what ---------------------------------------------------------------------------------
def test_admins_see_every_file_adults_only_theirs_kids_none(client, auth_headers, place, checked):
    admin = _list(client, auth_headers)
    assert [i["kind"] for i in admin["items"]] == ["file", "file", "metadata"]
    share_item, home_item, meta = admin["items"]
    assert share_item["where"] == {"kind": "share", "name": "Photos", "folders": ["2024"]}
    assert home_item["where"] == {"kind": "home", "name": place["names"]["sam"], "folders": ["2024"]}
    assert (
        share_item["name"] == "Café day.jpg"
        and share_item["size"] == len("today, damaged")
        and share_item["gone"] is False
    )
    assert share_item["can_copy"] and share_item["can_replace"] and share_item["found_at"] == FOUND
    assert meta["path"] == "" and meta["raw"] == "<metadata>:<0x1a>" and not meta["can_copy"]
    # another person's private folder: drawn for the admin, whose own password the page asks first (FM-25a)
    assert home_item["can_copy"] and home_item["can_replace"]
    assert admin["checked_at"] == FOUND and admin["checks"] == [
        {"pool": "tank", "state": "finished", "finished_at": FOUND}
    ]
    assert admin["can_mark"] is True

    sam = _list(client, _login(client, place, "sam", "share_user"))
    assert [i["path"] for i in sam["items"]] == [share_item["path"], home_item["path"]]  # his folder and the share
    assert all(i["raw"] == "" for i in sam["items"])  # ZFS's own words are for administrators
    assert sam["items"][0]["can_copy"] and not sam["items"][0]["can_replace"]  # replace in a share: admins
    assert sam["items"][1]["can_copy"] and sam["items"][1]["can_replace"]  # his own private folder: his
    alex = _list(client, _login(client, place, "alex", "share_user"))
    assert [i["path"] for i in alex["items"]] == [share_item["path"]]  # Sam's private folder stays his
    assert not alex["items"][0]["can_copy"]  # he may only read there: no action is drawn
    kim = _login(client, place, "kim", "kid")
    assert client.get("/api/storage/damaged-files/list", headers=kim).status_code == 403
    gus = _login(client, place, "gus", "guest")
    assert client.get("/api/storage/damaged-files/list", headers=gus).status_code == 403
    assert client.get("/api/storage/damaged-files/list").status_code in (401, 403)


def test_a_sleeping_pool_is_not_woken_to_list_it(client, auth_headers, place, checked, monkeypatch):
    looked = []
    monkeypatch.setattr(damaged_files, "_pool_asleep", lambda mp: True)
    monkeypatch.setattr(damaged_files, "_looked_at", lambda p: looked.append(p) or (1, False))
    admin = _list(client, auth_headers)
    assert looked == [] and admin["items"][0]["size"] is None and admin["items"][0]["gone"] is None
    assert admin["items"][0]["can_copy"] and admin["items"][0]["can_replace"]  # the role's, not the folder's
    sam = _list(client, _login(client, place, "sam", "share_user"))
    assert sam["items"] == [] and sam["asleep"] is True


def test_nothing_found_says_when_the_last_check_ran(client, auth_headers, monkeypatch):
    clean = {
        "id": "tank",
        "name": "tank",
        "fs_type": "zfs",
        "mountpoint": "/mnt/tank",
        "devices": [],
        "state": "finished",
        "errors": 0,
        "finished_at": FOUND,
        "damaged": {"files": [], "count": 0, "other": 0, "unnamed": []},
    }
    monkeypatch.setattr(pool_alerts, "checks", lambda max_age=0, now=None: [clean])
    out = _list(client, auth_headers)
    assert out["items"] == [] and out["checked_at"] == FOUND and out["handled"] == 0


def test_more_than_zfs_lists_is_counted_for_admins(place, monkeypatch):
    check = _zfs_check(place)
    check["damaged"]["count"] = 150
    assert damaged_files._more([check], admin=True) == 148 and damaged_files._more([check], admin=False) == 0


def test_handled_is_per_person_and_an_admins_mark_is_for_everyone(client, auth_headers, place, checked):
    sam = _login(client, place, "sam", "share_user")
    first = _list(client, sam)["items"][0]["id"]
    r = client.post("/api/storage/damaged-files/handled", json={"id": first, "handled": True}, headers=sam)
    assert r.status_code == 200 and r.json() == {"id": first, "handled": True}
    assert first not in [i["id"] for i in _list(client, sam)["items"]] and _list(client, sam)["handled"] == 1
    assert first in [i["id"] for i in _list(client, auth_headers)["items"]]  # his mark hides it from him alone
    shown = _list(client, sam, handled=True)["items"]
    assert [i["handled"] for i in shown if i["id"] == first] == [True]
    client.post("/api/storage/damaged-files/handled", json={"id": first, "handled": True}, headers=auth_headers)
    alex = _login(client, place, "alex", "share_user")
    assert _list(client, alex)["items"] == [] and _list(client, alex)["handled"] == 1
    # a later check that finds it again shows it again
    checked[0] = [{**c, "finished_at": FOUND + 86400} for c in checked[0]]
    assert first in [i["id"] for i in _list(client, alex)["items"]]
    checked[0] = [_zfs_check(place)]
    client.post("/api/storage/damaged-files/handled", json={"id": first, "handled": False}, headers=auth_headers)
    assert first in [i["id"] for i in _list(client, alex)["items"]]
    assert client.post("/api/storage/damaged-files/handled", json={"id": "nope"}, headers=sam).status_code == 404
    kim = _login(client, place, "kim", "kid")
    assert client.post("/api/storage/damaged-files/handled", json={"id": first}, headers=kim).status_code == 403
    # an auditor reads (the pool's metadata), marks nothing and is offered no mark
    gus = _login(client, place, "gus", "auditor")
    seen = _list(client, gus)
    assert [i["kind"] for i in seen["items"]] == ["metadata"] and seen["can_mark"] is False
    assert (
        client.post("/api/storage/damaged-files/handled", json={"id": seen["items"][0]["id"]}, headers=gus).status_code
        == 403
    )


# --- put back ---------------------------------------------------------------------------------------
def test_put_back_skips_the_damaged_copy_and_lands_beside(place):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    tries = []
    out = damaged_files.put_back(path, False, set(), lambda src, n, total: tries.append((src["label"], n, total)))
    assert out["state"] == "done" and out["source"]["kind"] == "snapshot" and out["replaced"] is False
    assert tries == [("auto-20261212-0300", 0, 2), ("auto-20261201-0300", 1, 2)]  # newest first
    assert os.path.basename(out["to"]) == "Café day (restored).jpg"
    assert _read(out["to"]) == "good copy of 1 Dec" and _read(path) == "today, damaged"
    with open(out["to"], "rb") as restored:
        assert hashlib.file_digest(restored, "sha256").digest() == hashlib.sha256(b"good copy of 1 Dec").digest()
    again = damaged_files.put_back(path, False, set())
    assert os.path.basename(again["to"]) == "Café day (restored) (2).jpg"  # never on another copy
    left = os.listdir(os.path.dirname(path))
    assert not [n for n in left if n.startswith(".kiboto-restore-")]  # nothing of the damaged read stays


def test_a_copy_zfs_lists_as_damaged_is_never_read(place, monkeypatch):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    read = []
    real = file_versions.restore_version
    monkeypatch.setattr(file_versions, "restore_version", lambda p, vid, **kw: read.append(vid) or real(p, vid, **kw))
    out = damaged_files.put_back(path, False, {("auto-20261212-0300", "2024/Café day.jpg")})
    assert out["state"] == "done" and read == ["zfs:auto-20261201-0300"]


def test_replace_puts_the_damaged_file_in_the_recycle_bin(place):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    out = damaged_files.put_back(path, True, set())
    assert out["state"] == "done" and out["to"] == path and out["in_bin"] is True and out["replaced"] is True
    assert _read(path) == "good copy of 1 Dec"


def test_a_deleted_file_comes_back_in_its_own_place(place):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    os.unlink(path)
    out = damaged_files.put_back(path, True, set())  # replace asked: nothing is there to replace
    assert out["state"] == "done" and out["to"] == path and out["replaced"] is False
    assert _read(path) == "good copy of 1 Dec"


def test_no_good_copy_and_no_copy_say_so(place, monkeypatch):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    place["bad"].update(
        os.path.join(place["share"], ".zfs", "snapshot", s, "2024", "Café day.jpg") for s in ("auto-20261201-0300",)
    )
    assert damaged_files.put_back(path, False, set()) == {"state": "failed", "error": "no_good_copy", "tried": 2}
    shutil.rmtree(os.path.join(place["share"], ".zfs"))
    assert damaged_files.put_back(path, False, set()) == {"state": "failed", "error": "no_copy", "tried": 0}
    assert sorted(os.listdir(os.path.dirname(path))) == ["Café day.jpg"]


def test_a_full_pool_stops_at_once(place, monkeypatch):
    path = os.path.join(place["share"], "2024", "Café day.jpg")

    def full(*a, **kw):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(file_versions, "restore_version", full)
    assert damaged_files.put_back(path, False, set()) == {"state": "failed", "error": "no_room", "tried": 1}


def test_a_newer_backup_is_tried_when_the_snapshots_are_damaged(place, monkeypatch):
    from backend.services import offsite_backup

    path = os.path.join(place["share"], "2024", "Café day.jpg")
    place["bad"].add(os.path.join(place["share"], ".zfs", "snapshot", "auto-20261201-0300", "2024", "Café day.jpg"))
    monkeypatch.setattr(damaged_files, "_backup_sources", REAL_BACKUP_SOURCES)
    repos = [
        {
            "id": "usb",
            "name": "Weekly to USB",
            "initialized": True,
            "location": "/nowhere/usb",
            "paths": [place["top"]],
        },
        {
            "id": "other",
            "name": "Not this folder",
            "initialized": True,
            "location": "rclone:b2:x",
            "paths": ["/elsewhere"],
        },
        {"id": "new", "name": "Not set up", "initialized": False, "location": "rclone:b2:y", "paths": [place["top"]]},
    ]
    monkeypatch.setattr(offsite_backup, "list_repos", lambda: repos)
    monkeypatch.setattr(offsite_backup, "disk_missing", lambda loc: None)
    asked = []
    monkeypatch.setattr(
        offsite_backup,
        "snapshots",
        lambda rid: asked.append(rid) or [{"id": "b1", "time": "2026-12-10T02:00:00Z", "paths": [place["top"]]}],
    )
    monkeypatch.setattr(
        offsite_backup, "browse", lambda rid, sid, folder, **_kw: [{"name": "Café day.jpg", "is_dir": False}]
    )

    def restore(rid, sid, p, target, **_kw):
        _write(os.path.join(target, p.lstrip("/")), "from the backup of 10 Dec", 1000)
        return {"restored_to": os.path.join(target, p.lstrip("/"))}

    monkeypatch.setattr(offsite_backup, "restore", restore)
    out = damaged_files.put_back(path, False, set())
    assert (
        asked == ["usb"]
        and out["state"] == "done"
        and out["source"] == {"kind": "backup", "when": out["source"]["when"], "name": "Weekly to USB"}
    )
    assert _read(out["to"]) == "from the backup of 10 Dec"
    assert not [n for n in os.listdir(os.path.dirname(path)) if n.startswith(".kiboto-restore-")]
    # a backup whose disk is not connected is not asked
    monkeypatch.setattr(offsite_backup, "disk_missing", lambda loc: "not connected")
    asked.clear()
    assert damaged_files.put_back(path, False, set())["error"] == "no_good_copy" and asked == []


def test_the_route_runs_a_job_and_records_the_activity(client, auth_headers, place, checked, monkeypatch):
    from backend.api import damaged_files as route

    monkeypatch.setattr(damaged_files, "_spawn", lambda work: work())
    noted = []

    monkeypatch.setattr(route, "record_activity", lambda *a, **kw: noted.append((a, kw)))
    sam = _login(client, place, "sam", "share_user")
    share_item = _list(client, sam)["items"][0]
    refused = client.post(
        "/api/storage/damaged-files/put-back", json={"id": share_item["id"], "how": "replace"}, headers=sam
    )
    assert refused.status_code == 403  # replace in a shared folder: administrators
    r = client.post("/api/storage/damaged-files/put-back", json={"id": share_item["id"]}, headers=sam)
    assert r.status_code == 200, r.text
    job_id = r.json()["job"]
    done = jobs.job_manager.finished(job_id)
    assert done and done["status"] == "done" and done["title_id"] == "jobs.t.put_back"
    item = next(i for i in _list(client, sam)["items"] if i["id"] == share_item["id"])
    assert item["put_back"]["state"] == "done" and item["put_back"]["how"] == "beside"
    assert os.path.basename(item["put_back"]["to"]) == "Café day (restored).jpg"
    ((args, kw),) = noted
    assert args[0] == "restore" and "beside it" in kw["detail"]
    alex = _login(client, place, "alex", "share_user")
    assert (
        client.post("/api/storage/damaged-files/put-back", json={"id": share_item["id"]}, headers=alex).status_code
        == 403
    )
    meta = next(i for i in _list(client, auth_headers)["items"] if i["kind"] == "metadata")
    assert (
        client.post("/api/storage/damaged-files/put-back", json={"id": meta["id"]}, headers=auth_headers).status_code
        == 409
    )


def test_a_put_back_that_finds_nothing_ends_the_job_with_why(client, auth_headers, place, checked, monkeypatch):
    monkeypatch.setattr(damaged_files, "_spawn", lambda work: work())
    shutil.rmtree(os.path.join(place["share"], ".zfs"))
    item = _list(client, auth_headers)["items"][0]
    r = client.post(
        "/api/storage/damaged-files/put-back", json={"id": item["id"], "how": "replace"}, headers=auth_headers
    )
    assert r.status_code == 200
    done = jobs.job_manager.finished(r.json()["job"])
    assert done["status"] == "error" and done["error_id"] == "dmf.e_no_copy"
    again = next(i for i in _list(client, auth_headers)["items"] if i["id"] == item["id"])
    assert (
        again["put_back"]["state"] == "failed"
        and again["put_back"]["error"] == "no_copy"
        and again["put_back"]["how"] == "replace"
    )


def test_a_put_back_that_breaks_still_ends(place, monkeypatch):
    monkeypatch.setattr(damaged_files, "_spawn", lambda work: work())

    def broken(*a, **kw):
        raise RuntimeError("no")

    monkeypatch.setattr(damaged_files, "put_back", broken)
    monkeypatch.setattr(damaged_files, "entries", lambda **_kw: ([], []))
    entry = {"id": "x1", "pool": "tank", "path": os.path.join(place["share"], "2024", "Café day.jpg")}
    job_id = damaged_files.start_put_back(entry, False, "sam")
    assert jobs.job_manager.finished(job_id)["error_id"] == "dmf.e_broken"
    assert damaged_files._state()["put_back"]["x1"]["state"] == "failed"


def test_a_scrub_repair_only_clears_the_reported_pool_and_block():
    problem, repair = KERNEL[2:4]
    other = problem.replace("sdb1", "sdz1").replace("sdc1", "sdy1").replace("fixed.jpg", "other.jpg")
    rows = damaged_files.parse_btrfs_kernel([problem, other, repair])
    assert [(row["device"], row["path"]) for row in rows] == [("sdz1", "Photos/other.jpg")]
    assert damaged_files.parse_btrfs_kernel([problem, repair]) == []
    bare = problem.split(": checksum ", 1)[1]
    assert damaged_files.parse_btrfs_kernel([bare, "fixed up error at logical 40960"])
    assert not damaged_files.parse_btrfs_kernel([bare, "fixed up error at logical 40960 on dev /dev/sdc1"])
    assert damaged_files.parse_btrfs_kernel([problem, repair, problem])[0]["device"] == "sdb1"


def test_reusing_a_repaired_block_cannot_reopen_the_previous_file():
    problem, repair = KERNEL[2:4]
    reused = problem.replace("inode 300", "inode 301").replace("fixed.jpg", "new.jpg")
    parse = damaged_files.parse_btrfs_kernel
    assert [e["path"] for e in parse([problem, repair, reused])] == ["Photos/new.jpg"]
    assert parse([problem, repair, reused, repair]) == []
    # The old file still needs help if it had a second, unrepaired block.
    other = problem.replace("40960", "81920").replace("03:11:00", "03:10:00")
    old, new = parse([other, problem, repair, reused])
    assert old["path"] == "Photos/fixed.jpg" and old["found_at"] == parse([other])[0]["found_at"]
    assert new["path"] == "Photos/new.jpg" and new["inode"] == 301


def test_backup_recovery_uses_actual_time_before_limiting_attempts(place, monkeypatch):
    from backend.services import offsite_backup

    path = os.path.join(place["share"], "2024", "Café day.jpg")
    monkeypatch.setattr(damaged_files, "_backup_sources", REAL_BACKUP_SOURCES)
    monkeypatch.setattr(file_versions, "copies", lambda path: [])
    monkeypatch.setattr(
        offsite_backup,
        "list_repos",
        lambda: [{"id": "weekly", "location": "rclone:test:", "initialized": True, "paths": [place["top"]]}],
    )
    # The five later wall-clock readings are actually older than the last two.
    times = ["2026-12-10T10:00:00+08:00"] * 5 + ["2026-12-10T08:00:00Z", "2026-12-10T07:00:00-02:00"]
    monkeypatch.setattr(
        offsite_backup,
        "snapshots",
        lambda rid: [{"id": str(i), "time": stamp, "paths": [place["top"]]} for i, stamp in enumerate(times)],
    )
    monkeypatch.setattr(offsite_backup, "browse", lambda *_: [{"name": os.path.basename(path), "is_dir": False}])
    attempts = []

    def restore(repo, snapshot, source, target):
        attempts.append(snapshot)
        _write(os.path.join(target, source.lstrip("/")), "from " + snapshot, 1000)
        if snapshot == "6":
            raise OSError(errno.EIO, "unreadable")

    monkeypatch.setattr(offsite_backup, "restore", restore)
    result = damaged_files.put_back(path, False)
    assert attempts == ["6", "5"] and _read(result["to"]) == "from 5"
    assert _read(path) == "today, damaged"
    assert not any(name.startswith(".kiboto-restore-") for name in os.listdir(os.path.dirname(path)))
    assert damaged_files._iso_time("invalid") == 0
    assert damaged_files._iso_time("2026-12-10T08:00:00") == damaged_files._iso_time(times[5])


def test_a_handled_file_reappears_if_a_new_scrub_finds_damage_after_repair(monkeypatch, tmp_path):
    monkeypatch.setattr(damaged_files, "_state_file", lambda: str(tmp_path / "marks.json"))
    check = {"name": "photos", "devices": ["sdb1", "sdc1"], "mountpoint": "/photos"}
    problem, repair = KERNEL[2:4]
    (first,) = damaged_files.btrfs_entries(check, damaged_files.parse_btrfs_kernel([problem]), only=True)
    damaged_files.mark_handled(first, "sam", False)
    marks = damaged_files._state()["handled"]
    assert damaged_files._hidden_for(first, marks, "sam")
    assert not damaged_files.parse_btrfs_kernel([problem, repair])
    again = problem.replace("03:11:00", "04:13:00").replace("/dev/sdc1", "/dev/sdb1")
    found = damaged_files.parse_btrfs_kernel([problem, repair, again])
    assert found[0]["member"] == "sdb1"
    (current,) = damaged_files.btrfs_entries(check, found, only=True)
    assert current["id"] == first["id"] and current["found_at"] > first["found_at"]
    assert not damaged_files._hidden_for(current, marks, "sam")


def test_a_partition_error_is_never_attributed_to_its_sibling(monkeypatch):
    pools = [
        {"name": dev, "devices": [dev], "errors": 1, "mountpoint": f"/mnt/{dev}", "fs_type": "btrfs"}
        for dev in ("sdb1", "sdb2")
    ]
    monkeypatch.setattr(pool_alerts, "checks", lambda: pools)
    logs = [KERNEL[0]]
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: logs)
    assert [e["pool"] for e in damaged_files.entries()[0]] == ["sdb1"]
    logs[0] = KERNEL[0].replace("sdb1", "sdb")
    assert not damaged_files.entries()[0]  # a whole-drive report is ambiguous here
    pools.pop()
    assert [e["pool"] for e in damaged_files.entries()[0]] == ["sdb1"]


def test_scrub_with_no_current_path_is_not_clean(client, auth_headers, monkeypatch, tmp_path):
    logs = [KERNEL[0]]
    pools = [
        {
            "name": dev,
            "devices": [dev],
            "errors": 1,
            "mountpoint": str(tmp_path / dev),
            "fs_type": "btrfs",
            "state": "finished",
            "finished_at": FOUND,
        }
        for dev in ("sdb1", "sdc1")
    ]
    monkeypatch.setattr(pool_alerts, "checks", lambda: pools)
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: logs)
    got = _list(client, auth_headers)
    assert [e["pool"] for e in got["items"]] == ["sdb1"]
    assert not got["checks"][0].get("unlocated") and got["checks"][1]["unlocated"]
    pools[0]["errors"] = 2
    mixed = _list(client, auth_headers)
    assert mixed["items"] and mixed["checks"][0]["unlocated"]
    pools[0]["errors"] = 1
    pools[0]["started_at"] = got["items"][0]["found_at"] + 1
    got = _list(client, auth_headers)
    assert not got["items"] and all(c["unlocated"] for c in got["checks"])


def test_reused_path_cannot_inherit_damage_marks_or_restore(client, auth_headers, monkeypatch, tmp_path):
    photo = tmp_path / "Photos" / "Ünïcode day.jpg"
    photo.parent.mkdir()
    photo.write_bytes(b"damaged")
    os.utime(photo, (1, 1))
    logs = [KERNEL[0].replace("inode 257", f"inode {photo.stat().st_ino}")]
    pools = [
        {
            "name": "photos",
            "devices": ["sdb1"],
            "errors": 1,
            "mountpoint": str(tmp_path),
            "fs_type": "btrfs",
            "state": "finished",
        }
    ]
    monkeypatch.setattr(pool_alerts, "checks", lambda: pools)
    monkeypatch.setattr(damaged_files, "_kernel_lines", lambda: logs)
    old = damaged_files.entries()[0][0]
    damaged_files.mark_handled(old, "sam", True)
    damaged_files._note_put_back(old["id"], {"state": "done", "found": old["found_at"]})
    photo.rename(photo.with_suffix(".old"))
    photo.write_bytes(b"new")
    os.utime(photo, (1, 1))
    got = _list(client, auth_headers)
    assert not got["items"] and got["checks"][0]["unlocated"]
    refused = client.post(
        "/api/storage/damaged-files/put-back", json={"id": old["id"], "how": "replace"}, headers=auth_headers
    )
    assert refused.status_code == 404 and photo.read_bytes() == b"new"
    logs[0] = KERNEL[0].replace("inode 257", f"inode {photo.stat().st_ino}")
    item = _list(client, auth_headers)["items"][0]
    assert item["id"] != old["id"] and not item["put_back"] and not item["handled"]
    damaged_files._note_put_back(item["id"], {"state": "running", "found": item["found_at"], "process": 0})
    assert _list(client, auth_headers)["items"][0]["put_back"]["state"] == "failed"
    logs[0] = logs[0].replace("03:10:12", "03:10:13")
    assert _list(client, auth_headers)["items"][0]["put_back"] is None


def test_put_back_rechecks_inode_after_the_long_copy(place, monkeypatch):
    path = os.path.join(place["share"], "2024", "Café day.jpg")
    inode = os.stat(path).st_ino
    copy = file_versions._copy_file

    def changed(src, dest):
        copy(src, dest)
        os.rename(path, path + ".old")
        _write(path, "different", FOUND)

    monkeypatch.setattr(file_versions, "_copy_file", changed)
    answer = damaged_files.put_back(path, True, expected_inode=inode)
    assert answer["state"] == "failed" and _read(path) == "different"
