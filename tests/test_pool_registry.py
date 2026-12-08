"""The record of the pools Kiboto made.

Found with real tools on a Debian machine: a btrfs or ext4 pool was not listed after Kiboto made it
(the listing went by drive names and sizes), nothing mounted it again after a restart, and a write
into its empty folder landed on the system disk. A pool is now written down when it is made or
imported, listed from that record, brought back at start, and shown as missing when it is away."""

import json
import os

import pytest

from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal_storage import GenericLinuxStorageAdapter
from backend.services import pool_alerts


class Tools:
    """Pretend tools: `answers` maps the start of a command to (code, out, err); the rest succeed."""

    def __init__(self):
        self.ran = []
        self.answers = {}

    def __call__(self, cmd):
        self.ran.append(cmd)
        for start, answer in self.answers.items():
            if " ".join(cmd).startswith(start):
                return answer(cmd) if callable(answer) else answer
        return 0, "", ""

    def did(self, start):
        return [c for c in self.ran if " ".join(c).startswith(start)]


@pytest.fixture(autouse=True)
def _storage_everywhere(monkeypatch):
    """These tests are about other rules: any folder counts as inside the storage folder."""
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/")


@pytest.fixture
def tools():
    return Tools()


def _row(tmp_path, name="media", fs="btrfs", profile="raid1", uuid="u-1", **more):
    mp = str(tmp_path / "pools" / name)
    return reg.record(name, fs, profile, uuid, [str(tmp_path / "drive-a")], mp, **more)


# ---- the record itself


def test_a_pool_is_written_down_found_renamed_and_forgotten(tmp_path):
    assert reg.load() == []
    _row(tmp_path, options="noatime")
    _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    assert [r["name"] for r in reg.load()] == ["media", "tank"]
    assert reg.find("media")["options"] == "noatime" and reg.find("nope") is None
    _row(tmp_path, uuid="u-2")  # written again: in place of the older record
    assert [r["uuid"] for r in reg.load() if r["name"] == "media"] == ["u-2"]
    reg.set_ejected("media", True)
    reg.set_ejected("media", True)  # twice changes nothing
    assert reg.find("media")["ejected"] is True
    reg.rename("media", "films")
    assert reg.find("films") and not reg.find("media")
    assert reg.forget("films") is True and reg.forget("films") is False
    assert [r["name"] for r in reg.load()] == ["tank"]


def test_a_record_that_cannot_be_read_is_no_pools(tmp_path):
    path = reg._file()
    os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert reg.load() == []
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            [{"name": "ok", "fs_type": "ext4"}, {"name": "", "fs_type": "ext4"}, {"name": "x", "fs_type": "ntfs"}, 7], f
        )
    assert [r["name"] for r in reg.load()] == ["ok"]


def test_the_id_comes_from_the_file_system(tools):
    tools.answers["zpool get"] = (0, "123\n", "")
    tools.answers["blkid"] = (0, "abc-def\n", "")
    assert reg.read_uuid("zfs", "tank", "", tools) == "123"
    assert reg.read_uuid("ext4", "docs", "/dev/sdb", tools) == "abc-def"
    tools.answers["blkid"] = (2, "", "nothing")
    assert reg.read_uuid("btrfs", "docs", "/dev/sdb", tools) == ""


def test_there_means_this_very_pool(tmp_path, tools):
    row = _row(tmp_path)
    tools.answers["findmnt"] = (0, "u-1\n", "")
    assert reg.is_there(row, tools) is True
    tools.answers["findmnt"] = (0, "someone-else\n", "")  # another file system sits on its folder
    assert reg.is_there(row, tools) is False
    tools.answers["findmnt"] = (1, "", "")
    assert reg.is_there(row, tools) is False
    z = _row(tmp_path, name="tank", fs="zfs", uuid="42")
    tools.answers["zpool get"] = (0, "42\n", "")
    assert reg.is_there(z, tools) is True
    tools.answers["zpool get"] = (1, "", "no such pool")
    assert reg.is_there(z, tools) is False


def test_only_an_empty_unmounted_folder_is_made_unwritable(tmp_path, tools):
    empty, full = tmp_path / "empty", tmp_path / "full"
    empty.mkdir()
    full.mkdir()
    (full / "a.txt").write_text("x")
    reg.protect(str(empty), tools)
    reg.protect(str(full), tools)
    reg.protect(str(tmp_path / "not-there"), tools)
    assert tools.did("chattr") == [["chattr", "+i", str(empty)]]
    tools.answers["chattr +i"] = (1, "", "Operation not supported")
    reg.protect(str(empty), tools)  # a file system without the flag: left as it is
    reg.unprotect(str(empty), tools)
    reg.unprotect(str(tmp_path / "not-there"), tools)
    assert tools.did("chattr -i") == [["chattr", "-i", str(empty)]]


