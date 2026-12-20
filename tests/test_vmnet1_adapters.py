"""vmnet-1: up to four network adapters per machine, each with an optional VLAN number.

- Machines made before read as one adapter (net0) with the same network and address (no rewrite).
- The adapter list a save sends: kept addresses, new ones for new adapters, refusals in words.
- QEMU's command line per adapter, model and VLAN; a VLAN adapter without its tap is on the
  private network, never untagged on the bridge.
- The root operation vm.tap_at (strict checks) beside vm.tap, which keeps its two arguments for
  older callers; vm.tap_remove takes the new names.
- vm_tap: the ip/bridge commands for a plain bridge (a VLAN link and bridge of its own, the NAS's
  own network untouched) and for a bridge that already filters by VLAN; the VLAN bridge goes with
  its last tap.
"""

import os
import subprocess
import uuid

import pytest

from backend import door, proc
from backend.services import (
    host_door,
    vm_clone,
    vm_host,
    vm_net,
    vm_nics,
    vm_pending,
    vm_qemu,
    vm_store,
    vm_tap,
    vm_usb,
)
from tests.vmr_helpers import rec

# ---- the adapter list ----


def test_a_machine_made_before_is_one_adapter_as_it_was():
    old = {"id": "vm-a", "bridge": "br0", "mac": "52:54:00:aa:bb:cc"}
    assert vm_nics.adapters(old) == [
        {"index": 0, "bridge": "br0", "vlan": None, "model": "virtio", "mac": "52:54:00:aa:bb:cc"}
    ]
    assert vm_nics.adapters({"id": "vm-b"})[0]["bridge"] == "nat"  # no network stored: the private one
    odd = {"bridge": "br0", "nic_vlan": True, "nic_model": "rtl8139", "more_nics": ["x", {"bridge": "br1"}] * 3}
    got = vm_nics.adapters(odd)
    assert got[0]["vlan"] is None and got[0]["model"] == "virtio" and len(got) == 4  # 3 more at most
    assert [a["index"] for a in got] == [0, 1, 2, 3]


def test_a_save_keeps_addresses_and_gives_new_adapters_their_own():
    vm = {"bridge": "nat", "mac": "52:54:00:AA:BB:CC"}
    vm_nics.apply(
        vm,
        [
            {"bridge": "br0", "vlan": 20, "model": "e1000", "mac": "52:54:00:aa:bb:cc"},
            {"bridge": "br0", "mac": "52:54:00:aa:bb:cc"},  # the same address twice: a new one
            {"bridge": "nat", "vlan": None, "mac": "02:00:00:00:00:01"},  # one typed in: a new one
        ],
    )
    assert vm["bridge"] == "br0" and vm["mac"] == "52:54:00:AA:BB:CC"  # kept as it was written
    assert vm["nic_vlan"] == 20 and vm["nic_model"] == "e1000"
    more = vm["more_nics"]
    assert len(more) == 2 and more[0]["bridge"] == "br0" and more[0]["vlan"] is None
    macs = [vm["mac"].lower()] + [m["mac"] for m in more]
    assert len(set(macs)) == 3 and all(m.startswith("52:54:00:") for m in macs)
    assert more[1]["mac"] != "02:00:00:00:00:01"
    kept = more[0]["mac"]
    vm_nics.apply(vm, [{"bridge": "br0", "mac": vm["mac"]}, {"bridge": "br1", "mac": kept}])
    assert vm["more_nics"] == [{"bridge": "br1", "vlan": None, "model": "virtio", "mac": kept}]
    assert "nic_vlan" not in vm and "nic_model" not in vm  # back to plain: nothing left behind
    vm_nics.apply(vm, [{"bridge": "nat", "mac": vm["mac"]}])
    assert "more_nics" not in vm and vm["bridge"] == "nat"


@pytest.mark.parametrize(
    "entries, words",
    [
        ([], "1 to 4"),
        ([{"bridge": "nat"}] * 5, "1 to 4"),
        ([{"bridge": "br0", "vlan": 4095}], "between 1 and 4094"),
        ([{"bridge": "br0", "vlan": True}], "between 1 and 4094"),
        ([{"bridge": "br0", "vlan": "20"}], "between 1 and 4094"),
        ([{"bridge": "nat", "vlan": 20}], "private network has no VLANs"),
        ([{"bridge": "br0", "model": "rtl8139"}], "virtio or e1000"),
        ([{"bridge": "br0; reboot"}], "not a network"),
        ([{"bridge": "kbb1a2bv20"}], "not a network"),
        (["br0"], "not readable"),
    ],
)
def test_an_adapter_list_that_cannot_be_is_refused(entries, words):
    with pytest.raises(vm_nics.NicRefused, match=words):
        vm_nics.apply({"bridge": "nat", "mac": "52:54:00:00:00:01"}, entries)


