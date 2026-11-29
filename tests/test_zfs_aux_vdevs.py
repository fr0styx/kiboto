"""Tests for ZFS auxiliary VDEVs (L2ARC cache, SLOG write log, hot spares) and encrypted ZFS re-import."""

import json

import pytest

STATUS_WITH_AUX = """  pool: tank
 state: ONLINE
config:

\tNAME                                STATE     READ WRITE CKSUM
\ttank                                ONLINE       0     0     0
\t  raidz1-0                          ONLINE       0     0     0
\t    /dev/disk/by-id/scsi-DATA1      ONLINE       0     0     0
\t    /dev/disk/by-id/scsi-DATA2      ONLINE       0     0     0
\t    /dev/disk/by-id/scsi-DATA3      ONLINE       0     0     0
\tlogs
\t  mirror-1                          ONLINE       0     0     0
\t    /dev/disk/by-id/nvme-SLOG1      ONLINE       0     0     0
\t    /dev/disk/by-id/nvme-SLOG2      ONLINE       0     0     0
\tcache
\t  /dev/disk/by-id/nvme-CACHE1       ONLINE       0     0     0
\tspares
\t  /dev/disk/by-id/scsi-SPARE1       AVAIL

errors: No known data errors
"""

STATUS_STRIPE = """  pool: fast
 state: ONLINE
config:

\tNAME                                STATE     READ WRITE CKSUM
\tfast                                ONLINE       0     0     0
\t  /dev/disk/by-id/scsi-DATA1        ONLINE       0     0     0

errors: No known data errors
"""


def _lsblk_json(rows):
    return json.dumps({"blockdevices": rows})


def test_zfs_aux_plan_add_and_remove(monkeypatch):
    from backend.hardware.pal import zfs_aux

    monkeypatch.setattr(zfs_aux, "_by_id_path", lambda p: p)
    ran: list[list[str]] = []

    def fake_run(cmd):
        ran.append(cmd)
        if cmd[:3] == ["zpool", "status", "-P"]:
            return (0, STATUS_WITH_AUX if cmd[-1] == "tank" else STATUS_STRIPE, "")
        if cmd[:3] == ["zpool", "get", "-H"]:
            return (0, "off\n", "")
        if cmd[:2] == ["lsblk", "-J"] and "-d" in cmd:
            return (
                0,
                _lsblk_json(
                    [
                        {"path": "/dev/disk/by-id/scsi-DATA1", "size": 8_000_000_000},
                        {"path": "/dev/disk/by-id/scsi-DATA2", "size": 8_000_000_000},
                        {"path": "/dev/disk/by-id/scsi-DATA3", "size": 8_000_000_000},
                    ]
                ),
                "",
            )
        if cmd[:2] == ["lsblk", "-J"]:
            return (
                0,
                _lsblk_json(
                    [
                        {
                            "name": "sdb",
                            "path": "/dev/sdb",
                            "size": 2_000_000_000,
                            "type": "disk",
                            "fstype": None,
                            "mountpoint": None,
                            "ro": False,
                        },
                        {
                            "name": "sdc",
                            "path": "/dev/sdc",
                            "size": 2_000_000_000,
                            "type": "disk",
                            "fstype": None,
                            "mountpoint": None,
                            "ro": False,
                        },
                        {
                            "name": "sdd",
                            "path": "/dev/sdd",
                            "size": 10_000_000_000,
                            "type": "disk",
                            "fstype": None,
                            "mountpoint": None,
                            "ro": False,
                        },
                    ]
                ),
                "",
            )
        if cmd[:2] == ["zpool", "add"] or cmd[:2] == ["zpool", "remove"]:
            return (0, "", "")
        return (1, "", "unexpected")

    # Plan parses mirrored SLOG, L2ARC cache, hot spare, and min_spare_bytes
    info = zfs_aux.plan_here("tank", do=fake_run)
    assert info["can_add_spare"] is True
    assert info["read_only"] is False
    roles = {(a["role"], a["device"], a["remove_target"]) for a in info["aux_vdevs"]}
    assert ("log", "/dev/disk/by-id/nvme-SLOG1", "mirror-1") in roles
    assert ("cache", "/dev/disk/by-id/nvme-CACHE1", "/dev/disk/by-id/nvme-CACHE1") in roles
    assert ("spare", "/dev/disk/by-id/scsi-SPARE1", "/dev/disk/by-id/scsi-SPARE1") in roles

    # Add cache, mirrored log, and hot spare
    r1 = zfs_aux.add_here("tank", "cache", ["/dev/sdb"], do=fake_run)
    assert r1["status"] == "added" and ["zpool", "add", "tank", "cache", "/dev/sdb"] in ran

    r2 = zfs_aux.add_here("tank", "log", ["/dev/sdb", "/dev/sdc"], do=fake_run)
    assert r2["status"] == "added" and ["zpool", "add", "tank", "log", "mirror", "/dev/sdb", "/dev/sdc"] in ran

    r3 = zfs_aux.add_here("tank", "spare", ["/dev/sdd"], do=fake_run)
    assert r3["status"] == "added" and ["zpool", "add", "tank", "spare", "/dev/sdd"] in ran

    # Rejects too-small spare, spare on non-redundant stripe, invalid role, and data-vdev removal
    with pytest.raises(ValueError, match="at least as large"):
        zfs_aux.add_here("tank", "spare", ["/dev/sdb"], do=fake_run)
    with pytest.raises(ValueError, match="redundant"):
        zfs_aux.add_here("fast", "spare", ["/dev/sdd"], do=fake_run)
    with pytest.raises(ValueError, match="cache, log, or spare"):
        zfs_aux.add_here("tank", "special", ["/dev/sdb"], do=fake_run)
    with pytest.raises(ValueError, match="not an empty"):
        zfs_aux.add_here("tank", "cache", ["/dev/sdz"], do=fake_run)

    # Remove mirrored log via leaf or group, and remove cache; refuse data drive!
    rm1 = zfs_aux.remove_here("tank", "/dev/disk/by-id/nvme-SLOG1", do=fake_run)
    assert rm1["device"] == "mirror-1" and ["zpool", "remove", "tank", "mirror-1"] in ran
    rm2 = zfs_aux.remove_here("tank", "/dev/disk/by-id/nvme-CACHE1", do=fake_run)
    assert rm2["role"] == "cache"
    with pytest.raises(ValueError, match="Only cache, log, and hot spare"):
        zfs_aux.remove_here("tank", "/dev/disk/by-id/scsi-DATA1", do=fake_run)