# ---- bringing a pool back


def test_a_pool_that_is_there_is_left_alone(tmp_path, tools):
    row = _row(tmp_path)
    tools.answers["findmnt"] = (0, "u-1\n", "")
    assert reg.bring_back(row, tools) == ""
    assert not tools.did("mount")


def test_btrfs_is_scanned_then_mounted_by_its_id(tmp_path, tools):
    row = _row(tmp_path, options="noatime")
    tools.answers["findmnt"] = (1, "", "")
    assert reg.bring_back(row, tools) == ""
    names = [c[0] + " " + c[1] for c in tools.ran]
    assert names.index("btrfs device") < names.index("mount -o")
    assert tools.did("mount") == [["mount", "-o", "noatime,nosuid,nodev", "--", "UUID=u-1", row["mountpoint"]]]
    assert tools.did("chattr +i")  # the new folder is closed before anything is mounted on it


def test_a_mirror_with_a_drive_gone_comes_up_read_only(tmp_path, tools):
    row = _row(tmp_path, options="noatime")
    tools.answers["findmnt"] = (1, "", "")
    tools.answers["mount -o noatime,nosuid,nodev -- UUID"] = (32, "", "fsconfig() failed")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("mount")[-1] == [
        "mount",
        "-o",
        "noatime,nosuid,nodev,degraded,ro",
        "--",
        "UUID=u-1",
        row["mountpoint"],
    ]
    tools.answers["mount -o noatime,nosuid,nodev,degraded,ro"] = (32, "", "still no")
    assert "fsconfig" in reg.bring_back(row, tools)


def test_a_pool_without_a_second_copy_is_not_forced(tmp_path, tools):
    row = _row(tmp_path, name="docs", fs="ext4", profile="single", uuid="e-1")
    tools.answers["findmnt"] = (1, "", "")
    tools.answers["mount"] = (32, "", "can't find UUID=e-1")
    assert "can't find" in reg.bring_back(row, tools)
    assert tools.did("mount") == [["mount", "-o", "nosuid,nodev", "--", "UUID=e-1", row["mountpoint"]]]


def test_zfs_is_imported_by_its_id(tmp_path, tools):
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    tools.answers["zpool get"] = (1, "", "no such pool")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("zpool import") == [["zpool", "import", "42"]]
    tools.answers["zpool import"] = (1, "", "no pools available to import")
    assert "no pools available" in reg.bring_back(row, tools)


def test_what_cannot_be_found_says_why(tmp_path, tools):
    row = _row(tmp_path, uuid="")
    tools.answers["findmnt"] = (1, "", "")
    assert "no id" in reg.bring_back(row, tools)
    blocked = tmp_path / "a-file"
    blocked.write_text("x")
    row2 = reg.record("docs", "ext4", "single", "e-1", [], str(blocked / "docs"))
    assert reg.bring_back(row2, tools)  # its folder cannot be made


def test_start_brings_back_all_but_the_ejected(tmp_path, tools):
    _row(tmp_path)
    _row(tmp_path, name="docs", fs="ext4", profile="single", uuid="e-1")
    _row(tmp_path, name="away", fs="ext4", profile="single", uuid="e-2")
    reg.set_ejected("away", True)
    tools.answers["findmnt"] = (1, "", "")
    tools.answers["mount -o nosuid,nodev -- UUID=e-1"] = (32, "", "can't find UUID=e-1")
    done = reg.bring_back_all(tools)
    assert done == {"media": "", "docs": "can't find UUID=e-1"}


# ---- the adapter keeps the record and lists from it


@pytest.fixture
def nas(tmp_path, tools):
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))
    adapter._run_cmd = tools
    adapter._resolve_disk_path = lambda d: d
    adapter._discover_hal_disks = lambda: []
    return adapter


def _pool(adapter, name):
    return next((p for p in adapter.list_pools() if p.id == name), None)