def test_a_copy_gets_new_addresses_for_every_adapter():
    vm = {"mac": "52:54:00:00:00:01", "more_nics": [{"bridge": "br0", "mac": "52:54:00:00:00:02", "vlan": 5}]}
    fresh = vm_nics.fresh_macs(vm)
    assert fresh[0]["mac"] != "52:54:00:00:00:02" and fresh[0]["vlan"] == 5
    assert vm["more_nics"][0]["mac"] == "52:54:00:00:00:02"  # the original keeps its own
    assert vm_nics.fresh_macs({"mac": "x"}) is None


def test_a_change_of_adapters_while_running_waits_for_a_restart():
    vm = {"state": "running", "bridge": "br0", "mac": "52:54:00:00:00:01"}
    vm["started_with"] = vm_pending.started_with(vm)
    vm_nics.apply(vm, [{"bridge": "br0", "vlan": 30, "mac": vm["mac"]}, {"bridge": "nat"}])
    keys = {c["key"] for c in vm_pending.changes(vm)}
    assert keys == {"nic_vlan", "more_nics"}
    assert set(vm_pending.undo_fields(vm)) == keys


# ---- the API ----


def test_the_settings_save_and_show_the_adapters(client, auth_headers):
    vm_qemu._save_vms([rec("vm-nic", "nic", bridge="br0", autostart_order=0, autostart_delay_s=0, secure_boot=False)])
    res = client.patch(
        "/api/vms/vm-nic",
        json={"adapters": [{"bridge": "br0", "mac": "52:54:00:00:00:0a"}, {"bridge": "br0", "vlan": 40}]},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mac"] == "52:54:00:00:00:0a" and body["more_nics"][0]["vlan"] == 40
    detail = client.get("/api/vms/vm-nic", headers=auth_headers).json()
    assert [a["vlan"] for a in detail["adapters"]] == [None, 40]
    assert detail["adapters"][1]["fell_back"] is False
    stored = next(v for v in vm_qemu.load_vms() if v["id"] == "vm-nic")
    assert "adapters" not in stored  # the view's list is never written back
    bad = client.patch("/api/vms/vm-nic", json={"adapters": [{"bridge": "nat", "vlan": 7}]}, headers=auth_headers)
    assert bad.status_code == 400 and "VLAN" in bad.json()["detail"]
    too_many = client.patch("/api/vms/vm-nic", json={"adapters": [{"bridge": "nat"}] * 5}, headers=auth_headers)
    assert too_many.status_code == 422


def test_a_copy_of_a_machine_has_its_own_adapter_addresses(monkeypatch):
    mac2 = "52:54:00:00:00:02"
    vm = rec("vm-src", "src", more_nics=[{"bridge": "br0", "vlan": 9, "model": "virtio", "mac": mac2}])
    monkeypatch.setattr(vm_clone, "_disks", lambda v: [])
    monkeypatch.setattr(vm_clone.vm_places, "make_own", lambda vm_id: None)
    monkeypatch.setattr(vm_clone, "_copy_small_files", lambda src, dst: None)
    saved = []
    vm_clone.clone(vm, [vm], "copy", False, False, None, saved.append)
    (made,) = saved
    assert made["mac"] != vm["mac"] and made["more_nics"][0]["mac"] != mac2 and made["more_nics"][0]["vlan"] == 9
    assert vm["more_nics"][0]["mac"] == mac2


# ---- QEMU's command line ----


class FakeProc:
    pid = 4242

    def poll(self):
        return None

    def communicate(self):
        return b"", b""


@pytest.fixture
def host(tmp_path, monkeypatch):
    """qemu installed, br0 and br1 there, /dev/net/tun usable, no KVM; records the commands started."""
    monkeypatch.delenv("KIBOTO_TEST_MODE", raising=False)
    monkeypatch.setattr(vm_qemu, "test_mode", lambda: False)
    qemu = tmp_path / "qemu-system-x86_64"
    qemu.write_text("")
    monkeypatch.setattr(vm_qemu.shutil, "which", lambda name: {"qemu-system-x86_64": str(qemu)}.get(name))
    monkeypatch.setattr(vm_host, "_pci_passthrough_problem", lambda vm: None)
    monkeypatch.setattr(vm_store, "_primary_disk_problem", lambda vm, path: None)
    monkeypatch.setattr(vm_host, "_can_use_kvm", lambda: False)
    monkeypatch.setattr(vm_host, "scan_bridges", lambda **kw: ["br0", "br1"])
    monkeypatch.setattr(vm_usb, "plugged", lambda scan=None: [])
    monkeypatch.setattr(vm_host, "_sanitize_pci_list", lambda lst: lst or [])
    monkeypatch.setattr(vm_store, "_confined", lambda path, roots, kind: path)
    monkeypatch.setattr(vm_qemu.time, "sleep", lambda s: None)
    monkeypatch.setattr(vm_qemu._QMP_ENGINE, "watch", lambda vm_id: None)
    monkeypatch.setattr(vm_qemu.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    helper = "/usr/lib/qemu/qemu-bridge-helper"
    real_exists, real_access = vm_qemu.os.path.exists, vm_qemu.os.access
    monkeypatch.setattr(vm_qemu.os.path, "exists", lambda p: p in ("/dev/net/tun", helper) or real_exists(p))
    monkeypatch.setattr(vm_qemu.os, "access", lambda p, m: p in ("/dev/net/tun", helper) or real_access(p, m))
    started = []
    monkeypatch.setattr(vm_qemu.subprocess, "Popen", lambda cmd, **kw: started.append(cmd) or FakeProc())
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    monkeypatch.setattr(vm_store, "_LAST_QEMU_ERRORS", {})
    taps = []

    def door_tap(vm_id, bridge, index=0, vlan=0):
        taps.append((index, bridge, vlan))
        return host["tap"](vm_id, index, vlan)

    monkeypatch.setattr(vm_qemu, "_door_tap", door_tap)
    host = {"started": started, "tmp": tmp_path, "taps": taps, "tap": lambda vm_id, i, v: ""}
    return host


def _machine(tmp_path, **extra):
    vm_id = "vm-" + uuid.uuid4().hex[:6]
    disk = tmp_path / f"{vm_id}.qcow2"
    disk.write_text("")
    return {"id": vm_id, "name": "Router", "ram_gb": 1, "vcpus": 1, "disk_path": str(disk), **extra}


def _line(host):
    return " ".join(host["started"][0])


def test_one_adapter_is_the_command_line_it_always_was(host):
    target = _machine(host["tmp"], bridge="br0", mac="52:54:00:00:00:01")
    assert vm_qemu._start_qemu(target, 5911)[0]
    line = _line(host)
    assert "-netdev bridge,id=net0,br=br0,helper=/usr/lib/qemu/qemu-bridge-helper" in line
    assert "-device virtio-net-pci,netdev=net0,mac=52:54:00:00:00:01" in line
    assert "net1" not in line and target["more_nics_fell_back"] == []


def test_each_adapter_gets_its_own_netdev_model_and_tap(host):
    host["tap"] = lambda vm_id, i, vlan: vm_qemu.tap_name(vm_id, i) if vlan else ""
    target = _machine(
        host["tmp"],
        bridge="br0",
        mac="52:54:00:00:00:01",
        more_nics=[
            {"bridge": "br1", "vlan": 20, "model": "virtio", "mac": "52:54:00:00:00:02"},
            {"bridge": "nat", "model": "e1000", "mac": "52:54:00:00:00:03"},
            {"bridge": "br0", "mac": "not,a=mac"},
        ],
    )
    assert vm_qemu._start_qemu(target, 5912)[0]
    line = _line(host)
    tap1 = vm_qemu.tap_name(target["id"], 1)
    assert tap1.endswith("n1") and len(tap1) == 13
    assert f"-netdev tap,id=net1,ifname={tap1},script=no,downscript=no" in line
    assert "-device virtio-net-pci,netdev=net1,mac=52:54:00:00:00:02" in line
    assert "-netdev user,id=net2 -device e1000,netdev=net2,mac=52:54:00:00:00:03" in line
    assert "-netdev bridge,id=net3,br=br0" in line and "not,a=mac" not in line  # a bad address is replaced
    assert host["taps"] == [(0, "br0", 0), (1, "br1", 20), (3, "br0", 0)]
    assert target["more_nics_fell_back"] == []
    assert line.index("id=net0") < line.index("id=net1") < line.index("id=net2") < line.index("id=net3")


def test_a_vlan_adapter_without_its_tap_is_never_untagged_on_the_bridge(host):
    """An older door (no vm.tap_at) or a refused VLAN: the private network, said, not br0 untagged."""
    target = _machine(
        host["tmp"],
        bridge="br0",
        nic_vlan=10,
        mac="52:54:00:00:00:01",
        more_nics=[{"bridge": "br0", "vlan": 11, "mac": "52:54:00:00:00:02"}],
    )
    assert vm_qemu._start_qemu(target, 5913)[0]
    line = _line(host)
    assert "bridge,id=net" not in line and "user,id=net0" in line and "user,id=net1" in line
    assert target["network_fell_back"] is True and target["more_nics_fell_back"] == [1]


def test_a_vlan_on_the_first_adapter_is_said_in_its_note(host):
    host["tap"] = lambda vm_id, i, vlan: vm_qemu.tap_name(vm_id, i)
    target = _machine(host["tmp"], bridge="br0", nic_vlan=30, nic_model="e1000", mac="52:54:00:00:00:01")
    assert vm_qemu._start_qemu(target, 5914)[0]
    line = _line(host)
    assert f"tap,id=net0,ifname={vm_qemu.tap_name(target['id'])}" in line
    assert "-device e1000,netdev=net0,mac=52:54:00:00:00:01" in line
    assert target["network_note"] == "Bridged to br0, VLAN 30"


# ---- which root operation Kiboto asks ----


def test_the_first_plain_adapter_asks_the_old_operation_and_the_rest_the_new(monkeypatch):
    calls = []
    monkeypatch.setattr(vm_qemu.os, "geteuid", lambda: 999)
    monkeypatch.setattr(door, "available", lambda sock=door.SOCK: True)
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, a)) or True)
    assert vm_qemu._door_tap("vm-1", "br0") == vm_qemu.tap_name("vm-1")
    assert vm_qemu._door_tap("vm-1", "br0", 0, 20) == vm_qemu.tap_name("vm-1")
    assert vm_qemu._door_tap("vm-1", "br1", 2, 0) == vm_qemu.tap_name("vm-1", 2)
    assert [c[0] for c in calls] == ["vm.tap", "vm.tap_at", "vm.tap_at"]
    assert calls[1][1] == {"name": vm_qemu.tap_name("vm-1"), "bridge": "br0", "index": 0, "vlan": 20}
    for op, args in calls:
        host_door._checked({"op": op, "args": args})  # every one is what the door takes

    def older_door(op, **a):
        raise door.DoorError("no such operation: vm.tap_at")

    monkeypatch.setattr(door, "call", older_door)
    assert vm_qemu._door_tap("vm-1", "br0", 1, 20) == ""