def test_zfs_aux_host_door_and_api_routes(client, auth_headers, monkeypatch):
    from backend.hardware.pal import zfs_aux
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType
    from backend.services import host_door

    # Host door ops registered and validate pool_id
    for op_name in ("storage.aux_plan", "storage.aux_add", "storage.aux_remove"):
        assert op_name in host_door.OPERATIONS
    monkeypatch.setattr(zfs_aux, "plan_here", lambda pool_id: {"pool_id": pool_id, "aux_vdevs": [], "drives": []})
    assert host_door.OPERATIONS["storage.aux_plan"].run(pool_id="tank")["pool_id"] == "tank"
    with pytest.raises(ValueError):
        host_door.OPERATIONS["storage.aux_plan"].run(pool_id="-bad")

    class FakeAdapter:
        def get_platform_type(self):
            return PlatformType.GENERIC_LINUX

        def get_capabilities(self):
            return PlatformCapabilities(
                platform=PlatformType.GENERIC_LINUX,
                is_observer_mode=False,
                can_create_pools=True,
            )

    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter())
    monkeypatch.setattr(zfs_aux, "plan", lambda pid: {"pool_id": pid, "aux_vdevs": [], "drives": []})
    monkeypatch.setattr(
        zfs_aux, "add", lambda pid, role, drives: {"status": "added", "pool_id": pid, "role": role, "drives": drives}
    )
    monkeypatch.setattr(
        zfs_aux, "remove", lambda pid, dev: {"status": "removed", "pool_id": pid, "role": "cache", "device": dev}
    )

    r_get = client.get("/api/storage/pools/tank/aux-vdevs", headers=auth_headers)
    assert r_get.status_code == 200 and r_get.json()["pool_id"] == "tank"

    r_add = client.post(
        "/api/storage/pools/tank/aux-vdevs", json={"role": "cache", "drives": ["/dev/sdb"]}, headers=auth_headers
    )
    assert r_add.status_code == 200 and r_add.json()["role"] == "cache"

    r_rm = client.post("/api/storage/pools/tank/aux-vdevs/remove", json={"device": "/dev/sdb"}, headers=auth_headers)
    assert r_rm.status_code == 200 and r_rm.json()["status"] == "removed"

    # Error mappings (404, 400, 409)
    monkeypatch.setattr(zfs_aux, "plan", lambda pid: (_ for _ in ()).throw(LookupError("missing")))
    assert client.get("/api/storage/pools/tank/aux-vdevs", headers=auth_headers).status_code == 404
    monkeypatch.setattr(zfs_aux, "plan", lambda pid: (_ for _ in ()).throw(RuntimeError("boom")))
    assert client.get("/api/storage/pools/tank/aux-vdevs", headers=auth_headers).status_code == 500
    monkeypatch.setattr(zfs_aux, "add", lambda *a: (_ for _ in ()).throw(ValueError("bad")))
    assert (
        client.post(
            "/api/storage/pools/tank/aux-vdevs", json={"role": "cache", "drives": ["/dev/sdb"]}, headers=auth_headers
        ).status_code
        == 400
    )
    monkeypatch.setattr(zfs_aux, "add", lambda *a: (_ for _ in ()).throw(RuntimeError("busy")))
    assert (
        client.post(
            "/api/storage/pools/tank/aux-vdevs", json={"role": "cache", "drives": ["/dev/sdb"]}, headers=auth_headers
        ).status_code
        == 409
    )
    monkeypatch.setattr(zfs_aux, "remove", lambda *a: (_ for _ in ()).throw(ValueError("data drive")))
    assert (
        client.post(
            "/api/storage/pools/tank/aux-vdevs/remove", json={"device": "/dev/sda"}, headers=auth_headers
        ).status_code
        == 400
    )
    monkeypatch.setattr(zfs_aux, "remove", lambda *a: (_ for _ in ()).throw(RuntimeError("in use")))
    assert (
        client.post(
            "/api/storage/pools/tank/aux-vdevs/remove", json={"device": "/dev/sda"}, headers=auth_headers
        ).status_code
        == 409
    )


