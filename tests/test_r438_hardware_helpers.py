"""Unit tests for r438 extracted hardware/PAL helpers (list_pools, _query_direct_usb, fetch_disk_smart_detail)."""

from types import SimpleNamespace


def test_generic_linux_list_pools_helpers(monkeypatch):
    from backend.hardware.pal import generic_linux as gl
    from backend.hardware.pal.base import PoolMember

    adapter = gl.GenericLinuxStorageAdapter()
    hal = {"sda": PoolMember(name="sda", device="sda", id="sda", type="Data", role="data", status="OK")}
    mounts = [
        {"device": "/dev/md0", "mountpoint": "/mnt/md0", "fstype": "ext4"},
        {"device": "/dev/nvme0n1p1", "mountpoint": "/mnt/fast", "fstype": "btrfs"},
    ]
    monkeypatch.setattr(
        adapter,
        "_parse_mdstat",
        lambda: {"md0": {"size_bytes": 50 * 1024**3, "level": "raid1", "degraded": False, "members": ["sda1", "sdb1"]}},
    )
    monkeypatch.setattr(
        adapter, "_get_mount_or_device_usage", lambda **kw: (50 * 1024**3, 10 * 1024**3, 40 * 1024**3, 20.0, "ext4")
    )
    monkeypatch.setattr(adapter, "_is_os_overlay_or_emmc", lambda mp: False)
    monkeypatch.setattr(
        gl.shutil, "disk_usage", lambda mp: SimpleNamespace(total=40 * 1024**3, used=5 * 1024**3, free=35 * 1024**3)
    )

    claimed_m: set[str] = set()
    claimed_d: set[str] = set()
    md_pools = gl._discover_md_pools(adapter, hal, mounts, claimed_m, claimed_d)
    assert len(md_pools) == 1 and md_pools[0].id == "md0" and "/mnt/md0" in claimed_m

    blk_pools = gl._discover_block_mount_pools(adapter, hal, mounts, md_pools, claimed_m, claimed_d)
    assert len(blk_pools) == 1 and blk_pools[0].id == "nvme0n1p1"

    # Fallback boot flash when empty and overlay
    empty: list = []
    gl._append_default_or_boot_pool(adapter, hal, [], empty, set(), is_overlay=True)
    assert len(empty) == 1 and empty[0].id == "system_flash"
    assert empty[0].name == "System Boot Flash (eMMC)"  # the appliance's read-only system


def test_the_system_disk_is_called_an_emmc_only_when_it_is_one(monkeypatch, tmp_path):
    """A virtual machine's system disk was listed as "System Boot Flash (eMMC)"."""
    from backend.hardware import blockdev
    from backend.hardware.pal import generic_linux as gl

    parent = {"vda2": ["vda"], "mmcblk0p2": ["mmcblk0"], "sdb1": ["sdb"], "dm-0": ["sdc"]}
    monkeypatch.setattr(blockdev, "physical_disks", lambda name, sysroot=None, **_kw: parent.get(name, []))
    for disk, model in (("vda", ""), ("sdb", "QEMU HARDDISK  "), ("sdc", "Samsung SSD 870")):
        (tmp_path / "block" / disk / "device").mkdir(parents=True)
        if model:
            (tmp_path / "block" / disk / "device" / "model").write_text(model + "\n", encoding="utf-8")
    monkeypatch.setattr(gl, "HOST_SYS", str(tmp_path))

    def name(device: str, appliance: bool = False) -> str:
        return gl._system_disk_name([{"device": device, "mountpoint": "/"}], "/mnt/storage", appliance)

    assert name("/dev/vda2") == "System disk"  # a virtio disk has no model to name
    assert name("/dev/sdb1") == "System disk (QEMU HARDDISK)"
    assert name("/dev/dm-0") == "System disk (Samsung SSD 870)"  # the disk under an encrypted system
    assert name("/dev/mmcblk0p2") == gl.EMMC_NAME
    assert name("overlay", appliance=True) == gl.EMMC_NAME
    assert name("") == "System disk" and gl._system_disk_name([], "/", False) == "System disk"

    # the entry itself, on a managed host whose pools are all gone
    monkeypatch.setattr(gl.system_disk, "applies", lambda: True)
    monkeypatch.setattr(gl.os.path, "ismount", lambda p: False)
    monkeypatch.setattr(gl.shutil, "disk_usage", lambda mp: SimpleNamespace(total=100, used=40, free=60))
    adapter = gl.GenericLinuxStorageAdapter()
    pools: list = []
    gl._append_default_or_boot_pool(adapter, {}, [{"device": "/dev/sdb1", "mountpoint": "/"}], pools, set(), False)
    assert [(p.id, p.name) for p in pools] == [("system_flash", "System disk (QEMU HARDDISK)")]


