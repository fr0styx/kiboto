"""VM trial (vmfixe 1): a SATA system disk beside the driver disc did not start on q35 ("Can't create
IDE unit 1, bus supports only 1 units"): neither device named its place, and the second landed on an
AHCI port already in use. Every IDE/AHCI device now names its own (vm_qemu.ide_bus)."""

import re

from backend.services import vm_backup_test, vm_qemu
from tests.test_vm_qemu_launch import args, host, vm  # noqa: F401  (host is a fixture)


def _discs(host, **extra):  # noqa: F811
    win = host["tmp"] / "Win11.iso"
    win.write_text("")
    drivers = host["tmp"] / "virtio-win.iso"
    drivers.write_text("")
    return win, drivers, vm(host["tmp"], disk_bus="sata", driver_iso_path=str(drivers), **extra)


def _places(line):
    return re.findall(r"ide-(?:hd|cd),drive=(\w+)((?:,bus=[\w.]+)?(?:,unit=\d)?)", line)


def test_q35_sata_disk_driver_disc_and_installer_each_take_their_own_port(host):  # noqa: F811
    win, drivers, target = _discs(host, machine="q35")
    target["iso_path"] = str(win)
    assert vm_qemu._start_qemu(target, 5911)[0]
    line = args(host["started"][0])
    assert _places(line) == [("drivercd", ",bus=ide.1"), ("drive0", ",bus=ide.0")]
    assert f"-cdrom {win}" in line  # QEMU's index 2: port ide.2, free; -boot order=d still finds it
    assert "order=dc" in line


def test_q35_sata_disk_and_driver_disc_without_an_installer(host):  # noqa: F811
    _win, _drivers, target = _discs(host, machine="q35")
    assert vm_qemu._start_qemu(target, 5912)[0]
    line = args(host["started"][0])
    assert _places(line) == [("drivercd", ",bus=ide.1"), ("drive0", ",bus=ide.0")]
    assert "-cdrom" not in line


def test_i440fx_uses_bus_and_unit_pairs_around_the_installer(host):  # noqa: F811
    win, _drivers, target = _discs(host)
    target["iso_path"] = str(win)
    sd = host["tmp"] / "data.qcow2"
    sd.write_text("")
    sd2 = host["tmp"] / "more.qcow2"
    sd2.write_text("")
    target["secondary_disks"] = [{"path": str(sd), "bus": "sata"}, {"path": str(sd2), "bus": "sata"}]
    assert vm_qemu._start_qemu(target, 5913)[0]
    line = args(host["started"][0])
    # the installer (-cdrom, index 2) is ide.1 unit 0: the extra disk takes the last place, the next has none
    assert _places(line) == [
        ("drivercd", ",bus=ide.0,unit=1"),
        ("drive0", ",bus=ide.0,unit=0"),
        ("sdisk0", ",bus=ide.1,unit=1"),
    ]
    assert "sdisk1" not in line


def test_q35_extra_sata_disks_take_the_free_ports(host):  # noqa: F811
    target = vm(host["tmp"], machine="q35", disk_bus="sata")
    disks = []
    for n in range(3):
        f = host["tmp"] / f"x{n}.qcow2"
        f.write_text("")
        disks.append({"path": str(f), "bus": "sata"})
    target["secondary_disks"] = disks
    assert vm_qemu._start_qemu(target, 5914)[0]
    line = args(host["started"][0])
    assert _places(line) == [
        ("drive0", ",bus=ide.0"),
        ("sdisk0", ",bus=ide.1"),  # no driver disc, no installer: the next free ports
        ("sdisk1", ",bus=ide.2"),
        ("sdisk2", ",bus=ide.3"),
    ]


def test_places_are_numbered_like_qemus_ide_index():
    assert vm_qemu.ide_bus({"machine": "q35"}, 4) == ",bus=ide.4"
    assert vm_qemu.ide_bus({}, 3) == ",bus=ide.1,unit=1"
    assert vm_qemu.ide_slots({"machine": "q35"}) == 6 and vm_qemu.ide_slots({"machine": "pc"}) == 4


def test_the_backup_check_machine_places_its_sata_disks_too(tmp_path, monkeypatch):
    disks = [
        {"id": "drive0", "src": "/c/disk.qcow2", "fmt": "qcow2", "bus": "sata"},
        {"id": "sdisk0", "src": "/c/x.qcow2", "fmt": "qcow2", "bus": "sata"},
        {"id": "sdisk1", "src": "/c/y.qcow2", "fmt": "qcow2", "bus": "virtio"},
    ]
    monkeypatch.setattr(vm_backup_test, "disks_in_copy", lambda cfg, old, folder: disks)
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda *a, **k: None)
    monkeypatch.setattr(vm_backup_test, "_firmware", lambda cfg, folder, scratch: [])
    line = " ".join(vm_backup_test.argv_for({"machine": "q35"}, "/old", "/c", str(tmp_path), "t1", False))
    assert _places(line) == [("drive0", ",bus=ide.0"), ("sdisk0", ",bus=ide.1")]