def test_a_made_pool_is_written_down_and_listed(nas, tools, tmp_path):
    a, b = tmp_path / "drive-a", tmp_path / "drive-b"
    a.write_text("")
    b.write_text("")
    tools.answers["blkid -o value -s UUID"] = (0, "u-9\n", "")
    mp = str(tmp_path / "pools" / "media")
    nas.create_pool("media", "btrfs", "raid1", [str(a), str(b)], mp)
    row = reg.find("media")
    assert (row["uuid"], row["profile"], row["members"]) == ("u-9", "raid1", [str(a), str(b)])
    assert row["options"].startswith("compress=zstd")
    tools.answers["findmnt -rno UUID -M"] = (0, "u-9\n", "")
    tools.answers["btrfs filesystem show"] = (0, "Label: media  uuid: u-9\n devid 1\n devid 2\n", "")
    p = _pool(nas, "media")
    assert (p.status, p.fs_type, p.fs_profile, p.pool_type, p.parity_protected) == (
        "HEALTHY",
        "btrfs",
        "raid1",
        "btrfs_raid",
        True,
    )
    assert [m.status for m in p.members] == ["OK", "OK"] and p.total_bytes > 0
    tools.answers["btrfs filesystem show"] = (0, "Label: media\n devid 1\n *** Some devices missing\n", "")
    assert _pool(nas, "media").status == "DEGRADED"


def test_a_pool_that_is_not_there_is_missing_not_gone(nas, tools, tmp_path):
    reg.record("docs", "ext4", "single", "e-1", [str(tmp_path / "unplugged")], str(tmp_path / "pools" / "docs"))
    reg.record("tank", "zfs", "raidz1", "42", [], "/mnt/tank")
    tools.answers["findmnt -rno UUID -M"] = (1, "", "")
    tools.answers["zpool list"] = (0, "", "")
    docs, tank = _pool(nas, "docs"), _pool(nas, "tank")
    assert (docs.status, docs.total_bytes, [m.status for m in docs.members]) == ("MISSING", 0, ["MISSING"])
    assert (tank.status, tank.pool_type, tank.parity_protected) == ("MISSING", "zfs_raid", True)
    with pytest.raises(RuntimeError, match="was not found"):
        nas.trigger_scrub("docs")
    kinds = [(x["kind"], x["subject"]) for x in pool_alerts.problems(nas.list_pools())]
    assert ("pool_missing", "docs") in kinds and ("pool_missing", "tank") in kinds
    assert not [k for k in kinds if k[0].startswith("disk_")]  # one alert for the pool, none per drive


def test_an_ejected_pool_is_away_on_purpose_and_can_be_found_again(nas, tools, tmp_path):
    mp = tmp_path / "pools" / "docs"
    mp.mkdir(parents=True)
    reg.record("docs", "ext4", "single", "e-1", [], str(mp))
    tools.answers["findmnt -rno UUID -M"] = (0, "e-1\n", "")
    tools.answers["fuser"] = (1, "", "")
    assert nas.export_pool("docs")["status"] == "exported"
    assert reg.find("docs")["ejected"] is True and _pool(nas, "docs") is None
    tools.answers["zpool import"] = (1, "", "")
    assert {
        "pool_id": "docs",
        "fs_type": "ext4",
        "status": "EJECTED",
        "detachable": True,
    } in nas.discover_external_pools()
    tools.answers["blkid -U"] = (2, "", "")  # its drive is not connected: nothing to find
    assert nas.discover_external_pools() == []
    tools.answers["findmnt -rno UUID -M"] = (1, "", "")
    res = nas.import_pool("docs", fs_type="ext4")
    assert res["status"] == "imported" and res["mountpoint"] == str(mp)
    assert tools.did("mount -o nosuid,nodev -- UUID=e-1") and reg.find("docs")["ejected"] is False
    tools.answers["mount"] = (32, "", "can't find UUID=e-1")
    with pytest.raises(RuntimeError, match="docs could not be mounted: can't find"):
        nas.import_pool("docs", fs_type="ext4")


def test_an_imported_pool_is_written_down(nas, tools, tmp_path):
    # a ZFS pool from elsewhere is only looked at; it is written down when changes are allowed
    # (tests/test_pool_import_careful.py). A btrfs or ext4 pool is mounted, and written down at once.
    nas.import_pool("tank", fs_type="zfs")
    assert reg.find("tank") is None
    tools.answers["findmnt -rno UUID -M"] = (0, "b-5\n", "")
    tools.answers["findmnt -rno SOURCE -M"] = (0, "/dev/sdq1\n", "")
    res = nas.import_pool("backup", fs_type="btrfs", target_mount=str(tmp_path / "pools" / "backup"))
    assert res["status"] == "imported"
    row = reg.find("backup")
    assert (row["uuid"], row["members"], row["origin"]) == ("b-5", ["/dev/sdq1"], "imported")


