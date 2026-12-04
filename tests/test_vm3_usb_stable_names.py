"""ADR 0014: USB devices for machines by a stable name (serial number, socket, or model as before),
old entries converted by themselves when it is unambiguous, a USB controller on every machine, and
devices attached to and taken from a running machine (QMP), by hand or when plugged in."""

import os
import subprocess

import pytest

from backend.errors import SaidError
from backend.services import vm_devices, vm_qemu, vm_usb
from backend.services import vm_passthrough as vp
from tests.vmr_helpers import rec


def _d(port, vid="10c4", pid="ea60", serial="", **kw):
    return {"vendor_id": vid, "product_id": pid, "serial": serial, "sysfs_path": port, "description": "Stick", **kw}


def _entry(**kw):
    return vm_usb.normalize([{"vendor_id": "10c4", "product_id": "ea60", **kw}], [])[0]


@pytest.fixture(autouse=True)
def _clean():
    vm_usb._ATTACHED.clear()
    yield
    vm_usb._ATTACHED.clear()


def test_a_new_entry_is_found_by_serial_by_socket_or_by_model():
    two = [_d("1-2", serial="A1"), _d("1-3", serial="B2")]
    [entry] = vm_usb.normalize([{"vendor_id": "10c4", "product_id": "ea60", "serial": "B2"}], two)
    assert entry["match"] == "serial" and entry["port"] == "1-3" and entry["auto_attach"] is True
    twins = [_d("1-2", serial="0001"), _d("1-3", serial="0001")]  # cheap adapters all say 0001
    [entry] = vm_usb.normalize([{"vendor_id": "10c4", "product_id": "ea60", "sysfs_path": "1-3"}], twins)
    assert entry["match"] == "port" and entry["port"] == "1-3"
    [entry] = vm_usb.normalize([{"vendor_id": "0x10C4", "product_id": "ea60", "label": "Zigbee"}], [])
    assert entry["match"] == "model" and entry["label"] == "Zigbee" and entry["key"].startswith("u")
    assert _entry(auto_attach=False)["auto_attach"] is False
    assert vm_usb.normalize([{"vendor_id": "zz", "product_id": "1"}, "x"], []) == []
    # stored entries keep their match; a serial with characters a udev rule must not hold is dropped
    assert _entry(match="serial", serial='a"b')["match"] == "model"
    assert _entry(match="port", port="nope")["match"] == "model"
    assert len(vm_usb.normalize([{"vendor_id": "10c4", "product_id": "ea60"}] * 3, [])) == 1  # the same one once


def test_old_entries_by_model_convert_by_themselves_only_when_unambiguous():
    vm = {"id": "v", "usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60", "description": "Sonoff"}]}
    assert vm_usb.convert_old(vm, [_d("1-2", serial="S9"), _d("2-1", vid="046d", pid="c52b")]) is True
    entry = vm["usb_passthrough"][0]
    assert entry["match"] == "serial" and entry["serial"] == "S9" and entry["auto_attach"] is True
    assert vm["usb_notes"][-1]["text_key"] == "srv.vmusb_converted_serial"
    vm2 = {"id": "w", "usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60"}]}
    assert vm_usb.convert_old(vm2, [_d("1-2", serial="0001"), _d("1-3", serial="0001")]) is False
    assert vm2["usb_passthrough"][0]["match"] == "model"
    assert vm2["usb_notes"][-1]["text_key"] == "srv.vmusb_two_of_model"
    vm_usb.convert_old(vm2, [_d("1-2", serial="0001"), _d("1-3", serial="0001")])
    assert len(vm2["usb_notes"]) == 1  # said once, not at every start
    vm3 = {"id": "x", "usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60"}]}
    assert vm_usb.convert_old(vm3, []) is False and "usb_notes" not in vm3  # not plugged in: as it was
    vm4 = {"id": "y", "usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60"}]}
    assert vm_usb.convert_old(vm4, [_d("1-4")]) is True and vm4["usb_passthrough"][0]["match"] == "port"