def test_encrypted_zfs_reconnect_auto_unlocks(monkeypatch):
    """Re-importing an ejected encrypted ZFS pool calls unlock_at_boot and reports encryption state."""
    from backend.hardware.pal import pool_encryption, pool_registry
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    adapter = GenericLinuxStorageAdapter()
    monkeypatch.setattr(pool_registry, "find", lambda pid: {"name": pid, "fs_type": "zfs", "ejected": True})
    monkeypatch.setattr(pool_registry, "bring_back", lambda row, run: "")
    monkeypatch.setattr(pool_registry, "set_ejected", lambda pid, flag: None)
    unlocked: list[str] = []
    monkeypatch.setattr(pool_encryption, "unlock_at_boot", lambda pid, do=None: unlocked.append(pid) or "")
    monkeypatch.setattr(pool_encryption, "zfs_encryption_status", lambda pid, do=None: (True, False))

    res = adapter._import_pool_here("vault", fs_type="zfs")
    assert unlocked == ["vault"]
    assert res["encrypted"] is True and res["locked"] is False and res["read_only"] is False

    # External read-only encrypted ZFS import reports encrypted & locked
    monkeypatch.setattr(pool_registry, "find", lambda pid: None)
    monkeypatch.setattr(adapter, "_run_cmd", lambda cmd: (0, "", ""))
    monkeypatch.setattr(pool_encryption, "zfs_encryption_status", lambda pid, do=None: (True, True))
    res_ext = adapter._import_pool_here("foreign", fs_type="zfs")
    assert res_ext["read_only"] is True and res_ext["encrypted"] is True and res_ext["locked"] is True


def test_zfs_aux_by_id_and_edge_errors(monkeypatch, tmp_path):
    from backend.hardware.pal import zfs_aux

    # _by_id_path picks wwn-/nvme- symlink matching realpath, or falls back to original
    disk = tmp_path / "sda"
    disk.write_text("")
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    link_part = by_id / "ata-Disk-part1"
    link_part.symlink_to(disk)
    link_wwn = by_id / "wwn-0x5000"
    link_wwn.symlink_to(disk)
    link_scsi = by_id / "scsi-0QEMU"
    link_scsi.symlink_to(disk)
    monkeypatch.setattr(zfs_aux.os.path, "isdir", lambda d: d == "/dev/disk/by-id")
    monkeypatch.setattr(zfs_aux.os, "listdir", lambda d: ["ata-Disk-part1", "scsi-0QEMU", "wwn-0x5000"])
    monkeypatch.setattr(
        zfs_aux.os.path,
        "realpath",
        lambda x: str(disk) if x in (str(disk), "/dev/disk/by-id/wwn-0x5000", "/dev/disk/by-id/scsi-0QEMU") else x,
    )
    assert zfs_aux._by_id_path(str(disk)) == "/dev/disk/by-id/wwn-0x5000"
    assert zfs_aux._by_id_path("/dev/disk/by-id/already") == "/dev/disk/by-id/already"

    # _disk_sizes failure/invalid json, missing pool LookupError, readonly pool refusal, and door wrappers
    assert zfs_aux._disk_sizes(lambda cmd: (1, "", "err")) == {}
    assert zfs_aux._disk_sizes(lambda cmd: (0, "{bad", "")) == {}
    with pytest.raises(LookupError):
        zfs_aux.plan_here("missing", do=lambda cmd: (1, "", "no such pool"))

    def ro_run(cmd):
        if cmd[:3] == ["zpool", "status", "-P"]:
            return (0, STATUS_WITH_AUX, "")
        if cmd[:3] == ["zpool", "get", "-H"]:
            return (0, "on\n", "")
        return (0, "{}", "")

    with pytest.raises(ValueError, match="Allow changes"):
        zfs_aux.add_here("tank", "cache", ["/dev/sdb"], do=ro_run)
    with pytest.raises(ValueError, match="Allow changes"):
        zfs_aux.remove_here("tank", "/dev/disk/by-id/nvme-CACHE1", do=ro_run)
    with pytest.raises(ValueError, match="valid auxiliary"):
        zfs_aux.remove_here("tank", "-f", do=ro_run)
    with pytest.raises(ValueError, match="one drive, or two"):
        zfs_aux.add_here("tank", "log", ["/dev/a", "/dev/b", "/dev/c"], do=ro_run)
    with pytest.raises(ValueError, match="one hot spare"):
        zfs_aux.add_here("tank", "spare", ["/dev/a", "/dev/b"], do=ro_run)