def _links(tmp_path, monkeypatch, **links):
    """A /dev/disk/by-id of its own: each link name leads to a pretend kernel device."""
    dev, by_id = tmp_path / "dev", tmp_path / "by-id"
    dev.mkdir(exist_ok=True)
    by_id.mkdir(exist_ok=True)
    for name, kernel in links.items():
        (dev / kernel).touch()
        (by_id / name).symlink_to(dev / kernel)
    monkeypatch.setattr(reg, "BY_ID", str(by_id))
    real = os.path.realpath
    monkeypatch.setattr(
        reg.os.path, "realpath", lambda p, **k: real(str(dev / p[5:])) if p.startswith("/dev/") else real(p, **k)
    )
    return by_id


def test_a_pool_taken_in_names_its_drives_by_id(nas, tools, tmp_path, monkeypatch):
    by_id = _links(tmp_path, monkeypatch, **{"virtio-DT40B": "vde", "virtio-DT40B-part1": "vde1", "dm-name-x": "vde"})
    tools.answers["findmnt -rno UUID -M"] = (0, "e-5\n", "")
    tools.answers["findmnt -rno SOURCE -M"] = (0, "/dev/vde\n", "")
    nas.import_pool("docs", fs_type="ext4", target_mount=str(tmp_path / "pools" / "docs"))
    assert reg.find("docs")["members"] == [str(by_id / "virtio-DT40B")]
    tools.answers["findmnt -rno SOURCE -M"] = (0, "/dev/vde1\n", "")  # on a partition: its own link
    nas.import_pool("part", fs_type="ext4", target_mount=str(tmp_path / "pools" / "part"))
    assert reg.find("part")["members"] == [str(by_id / "virtio-DT40B-part1")]
    tools.answers["findmnt -rno SOURCE -M"] = (0, "/dev/sdz\n", "")  # no link leads to it: as it is
    nas.import_pool("bare", fs_type="ext4", target_mount=str(tmp_path / "pools" / "bare"))
    assert reg.find("bare")["members"] == ["/dev/sdz"]
    assert reg.lasting_name("/dev/mapper/kb-docs-0") == "/dev/mapper/kb-docs-0"  # no kernel name


def test_a_pool_recorded_by_kernel_name_is_named_by_id_once_at_start(tmp_path, tools, monkeypatch):
    by_id = _links(tmp_path, monkeypatch, **{"ata-WD_RED_SER1": "sdc", "wwn-0x5000": "sdc", "ata-WD_RED_SER2": "sdd"})
    mp = str(tmp_path / "pools" / "docs")
    # recorded as /dev/sdb: after a restart that name is another drive; the pool's own UUID finds its drive
    reg.record("docs", "ext4", "", "e-1", ["/dev/sdb"], mp, origin="imported")
    reg.record("media", "btrfs", "raid1", "b-2", ["/dev/sdb", "/dev/sdx"], str(tmp_path / "pools" / "media"))
    reg.record("away", "ext4", "", "a-3", ["/dev/sdq"], str(tmp_path / "pools" / "away"))
    reg.record("keep", "ext4", "", "k-4", [str(by_id / "ata-WD_RED_SER2")], str(tmp_path / "pools" / "keep"))
    there = {"docs": "e-1", "media": "b-2", "keep": "k-4"}
    tools.answers["findmnt -rno UUID -M"] = lambda cmd: (0, there.get(os.path.basename(cmd[-1]), "") + "\n", "")
    tools.answers["mount -o nosuid,nodev -- UUID=a-3"] = (32, "", "can't find UUID=a-3")
    tools.answers["lsblk"] = (0, "/dev/sda\n/dev/sdb x-9\n/dev/sdc e-1\n/dev/sdd b-2\n/dev/sde b-2\n", "")
    done = reg.bring_back_all(tools)
    assert done["away"] and len(tools.did("lsblk")) == 2  # docs and media; keep names its drive by id
    assert done["docs"] == "" and reg.find("docs")["members"] == [str(by_id / "wwn-0x5000")]
    assert reg.find("media")["members"] == ["/dev/sdb", "/dev/sdx"]  # /dev/sde has no link: next start
    assert reg.find("keep")["members"] == [str(by_id / "ata-WD_RED_SER2")]
    assert reg.find("away")["members"] == ["/dev/sdq"]  # not there: left for a later start
    reg.bring_back_all(tools)  # once: docs names its drive by id now and is not looked at again
    assert len(tools.did("lsblk")) == 3  # only media, still waiting for a link
    tools.answers["lsblk"] = (1, "", "lsblk: failed")
    assert reg.lasting_members(reg.find("media"), tools) is None
    assert reg.lasting_members({"fs_type": "zfs", "uuid": "1", "members": ["/dev/sdb"]}, tools) is None

    # on md RAID or LVM the UUID is on the array or volume, not on the drives: the record is left alone
    tools.answers["lsblk"] = (0, "/dev/sdc\n/dev/sdd\n/dev/md0 e-1\n", "")
    assert reg.lasting_members({"fs_type": "ext4", "uuid": "e-1", "members": ["/dev/sdb", "/dev/sdx"]}, tools) is None
    tools.answers["lsblk"] = (0, "/dev/mapper/vg-docs e-1\n", "")
    assert reg.lasting_members({"fs_type": "ext4", "uuid": "e-1", "members": ["/dev/sdb"]}, tools) is None
    # a drive more or fewer than recorded is not a one-for-one stand-in either
    tools.answers["lsblk"] = (0, "/dev/sdc e-1\n/dev/sdd e-1\n", "")
    assert reg.lasting_members({"fs_type": "ext4", "uuid": "e-1", "members": ["/dev/sdb"]}, tools) is None