def test_a_start_converts_and_saves(monkeypatch):
    vm_qemu._save_vms([rec("vm-a", "a", usb_passthrough=[{"vendor_id": "10c4", "product_id": "ea60"}])])
    vm = vm_qemu.load_vms()[0]
    devices = vm_usb.prepare_start(vm, scan=lambda: [_d("1-2", serial="S9"), {"is_root_hub": True}])
    assert len(devices) == 1  # the NAS's own root hub left out
    saved = vm_qemu.load_vms()[0]
    assert saved["usb_passthrough"][0]["match"] == "serial" and saved["usb_notes"][0]["params"]["device"] == "10c4:ea60"


def test_resolving_says_why_a_device_is_not_there():
    by_port = _entry(match="port", port="1-3")
    assert vm_usb.resolve(by_port, [_d("1-3")])[0]["sysfs_path"] == "1-3"
    assert vm_usb.resolve(by_port, [_d("1-3", vid="046d")]) == (None, "other_in_socket")
    assert vm_usb.resolve(by_port, []) == (None, "not_plugged")
    by_serial = _entry(match="serial", serial="Q")
    assert vm_usb.resolve(by_serial, [_d("4-1", serial="Q")])[0]["sysfs_path"] == "4-1"  # any socket
    assert vm_usb.resolve(by_serial, [_d("4-1", serial="Q"), _d("4-2", serial="Q")]) == (None, "serial_repeats")
    assert vm_usb.resolve(by_serial, []) == (None, "not_plugged")
    model = _entry()
    assert vm_usb.resolve(model, [_d("1-2"), _d("1-3")]) == (None, "two_of_model")
    assert vm_usb.resolve(model, [])[1] == "not_plugged"


def test_every_machine_gets_a_usb_controller_and_exact_devices():
    vm = {
        "id": "v",
        "usb_passthrough": [
            {"vendor_id": "10c4", "product_id": "ea60", "match": "serial", "serial": "S9", "port": "1-2"},
            {"vendor_id": "0x051d", "product_id": "0002"},
            {"vendor_id": "1a86", "product_id": "7523", "match": "port", "port": "3-1.4"},
        ],
    }
    args = vm_usb.qemu_args("v", vm, [_d("2-1.2", serial="S9")])
    line = " ".join(args)
    assert args[:2] == ["-device", "qemu-xhci,id=xhci"]
    assert "usb-host,hostbus=2,hostport=1.2,vendorid=0x10c4,productid=0xea60,bus=xhci.0,id=usb-u" in line
    assert "usb-host,vendorid=0x051d,productid=0x0002,bus=xhci.0" in line  # by model, as before
    assert "7523" not in line  # not plugged in: attached when it is
    assert sorted(vm_usb._ATTACHED["v"].values()) == ["", "2-1.2"]  # the model entry: QEMU's to take
    assert vm_usb.qemu_args("e", {"id": "e"}, []) == ["-device", "qemu-xhci,id=xhci"]
    assert vm_usb.grant_items(vm, [_d("2-1.2", serial="S9")]) == ["10c4:ea60@2-1.2#S9", "051d:0002"]
    assert vm_usb.grant_item(_entry(match="port", port="1-2"), _d("1-2")) == "10c4:ea60@1-2"


def _usb(sys_root, dev_root, name, vid, pid, bus, num):
    d = os.path.join(sys_root, "bus", "usb", "devices", name)
    os.makedirs(d, exist_ok=True)
    for k, v in {
        "idVendor": vid,
        "idProduct": pid,
        "busnum": str(bus),
        "devnum": str(num),
        "bDeviceClass": "00",
    }.items():
        with open(os.path.join(d, k), "w") as f:
            f.write(v + "\n")
    node = os.path.join(dev_root, "bus", "usb", f"{bus:03d}", f"{num:03d}")
    os.makedirs(os.path.dirname(node), exist_ok=True)
    open(node, "w").close()