def test_taps_of_more_adapters_go_when_they_are_there(monkeypatch):
    calls = []
    monkeypatch.setattr(vm_qemu.os, "geteuid", lambda: 999)
    monkeypatch.setattr(door, "available", lambda sock=door.SOCK: True)
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append(a["name"]) or True)
    there = {f"{vm_tap.NET}/{vm_qemu.tap_name('vm-1', 2)}"}
    real = vm_qemu.os.path.exists
    monkeypatch.setattr(vm_qemu.os.path, "exists", lambda p: p in there or (not p.startswith(vm_tap.NET) and real(p)))
    vm_qemu._door_tap_gone("vm-1")
    assert calls == [vm_qemu.tap_name("vm-1"), vm_qemu.tap_name("vm-1", 2)]


def test_as_root_a_vlan_adapter_is_made_here(monkeypatch):
    made = []
    monkeypatch.setattr(vm_qemu.os, "geteuid", lambda: 0)
    monkeypatch.setattr(vm_tap, "make", lambda *a, **k: made.append(a) or "kbb0000v5")
    assert vm_qemu._door_tap("vm-1", "br0", 1, 5) == vm_qemu.tap_name("vm-1", 1)
    assert made == [(vm_qemu.tap_name("vm-1", 1), "br0", 5, "root")]
    assert vm_qemu._door_tap("vm-1", "br0", 1, 0) == ""  # no VLAN: qemu-bridge-helper, as before

    def refused(*a, **k):
        raise RuntimeError("ip link: Operation not permitted")

    monkeypatch.setattr(vm_tap, "make", refused)
    assert vm_qemu._door_tap("vm-1", "br0", 0, 5) == ""