def test_disconnect_erase_and_rename_keep_the_record_true(nas, tools, tmp_path, monkeypatch):
    mp = tmp_path / "pools" / "docs"
    mp.mkdir(parents=True)
    reg.record("docs", "ext4", "single", "e-1", [], str(mp))
    reg.record("media", "btrfs", "single", "u-1", [], str(tmp_path / "pools" / "media"))
    tools.answers["findmnt -rno UUID -M"] = lambda cmd: (0, "e-1\n" if cmd[-1].endswith("docs") else "u-1\n", "")
    assert nas.destroy_pool("docs")["status"] == "disconnected"
    assert reg.find("docs")["ejected"] is True
    res = nas.rename_pool("media", "films")
    assert res["status"] == "renamed" and reg.find("films") and not reg.find("media")

    from backend.hardware.pal import pool_erase

    monkeypatch.setattr(
        pool_erase, "plan", lambda pool, run: {"pool": pool.id, "mountpoint": str(mp), "drives": ["/dev/sdz"]}
    )
    monkeypatch.setattr(pool_erase, "execute", lambda plan, run: plan["drives"])
    reg.set_ejected("docs", False)
    assert nas.erase_pool("docs")["status"] == "erased"
    assert reg.find("docs") is None and not mp.exists()


def test_start_up_step(monkeypatch, tools, tmp_path):
    """Start brings the recorded pools back with the boot unit's own runner, as root: through the
    host door on a machine Kiboto runs, here in the tests where there is no door."""
    from backend import main
    from backend.services import pools_at_boot

    seen = []
    monkeypatch.setattr(reg, "bring_back_all", lambda run: seen.append(run) or {})
    main._bring_pools_back()
    assert seen == []  # no recorded pools: nothing is asked
    _row(tmp_path)
    main._bring_pools_back()
    assert seen == [pools_at_boot._run]

    def broken(run):
        raise RuntimeError("no zpool")

    monkeypatch.setattr(reg, "bring_back_all", broken)
    main._bring_pools_back()  # logged, and the start goes on


def test_the_root_service_gives_the_record_to_the_data_folders_owner(tmp_path, monkeypatch):
    """Found by the Kiboto OS update check: on a fresh machine the root service wrote the record as
    root's, the web process (its own user) could not read it, and a new pool looked like the system
    disk until the next start, so no shared folder could go on it."""
    monkeypatch.setattr(reg, "DATA_DIR", str(tmp_path))
    given = []
    monkeypatch.setattr(
        reg.os, "chown", lambda path, uid, gid, follow_symlinks=True: given.append((path, uid, gid, follow_symlinks))
    )
    real_stat = os.stat
    monkeypatch.setattr(
        reg.os,
        "stat",
        lambda path, *a, **k: (
            type("S", (), {"st_uid": 999, "st_gid": 998})() if path == str(tmp_path) else real_stat(path, *a, **k)
        ),
    )
    monkeypatch.setattr(reg.os, "geteuid", lambda: 0)
    reg.record("tank", "zfs", "mirror", "1", ["/dev/vdb", "/dev/vdc"], "/mnt/storage/tank")
    record = reg._file()
    assert given == [(os.path.dirname(record), 999, 998, False), (record, 999, 998, False)]
    # the web process writing it itself, or a data folder that is root's: nothing to hand over
    given.clear()
    monkeypatch.setattr(reg.os, "geteuid", lambda: 999)
    reg.record("tank", "zfs", "mirror", "1", ["/dev/vdb", "/dev/vdc"], "/mnt/storage/tank")
    monkeypatch.setattr(reg.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        reg.os,
        "stat",
        lambda path, *a, **k: (
            type("S", (), {"st_uid": 0, "st_gid": 0})() if path == str(tmp_path) else real_stat(path, *a, **k)
        ),
    )
    reg.record("tank", "zfs", "mirror", "1", ["/dev/vdb", "/dev/vdc"], "/mnt/storage/tank")
    assert given == []