def test_the_root_service_grants_one_exact_device_and_keeps_only_it_in_the_rule(tmp_path, monkeypatch):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    _usb(sys_root, dev_root, "1-2", "10c4", "ea60", 1, 4)
    _usb(sys_root, dev_root, "1-3", "10c4", "ea60", 1, 5)  # a second stick of the same model
    kept = []
    monkeypatch.setattr(vp, "SYS", sys_root)
    monkeypatch.setattr(vp, "keep_usb_rule", lambda ids, user, setfacl, run=None: kept.append(ids))
    run = lambda cmd, timeout=30: subprocess.CompletedProcess(cmd, 0, "", "")  # noqa: E731
    out = vp.grant_here(
        ["10c4:ea60@1-3#ZB-77", "bad;item"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run
    )
    assert out["usb"] == [os.path.join(dev_root, "bus/usb/001/005")]  # not the stick in 1-2
    assert kept == [[("10c4", "ea60", "serial", "ZB-77")]]
    vp.grant_here(["10c4:ea60@1-2"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run)
    assert kept[-1] == [("10c4", "ea60", "port", "1-2")]


def test_the_udev_rule_names_the_exact_device_and_drops_the_models_line(tmp_path):
    rules = tmp_path / "71-kiboto-vm-usb.rules"
    run = lambda cmd, timeout=30: subprocess.CompletedProcess(cmd, 0, "", "")  # noqa: E731
    acl = "/usr/bin/setfacl"
    assert vp.keep_usb_rule([("10c4", "ea60"), ("1a86", "7523")], "kiboto", acl, str(rules), run)
    exact = [("10c4", "ea60", "serial", "ZB-77"), ("1a86", "7523", "port", "3-1.4")]
    assert vp.keep_usb_rule(exact, "kiboto", acl, str(rules), run)
    text = rules.read_text()
    assert 'ATTR{serial}=="ZB-77", ATTR{idVendor}=="10c4"' in text
    assert 'KERNEL=="3-1.4", ATTR{idVendor}=="1a86"' in text
    assert text.count('ATTR{idVendor}=="10c4"') == 1  # every-device line gone: a second stick gets nothing
    assert not vp.keep_usb_rule([("10c4", "ea60", "serial", 'x", RUN+="/bin/sh')], "kiboto", acl, str(rules), run)
    assert vp._rule_entries(text) == exact
    assert vp.usb_rule_text(exact, "bad user", acl).count("\n") == 1  # no line for a user name that is not one


def test_two_sticks_of_one_model_on_two_machines_do_not_clash():
    stick = {"vendor_id": "10c4", "product_id": "ea60", "match": "serial"}
    a = {"id": "a", "name": "ha", "state": "running", "usb_passthrough": [{**stick, "serial": "A1"}]}
    b = {"id": "b", "name": "lab", "usb_passthrough": [{**stick, "serial": "B2"}]}
    assert vm_devices.conflict(b, [a, b], lambda i: True) is None
    old = {"id": "c", "name": "old", "usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60"}]}
    assert vm_devices.conflict(old, [a, old], lambda i: True)["params"]["vm"] == "ha"  # by model: any of them


def test_attach_and_detach_while_it_runs(monkeypatch):
    sent = []

    def qmp(vm_id, command, arguments=None):
        sent.append((command, arguments))
        if command == "device_del":
            vm_usb.on_qmp_event(vm_id, "DEVICE_DELETED", {"device": arguments["id"]})
        return {"return": {}}

    monkeypatch.setattr(vm_usb, "_qmp", qmp)
    granted = []
    monkeypatch.setattr(vm_usb, "_grant", granted.append)
    vm = {"id": "v", "usb_passthrough": [_entry(match="serial", serial="S9")]}
    key = vm["usb_passthrough"][0]["key"]
    with pytest.raises(SaidError) as e:
        vm_usb.attach(vm, key, [])
    assert e.value.text["msg_key"] == "srv.vmusb_not_plugged"
    with pytest.raises(SaidError):
        vm_usb.attach(vm, "u0000000000", [])
    assert vm_usb.attach(vm, key, [_d("3-2", serial="S9")]) == {"attached": True, "port": "3-2"}
    command, args = sent[-1]
    assert command == "device_add" and args["hostbus"] == 3 and args["hostport"] == "2" and args["bus"] == "xhci.0"
    assert args["vendorid"] == 0x10C4 and granted == ["10c4:ea60@3-2#S9"]
    assert vm_usb.attach(vm, key, [_d("3-2", serial="S9")])["port"] == "3-2" and len(sent) == 1  # already there
    assert vm_usb.status(vm, True, [_d("3-2", serial="S9")])["devices"][0]["attached"] is True
    assert vm_usb.held_elsewhere("other", "3-2") == "v"
    with pytest.raises(SaidError) as e:
        vm_usb.attach({**vm, "id": "other"}, key, [_d("3-2", serial="S9")])
    assert e.value.text["msg_key"] == "srv.vmusb_in_use"
    vm_usb.attach(vm, key, [_d("4-1", serial="S9")])  # moved to another socket: out, then in again
    assert [c for c, _ in sent[-2:]] == ["device_del", "device_add"]
    assert vm_usb.detach(vm, key) == {"attached": False} and sent[-1][0] == "device_del"
    assert vm_usb._ATTACHED["v"] == {}


