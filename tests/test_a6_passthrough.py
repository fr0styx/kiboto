"""A6: USB and PCI devices handed to a machine's own unit on Kiboto OS, never a hub, a bridge or
the system disk's controller."""

import os
import pathlib
import subprocess

import pytest

from backend.errors import SaidError
from backend.services import vm_passthrough as vp
from backend.services import vm_unit


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _usb(sys_root, dev_root, name, vid, pid, bus, num, cls="00"):
    d = os.path.join(sys_root, "bus", "usb", "devices", name)
    for k, v in {
        "idVendor": vid,
        "idProduct": pid,
        "busnum": str(bus),
        "devnum": str(num),
        "bDeviceClass": cls,
    }.items():
        _w(os.path.join(d, k), v + "\n")
    _w(os.path.join(dev_root, "bus", "usb", f"{bus:03d}", f"{num:03d}"))


def _pci(sys_root, slot, cls, group, driver=""):
    real = os.path.join(sys_root, "devices", "pci0000:00", slot)
    _w(os.path.join(real, "class"), cls + "\n")
    _w(os.path.join(real, "driver_override"))
    link = os.path.join(sys_root, "bus", "pci", "devices", slot)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(real, link)
    gdir = os.path.join(sys_root, "kernel", "iommu_groups", str(group))
    os.makedirs(os.path.join(gdir, "devices"), exist_ok=True)
    os.symlink(gdir, os.path.join(real, "iommu_group"))
    os.symlink(real, os.path.join(gdir, "devices", slot))
    if driver:
        drv = os.path.join(sys_root, "bus", "pci", "drivers", driver)
        _w(os.path.join(drv, "unbind"))
        os.symlink(drv, os.path.join(real, "driver"))


def _runner(source="/dev/sda2", ok=True):
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        out = f"{source}[/@rootfs]\n" if cmd[0] == "findmnt" else ""
        return subprocess.CompletedProcess(cmd, 0 if ok else 1, out, "")

    run.calls = calls
    return run


@pytest.fixture
def roots(tmp_path):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    _w(os.path.join(sys_root, "bus", "pci", "drivers_probe"))
    # the system disk sda2 hangs off the SATA controller 0000:00:17.0
    sata = os.path.join(sys_root, "devices", "pci0000:00", "0000:00:17.0", "ata1", "block", "sda", "sda2")
    os.makedirs(sata)
    os.makedirs(os.path.join(sys_root, "class", "block"))
    os.symlink(sata, os.path.join(sys_root, "class", "block", "sda2"))
    return sys_root, dev_root


def test_usb_nodes_match_vendor_and_product_never_a_hub(roots):
    sys_root, dev_root = roots
    _usb(sys_root, dev_root, "1-2", "0781", "5581", 1, 4)
    _usb(sys_root, dev_root, "1-3", "0781", "5581", 1, 5, cls="09")  # same ids, but a hub
    _usb(sys_root, dev_root, "1-4", "1234", "5678", 1, 6)
    assert vp.usb_nodes("0x0781", "5581", sys_root, dev_root) == [os.path.join(dev_root, "bus/usb/001/004")]
    assert vp.usb_nodes("zz", "5581", sys_root, dev_root) == []