# ---- the root operation ----


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))


def _op(which, **args):
    return host_door.handle({"op": which, "args": args}, 0)


def test_vm_tap_at_takes_only_a_machines_adapter_on_kibotos_bridges(audit, monkeypatch):
    made = []
    monkeypatch.setattr(vm_tap, "make", lambda *a, **k: made.append(a) or a[1])
    monkeypatch.setattr(vm_net, "bridges_in", lambda nd: ["br0", "virbr0"])
    real_isdir = host_door.os.path.isdir
    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: p.endswith("/bridge") or real_isdir(p))
    monkeypatch.setattr(host_door, "_tap_owner", lambda: "kiboto-vm")
    assert _op("vm.tap_at", name="kbt0123abcd", bridge="br0", index=0, vlan=20)["ok"]
    assert _op("vm.tap_at", name="kbt0123abcdn3", bridge="virbr0", index=3, vlan=0)["ok"]
    assert made == [("kbt0123abcd", "br0", 20, "kiboto-vm"), ("kbt0123abcdn3", "virbr0", 0, "kiboto-vm")]
    refused = [
        {"name": "kbt0123abcd", "bridge": "br0", "index": 4, "vlan": 0},  # adapters 0 to 3
        {"name": "kbt0123abcd", "bridge": "br0", "index": -1, "vlan": 0},
        {"name": "kbt0123abcd", "bridge": "br0", "index": True, "vlan": 0},  # a bool is no number
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": 4095},
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": -3},
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": False},
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": "20"},
        {"name": "kbt0123abcdn1", "bridge": "br0", "index": 2, "vlan": 0},  # the name of another adapter
        {"name": "kbt0123abcd", "bridge": "br0", "index": 1, "vlan": 0},
        {"name": "eth0", "bridge": "br0", "index": 0, "vlan": 0},
        {"name": "kbt0123abcd", "bridge": "docker0", "index": 0, "vlan": 0},  # not on Kiboto's list
        {"name": "kbt0123abcd", "bridge": "kbb1a2bv20", "index": 0, "vlan": 0},
        {"name": "kbt0123abcd", "bridge": "br0; reboot", "index": 0, "vlan": 0},
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0},  # every argument, none more
        {"name": "kbt0123abcd", "bridge": "br0", "index": 0, "vlan": 0, "user": "root"},
    ]
    for args in refused:
        assert _op("vm.tap_at", **args)["ok"] is False, args
    assert len(made) == 2