def test_handing_the_record_over_never_stops_the_pool_being_recorded(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(reg, "DATA_DIR", str(tmp_path / "gone"))  # a data folder that cannot be read
    monkeypatch.setattr(reg.os, "geteuid", lambda: 0)
    tried = []
    monkeypatch.setattr(reg.os, "chown", lambda *a, **k: tried.append(a))
    reg.record("tank", "zfs", "mirror", "1", ["/dev/vdb", "/dev/vdc"], "/mnt/storage/tank")
    assert tried == [] and reg.find("tank")

    def refuse(*a, **k):
        raise PermissionError("no")

    monkeypatch.setattr(reg, "DATA_DIR", str(tmp_path))
    real_stat = os.stat
    monkeypatch.setattr(
        reg.os,
        "stat",
        lambda path, *a, **k: (
            type("S", (), {"st_uid": 999, "st_gid": 998})() if path == str(tmp_path) else real_stat(path, *a, **k)
        ),
    )
    monkeypatch.setattr(reg.os, "chown", refuse)
    reg.record("media", "zfs", "single", "2", ["/dev/vdd"], "/mnt/storage/media")
    assert reg.find("media") and "could not be given to the data folder's owner" in caplog.text


def test_a_pool_mounted_with_the_hosts_drive_name_is_there_inside_a_container(tmp_path, monkeypatch):
    """findmnt gives no UUID when the mount's source is the host's name for the drive (/dev/nvme0n1),
    which a container only has as /host/dev/nvme0n1: the mounted pool showed as Not found (#71)."""
    from backend import config

    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path / "sys"))
    monkeypatch.setattr(config, "HOST_DEV", "/host/dev")
    (tmp_path / "sys" / "fs" / "btrfs" / "1234-abcd").mkdir(parents=True)
    said = {"UUID": "", "FSTYPE": "btrfs", "SOURCE": "/dev/nvme0n1[/@shares]"}
    asked = []

    def run(cmd):
        asked.append(cmd)
        if cmd[0] == "findmnt":
            return 0, said[cmd[2]] + "\n", ""
        if cmd[0] == "blkid":
            return 0, "9999-ext4\n", ""
        return 1, "", ""

    fast = {"name": "fast", "fs_type": "btrfs", "uuid": "1234-abcd", "mountpoint": "/mnt/storage/fast"}
    assert reg.is_there(fast, run) is True
    assert reg.is_there({**fast, "uuid": "other"}, run) is False
    said["FSTYPE"] = ""  # nothing of btrfs mounted there: asked through the host's /dev
    plain = {"name": "plain", "fs_type": "ext4", "uuid": "9999-ext4", "mountpoint": "/mnt/storage/plain"}
    assert reg.is_there(plain, run) is True
    assert asked[-1] == ["blkid", "-s", "UUID", "-o", "value", "/host/dev/nvme0n1"]
    monkeypatch.setattr(config, "HOST_DEV", "/dev")  # not in a container: findmnt had it right
    assert reg.is_there(plain, run) is False
    said["SOURCE"] = "server:/export"
    monkeypatch.setattr(config, "HOST_DEV", "/host/dev")
    assert reg.is_there(plain, run) is False


# ---- B3: a ZFS pool's folder while the pool is away
@pytest.fixture
def storage(tmp_path, monkeypatch):
    root = tmp_path / "pools"
    root.mkdir()
    monkeypatch.setattr(reg.config, "POOL_PATH", str(root))
    return root