def test_grant_gives_the_user_each_usb_node(roots):
    sys_root, dev_root = roots
    _usb(sys_root, dev_root, "1-2", "0781", "5581", 1, 4)
    run = _runner()
    out = vp.grant_here(["0781:5581", "dead:beef"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run)
    assert out == {"usb": [os.path.join(dev_root, "bus/usb/001/004")], "pci": []}
    assert run.calls[-1][1:] == ["-m", "u:kiboto:rw", os.path.join(dev_root, "bus/usb/001/004")]


def test_pci_device_goes_to_vfio_and_its_group_to_the_user(roots):
    sys_root, dev_root = roots
    _pci(sys_root, "0000:01:00.0", "0x030000", 12, driver="nouveau")
    run = _runner()
    out = vp.grant_here([], ["01:00.0"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run)
    base = os.path.join(sys_root, "bus", "pci", "devices", "0000:01:00.0")
    assert pathlib.Path(os.path.join(base, "driver_override")).read_text() == "vfio-pci"
    assert pathlib.Path(os.path.join(sys_root, "bus/pci/drivers/nouveau/unbind")).read_text() == "0000:01:00.0"
    assert pathlib.Path(os.path.join(sys_root, "bus/pci/drivers_probe")).read_text() == "0000:01:00.0"
    assert ["modprobe", "vfio-pci"] in run.calls
    assert out["pci"] == [os.path.join(dev_root, "vfio", "12")]


def test_pci_already_on_vfio_is_left_bound(roots):
    sys_root, dev_root = roots
    _pci(sys_root, "0000:01:00.0", "0x030000", 12, driver="vfio-pci")
    vp.grant_here([], ["0000:01:00.0"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert pathlib.Path(os.path.join(sys_root, "bus/pci/devices/0000:01:00.0/driver_override")).read_text() == ""


@pytest.mark.parametrize(
    ("slot", "cls", "key"),
    [
        ("0000:00:1c.0", "0x060400", "vm_pci_bridge"),
        ("0000:00:00.0", "0x060000", "vm_pci_bridge"),
        ("0000:00:17.0", "0x010601", "vm_pci_system_disk"),
    ],
)
def test_refuses_bridges_and_the_system_disk(roots, slot, cls, key):
    sys_root, dev_root = roots
    _pci(sys_root, slot, cls, 3, driver="ahci")
    with pytest.raises(SaidError) as e:
        vp.grant_here([], [slot], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert e.value.text["msg_key"] == f"srv.{key}"
    assert pathlib.Path(os.path.join(sys_root, "bus/pci/devices", slot, "driver_override")).read_text() == ""


def test_refuses_a_device_sharing_a_group_with_the_system_disk(roots):
    sys_root, dev_root = roots
    _pci(sys_root, "0000:00:17.0", "0x010601", 3, driver="ahci")
    _pci(sys_root, "0000:00:17.1", "0x0c0330", 3, driver="xhci_hcd")
    with pytest.raises(SaidError) as e:
        vp.grant_here([], ["00:17.1"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert e.value.text["msg_key"] == "srv.vm_pci_system_disk"


def test_the_system_disk_is_named_even_without_an_iommu(roots):
    sys_root, dev_root = roots
    base = os.path.join(sys_root, "devices", "pci0000:00", "0000:00:17.0")
    _w(os.path.join(base, "class"), "0x010601\n")
    os.makedirs(os.path.join(sys_root, "bus", "pci", "devices"), exist_ok=True)
    os.symlink(base, os.path.join(sys_root, "bus", "pci", "devices", "0000:00:17.0"))
    with pytest.raises(SaidError) as e:
        vp.grant_here([], ["00:17.0"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert e.value.text["msg_key"] == "srv.vm_pci_system_disk"


def test_encrypted_system_disk_is_followed_to_its_drive(roots):
    sys_root, _ = roots
    dm = os.path.join(sys_root, "devices", "virtual", "block", "dm-0")
    os.makedirs(os.path.join(dm, "slaves"))
    os.symlink(os.path.join(sys_root, "class", "block", "sda2"), os.path.join(dm, "slaves", "sda2"))
    os.symlink(dm, os.path.join(sys_root, "class", "block", "dm-0"))
    run = _runner(source="/dev/dm-0")
    assert "0000:00:17.0" in vp.system_disk_slots(sys_root, run)


def test_refuses_without_an_iommu_group_and_bad_addresses(roots):
    sys_root, dev_root = roots
    os.makedirs(os.path.join(sys_root, "bus", "pci", "devices", "0000:02:00.0"))
    _w(os.path.join(sys_root, "bus", "pci", "devices", "0000:02:00.0", "class"), "0x020000")
    with pytest.raises(SaidError) as e:
        vp.grant_here([], ["02:00.0"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert e.value.text["msg_key"] == "srv.vm_pci_no_iommu"
    for bad in ("../../x", "02:00.9", ""):
        with pytest.raises(SaidError):
            vp.full_slot(bad)
    with pytest.raises(SaidError) as e:
        vp.grant_here([], ["0000:09:00.0"], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner())
    assert e.value.text["msg_key"] == "srv.vm_pci_no_device"


def test_web_side_asks_the_door_only_when_there_are_devices(monkeypatch):
    from backend import door

    seen = []
    monkeypatch.setattr(door, "via", lambda op, here, **a: seen.append((op, a)) or {"usb": [], "pci": []})
    assert vp.grant({"usb_passthrough": [], "pci_passthrough": []}) == {"usb": [], "pci": []}
    assert seen == []
    vp.grant(
        {
            "usb_passthrough": [{"vendor_id": "0x0781", "product_id": "5581"}, "junk"],
            "pci_passthrough": [{"slot": "01:00.0"}],
        }
    )
    assert seen == [("vm.grant_devices", {"usb": ["0781:5581"], "pci": ["01:00.0"]})]


def test_door_operation_is_known():
    from backend.services import host_door

    op = host_door.OPERATIONS["vm.grant_devices"]
    assert set(op.args) == {"usb", "pci"}


def test_unit_locks_memory_only_with_a_pci_device():
    def run_with(argv):
        calls = []

        def run(cmd, timeout=30):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "123\n", "")

        vm_unit.start_here(
            "vm1",
            argv,
            "/v/qemu.log",
            run=run,
            user="kiboto",
            here="/opt/kiboto/current",
            find=lambda n: f"/usr/bin/{n}",
        )
        return next(c for c in calls if c[0] == "systemd-run")

    qemu = "/usr/bin/qemu-system-x86_64"
    assert "LimitMEMLOCK=infinity" in run_with([qemu, "-device", "vfio-pci,host=0000:01:00.0"])
    assert "LimitMEMLOCK=infinity" not in run_with([qemu, "-device", "usb-host,vendorid=0x0781"])


def test_the_pools_controller_the_network_port_and_the_console_gpu_are_refused(roots, monkeypatch, tmp_path):
    """C3-3: each was offered, with no warning."""
    from backend.hardware.pal import pool_registry

    sys_root, _dev_root = roots
    for slot, cls, group in (
        ("0000:02:00.0", "0x010601", 20),  # the pool's SATA card
        ("0000:03:00.0", "0x020000", 21),  # the only network port
        ("0000:04:00.0", "0x030000", 22),  # the screen's graphics card
        ("0000:05:00.0", "0x030000", 23),  # a second graphics card
    ):
        _pci(sys_root, slot, cls, group)
    pool_drive = os.path.join(sys_root, "devices", "pci0000:00", "0000:02:00.0", "ata3", "block", "sdb")
    os.makedirs(pool_drive)
    os.symlink(pool_drive, os.path.join(sys_root, "class", "block", "sdb"))
    member = tmp_path / "by-id-sdb"
    member.symlink_to(tmp_path / "sdb")
    (tmp_path / "sdb").write_text("")
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "tank", "members": [str(member)]}])
    nic = os.path.join(sys_root, "class", "net", "enp3s0")
    os.makedirs(nic)
    os.symlink(os.path.join(sys_root, "devices", "pci0000:00", "0000:03:00.0"), os.path.join(nic, "device"))
    _w(os.path.join(sys_root, "devices", "pci0000:00", "0000:04:00.0", "boot_vga"), "1\n")
    _w(os.path.join(sys_root, "devices", "pci0000:00", "0000:05:00.0", "boot_vga"), "0\n")

    def run(cmd, timeout=30):
        out = "/dev/sda2[/@rootfs]\n" if cmd[0] == "findmnt" else ""
        if cmd[:2] == ["ip", "-o"]:
            out = "default via 192.0.2.1 dev enp3s0 proto dhcp\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    assert vp.check_pci("0000:02:00.0", sys_root, run) == "pool_disk"
    assert vp.check_pci("0000:03:00.0", sys_root, run) == "network"
    assert vp.check_pci("0000:04:00.0", sys_root, run) == "console_gpu"
    assert vp.check_pci("0000:05:00.0", sys_root, run) == ""  # a second card is the machine's to have


def test_a_usb_device_made_again_keeps_its_entry_through_a_udev_rule(tmp_path):
    """C3-8: a Zigbee stick that resets got a new node without the entry, lost to its machine."""
    rules = tmp_path / "rules.d" / "71-kiboto-vm-usb.rules"
    rules.parent.mkdir()
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert vp.keep_usb_rule([("0x10C4", "ea60")], "kiboto", "/usr/bin/setfacl", str(rules), run) is True
    text = rules.read_text()
    assert 'ATTR{idVendor}=="10c4", ATTR{idProduct}=="ea60"' in text and "u:kiboto:rw $devnode" in text
    assert calls == [["udevadm", "control", "--reload"]]
    assert vp.keep_usb_rule([("10c4", "ea60")], "kiboto", "/usr/bin/setfacl", str(rules), run) is False  # known
    assert vp.keep_usb_rule([("1a86", "7523")], "kiboto", "/usr/bin/setfacl", str(rules), run) is True
    assert rules.read_text().count("ACTION==") == 2  # the earlier device stays
    assert vp.keep_usb_rule([("zz", "1"), ('1"; rm', "x")], "kiboto", "/usr/bin/setfacl", str(rules), run) is False
    assert vp.keep_usb_rule([("1a86", "7523")], "kiboto", "/s", str(tmp_path / "none" / "x.rules"), run) is False


def test_the_port_under_the_vm_bridge_and_a_zfs_pool_with_no_record_are_refused(roots, monkeypatch, tmp_path):
    """Review: the default route on Kiboto's bridge hid its port; a pool imported read-only has no members."""
    from backend.hardware.pal import pool_registry

    sys_root, _dev_root = roots
    _pci(sys_root, "0000:03:00.0", "0x020000", 21)
    _pci(sys_root, "0000:02:00.0", "0x010601", 20)
    nic = os.path.join(sys_root, "class", "net", "enp3s0")
    os.makedirs(nic)
    os.symlink(os.path.join(sys_root, "devices", "pci0000:00", "0000:03:00.0"), os.path.join(nic, "device"))
    os.makedirs(os.path.join(sys_root, "class", "net", "br0", "brif"))
    os.symlink(nic, os.path.join(sys_root, "class", "net", "br0", "brif", "enp3s0"))
    drive = os.path.join(sys_root, "devices", "pci0000:00", "0000:02:00.0", "ata3", "block", "sdc")
    os.makedirs(drive)
    os.symlink(drive, os.path.join(sys_root, "class", "block", "sdc"))
    dev = tmp_path / "sdc"
    dev.write_text("")
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "tank", "members": []}])

    def run(cmd, timeout=30):
        out = {
            "findmnt": "/dev/sda2[/@rootfs]\n" if cmd[1:2] == ["-no"] else "",
            "ip": "default via 192.0.2.1 dev br0 proto dhcp\n",
            "zpool": f"  pool: tank\n config:\n\t{dev}  ONLINE 0 0 0\n",
        }.get(cmd[0], "")
        return subprocess.CompletedProcess(cmd, 0, out, "")

    assert vp.check_pci("0000:03:00.0", sys_root, run) == "network"
    assert vp.check_pci("0000:02:00.0", sys_root, run) == "pool_disk"
    assert vp._ports_under("nope", sys_root) == ["nope"] and vp._ports_under("a/b", sys_root) == []


def test_a_usb_disk_is_handed_over_but_never_kept_in_the_replug_rule(roots, monkeypatch):
    """Review: a second enclosure of the same model (a pool's) would have got the entry by itself."""
    sys_root, dev_root = roots
    _usb(sys_root, dev_root, "1-2", "152d", "0578", 1, 4)
    _w(os.path.join(sys_root, "bus", "usb", "devices", "1-2", "1-2:1.0", "bInterfaceClass"), "08\n")
    _usb(sys_root, dev_root, "1-3", "10c4", "ea60", 1, 5)
    kept = []
    monkeypatch.setattr(vp, "SYS", sys_root)
    monkeypatch.setattr(vp, "keep_usb_rule", lambda ids, user, setfacl, run=None: kept.append(ids))
    out = vp.grant_here(
        ["152d:0578", "10c4:ea60", "dead:beef"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=_runner()
    )
    assert len(out["usb"]) == 2  # both handed over now
    assert kept == [[("10c4", "ea60")]]  # only the stick that is not a disk, and not one that is not plugged in
    assert 'ATTR{bDeviceClass}!="09"' in vp.usb_rule_text([("10c4", "ea60")], "kiboto", "/usr/bin/setfacl")