def test_ups_direct_usb_layer_helpers(monkeypatch, tmp_path):
    from backend.hardware import ups

    # Layer 1: sysfs power_supply UPS
    psy_root = tmp_path / "psy"
    ups_dir = psy_root / "hidpp_ups"
    ups_dir.mkdir(parents=True)
    (ups_dir / "type").write_text("UPS\n")
    (ups_dir / "online").write_text("0\n")
    (ups_dir / "capacity").write_text("88\n")
    (ups_dir / "status").write_text("Discharging\n")
    (ups_dir / "voltage_now").write_text("12500000\n")
    (ups_dir / "current_now").write_text("1500000\n")
    (ups_dir / "power_now").write_text("45000000\n")
    (ups_dir / "time_to_empty_now").write_text("1200\n")
    (ups_dir / "model_name").write_text("TestUPS\n")
    (ups_dir / "manufacturer").write_text("TestMfr\n")
    monkeypatch.setattr(ups, "PSY_ROOTS", [str(psy_root)])
    res = ups._query_psy_usb_ups()
    assert res["BCHARGE"] == "88" and res["STATUS"] == "OB" and res["MODEL"] == "TestUPS" and res["TIMELEFT"] == "20.0"

    # Layer 3: sysfs USB metadata fallback
    usb_root = tmp_path / "usb"
    dev_dir = usb_root / "1-1"
    dev_dir.mkdir(parents=True)
    (dev_dir / "idVendor").write_text("051d\n")
    (dev_dir / "idProduct").write_text("0002\n")
    (dev_dir / "product").write_text("Back-UPS\n")
    (dev_dir / "manufacturer").write_text("APC\n")
    monkeypatch.setattr(ups, "USB_DEVICE_ROOTS", [str(usb_root)])
    fb = ups._query_sysfs_usb_ups()
    assert fb["STATUS"] == "ACTION_REQUIRED" and fb["VENDOR_ID"] == "051d"

    # Dispatcher falls through layers cleanly
    monkeypatch.setattr(ups, "PSY_ROOTS", [])
    monkeypatch.setattr(ups, "_cached_hid_ups", lambda: {})
    monkeypatch.setattr(ups, "HIDRAW_ROOTS", [])
    assert ups._query_direct_usb()["STATUS"] == "ACTION_REQUIRED"


def test_disks_standby_and_wake_helpers(monkeypatch):
    from backend.hardware import disks

    monkeypatch.setattr(disks, "get_latest_smart_test_result", lambda d: None)
    monkeypatch.setattr(disks.drive_prediction, "prediction", lambda d: {})
    monkeypatch.setattr(disks, "drive_health_for", lambda d, s: {})
    st = disks._standby_smart_detail("sda", 31)
    assert st["health"] == "STANDBY" and st["is_standby"] is True and st["temp"] == 31

    spawned: list = []
    monkeypatch.setattr(disks.os.path, "exists", lambda p: False)
    monkeypatch.setattr(disks.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    disks._wake_hdd("/dev/sda", "sda")
    assert spawned and spawned[0][0] == "dd"


def test_disks_sysfs_removable_fallback(monkeypatch, tmp_path):
    from backend.hardware import disks

    blk = tmp_path / "block" / "sde"
    (blk / "device").mkdir(parents=True)
    (blk / "device" / "vendor").write_text("SanDisk\n")
    (blk / "device" / "model").write_text("Ultra\n")
    (blk / "removable").write_text("1\n")
    (blk / "size").write_text(str(32 * 1024**3 // 512))
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path))
    fb = disks._sysfs_removable_fallback("sde")
    assert fb is not None and "SanDisk Ultra" in fb[0] and fb[3] == "PASSED"
    assert disks._sysfs_removable_fallback("missing") is None


def test_r438_extra_coverage_paths(monkeypatch, tmp_path):
    from backend.hardware import disks
    from backend.hardware.pal import generic_linux as gl

    # 1. _wake_hdd Unraid mdcmd spinup branch
    emhttp = tmp_path / "emhttp"
    emhttp.mkdir()
    (emhttp / "disks.ini").write_text('[disk1]\ndevice="sda"\nidx="1"\n', encoding="utf-8")
    mdcmd = tmp_path / "mdcmd"
    mdcmd.write_text("", encoding="utf-8")

    monkeypatch.setattr("backend.hardware.unraid._find_emhttp_dir", lambda: str(emhttp))
    real_open = open
    monkeypatch.setattr(disks.os.path, "exists", lambda p: p == "/proc/mdcmd" or p == str(mdcmd))
    monkeypatch.setattr(disks.os, "access", lambda p, m: p == "/proc/mdcmd")
    written: list[str] = []

    class FakeMd:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def write(self, s):
            written.append(s)

    monkeypatch.setattr(
        "builtins.open",
        lambda path, *a, **k: FakeMd() if path == "/proc/mdcmd" else real_open(path, *a, **k),
    )
    monkeypatch.setattr(disks.subprocess, "Popen", lambda cmd, **kw: None)
    disks._wake_hdd("/dev/sda", "sda")
    assert written == ["spinup 1\n"]

    # 2. _append_default_or_boot_pool non-overlay primary pool branch
    adapter = gl.GenericLinuxStorageAdapter()
    adapter._pool_path = str(tmp_path)
    monkeypatch.setattr(gl.os.path, "ismount", lambda p: True)
    monkeypatch.setattr(
        gl.shutil, "disk_usage", lambda p: SimpleNamespace(total=100 * 1024**3, used=20 * 1024**3, free=80 * 1024**3)
    )
    monkeypatch.setattr(adapter, "_main_pool_facts", lambda: ("btrfs", "raid1"))
    monkeypatch.setattr(adapter, "_main_pool_members", lambda hal: [])
    pools: list = []
    gl._append_default_or_boot_pool(adapter, {}, [], pools, set(), is_overlay=False)
    assert len(pools) == 1 and pools[0].id == "default_pool" and pools[0].parity_protected is True