def test_qemu_errors_are_said(monkeypatch):
    replies = iter(
        [
            {"error": {"class": "GenericError", "desc": "Bus 'xhci.0' not found"}},
            {"error": {"class": "GenericError", "desc": "device is busy"}},
            {"error": "QMP connect failed: gone"},
            {"error": {"class": "DeviceNotFound", "desc": "Device 'usb-x' not found"}},
        ]
    )
    monkeypatch.setattr(vm_usb, "_qmp", lambda vm_id, c, a=None: next(replies))
    monkeypatch.setattr(vm_usb, "_grant", lambda item: None)
    vm = {"id": "v", "usb_passthrough": [_entry(match="port", port="1-2")]}
    key = vm["usb_passthrough"][0]["key"]
    for wanted in ("srv.vmusb_needs_restart", "srv.vmusb_attach_failed"):
        with pytest.raises(SaidError) as e:
            vm_usb.attach(vm, key, [_d("1-2")])
        assert e.value.text["msg_key"] == wanted
    with pytest.raises(SaidError) as e:
        vm_usb.detach(vm, key)
    assert e.value.text["msg_key"] == "srv.vmusb_detach_failed"
    assert vm_usb.detach(vm, key) == {"attached": False}  # not there any more: taken away all the same


def test_the_watcher_attaches_on_plug_in_and_notes_an_unplug(monkeypatch):
    entries = vm_usb.normalize(
        [
            {"vendor_id": "10c4", "product_id": "ea60", "match": "serial", "serial": "S9", "label": "Zigbee"},
            {"vendor_id": "1a86", "product_id": "7523", "match": "port", "port": "1-4", "auto_attach": False},
        ],
        [],
    )
    vm_qemu._save_vms([rec("vm-ha", "ha", state="running", usb_passthrough=entries)])
    vm = vm_qemu.load_vms()[0]
    attached = []

    def fake_attach(v, key, devices=None):
        attached.append(key)
        vm_usb._ATTACHED.setdefault("vm-ha", {})[key] = "2-1"

    monkeypatch.setattr(vm_usb, "attach", fake_attach)
    monkeypatch.setattr(vm_usb, "detach", lambda v, key, wait=5.0: vm_usb._ATTACHED["vm-ha"].pop(key, None))
    plugged = [_d("2-1", serial="S9"), _d("1-4", vid="1a86", pid="7523")]
    done = vm_usb.on_change({}, {"2-1": "7", "1-4": "8"}, [vm], plugged)
    assert attached == [entries[0]["key"]] and done == ["vm-ha: Zigbee attached"]  # not the one set off
    done = vm_usb.on_change({"2-1": "7"}, {}, [vm], [])
    assert done == ["vm-ha: Zigbee unplugged"]
    notes = vm_qemu.load_vms()[0]["usb_notes"]
    assert [n["text_key"] for n in notes] == ["srv.vmusb_attached", "srv.vmusb_unplugged"]
    assert vm_usb.on_change({}, {"9-9": "1"}, [], []) == []  # no machine with USB devices: nothing read

    def refuse(v, key, devices=None):
        raise SaidError("not now", "vmusb_in_use")

    monkeypatch.setattr(vm_usb, "attach", refuse)
    assert vm_usb.on_change({}, {"2-1": "9"}, [vm], plugged) == []  # logged, nothing noted


