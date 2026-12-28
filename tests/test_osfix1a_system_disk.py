"""The system disk is known as such however it is mounted, so the pool dialog never offers it."""

import json
import subprocess

import pytest

from backend.hardware import hal, pal_storage

GB = 1_000_000_000


def _disk(name, size, *children, **more):
    return {"name": name, "kname": name, "type": "disk", "size": size, "rota": True, "children": list(children), **more}


def _at(name, *folders, shown=None, children=()):
    """A partition mounted at `folders`; lsblk's MOUNTPOINT names one of them (`shown`)."""
    return {
        "name": name,
        "type": "part",
        "mountpoint": shown or (folders[0] if folders else None),
        "mountpoints": list(folders),
        "children": list(children),
    }


# as Kiboto OS is installed: one btrfs partition with several of its folders mounted
BTRFS = _disk("vda", 25 * GB, _at("vda1", "/var/lib/docker", "/"), _at("vda5", "[SWAP]"))
# with an encrypted system disk: the partition holds an LVM volume, which holds /
CRYPT = _disk(
    "sda",
    500 * GB,
    _at("sda1", "/boot"),
    _at("sda5", children=[_at("sda5_crypt", children=[_at("vg-root", "/var/log", "/"), _at("vg-swap", "[SWAP]")])]),
)
NO_BOOT_PART = _disk("sdc", 500 * GB, _at("sdc2", children=[_at("sdc2_crypt", "/home", "/")]))
EMPTY = _disk("vdb", 12 * GB, serial="SPARE1")


@pytest.fixture
def drives(monkeypatch):
    def set_(*disks, container=False):
        said = json.dumps({"blockdevices": list(disks)})
        asked = []

        def run(cmd, **_kw):
            asked.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, said, "")

        monkeypatch.setattr(hal.subprocess, "run", run)
        monkeypatch.setattr(hal.runtime, "in_container", lambda: container)
        hal.DiskDiscoveryHAL.clear_cache()
        roles = {r.dev_name: r.role for r in hal.DiskDiscoveryHAL.discover_physical_disks(force=True)}
        assert "MOUNTPOINTS" in asked[0][-1].split(",")
        return roles

    yield set_
    hal.DiskDiscoveryHAL.clear_cache()
    pal_storage.invalidate_storage_cache()  # the pools listed with these made-up drives


@pytest.mark.parametrize("disk", [BTRFS, CRYPT, NO_BOOT_PART], ids=["btrfs folders", "encrypted LVM", "encrypted"])
def test_the_system_disk_is_known_however_it_is_mounted(drives, disk):
    roles = drives(disk, EMPTY)
    assert roles[disk["name"]] == "os" and roles["vdb"] == "data"


def test_a_pool_beside_it_stays_a_data_drive(drives):
    assert drives(_disk("sdb", 4000 * GB, _at("sdb1", "/mnt/storage/vault", "/srv/apps")))["sdb"] == "data"


def test_the_drive_under_a_container_is_not_its_system_disk(drives):
    # Docker's data on a btrfs pool: the container's own / is a folder of that pool
    pool = _disk("sdb", 4000 * GB, _at("sdb1", "/data", "/"))
    assert drives(pool, container=True)["sdb"] == "data"


def test_the_pool_dialog_is_offered_only_the_empty_drive(drives, client, auth_headers, monkeypatch):
    # Kiboto OS's own reader (an earlier test may have left another system's) and no mount of the
    # machine this runs on: some of GitHub's have one that took every drive (test_drivefix1_free_drives)
    adapter = pal_storage.GenericLinuxStorageAdapter()
    monkeypatch.setattr(adapter, "_parse_mounts", list)
    monkeypatch.setattr(pal_storage, "_CACHED_ADAPTER", adapter)
    pal_storage.invalidate_storage_cache()
    drives(BTRFS, EMPTY)
    said = client.get("/api/storage/overview", headers=auth_headers).json()
    assert [d["dev"] for d in said["unassigned_disks"]] == ["vdb"]
    assert {d["dev"]: d["assigned"] for d in said["disks"]} == {"vda": True, "vdb": False}


def test_an_older_lsblk_without_the_column_still_lists_the_drives(monkeypatch):
    """util-linux before 2.37 refuses the whole command for one column it does not know."""
    said = json.dumps({"blockdevices": [_disk("sda", 500 * GB, _at("sda1", "/"), serial="S1"), EMPTY]})
    asked = []

    def run(cmd, **_kw):
        asked.append(cmd[-1].split(","))
        if "MOUNTPOINTS" in asked[-1]:
            return subprocess.CompletedProcess(cmd, 1, "", "lsblk: unknown column: MOUNTPOINTS")
        return subprocess.CompletedProcess(cmd, 0, said, "")

    monkeypatch.setattr(hal.subprocess, "run", run)
    listed = hal.DiskDiscoveryHAL._query_lsblk_disks()
    assert [d["name"] for d in listed] == ["sda", "vdb"] and len(asked) == 2
    assert [c for c in asked[0] if c != "MOUNTPOINTS"] == asked[1]
