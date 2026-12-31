"""PR 3b: Full real-world drive hot-swap support tests.

Covers:
1. Zero-wake AHCI (HPCP/ESP), SAS HBA, SES enclosure, and Virtio-SCSI hot-swap detection.
2. USB vs internal hot-swap SATA/SAS classification in usb_mount, HAL, and ChassisEngine.
3. Safe unplug (disks.detach: validation, refusal guards, flush, spin-down, sysfs delete) & disks.rescan.
4. Host door operations, storage API endpoints, confirmation, and helper_access.NEVER.
5. Instant zero-wake hotplug detection in stats_collector + broadcaster.broadcast_event.
6. Bay-slot continuity on physical port_path across drive replacements.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types

import pytest

from backend import door, helper_access, runtime
from backend.broadcaster import StatsBroadcaster
from backend.hardware import chassis, usb_mount


def _hal():
    import backend.hardware.hal as _h

    return sys.modules["backend.hardware.hal"] if "backend.hardware.hal" in sys.modules else _h


from backend.hardware.pal import drive_hotswap, pool_live, pool_registry
from backend.hardware.pal.base import PlatformType, PoolMember, StoragePool
from backend.services import drive_check as dc
from backend.services import drive_replace_guide as rg
from backend.services import host_door, stats_collector

# ---------------------------------------------------------------------------
# 1. AHCI, SAS HBA, SES enclosure, and Virtio-SCSI hot-swap detection
# ---------------------------------------------------------------------------


def _make_scsi_sysfs(
    tmp_path,
    dev: str,
    *,
    host: str = "host0",
    ata: str | None = "ata1",
    sas_port: str | None = None,
    target: str = "target0:0:0",
    lun: str = "0:0:0:0",
    removable: str | None = "fixed",
    ahci_port_cmd: str | None = None,
    proc_name: str | None = None,
    driver_name: str | None = None,
    enclosure_slot: str | None = None,
    sas_subdir: str | None = None,
    rotational: str = "1",
):
    root = tmp_path / "sys"
    (root / "block").mkdir(parents=True, exist_ok=True)
    pci = root / "devices" / "pci0000:00" / "0000:00:17.0"
    chain = pci
    if ata:
        chain = chain / ata
    host_tree = chain / host
    parent = host_tree
    if sas_port:
        parent = parent / sas_port / f"end_device-{sas_port.removeprefix('port-')}"
    dev_dir = parent / target / lun
    block_dir = dev_dir / "block" / dev
    (block_dir / "queue").mkdir(parents=True, exist_ok=True)
    (block_dir / "queue" / "rotational").write_text(rotational + "\n", encoding="utf-8")
    (block_dir / "size").write_text("15625000000\n", encoding="utf-8")
    (dev_dir / "delete").write_text("", encoding="utf-8")

    if removable is not None:
        (pci / "removable").write_text(removable + "\n", encoding="utf-8")
    if sas_subdir:
        (parent / sas_subdir).mkdir(parents=True, exist_ok=True)
    if enclosure_slot:
        enc_dir = root / "class" / "enclosure" / "0:0:1:0" / enclosure_slot
        enc_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(enc_dir, dev_dir / f"enclosure_device:{enclosure_slot}")

    scsi_host = root / "class" / "scsi_host" / host
    scsi_host.mkdir(parents=True, exist_ok=True)
    if ahci_port_cmd is not None:
        (scsi_host / "ahci_port_cmd").write_text(ahci_port_cmd + "\n", encoding="utf-8")
    if proc_name is not None:
        (scsi_host / "proc_name").write_text(proc_name + "\n", encoding="utf-8")
    if driver_name is not None:
        drv_dir = root / "bus" / "pci" / "drivers" / driver_name
        drv_dir.mkdir(parents=True, exist_ok=True)
        drv_parent = scsi_host / "device"
        drv_parent.mkdir(parents=True, exist_ok=True)
        os.symlink(drv_dir, drv_parent / "driver")
    if not (scsi_host / "scan").exists():
        (scsi_host / "scan").write_text("", encoding="utf-8")

    os.symlink(dev_dir, block_dir / "device")
    os.symlink(block_dir, root / "block" / dev)
    return root


def test_ahci_hpcp_and_esp_and_fixed_detection(tmp_path, monkeypatch):
    # HPCP bit 18 (0x40000) set even with removable=="fixed" -> True
    root = _make_scsi_sysfs(
        tmp_path, "sda", host="host0", ata="ata1", removable="fixed", ahci_port_cmd="40006", proc_name="ahci"
    )
    # ESP bit 21 (0x200000) set -> True
    _make_scsi_sysfs(
        tmp_path, "sdb", host="host1", ata="ata2", removable="fixed", ahci_port_cmd="200006", proc_name="ahci"
    )
    # Neither HPCP nor ESP set -> False
    _make_scsi_sysfs(
        tmp_path, "sdc", host="host2", ata="ata3", removable=None, ahci_port_cmd="000006", proc_name="ahci"
    )
    # Invalid hex falls back to removable="fixed" -> False
    _make_scsi_sysfs(
        tmp_path, "sdd", host="host3", ata="ata4", removable="fixed", ahci_port_cmd="not-hex", proc_name="ahci"
    )

    monkeypatch.setattr(dc, "HOST_SYS", str(root))
    assert rg.hot_swap_said("sda") is True
    assert rg.hot_swap_said("sdb") is True
    assert rg.hot_swap_said("sdc") is False
    assert rg.hot_swap_said("sdd") is False
    assert rg.hot_swap_said("../etc/passwd") is None
    assert rg.hot_swap_said("") is None
    assert rg.take_out("sda", {"kind": "bay", "slot": 1}) == {"how": "hot_swap", "host_says": True}
    assert rg.take_out("sdc", {"kind": "bay", "slot": 3}) == {"how": "power_off", "host_says": False}


def test_sas_hba_enclosure_and_virtio_scsi_detection(tmp_path, monkeypatch):
    # SES enclosure link -> True
    root = _make_scsi_sysfs(tmp_path, "sda", host="host0", ata=None, removable="fixed", enclosure_slot="Slot01")
    # SAS transport subdir -> True
    _make_scsi_sysfs(
        tmp_path, "sdb", host="host1", ata=None, sas_port="port-1:0", removable="fixed", sas_subdir="sas_device"
    )
    # SAS HBA proc_name -> True
    _make_scsi_sysfs(tmp_path, "sdc", host="host2", ata=None, removable="fixed", proc_name="mpt3sas")
    # Virtio-SCSI via driver symlink fallback (empty proc_name) -> True
    _make_scsi_sysfs(
        tmp_path, "sdd", host="host3", ata=None, removable="fixed", proc_name="(null)", driver_name="virtio_scsi"
    )

    monkeypatch.setattr(dc, "HOST_SYS", str(root))
    for dev in ("sda", "sdb", "sdc", "sdd"):
        assert rg.hot_swap_said(dev) is True, dev


# ---------------------------------------------------------------------------
# 2. HAL & usb_mount classification + bay visibility for hot-swap SATA/SAS
# ---------------------------------------------------------------------------


def test_hal_distinguishes_hotplug_sata_from_removable_usb(tmp_path, monkeypatch):
    root = _make_scsi_sysfs(tmp_path, "sda", host="host0", ata="ata1", ahci_port_cmd="40006", proc_name="ahci")
    _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata=None, proc_name="mpt3sas")
    monkeypatch.setattr(_hal().DiskDiscoveryHAL, "_resolve_sys_root", classmethod(lambda cls: str(root)))
    monkeypatch.setattr(_hal().DiskDiscoveryHAL, "_read_by_id_links", classmethod(lambda cls: {}))
    monkeypatch.setattr(
        _hal().DiskDiscoveryHAL,
        "_query_lsblk_disks",
        staticmethod(
            lambda: [
                {
                    "name": "sda",
                    "kname": "sda",
                    "path": "/dev/sda",
                    "type": "disk",
                    "tran": "sata",
                    "hotplug": True,
                    "rm": False,
                    "rota": True,
                    "size": 4_000_000_000_000,
                    "model": "SATA Bay",
                    "serial": "SAT1",
                },
                {
                    "name": "sdb",
                    "kname": "sdb",
                    "path": "/dev/sdb",
                    "type": "disk",
                    "tran": "sas",
                    "hotplug": True,
                    "rm": False,
                    "rota": True,
                    "size": 8_000_000_000_000,
                    "model": "SAS Bay",
                    "serial": "SAS1",
                },
                {
                    "name": "sdc",
                    "kname": "sdc",
                    "path": "/dev/sdc",
                    "type": "disk",
                    "tran": "usb",
                    "hotplug": True,
                    "rm": True,
                    "rota": False,
                    "size": 64_000_000_000,
                    "model": "USB Stick",
                    "serial": "USB1",
                },
                {
                    "name": "sdd",
                    "kname": "sdd",
                    "path": "/dev/sdd",
                    "type": "disk",
                    "tran": "",
                    "hotplug": True,
                    "rm": True,
                    "rota": False,
                    "size": 32_000_000_000,
                    "model": "Removable Media",
                    "serial": "RM1",
                },
            ]
        ),
    )
    _hal().DiskDiscoveryHAL.clear_cache()
    recs = {r.dev_name: r for r in _hal().DiskDiscoveryHAL.discover_physical_disks(force=True)}
    assert recs["sda"].removable is False and recs["sda"].hotplug is True
    assert recs["sda"].port_path == "devices/pci0000:00/0000:00:17.0/ata1"
    assert recs["sdb"].removable is False and recs["sdb"].hotplug is True
    assert recs["sdc"].removable is True and recs["sdc"].hotplug is True
    assert recs["sdd"].removable is True and recs["sdd"].hotplug is True

    # usb_mount must never offer internal hot-swap SATA/SAS disks
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "sata", "hotplug": True, "rm": False}) is False
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "sas", "hotplug": True, "rm": True}) is False
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "nvme", "hotplug": True, "rm": True}) is False
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "usb", "hotplug": True, "rm": False}) is True
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "mmc", "hotplug": True, "rm": False}) is True
    assert usb_mount._is_removable_usb_disk({"type": "disk", "tran": "", "hotplug": False, "rm": True}) is True
    assert usb_mount._is_removable_usb_disk({"type": "part", "tran": "usb", "hotplug": True, "rm": True}) is False


# ---------------------------------------------------------------------------
# 3. Safe detach (disks.detach) & zero-wake bus rescan (disks.rescan)
# ---------------------------------------------------------------------------


def _lsblk_json(disks):
    return json.dumps({"blockdevices": disks})


def test_detach_validation_and_safety_guards(tmp_path, monkeypatch):
    root = _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata="ata2", rotational="1")
    _make_scsi_sysfs(tmp_path, "sda", host="host0", ata="ata1", rotational="1")
    mounts = tmp_path / "mounts"
    swaps = tmp_path / "swaps"
    mdstat = tmp_path / "mdstat"
    mounts.write_text("", encoding="utf-8")
    swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n", encoding="utf-8")
    mdstat.write_text("Personalities : [raid1]\n", encoding="utf-8")

    monkeypatch.setattr(pool_live, "system_devices", lambda _run: {"/dev/sda", "/dev/sda1"})
    monkeypatch.setattr(pool_live, "live_members", lambda _run: (set(), set()))

    base_disk = {
        "name": "sdb",
        "path": "/dev/sdb",
        "type": "disk",
        "serial": "SER-B",
        "model": "WD Red",
        "rota": True,
        "mountpoints": [None],
    }
    calls = []

    def make_runner(*, disks=None, zpool_out="", btrfs_out="", sdparm_rc=0, hdparm_rc=0, flush_rc=0):
        def run(cmd):
            calls.append(list(cmd))
            if cmd[0] == "lsblk":
                return 0, _lsblk_json(disks if disks is not None else [base_disk]), ""
            if cmd[0] == "zpool":
                return (0, zpool_out, "") if zpool_out else (1, "", "no pools")
            if cmd[0] == "btrfs":
                return (0, btrfs_out, "") if btrfs_out else (1, "", "no btrfs")
            if cmd[0] == "blockdev":
                return flush_rc, "", "err" if flush_rc else ""
            if cmd[0] == "sdparm":
                return sdparm_rc, "", ""
            if cmd[0] == "hdparm":
                return hdparm_rc, "", ""
            return 0, "", ""

        return run

    # Invalid dev names & serials
    for bad in ("nvme0n1", "mmcblk0", "zram0", "loop0", "sda1", "../sda"):
        with pytest.raises(drive_hotswap.HotswapError) as exc:
            drive_hotswap.detach_here(bad, "SER-B", do=make_runner(), sys_root=str(root))
        assert exc.value.key == "unsupported_device"

    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here("sdb", "", do=make_runner(), sys_root=str(root))
    assert exc.value.key == "invalid_serial"

    # Not found / serial mismatch / ambiguous serial
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here("sdc", "SER-C", do=make_runner(), sys_root=str(root))
    assert exc.value.key == "not_found"

    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here("sdb", "WRONG", do=make_runner(), sys_root=str(root))
    assert exc.value.key == "serial_mismatch"

    dup = [base_disk, {**base_disk, "name": "sdc", "path": "/dev/sdc"}]
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here("sdb", "SER-B", do=make_runner(disks=dup), sys_root=str(root))
    assert exc.value.key == "ambiguous_serial"

    # System disk
    sys_d = {**base_disk, "name": "sda", "path": "/dev/sda", "serial": "SER-SYS"}
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sda",
            "SER-SYS",
            do=make_runner(disks=[sys_d]),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "system_disk"

    # Mounted via lsblk or /proc/mounts
    mounted_d = {**base_disk, "children": [{"name": "sdb1", "path": "/dev/sdb1", "mountpoints": ["/mnt/data"]}]}
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(disks=[mounted_d]),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "mounted"

    mounts.write_text("/dev/sdb1 /mnt/data ext4 rw 0 0\n", encoding="utf-8")
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "mounted"
    mounts.write_text("", encoding="utf-8")

    # Active swap
    swaps.write_text("Filename\tType\tSize\n/dev/sdb2\tpartition\t1000\n", encoding="utf-8")
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "swap_active"
    swaps.write_text("Filename\tType\tSize\n", encoding="utf-8")

    # Active ZFS ONLINE refused; OFFLINE allowed!
    zfs_online = "  pool: tank\n\t  mirror-0  ONLINE  0 0 0\n\t    /dev/sdb  ONLINE  0 0 0\n"
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(zpool_out=zfs_online),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "zfs_active"

    # Active Btrfs mounted member refused
    btrfs_show = (
        "Label: 'media'  uuid: 11111111-2222-3333-4444-555555555555\n\tdevid 1 size 4TiB used 1TiB path /dev/sdb\n"
    )
    monkeypatch.setattr(pool_live, "live_members", lambda _run: (set(), {"11111111-2222-3333-4444-555555555555"}))
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(btrfs_out=btrfs_show),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "btrfs_active"
    monkeypatch.setattr(pool_live, "live_members", lambda _run: (set(), set()))

    # Active mdadm member refused
    mdstat.write_text("md0 : active raid1 sdb1[0] sdc1[1]\n", encoding="utf-8")
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-B",
            do=make_runner(),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "md_active"
    mdstat.write_text("Personalities : [raid1]\n", encoding="utf-8")

    # Success on OFFLINE ZFS HDD: flushes, falls back from sdparm to hdparm, writes "1\n" to device/delete
    zfs_offline = "  pool: tank\n\t  mirror-0  DEGRADED  0 0 0\n\t    /dev/sdb  OFFLINE  0 0 0\n"
    calls.clear()
    res = drive_hotswap.detach_here(
        "sdb",
        "SER-B",
        do=make_runner(zpool_out=zfs_offline, sdparm_rc=1, hdparm_rc=0),
        sys_root=str(root),
        proc_mounts=str(mounts),
        proc_swaps=str(swaps),
        proc_mdstat=str(mdstat),
    )
    assert res == {"detached": True, "spun_down": True, "dev": "sdb", "serial": "SER-B"}
    assert ["blockdev", "--flushbufs", "/dev/sdb"] in calls
    assert ["sdparm", "--command=stop", "/dev/sdb"] in calls
    assert ["hdparm", "-Y", "/dev/sdb"] in calls
    assert (root / "block" / "sdb" / "device" / "delete").read_text(encoding="utf-8") == "1\n"

    # SSD skips spin-down
    _make_scsi_sysfs(tmp_path, "sde", host="host4", ata="ata5", rotational="0")
    ssd = {**base_disk, "name": "sde", "path": "/dev/sde", "serial": "SER-SSD", "rota": False}
    calls.clear()
    res_ssd = drive_hotswap.detach_here(
        "sde",
        "SER-SSD",
        do=make_runner(disks=[ssd]),
        sys_root=str(root),
        proc_mounts=str(mounts),
        proc_swaps=str(swaps),
        proc_mdstat=str(mdstat),
    )
    assert res_ssd == {"detached": True, "spun_down": False, "dev": "sde", "serial": "SER-SSD"}
    assert not any(c[0] in ("sdparm", "hdparm") for c in calls)


def test_rescan_scans_only_sata_sas_scsi_and_skips_usb_iscsi(tmp_path):
    root = _make_scsi_sysfs(tmp_path, "sda", host="host0", ata="ata1", proc_name="ahci")
    for host, drv in (
        ("host1", "mpt3sas"),
        ("host2", "usb-storage"),
        ("host3", "uas"),
        ("host4", "iscsi_tcp"),
        ("host5", "virtio_scsi"),
    ):
        h = root / "class" / "scsi_host" / host
        h.mkdir(parents=True, exist_ok=True)
        (h / "proc_name").write_text(drv + "\n", encoding="utf-8")
        (h / "scan").write_text("", encoding="utf-8")

    ran = []

    def fake_run(cmd):
        ran.append(list(cmd))
        if cmd[:2] == ["udevadm", "settle"]:
            # Simulate a new drive appearing on rescan
            _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata=None, proc_name="mpt3sas")
        return 0, "", ""

    res = drive_hotswap.rescan_here(do=fake_run, sys_root=str(root))
    assert res["hosts_scanned"] == ["host0", "host1", "host5"]
    assert res["added"] == ["sdb"]
    assert ["udevadm", "settle", "--timeout=5"] in ran
    assert (root / "class" / "scsi_host" / "host0" / "scan").read_text(encoding="utf-8") == "- - -\n"
    assert (root / "class" / "scsi_host" / "host1" / "scan").read_text(encoding="utf-8") == "- - -\n"
    assert (root / "class" / "scsi_host" / "host5" / "scan").read_text(encoding="utf-8") == "- - -\n"
    # USB & iSCSI hosts were NOT touched
    assert (root / "class" / "scsi_host" / "host2" / "scan").read_text(encoding="utf-8") == ""
    assert (root / "class" / "scsi_host" / "host3" / "scan").read_text(encoding="utf-8") == ""
    assert (root / "class" / "scsi_host" / "host4" / "scan").read_text(encoding="utf-8") == ""


def test_door_routing_and_host_door_operations(monkeypatch):
    assert "disks.detach" in host_door.OPERATIONS
    assert "disks.rescan" in host_door.OPERATIONS
    seen = []
    monkeypatch.setattr(door, "available", lambda: True)
    monkeypatch.setattr(door, "call", lambda op, **kw: seen.append((op, kw)) or {"ok": True, **kw})
    assert drive_hotswap.detach("sdb", "SER-1") == {"ok": True, "dev": "sdb", "serial": "SER-1"}
    assert drive_hotswap.rescan() == {"ok": True}
    assert seen == [("disks.detach", {"dev": "sdb", "serial": "SER-1"}), ("disks.rescan", {})]


# ---------------------------------------------------------------------------
# 4. Storage API routes, confirmation, helper_access.NEVER, and guide flags
# ---------------------------------------------------------------------------


@pytest.mark.real_confirmations
def test_storage_hotswap_api_routes_and_helper_never(client, auth_headers, monkeypatch):
    assert helper_access.never("/api/storage/disks/sdb/detach")
    assert helper_access.never("/api/storage/disks/rescan")
    assert helper_access.refusal("POST", "/api/storage/disks/sdb/detach") == "never"
    assert helper_access.refusal("POST", "/api/storage/disks/rescan") == "never"

    from backend.api import storage as storage_api

    managed_adapter = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False
        )
    )
    observer_adapter = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.UNRAID, can_destroy_pools=False, is_observer_mode=True
        )
    )

    # Observer mode -> 403
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: observer_adapter)
    r_obs = client.post("/api/storage/disks/rescan", headers=auth_headers)
    assert r_obs.status_code == 403

    # Managed mode -> rescan succeeds
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: managed_adapter)
    monkeypatch.setattr(drive_hotswap, "rescan", lambda: {"hosts_scanned": ["host0"], "added": ["sdc"]})
    monkeypatch.setattr(
        _hal().DiskDiscoveryHAL,
        "discover_physical_disks",
        classmethod(
            lambda cls, force=False: [
                _hal().PhysicalDiskRecord(
                    dev_name="sdc",
                    canonical_id="ata-New_SER-C",
                    dev_path="/dev/sdc",
                    serial="SER-C",
                    model="New Drive",
                    size_bytes=4_000_000_000_000,
                    size_formatted="4.0 TB",
                    transport="sata",
                    hotplug=True,
                )
            ]
        ),
    )
    r_scan = client.post("/api/storage/disks/rescan", headers=auth_headers)
    assert r_scan.status_code == 200
    body = r_scan.json()
    assert body["hosts_scanned"] == ["host0"] and body["added"] == ["sdc"]
    assert body["disks"][0]["dev"] == "sdc" and body["disks"][0]["hotplug"] is True

    # Detach requires confirmation -> 428 without token
    r_428 = client.post("/api/storage/disks/sdb/detach", headers=auth_headers, json={"serial": "SER-B"})
    assert r_428.status_code == 428

    # Mint confirmation token and detach
    c_tok = client.post(
        "/api/confirmations",
        headers=auth_headers,
        json={"action": "storage.drive.detach", "target": "sdb"},
    ).json()["token"]
    hdrs = {**auth_headers, "X-Confirm-Token": c_tok}

    monkeypatch.setattr(
        drive_hotswap,
        "detach",
        lambda dev, serial: {"detached": True, "spun_down": True, "dev": dev, "serial": serial},
    )
    r_det = client.post("/api/storage/disks/sdb/detach", headers=hdrs, json={"serial": "SER-B"})
    assert r_det.status_code == 200
    assert r_det.json() == {"detached": True, "spun_down": True, "dev": "sdb", "serial": "SER-B"}

    # Error mapping: 404 not_found, 409 zfs_active, 400 unsupported_device
    for key, expected in (("not_found", 404), ("zfs_active", 409), ("unsupported_device", 400)):
        c_tok = client.post(
            "/api/confirmations",
            headers=auth_headers,
            json={"action": "storage.drive.detach", "target": "sdb"},
        ).json()["token"]

        def _boom(_d, _s, k=key):
            raise drive_hotswap.HotswapError(k, f"err-{k}")

        monkeypatch.setattr(drive_hotswap, "detach", _boom)
        r_err = client.post(
            "/api/storage/disks/sdb/detach",
            headers={**auth_headers, "X-Confirm-Token": c_tok},
            json={"serial": "SER-B"},
        )
        assert r_err.status_code == expected


def test_guide_build_sets_can_detach_and_btrfs_live_bay(monkeypatch):
    from backend.hardware import pal_storage

    btrfs_pool = StoragePool(
        id="data",
        name="Data",
        pool_type="btrfs_raid",
        fs_type="btrfs",
        fs_profile="raid1",
        used_bytes=1_000_000_000_000,
        members=[PoolMember(name="sda", device="sda"), PoolMember(name="sdb", device="sdb")],
    )
    adapter = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False
        ),
        list_pools=lambda: [btrfs_pool],
        replace_plan=lambda _pid: {"fs": "btrfs", "drives": [], "progress": {}, "used": [], "members": []},
    )
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(dc, "kernel_name", lambda dev, *_a, **_kw: dev)
    monkeypatch.setattr(dc, "size_bytes", lambda dev: 4_000_000_000_000)
    monkeypatch.setattr(dc, "in_use", lambda dev: "pool")
    monkeypatch.setattr(dc, "parts", lambda dev: [dev])
    monkeypatch.setattr(dc, "drives", lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdb", "role": "data"}])
    monkeypatch.setattr(rg.drive_write_pass, "identity", lambda dev: {"serial": "SER-A", "model": "Model"})
    monkeypatch.setattr(rg, "bay_of", lambda dev: {"kind": "bay", "slot": 1, "label": "", "mapped": True})
    monkeypatch.setattr(rg, "hot_swap_said", lambda dev: True)
    monkeypatch.setattr(rg, "_measured_rate", lambda devs: None)
    monkeypatch.setattr(rg, "_kind", lambda name: "hdd")

    guide = rg.build("sda")
    assert guide["btrfs_live_bay"] is True
    assert guide["can_detach"] is False  # active Btrfs member cannot be detached before replacement

    # Free hot-swap SATA drive -> can_detach is True
    adapter.list_pools = lambda: []
    monkeypatch.setattr(dc, "in_use", lambda dev: "")
    guide_free = rg.build("sda")
    assert guide_free["btrfs_live_bay"] is False
    assert guide_free["can_detach"] is True


# ---------------------------------------------------------------------------
# 5. Instant zero-wake hotplug detection & SSE broadcast_event
# ---------------------------------------------------------------------------


def test_detect_disk_hotplug_and_broadcaster_event(monkeypatch):
    sigs = [
        (("sda", "sdb", "loop0"), ("ata-A", "ata-B")),
        (("sda", "sdb", "loop0"), ("ata-A", "ata-B")),
        (("sda", "sdc", "loop0"), ("ata-A", "ata-C")),
    ]
    it = iter(sigs)
    monkeypatch.setattr(_hal().DiskDiscoveryHAL, "block_signature", classmethod(lambda cls: next(it)))
    monkeypatch.setattr(stats_collector, "_LAST_BLOCK_SIG", None)
    cleared = []
    monkeypatch.setattr(_hal().DiskDiscoveryHAL, "clear_cache", classmethod(lambda cls: cleared.append(1)))
    emitted = []
    monkeypatch.setattr(stats_collector.broadcaster, "broadcast_event", lambda k, d: emitted.append((k, d)))

    assert stats_collector.detect_disk_hotplug() is None  # baseline
    assert stats_collector.detect_disk_hotplug() is None  # unchanged
    ev = stats_collector.detect_disk_hotplug()
    assert ev is not None
    assert ev["added"] == ["sdc"] and ev["removed"] == ["sdb"]
    assert len(cleared) == 1
    assert len(emitted) == 1 and emitted[0][0] == "disks_changed"

    # Direct StatsBroadcaster.broadcast_event preserves _latest_full_data
    b = StatsBroadcaster()
    b.update_snapshot({"cpu": {"temp": 42}})

    async def _exercise():
        loop = asyncio.get_running_loop()
        b.set_loop(loop)
        q = await b.subscribe({"cpu": {"temp": 42}}, version=2)
        _ = await q.get()  # initial snapshot
        b.broadcast_event("disks_changed", {"added": ["sdc"], "removed": [], "timestamp": 1.0})
        await asyncio.sleep(0.01)
        frame = q.get_nowait()
        assert '"disks_changed"' in frame and '"sdc"' in frame
        assert b._latest_full_data == {"cpu": {"temp": 42}}
        await b.unsubscribe(q)

    asyncio.run(_exercise())


# ---------------------------------------------------------------------------
# 6. Bay-slot continuity via physical port_path
# ---------------------------------------------------------------------------


def test_bay_slot_continuity_inherits_vacated_physical_port(tmp_path, monkeypatch):
    root = _make_scsi_sysfs(tmp_path, "sda", host="host0", ata="ata1", ahci_port_cmd="40006", proc_name="ahci")
    _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata="ata2", ahci_port_cmd="40006", proc_name="ahci")
    _make_scsi_sysfs(tmp_path, "sdc", host="host2", ata=None, enclosure_slot="Slot03")
    _make_scsi_sysfs(tmp_path, "sdd", host="host3", ata=None, sas_port="port-3:2")

    assert drive_hotswap.resolve_port_path("sda", sys_root=str(root)) == "devices/pci0000:00/0000:00:17.0/ata1"
    assert drive_hotswap.resolve_port_path("sdc", sys_root=str(root)) == "enclosure:class/enclosure/0:0:1:0/Slot03"
    assert (
        drive_hotswap.resolve_port_path("sdd", sys_root=str(root)) == "devices/pci0000:00/0000:00:17.0/host3/port-3:2"
    )

    map_file = tmp_path / "bay_mapping.json"
    monkeypatch.setattr(chassis, "CHASSIS_MAP_FILE", str(map_file))
    monkeypatch.setattr(pool_registry, "load", lambda: [])
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(dc, "HOST_SYS", str(root))
    monkeypatch.setattr(drive_hotswap, "HOST_SYS", str(root))

    old_disk = _hal().PhysicalDiskRecord(
        dev_name="sda",
        canonical_id="ata-OldDrive_OLD1",
        dev_path="/dev/sda",
        serial="OLD1",
        model="OldDrive",
        transport="sata",
        hotplug=True,
        port_path="devices/pci0000:00/0000:00:17.0/ata1",
    )
    stay_disk = _hal().PhysicalDiskRecord(
        dev_name="sdb",
        canonical_id="ata-StayDrive_STAY2",
        dev_path="/dev/sdb",
        serial="STAY2",
        model="StayDrive",
        transport="sata",
        hotplug=True,
        port_path="devices/pci0000:00/0000:00:17.0/ata2",
    )
    monkeypatch.setattr(
        chassis.DiskDiscoveryHAL, "discover_physical_disks", classmethod(lambda cls, force=False: [old_disk, stay_disk])
    )

    # Save mapping (without specifying port_path explicitly -> auto-populated!)
    req = chassis.ChassisBayMapRequest(
        profile="tower_desktop",
        total_bays=4,
        mappings=[
            chassis.BaySlotMapping(slot_index=3, canonical_id="ata-OldDrive_OLD1", custom_label="Parity Bay"),
            chassis.BaySlotMapping(slot_index=1, canonical_id="ata-StayDrive_STAY2", custom_label="Data 1"),
        ],
    )
    saved = chassis.ChassisEngine.save_bay_mapping(req)
    assert saved["config"]["mappings"][0]["port_path"] == "devices/pci0000:00/0000:00:17.0/ata1"

    # Now swap OldDrive in Bay 3 for NewDrive on the exact same physical port (ata1)!
    new_disk = _hal().PhysicalDiskRecord(
        dev_name="sde",
        canonical_id="ata-NewDrive_NEW9",
        dev_path="/dev/sde",
        serial="NEW9",
        model="NewDrive",
        transport="sata",
        hotplug=True,
        port_path="devices/pci0000:00/0000:00:17.0/ata1",
    )
    monkeypatch.setattr(
        chassis.DiskDiscoveryHAL, "discover_physical_disks", classmethod(lambda cls, force=False: [stay_disk, new_disk])
    )

    status = chassis.ChassisEngine.get_chassis_status()
    assert status["managed"] is True
    bay3 = next(b for b in status["bays"] if b["slot_index"] == 3)
    assert bay3["is_populated"] is True
    assert bay3["mapped"] is True
    assert bay3["custom_label"] == "Parity Bay"
    assert bay3["disk"]["canonical_id"] == "ata-NewDrive_NEW9"
    # Persisted to bay_mapping.json so restart keeps the inherited slot!
    persisted = json.loads(map_file.read_text(encoding="utf-8"))
    m3 = next(m for m in persisted["mappings"] if m["slot_index"] == 3)
    assert m3["canonical_id"] == "ata-NewDrive_NEW9"
    assert m3["port_path"] == "devices/pci0000:00/0000:00:17.0/ata1"


# ---------------------------------------------------------------------------
# 7. Adversarial review & CodeQL hardening regression tests
# ---------------------------------------------------------------------------


def test_detach_refuses_crypt_lvm_holders_btrfs_findmnt_and_fails_closed(tmp_path, monkeypatch):
    root = _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata="ata2", rotational="1")
    mounts = tmp_path / "mounts"
    swaps = tmp_path / "swaps"
    mdstat = tmp_path / "mdstat"
    mounts.write_text("", encoding="utf-8")
    swaps.write_text("Filename\tType\tSize\n", encoding="utf-8")
    mdstat.write_text("Personalities : [raid1]\n", encoding="utf-8")

    monkeypatch.setattr(pool_live, "system_devices", lambda _run: set())
    monkeypatch.setattr(pool_live, "live_members", lambda _run: (set(), set()))

    base = {
        "name": "sdb",
        "path": "/dev/sdb",
        "type": "disk",
        "serial": "SER-H1",
        "model": "Drive",
        "rota": "0",
        "mountpoints": [None],
    }

    def runner(*, disks=None, zpool_rc=1, btrfs_rc=1, btrfs_out="", findmnt_out=""):
        def run(cmd):
            if cmd[0] == "lsblk":
                return 0, _lsblk_json(disks if disks is not None else [base]), ""
            if cmd[0] == "zpool":
                return zpool_rc, "", "err" if zpool_rc else ""
            if cmd[0] == "btrfs":
                return btrfs_rc, btrfs_out, "err" if btrfs_rc else ""
            if cmd[0] == "findmnt":
                return (0, findmnt_out, "") if findmnt_out else (1, "", "")
            return 0, "", ""

        return run

    # 1. lsblk descendant with crypt/lvm/raid1 -> in_use_holder
    for dtype in ("crypt", "lvm", "raid1"):
        with_desc = {
            **base,
            "children": [
                {
                    "name": "sdb1",
                    "path": "/dev/sdb1",
                    "type": "part",
                    "children": [{"name": "dm-0", "path": "/dev/mapper/x", "type": dtype}],
                }
            ],
        }
        with pytest.raises(drive_hotswap.HotswapError) as exc:
            drive_hotswap.detach_here(
                "sdb",
                "SER-H1",
                do=runner(disks=[with_desc]),
                sys_root=str(root),
                proc_mounts=str(mounts),
                proc_swaps=str(swaps),
                proc_mdstat=str(mdstat),
            )
        assert exc.value.key == "in_use_holder"

    # 2. sysfs /sys/block/sdb/holders non-empty -> in_use_holder
    holders_dir = root / "block" / "sdb" / "holders"
    holders_dir.mkdir(parents=True, exist_ok=True)
    (holders_dir / "dm-0").write_text("", encoding="utf-8")
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-H1",
            do=runner(),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "in_use_holder"
    (holders_dir / "dm-0").unlink()

    # Partition holder /sys/block/sdb/sdb1/holders/md0 -> in_use_holder
    part_holders = root / "block" / "sdb" / "sdb1" / "holders"
    part_holders.mkdir(parents=True, exist_ok=True)
    (part_holders / "md0").write_text("", encoding="utf-8")
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-H1",
            do=runner(),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "in_use_holder"
    (part_holders / "md0").unlink()

    # 3. Multi-disk Btrfs mounted outside door_places.live_pools() caught via findmnt -t btrfs
    btrfs_out = "Label: 'other'  uuid: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n\tdevid 1 size 4TiB used 1TiB path /dev/sdc\n\tdevid 2 size 4TiB used 1TiB path /dev/sdb\n"
    findmnt_out = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee /dev/sdc\n"
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-H1",
            do=runner(btrfs_rc=0, btrfs_out=btrfs_out, findmnt_out=findmnt_out),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "btrfs_active"

    # 4. Fail-closed when /sys/module/zfs or /sys/module/btrfs is loaded and probe fails
    (root / "module" / "zfs").mkdir(parents=True, exist_ok=True)
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-H1",
            do=runner(zpool_rc=1),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "probe_failed"
    (root / "module" / "zfs").rmdir()

    (root / "module" / "btrfs").mkdir(parents=True, exist_ok=True)
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach_here(
            "sdb",
            "SER-H1",
            do=runner(btrfs_rc=1),
            sys_root=str(root),
            proc_mounts=str(mounts),
            proc_swaps=str(swaps),
            proc_mdstat=str(mdstat),
        )
    assert exc.value.key == "probe_failed"
    (root / "module" / "btrfs").rmdir()

    # 5. String rota="0" when rotational sysfs missing -> spun_down=False (SSD not spun down)
    (root / "block" / "sdb" / "queue" / "rotational").unlink()
    res = drive_hotswap.detach_here(
        "sdb",
        "SER-H1",
        do=runner(),
        sys_root=str(root),
        proc_mounts=str(mounts),
        proc_swaps=str(swaps),
        proc_mdstat=str(mdstat),
    )
    assert res == {"detached": True, "spun_down": False, "dev": "sdb", "serial": "SER-H1"}


@pytest.mark.real_confirmations
def test_door_error_translation_and_api_handling(client, auth_headers, monkeypatch):
    # host_door._disks_detach wraps HotswapError as structured dict preserving key
    monkeypatch.setattr(
        drive_hotswap,
        "detach_here",
        lambda _d, _s: (_ for _ in ()).throw(drive_hotswap.HotswapError("zfs_active", "active zfs")),
    )
    assert host_door._disks_detach("sdb", "SER-1") == {"detached": False, "key": "zfs_active", "error": "active zfs"}
    monkeypatch.setattr(
        drive_hotswap, "rescan_here", lambda: (_ for _ in ()).throw(drive_hotswap.HotswapError("rescan_failed", "bad"))
    )
    assert host_door._disks_rescan() == {"ok": False, "key": "rescan_failed", "error": "bad"}

    # drive_hotswap.detach translates both structured door dict and DoorError into HotswapError
    monkeypatch.setattr(door, "available", lambda: True)
    monkeypatch.setattr(door, "call", lambda op, **kw: {"detached": False, "key": "in_use_holder", "error": "held"})
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach("sdb", "SER-1")
    assert exc.value.key == "in_use_holder"

    monkeypatch.setattr(door, "call", lambda op, **kw: (_ for _ in ()).throw(door.DoorError("socket down", "runtime")))
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.detach("sdb", "SER-1")
    assert exc.value.key == "door_error"
    with pytest.raises(drive_hotswap.HotswapError) as exc:
        drive_hotswap.rescan()
    assert exc.value.key == "door_error"

    # Storage API maps DoorError -> 503 cleanly (never HTTP 500)
    from backend.api import storage as storage_api

    managed = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False
        )
    )
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: managed)
    r_rescan = client.post("/api/storage/disks/rescan", headers=auth_headers)
    assert r_rescan.status_code == 503 and r_rescan.json()["error"] == "drive_rescan_door_error"

    tok = client.post(
        "/api/confirmations", headers=auth_headers, json={"action": "storage.drive.detach", "target": "sdb"}
    ).json()["token"]
    r_det = client.post(
        "/api/storage/disks/sdb/detach", headers={**auth_headers, "X-Confirm-Token": tok}, json={"serial": "SER-1"}
    )
    assert r_det.status_code == 503 and r_det.json()["error"] == "drive_detach_door_error"


def test_btrfs_live_bay_false_on_fixed_sata_and_m2_and_chassis_in_pool_holders(tmp_path, monkeypatch):
    from backend.hardware import pal_storage

    btrfs_pool = StoragePool(
        id="data",
        name="Data",
        pool_type="btrfs_raid",
        fs_type="btrfs",
        fs_profile="raid1",
        used_bytes=1_000_000_000_000,
        members=[PoolMember(name="sda", device="sda"), PoolMember(name="sdb", device="sdb")],
    )
    adapter = types.SimpleNamespace(
        get_capabilities=lambda: types.SimpleNamespace(
            platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False
        ),
        list_pools=lambda: [btrfs_pool],
        replace_plan=lambda _pid: {"fs": "btrfs", "drives": [], "progress": {}, "used": [], "members": []},
    )
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(dc, "kernel_name", lambda dev, *_a, **_kw: dev)
    monkeypatch.setattr(dc, "size_bytes", lambda dev: 4_000_000_000_000)
    monkeypatch.setattr(dc, "in_use", lambda dev: "pool")
    monkeypatch.setattr(dc, "parts", lambda dev: [dev])
    monkeypatch.setattr(dc, "drives", lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdb", "role": "data"}])
    monkeypatch.setattr(rg.drive_write_pass, "identity", lambda dev: {"serial": "SER-A", "model": "Model"})
    monkeypatch.setattr(rg, "_measured_rate", lambda devs: None)
    monkeypatch.setattr(rg, "_kind", lambda name: "hdd")

    # Fixed SATA -> btrfs_live_bay must be False
    monkeypatch.setattr(rg, "bay_of", lambda dev: {"kind": "bay", "slot": 1, "label": "", "mapped": True})
    monkeypatch.setattr(rg, "hot_swap_said", lambda dev: False)
    assert rg.build("sda")["btrfs_live_bay"] is False

    # M.2 NVMe -> btrfs_live_bay must be False even if hot_swap_said is True
    monkeypatch.setattr(rg, "bay_of", lambda dev: {"kind": "m2", "slot": 1, "label": "", "mapped": True})
    monkeypatch.setattr(rg, "hot_swap_said", lambda dev: True)
    assert rg.build("nvme0n1")["btrfs_live_bay"] is False

    # ChassisEngine in_pool normalizes partitions (/dev/sdb1, -part1) and checks sysfs holders
    root = _make_scsi_sysfs(tmp_path, "sdb", host="host1", ata="ata2", ahci_port_cmd="40006", proc_name="ahci")
    _make_scsi_sysfs(tmp_path, "sdc", host="host2", ata="ata3", ahci_port_cmd="40006", proc_name="ahci")
    (root / "block" / "sdc" / "holders").mkdir(parents=True, exist_ok=True)
    (root / "block" / "sdc" / "holders" / "dm-0").write_text("", encoding="utf-8")
    monkeypatch.setattr(chassis, "HOST_SYS", str(root))
    monkeypatch.setattr(drive_hotswap, "HOST_SYS", str(root))
    monkeypatch.setattr(
        pool_registry, "load", lambda: [{"name": "tank", "disks": ["/dev/sdb1", "/dev/disk/by-id/ata-X_S1-part1"]}]
    )

    refs = chassis.ChassisEngine._pool_member_refs()
    assert "sdb" in refs and "ata-X_S1" in refs
    d_part = _hal().PhysicalDiskRecord(
        dev_name="sdb", canonical_id="ata-B_S2", dev_path="/dev/sdb", serial="S2", model="M", transport="sata"
    )
    d_held = _hal().PhysicalDiskRecord(
        dev_name="sdc", canonical_id="ata-C_S3", dev_path="/dev/sdc", serial="S3", model="M", transport="sata"
    )
    assert chassis.ChassisEngine._bay_disk(d_part, refs)["in_pool"] is True
    assert chassis.ChassisEngine._bay_disk(d_held, set())["in_pool"] is True


def test_hotplug_by_id_change_same_dev_and_broadcaster_full_queue_resync(monkeypatch):
    # Fast swap reusing same kernel name sdb while by-id changes still emits disks_changed
    sigs = [
        (("sda", "sdb"), ("ata-A", "ata-OLD")),
        (("sda", "sdb"), ("ata-A", "ata-NEW")),
    ]
    it = iter(sigs)
    monkeypatch.setattr(_hal().DiskDiscoveryHAL, "block_signature", classmethod(lambda cls: next(it)))
    monkeypatch.setattr(stats_collector, "_LAST_BLOCK_SIG", None)
    emitted = []
    monkeypatch.setattr(stats_collector.broadcaster, "broadcast_event", lambda k, d: emitted.append((k, d)))
    assert stats_collector.detect_disk_hotplug() is None
    ev = stats_collector.detect_disk_hotplug()
    assert ev is not None and ev["added"] == [] and ev["removed"] == []
    assert len(emitted) == 1

    # Full queue in _deliver_event drains and enqueues full snapshot resync before event frame
    b = StatsBroadcaster()
    b.update_snapshot({"cpu": {"temp": 45}})

    async def _run():
        q = asyncio.Queue(maxsize=2)
        q.put_nowait("data: old1\n\n")
        q.put_nowait("data: old2\n\n")
        b._subscribers.add(q)
        b._sub_versions[q] = 2
        b._deliver_event('data: {"disks_changed":{"added":["sdd"]}}\n\n')
        first = q.get_nowait()
        second = q.get_nowait()
        assert '"cpu"' in first and '"disks_changed"' in second

    asyncio.run(_run())