def test_a_zfs_folder_is_made_unwritable_before_and_after_the_import(tmp_path, tools, storage):
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    tools.answers["zpool get"] = (1, "", "no such pool")
    tools.answers["zpool import"] = (1, "", "no pools available to import")
    assert "no pools available" in reg.bring_back(row, tools)
    mp = row["mountpoint"]
    assert os.path.isdir(mp)  # made, so Docker cannot make it writable for an app
    assert tools.did("chattr") == [["chattr", "+i", mp], ["chattr", "+i", mp]]
    assert tools.ran.index(["chattr", "+i", mp]) < tools.ran.index(["zpool", "import", "42"])


def test_a_pool_imported_at_boot_but_locked_gets_its_folder_locked(tmp_path, tools, storage):
    """Debian's zfs-import-cache imports Kiboto's pools before Kiboto starts: an encrypted one without
    automatic unlock is there but not mounted, and its folder took writes."""
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    tools.answers["zpool get"] = (0, "42", "")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("chattr") == [["chattr", "+i", row["mountpoint"]]] and not tools.did("zpool import")


def test_a_zfs_folder_with_files_or_a_mount_is_left_as_it_is(tmp_path, tools, storage):
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    os.makedirs(row["mountpoint"])
    (storage / "tank" / "left.txt").write_text("x")
    tools.answers["zpool get"] = (1, "", "no such pool")
    assert reg.bring_back(row, tools) == ""
    assert not tools.did("chattr")


def test_a_pool_taken_in_whose_root_mounts_there_is_locked_while_it_waits_for_its_key(tmp_path, tools, storage):
    """After a move from the Companion every pool is a taken-in one: an encrypted pool imported at
    boot but locked must not leave its folder to the apps (OS10-STORAGE-4)."""
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42", origin="imported")
    mp = row["mountpoint"]
    tools.answers["zpool get"] = (0, "42", "")
    tools.answers["zfs get -H -o value canmount,mountpoint tank"] = (0, f"on\n{mp}\n", "")
    assert reg.bring_back(row, tools) == ""
    assert tools.did("chattr") == [["chattr", "+i", mp]]
    assert reg.find("tank")["root_mounts"] is True


@pytest.mark.parametrize("origin", ["created", "imported"])
def test_a_zfs_pool_locked_now_has_its_empty_folder_made_unwritable_at_once(
    tmp_path, tools, storage, monkeypatch, origin
):
    """VM trial T25-3: after a lock the empty folder stayed writable until the next start."""
    from backend.hardware.pal import pool_encryption

    monkeypatch.setattr(pool_encryption, "encryption_status", lambda pid, do=None, **_kw: (True, False))
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42", origin=origin)
    mp = row["mountpoint"]
    os.makedirs(mp)
    tools.answers["zfs get -H -o value canmount,mountpoint tank"] = (0, f"on\n{mp}\n", "")
    assert pool_encryption.lock_pool_here("tank", do=tools)["status"] == "locked"
    assert tools.did("zfs unload-key") and tools.did("chattr") == [["chattr", "+i", mp]]


def test_a_pool_taken_in_that_is_away_is_locked_by_what_was_seen_last(tmp_path, tools, storage):
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42", origin="imported")
    tools.answers["zpool get"] = (1, "", "no such pool")
    tools.answers["zpool import"] = (1, "", "no pools available to import")
    tools.answers["zfs get"] = (1, "", "dataset does not exist")
    reg.bring_back(row, tools)
    assert not tools.did("chattr")  # never seen mounting: left as it is
    reg._set_root_mounts("tank", True, "")
    reg.bring_back(reg.find("tank"), tools)
    assert tools.did("chattr") == [["chattr", "+i", row["mountpoint"]]] * 2


def test_a_pool_taken_in_whose_root_does_not_mount_is_never_locked(tmp_path, tools, storage):
    """Its root dataset does not mount (canmount=off) while children need folders made inside it."""
    row = _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42", origin="imported")
    reg._set_root_mounts("tank", True, "")
    tools.answers["zpool get"] = (0, "42", "")
    tools.answers["zfs get -H -o value canmount,mountpoint tank"] = (0, f"off\n{row['mountpoint']}\n", "")
    reg.bring_back(reg.find("tank"), tools)
    assert not tools.did("chattr")
    assert reg.find("tank")["root_mounts"] is False
    tools.answers["zfs get -H -o value canmount,mountpoint tank"] = (0, "on\n/tank\n", "")  # outside storage
    reg.bring_back(reg.find("tank"), tools)
    assert not tools.did("chattr")
    assert reg.find("tank")["mountpoint"] == "/tank"
    reg.protect_zfs(None, tools)  # not recorded at all (a pool disconnected that Kiboto never knew)
    assert not tools.did("chattr")