def test_vm_tap_keeps_its_two_arguments_for_older_callers(audit, monkeypatch):
    ran = []
    monkeypatch.setattr(
        proc, "run_bounded", lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
    )
    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: p == "/sys/class/net/br0/bridge")
    monkeypatch.setattr(host_door.os.path, "exists", lambda p: False)
    assert _op("vm.tap", name="kbt0123abcd", bridge="br0")["ok"]
    assert ran[0][:5] == ["ip", "tuntap", "add", "dev", "kbt0123abcd"]
    assert _op("vm.tap", name="kbt0123abcd", bridge="br0", index=0, vlan=0)["ok"] is False
    assert _op("vm.tap", name="kbt0123abcdn1", bridge="br0")["ok"] is False  # adapters 1-3: vm.tap_at
    assert _op("vm.tap_remove", name="kbt0123abcdn2")["ok"]
    assert _op("vm.tap_remove", name="kbt0123abcdn4")["ok"] is False
    assert _op("vm.tap_remove", name="kbb1a2bv20")["ok"] is False


# ---- vm_tap: the commands ----


def _link(net, name, *, bridge=False, master="", device=False, bonding=False):
    os.makedirs(net / name, exist_ok=True)
    if bridge:
        os.makedirs(net / name / "bridge", exist_ok=True)
        os.makedirs(net / name / "brif", exist_ok=True)
    if master:
        (net / master / "brif" / name).write_text("")
        os.symlink(net / master, net / name / "master")
    if device:
        os.makedirs(net / name / "device", exist_ok=True)
    if bonding:
        os.makedirs(net / name / "bonding", exist_ok=True)


