"""OS10-APPSVM-6 (a): the USB network adapter the NAS's own connection runs through (by its default
route, or as a port of the bridge that route is on) is never handed to a virtual machine: refused by
the root service at every start and hot-plug (grant_here), refused when the settings are saved, and
marked in the device picker (nas_use "network")."""

import os
import subprocess

import pytest

from backend.errors import SaidError
from backend.services import vm_host, vm_passthrough, vm_uplink, vm_usb


def _routes(v4="", v6=""):
    calls = []

    def run(cmd, timeout=30, **_kw):
        calls.append(cmd)
        if cmd[:2] == ["ip", "-6"]:
            return subprocess.CompletedProcess(cmd, 0, v6, "")
        if cmd[0] == "ip":
            return subprocess.CompletedProcess(cmd, 0, v4, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    run.calls = calls
    return run


@pytest.fixture
def sysfs(tmp_path):
    """A /sys with a USB 2.5 GbE adapter (2-1, r8152) as port enu1 of bridge br0, a USB stick
    (2-2), and a PCI port eth0."""
    root = tmp_path / "sys"
    usb = root / "devices" / "pci0000:00" / "0000:00:14.0" / "usb2"
    for dev, vid, pid in (("2-1", "0bda", "8156"), ("2-2", "0781", "5581")):
        d = usb / dev
        (d / f"{dev}:1.0").mkdir(parents=True)
        (d / "idVendor").write_text(vid + "\n")
        (d / "idProduct").write_text(pid + "\n")
        (d / "busnum").write_text("2\n")
        (d / "devnum").write_text(dev[-1] + "\n")
        (d / f"{dev}:1.0" / "bInterfaceClass").write_text("ff\n" if dev == "2-1" else "08\n")
    devices = root / "bus" / "usb" / "devices"
    devices.mkdir(parents=True)
    for dev in ("2-1", "2-2", "2-1:1.0", "2-2:1.0"):
        os.symlink(usb / dev.split(":")[0] / dev if ":" in dev else usb / dev, devices / dev)
    net = root / "class" / "net"
    (net / "br0" / "brif").mkdir(parents=True)
    (net / "enu1").mkdir(parents=True)
    os.symlink(usb / "2-1" / "2-1:1.0", net / "enu1" / "device")
    (net / "br0" / "brif" / "enu1").mkdir()
    pci = root / "devices" / "pci0000:00" / "0000:00:1f.6"
    pci.mkdir(parents=True)
    (net / "eth0").mkdir()
    os.symlink(pci, net / "eth0" / "device")
    dev_root = tmp_path / "dev"
    (dev_root / "bus" / "usb" / "002").mkdir(parents=True)
    for n in ("001", "002"):
        (dev_root / "bus" / "usb" / "002" / n).write_text("")
    return {"root": str(root), "dev": str(dev_root), "usb": usb}


BR0 = "default via 192.0.2.1 dev br0 proto dhcp src 192.0.2.20 metric 100\n"
ETH0 = "default via 192.0.2.1 dev eth0 proto static\n"


def test_the_uplink_is_found_through_the_bridge(sysfs):
    run = _routes(v4=BR0)
    assert vm_uplink.uplink_ports(sysfs["root"], run) == ["enu1"]
    found = vm_uplink.uplink_devices(sysfs["root"], run)
    assert vm_uplink.carries_uplink(str(sysfs["usb"] / "2-1"), found)
    assert not vm_uplink.carries_uplink(str(sysfs["usb"] / "2-2"), found)
    assert ["ip", "-6", "-o", "route", "show", "default"] in run.calls


def test_an_ipv6_only_default_route_counts(sysfs):
    run = _routes(v6="default via fe80::1 dev enu1 proto ra metric 1024\n")
    assert vm_uplink.uplink_ports(sysfs["root"], run) == ["enu1"]


def test_no_route_and_no_ip_tool_mean_no_uplink(sysfs):
    def missing(cmd, timeout=30, **_kw):
        raise FileNotFoundError("ip")

    assert vm_uplink.uplink_devices(sysfs["root"], missing) == set()
    assert vm_uplink.uplink_devices(sysfs["root"], _routes()) == set()
    assert not vm_uplink.carries_uplink("", {"/x"})


def test_the_shared_run_is_used_when_none_is_given(sysfs, monkeypatch):
    monkeypatch.setattr(vm_uplink, "_run", _routes(v4=BR0))
    assert vm_uplink.uplink_ports(sysfs["root"]) == ["enu1"]


def test_the_root_service_refuses_the_uplink_adapter(sysfs):
    run = _routes(v4=BR0)
    with pytest.raises(SaidError) as e:
        vm_passthrough.grant_here(
            ["0bda:8156"], [], user="kiboto-vm", sys_root=sysfs["root"], dev_root=sysfs["dev"], run=run
        )
    assert e.value.text["msg_key"] == "srv.vm_usb_uplink" and "drop off the network" in str(e.value)
    assert not [c for c in run.calls if "setfacl" in c[0]]


def test_the_root_service_still_gives_other_devices(sysfs):
    run = _routes(v4=ETH0)
    got = vm_passthrough.grant_here(
        ["0bda:8156"], [], user="kiboto-vm", sys_root=sysfs["root"], dev_root=sysfs["dev"], run=run
    )
    assert got["usb"] == [os.path.join(sysfs["dev"], "bus", "usb", "002", "001")]


def test_the_pci_rule_reads_the_same_uplink(sysfs):
    assert vm_passthrough.network_slots(sysfs["root"], _routes(v4=ETH0)) == {"0000:00:1f.6"}
    assert vm_passthrough.network_slots(sysfs["root"], _routes(v4=BR0)) == {"0000:00:14.0"}


def test_the_picker_marks_the_uplink_adapter(sysfs):
    usb_dir = os.path.join(sysfs["root"], "bus", "usb", "devices")
    names = sorted(os.listdir(usb_dir))
    found = vm_uplink.uplink_devices(sysfs["root"], _routes(v4=BR0))
    assert vm_host.usb_nas_use(usb_dir, "2-1", names, "0bda", found) == "network"
    assert vm_host.usb_nas_use(usb_dir, "2-2", names, "0781", found) == "storage"
    assert vm_host.usb_nas_use(usb_dir, "2-1", names, "0bda") == ""


def test_the_scan_reads_the_uplink_in_the_same_sys(sysfs, monkeypatch):
    asked = []
    monkeypatch.setattr(vm_uplink, "uplink_devices", lambda sys_root, run=None: asked.append(sys_root) or {"/x"})
    assert vm_host._uplinks_for(os.path.join(sysfs["root"], "bus", "usb", "devices")) == {"/x"}
    assert asked == [sysfs["root"]]

    def broken(sys_root, run=None):
        raise OSError("gone")

    monkeypatch.setattr(vm_uplink, "uplink_devices", broken)
    assert vm_host._uplinks_for("/sys/bus/usb/devices") == set()


DEVICES = [
    {"vendor_id": "0bda", "product_id": "8156", "port": "2-1", "serial": "", "nas_use": "network"},
    {"vendor_id": "046d", "product_id": "c52b", "port": "2-3", "serial": "", "nas_use": ""},
]


def test_saving_refuses_the_uplink_adapter():
    nic = vm_usb.normalize(
        [{"vendor_id": "0bda", "product_id": "8156", "port": "2-1", "description": "USB LAN"}], DEVICES
    )
    with pytest.raises(SaidError) as e:
        vm_usb.refuse_uplink(nic, DEVICES)
    assert e.value.text["params"] == {"device": "USB LAN"}
    mouse = vm_usb.normalize([{"vendor_id": "046d", "product_id": "c52b", "port": "2-3"}], DEVICES)
    vm_usb.refuse_uplink(mouse, DEVICES)
    vm_usb.refuse_uplink([], None)


def test_the_route_answers_400_and_leaves_entries_it_had(monkeypatch):
    from backend.api import vms as vms_api
    from backend.errors import ApiError

    monkeypatch.setattr(vm_usb, "plugged", lambda scan=None: DEVICES)
    raw = [{"vendor_id": "0bda", "product_id": "8156", "port": "2-1"}]
    with pytest.raises(ApiError) as e:
        vms_api.usb_checked(raw)
    assert e.value.status_code == 400
    had = vm_usb.normalize(raw, DEVICES)
    assert vms_api.usb_checked(raw, had) == had  # stored before: refused at its start, not at every edit