@pytest.mark.parametrize("where", ["", "/", "/tank", "pools", "pools/../elsewhere/tank"])
def test_only_a_folder_strictly_inside_the_storage_folder_is_locked(where, tmp_path, tools, storage):
    """The storage folder itself must stay writable for the other pools' folders; a pool mounted
    elsewhere (/tank, a USB disk) is not Kiboto's to lock."""
    (tmp_path / "elsewhere").mkdir()
    path = where if where.startswith("/") or not where else str(tmp_path / where)
    reg.protect_zfs_folder(path, tools)
    assert not tools.did("chattr")
    reg.protect_zfs_folder(str(storage / "tank"), tools)
    assert tools.did("chattr") == [["chattr", "+i", str(storage / "tank")]]


def test_a_zfs_folder_whose_parent_is_gone_is_not_made(tools, storage):
    reg.protect_zfs_folder(str(storage / "no" / "tank"), tools)
    assert not (storage / "no").exists() and not tools.did("chattr")


def test_a_new_zfs_pools_folder_is_locked_before_zfs_mounts_over_it(nas, tools, tmp_path):
    """Locked while empty from the start: Debian imports the pool at boot before Kiboto runs, so a pool
    that stays locked (encrypted) or away never had a writable folder to fill."""
    (tmp_path / "pools").mkdir()
    a = tmp_path / "drive-a"
    a.write_text("")
    mp = str(tmp_path / "pools" / "tank")
    tools.answers["zpool get"] = (0, "42", "")
    nas.create_pool("tank", "zfs", "single", [str(a)], mp)
    chattr = tools.ran.index(["chattr", "+i", mp])
    create = next(i for i, c in enumerate(tools.ran) if c[:2] == ["zpool", "create"])
    assert chattr < create


# ---- B5: Debian's own monthly scrub
def test_debians_monthly_scrub_is_turned_off_once_on_each_zfs_pool_at_start(tmp_path, tools):
    _row(tmp_path, name="tank", fs="zfs", profile="mirror", uuid="42")
    _row(tmp_path, name="media")  # btrfs: Debian's cron is for ZFS only
    tools.answers["zpool get"] = (0, "42", "")
    tools.answers["findmnt"] = (0, "u-1", "")
    tools.answers["zfs get -H -o value org.debian:periodic-scrub"] = (0, "-\n", "")
    assert reg.bring_back_all(tools) == {"tank": "", "media": ""}
    assert tools.did("zfs set org.debian") == [["zfs", "set", "org.debian:periodic-scrub=disable", "tank"]]
    tools.answers["zfs get -H -o value org.debian:periodic-scrub"] = (0, "disable\n", "")
    reg.bring_back_all(tools)
    assert len(tools.did("zfs set org.debian")) == 1  # already off: nothing written


def test_a_new_zfs_pool_is_made_with_debians_scrub_off(nas, tools, tmp_path):
    (tmp_path / "pools").mkdir()
    a = tmp_path / "drive-a"
    a.write_text("")
    tools.answers["zpool get"] = (0, "42", "")
    nas.create_pool("tank", "zfs", "single", [str(a)], str(tmp_path / "pools" / "tank"))
    create = next(c for c in tools.ran if c[:2] == ["zpool", "create"])
    assert create[create.index("org.debian:periodic-scrub=disable") - 1] == "-O"


def test_a_luks_pool_waiting_for_its_key_does_not_keep_the_restore_mark(tmp_path, tools, monkeypatch):
    """B3-7: the mark stayed while any pool gave a reason, LUKS_LOCKED included, forever."""
    monkeypatch.setattr(reg, "DATA_DIR", str(tmp_path))
    flag = tmp_path / reg.ADOPT_FLAG
    flag.write_text("")
    (tmp_path / (reg.ADOPT_FLAG + ".started")).write_text("1")
    answers = {"tank": "", "vault": reg.LUKS_LOCKED}
    monkeypatch.setattr(reg, "load", lambda: [{"name": n} for n in answers])
    monkeypatch.setattr(reg, "bring_back", lambda row, run, force=False: answers[row["name"]])
    monkeypatch.setattr(reg, "no_debian_scrub", lambda row, run: False)
    answers["tank"] = "the drive is not there"
    reg.bring_back_all(tools)
    assert flag.exists()  # a pool that really failed keeps it
    answers["tank"] = ""
    reg.bring_back_all(tools)
    assert not flag.exists() and not (tmp_path / (reg.ADOPT_FLAG + ".started")).exists()