@pytest.fixture
def sysfs(tmp_path, monkeypatch):
    net = tmp_path / "net"
    _link(net, "br0", bridge=True)
    _link(net, "enp1s0", master="br0", device=True)
    proc_vlan = tmp_path / "vlan"
    proc_vlan.mkdir()
    monkeypatch.setattr(vm_tap, "PROC_VLAN", str(proc_vlan))
    off = []
    monkeypatch.setattr(vm_tap, "_no_ipv6", off.append)
    ran = []

    def run(cmd):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return {"net": net, "proc": proc_vlan, "ran": ran, "run": run, "no_ipv6": off}


def test_a_plain_adapter_is_a_tap_on_the_bridge(sysfs):
    assert vm_tap.make("kbt0123abcd", "br0", 0, "kiboto-vm", sysfs["run"], str(sysfs["net"])) == "br0"
    assert sysfs["ran"] == [
        ["ip", "tuntap", "add", "dev", "kbt0123abcd", "mode", "tap", "user", "kiboto-vm"],
        ["ip", "link", "set", "dev", "kbt0123abcd", "master", "br0"],
        ["ip", "link", "set", "dev", "kbt0123abcd", "up"],
    ]


def test_a_vlan_on_kibotos_plain_bridge_gets_a_link_and_bridge_of_its_own(sysfs):
    """br0 is not touched: no vlan_filtering, no change to the port's own settings."""
    link, vbr = vm_tap.vlan_links("br0", 20)
    assert len(link) <= 15 and len(vbr) <= 15 and vm_net.VLAN_BRIDGE.fullmatch(vbr)
    assert vm_tap.make("kbt0123abcdn1", "br0", 20, "kiboto-vm", sysfs["run"], str(sysfs["net"])) == vbr
    assert sysfs["ran"] == [
        ["ip", "link", "add", "link", "enp1s0", "name", link, "type", "vlan", "id", "20"],
        ["ip", "link", "add", "name", vbr, "type", "bridge"],
        ["ip", "link", "set", "dev", link, "master", vbr],
        ["ip", "link", "set", "dev", link, "up"],
        ["ip", "link", "set", "dev", vbr, "up"],
        ["ip", "tuntap", "add", "dev", "kbt0123abcdn1", "mode", "tap", "user", "kiboto-vm"],
        ["ip", "link", "set", "dev", "kbt0123abcdn1", "master", vbr],
        ["ip", "link", "set", "dev", "kbt0123abcdn1", "up"],
    ]
    assert sysfs["no_ipv6"] == [link, vbr]  # the NAS gets no address on the VLAN
    assert not any("br0" in c and "vlan_filtering" in " ".join(c) for c in sysfs["ran"])


def test_a_second_machine_on_that_vlan_joins_its_bridge(sysfs):
    link, vbr = vm_tap.vlan_links("br0", 20)
    _link(sysfs["net"], vbr, bridge=True)
    _link(sysfs["net"], link, master=vbr)
    vm_tap.make("kbt99999999", "br0", 20, "kiboto-vm", sysfs["run"], str(sysfs["net"]))
    assert not any(c[:3] == ["ip", "link", "add"] for c in sysfs["ran"])


def test_a_vlan_the_nas_itself_uses_is_refused(sysfs):
    _link(sysfs["net"], "br0.20")
    (sysfs["net"] / "br0" / "upper_br0.20").write_text("")
    (sysfs["proc"] / "br0.20").write_text("br0.20  VID: 20  REORDER_HDR: 1\n")
    with pytest.raises(ValueError, match="uses VLAN 20 itself"):
        vm_tap.make("kbt0123abcd", "br0", 20, "kiboto-vm", sysfs["run"], str(sysfs["net"]))
    assert sysfs["ran"] == []
    vm_tap.make("kbt0123abcd", "br0", 21, "kiboto-vm", sysfs["run"], str(sysfs["net"]))  # another number is free


def test_a_bridge_with_no_single_port_carries_no_vlan(sysfs):
    _link(sysfs["net"], "virbr0", bridge=True)
    with pytest.raises(ValueError, match="no single network port"):
        vm_tap.make("kbt0123abcd", "virbr0", 20, "root", sysfs["run"], str(sysfs["net"]))
    _link(sysfs["net"], "eno2", master="br0", device=True)
    with pytest.raises(ValueError, match="no single network port"):
        vm_tap.make("kbt0123abcd", "br0", 20, "root", sysfs["run"], str(sysfs["net"]))
    _link(sysfs["net"], "br5", bridge=True)
    _link(sysfs["net"], "bond0", master="br5", bonding=True)
    assert vm_net.vlan_port(str(sysfs["net"]), "br5") == "bond0"