def test_the_watcher_reads_running_machines_only(monkeypatch):
    stick = [{"vendor_id": "10c4", "product_id": "ea60"}]
    vm_qemu._save_vms(
        [
            rec("vm-a", "a", state="running", usb_passthrough=stick),
            rec("vm-b", "b", state="stopped", usb_passthrough=stick),
            rec("vm-c", "c", state="running"),
        ]
    )
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: vm_id != "vm-b")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: vm_id != "vm-b")
    assert [v["id"] for v in vm_usb._running_with_entries()] == ["vm-a"]


def test_events_and_waiting(monkeypatch):
    vm_usb._ATTACHED["v"] = {"u1": "1-2"}
    vm_usb.on_qmp_event("v", "SHUTDOWN", {})
    vm_usb.on_qmp_event("v", "DEVICE_DELETED", {"device": "usb-u1"})  # the guest let it go
    assert vm_usb._ATTACHED["v"] == {}
    slept = []
    monkeypatch.setattr(vm_usb.time, "sleep", slept.append)
    vm_usb._wait(None, 3.0)
    assert slept == [3.0]


def test_snapshot_sees_devices_not_their_interfaces(tmp_path):
    root = tmp_path / "devices"
    for name, num in (("1-2", "4"), ("1-2:1.0", ""), ("usb1", "1")):
        (root / name).mkdir(parents=True)
        (root / name / "devnum").write_text(num + "\n")
    assert vm_usb.snapshot((str(root),)) == {"1-2": "4"}
    assert vm_usb.snapshot((str(tmp_path / "none"),)) == {}


def test_usb_routes(client, auth_headers, monkeypatch):
    entries = vm_usb.normalize([{"vendor_id": "10c4", "product_id": "ea60", "match": "port", "port": "1-2"}], [])
    vm_qemu._save_vms([rec("vm-a", "a", usb_passthrough=entries)])
    monkeypatch.setattr(vm_usb, "plugged", lambda scan=None: [_d("1-5")])
    body = client.get("/api/vms/vm-a/usb", headers=auth_headers).json()
    assert body["running"] is False and body["devices"][0]["plugged"] is False and body["devices"][0]["rematch"]
    key = entries[0]["key"]
    res = client.post("/api/vms/vm-a/usb/attach", json={"key": key}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmusb_not_running"
    assert client.post("/api/vms/vm-a/usb/detach", json={"key": key}, headers=auth_headers).status_code == 200
    res = client.post("/api/vms/vm-a/usb/rematch", json={"key": key}, headers=auth_headers)
    assert res.status_code == 200 and res.json()["devices"][0]["port"] == "1-5"
    assert vm_qemu.load_vms()[0]["usb_passthrough"][0]["port"] == "1-5"
    res = client.post("/api/vms/vm-a/usb/rematch", json={"key": "u0000000000"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmusb_rematch_refused"
    assert client.post("/api/vms/vm-a/usb/attach", json={"key": "nope"}, headers=auth_headers).status_code == 422
    assert client.get("/api/vms/vm-none/usb", headers=auth_headers).status_code == 404
    # a running machine: attached and detached through the service
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    vm_qemu._save_vms([rec("vm-a", "a", state="running", usb_passthrough=entries)])
    monkeypatch.setattr(vm_usb, "plugged", lambda scan=None: [_d("1-2")])
    calls = []
    monkeypatch.setattr(vm_usb, "attach", lambda vm, k, devices=None: calls.append(("attach", k)))
    monkeypatch.setattr(vm_usb, "detach", lambda vm, k, wait=5.0: calls.append(("detach", k)))
    assert client.post("/api/vms/vm-a/usb/attach", json={"key": key}, headers=auth_headers).status_code == 200
    assert client.post("/api/vms/vm-a/usb/detach", json={"key": key}, headers=auth_headers).status_code == 200
    assert calls == [("attach", key), ("detach", key)]

    def refuse(vm, k, devices=None):
        raise SaidError("x", "vmusb_in_use", device="x")

    monkeypatch.setattr(vm_usb, "attach", refuse)
    res = client.post("/api/vms/vm-a/usb/attach", json={"key": key}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmusb_in_use"