def test_on_a_vlan_aware_bridge_the_vlan_is_the_taps_untagged_one(sysfs):
    (sysfs["net"] / "br0" / "bridge" / "vlan_filtering").write_text("1\n")
    (sysfs["net"] / "br0" / "bridge" / "default_pvid").write_text("1\n")
    assert vm_tap.make("kbt0123abcd", "br0", 30, "kiboto-vm", sysfs["run"], str(sysfs["net"])) == "br0"
    assert sysfs["ran"][1:] == [
        ["ip", "link", "set", "dev", "kbt0123abcd", "master", "br0"],
        ["bridge", "vlan", "add", "dev", "kbt0123abcd", "vid", "30", "pvid", "untagged"],
        ["bridge", "vlan", "del", "dev", "kbt0123abcd", "vid", "1"],
        ["ip", "link", "set", "dev", "kbt0123abcd", "up"],
    ]
    assert vm_net.vlan_ok(str(sysfs["net"]), "br0")


def test_a_failed_command_says_which(sysfs):
    def fails(cmd):
        return subprocess.CompletedProcess(cmd, 2, "", "RTNETLINK answers: Operation not supported")

    with pytest.raises(RuntimeError, match="not supported"):
        vm_tap.make("kbt0123abcd", "br0", 20, "root", fails, str(sysfs["net"]))


def test_the_vlan_bridge_goes_with_its_last_tap(sysfs):
    net = sysfs["net"]
    link, vbr = vm_tap.vlan_links("br0", 20)
    _link(net, vbr, bridge=True)
    _link(net, link, master=vbr)
    _link(net, "kbt0123abcd", master=vbr)
    _link(net, "kbt99999999", master=vbr)
    vm_tap.remove("kbt0123abcd", sysfs["run"], str(net))
    assert sysfs["ran"] == [["ip", "link", "del", "dev", "kbt0123abcd"]]  # another machine is still there
    (net / vbr / "brif" / "kbt0123abcd").unlink()
    (net / vbr / "brif" / "kbt99999999").unlink()
    sysfs["ran"].clear()
    vm_tap.remove("kbt99999999", sysfs["run"], str(net))
    assert sysfs["ran"] == [
        ["ip", "link", "del", "dev", "kbt99999999"],
        ["ip", "link", "del", "dev", vbr],
        ["ip", "link", "del", "dev", link],
    ]
    sysfs["ran"].clear()
    _link(net, "kbtaaaaaaaa", master="br0")
    vm_tap.remove("kbtaaaaaaaa", sysfs["run"], str(net))
    assert sysfs["ran"] == [["ip", "link", "del", "dev", "kbtaaaaaaaa"]]  # br0 itself never goes


def test_a_tap_left_from_before_is_made_again(sysfs):
    _link(sysfs["net"], "kbt0123abcd", master="br0")
    vm_tap.make("kbt0123abcd", "br0", 0, "kiboto-vm", sysfs["run"], str(sysfs["net"]))
    assert sysfs["ran"][0] == ["ip", "link", "del", "dev", "kbt0123abcd"]


def test_kibotos_vlan_bridges_are_never_offered_as_networks(sysfs):
    link, vbr = vm_tap.vlan_links("br0", 20)
    _link(sysfs["net"], vbr, bridge=True)
    assert vm_net.bridges_in(str(sysfs["net"])) == ["br0"]
    nets = vm_net.networks(str(sysfs["net"]), route_iface="", own_dir=str(sysfs["net"]), tun_ok=True)
    assert nets[1] == {"id": "br0", "kind": "home", "vlan": True}


def test_names_and_numbers():
    assert vm_tap.name_fits("kbt0123abcd", 0) and vm_tap.name_fits("kbt0123abcdn2", 2)
    assert not vm_tap.name_fits("kbt0123abcdn2", 0) and not vm_tap.name_fits("kbt0123abcd", 2)
    assert not vm_tap.name_fits("kbt0123abcdn2x", 2)
    for ok in (0, 1, 4094):
        assert vm_tap.checked_vlan(ok) == ok
    for bad in (4095, -1, True, 1.0, "1", None):
        with pytest.raises(ValueError):
            vm_tap.checked_vlan(bad)
    assert vm_tap.vid_of("nothing-here") == -1
