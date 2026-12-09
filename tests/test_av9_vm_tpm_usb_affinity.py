"""av9: a machine's vTPM state is Kiboto's to copy (clone, backup, test start) and is backed up;
QEMU's files in a shared folder stay the household's; USB devices go back when a machine lets them
go; chosen processor cores are kept, through the unit's CPUAffinity= on Kiboto OS."""

import grp
import os
import pwd
import shutil
import subprocess

import pytest
from fastapi import HTTPException

from backend import door
from backend.services import host_door, vm_backup, vm_clone, vm_passthrough, vm_qemu, vm_store, vm_unit, vm_usb

FIND = {"find": lambda name: f"/usr/bin/{name}"}
QEMU = ["/usr/bin/qemu-system-x86_64", "-name", "vm1"]
# Names stand for this process's own ids; a test container's uid may have no passwd entry.
ME, MY_GROUP = "kb-av9-me", "kb-av9-mine"


class Run:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, timeout=30):
        self.calls.append(cmd)
        out = "7\n" if cmd[:2] == ["systemctl", "show"] else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def _unit_cmd(run):
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    return cmd, [cmd[i + 1] for i, a in enumerate(cmd) if a == "-p"]


# ---- the units: groups, umask, processors ----


def test_the_vtpm_unit_writes_for_kibotos_group_and_qemu_for_the_household(tmp_path, monkeypatch):
    shared = []
    monkeypatch.setattr(vm_unit, "share_tpm_state_here", lambda folder, user: shared.append((folder, user)))
    run = Run()
    vm_unit.start_here(
        "vm1", ["/usr/bin/swtpm", "socket"], f"{tmp_path}/swtpm.log", tpm=True, run=run, user="kiboto-vm", **FIND
    )
    cmd, props = _unit_cmd(run)
    assert "--uid=kiboto-vm" in cmd and "--gid=kiboto" in cmd and "UMask=0007" in props
    assert shared == [(f"{tmp_path}/tpm", "kiboto-vm")]  # files an earlier swtpm made 0640
    run = Run()
    vm_unit.start_here("vm1", QEMU, f"{tmp_path}/qemu.log", run=run, user="kiboto-vm", **FIND)
    cmd, props = _unit_cmd(run)
    assert "--gid=users" in cmd and "UMask=0002" in props and "UMask=0007" not in props
    assert not any(p.startswith("CPUAffinity=") for p in props)


def test_as_root_the_units_keep_roots_group(tmp_path):
    run = Run()
    vm_unit.start_here("vm1", QEMU, f"{tmp_path}/qemu.log", run=run, user="root", **FIND)
    cmd, props = _unit_cmd(run)
    assert "--gid=root" in cmd and not any(p.startswith("UMask=") for p in props)


def test_chosen_cores_become_the_units_cpu_affinity(tmp_path):
    run = Run()
    vm_unit.start_here("vm1", QEMU, f"{tmp_path}/qemu.log", run=run, user="kiboto-vm", cpus="3,1,1", **FIND)
    assert "CPUAffinity=1 3" in _unit_cmd(run)[1]
    assert vm_unit.cpu_affinity("", 4) == ""
    for bad in ("4", "1,x", "-1", "1;2", "0,1,2,3,0"):
        with pytest.raises(ValueError):
            vm_unit.cpu_affinity(bad, 4)
    with pytest.raises(ValueError):
        vm_unit.start_here("vm1", QEMU, "/v/q.log", run=Run(), user="kiboto-vm", cpus="99999", **FIND)


def test_launch_turns_a_taskset_prefix_into_the_units_cores(tmp_path, monkeypatch):
    calls, changed = [], []
    tpm = tmp_path / "tpm"
    tpm.mkdir()
    (tpm / "tpm2-00.permall").write_text("state")
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / name))
    monkeypatch.setattr(vm_unit.os, "getuid", lambda: 1000)
    monkeypatch.setattr(vm_unit, "let_machine_write", lambda folder, paths, owner: changed.append(paths))
    monkeypatch.setattr(door, "call", lambda op, **kw: calls.append((op, kw)) or 42)
    assert vm_unit.launch("vm1", ["/usr/bin/taskset", "-c", "2,3", *QEMU]) == 42
    assert calls[-1] == ("vm.run_unit", {"vm_id": "vm1", "argv": QEMU, "tpm": False, "cpus": "2,3"})
    swtpm = ["/usr/bin/swtpm", "socket", "--tpmstate", f"dir={tpm},mode=0660"]
    vm_unit.launch("vm1", swtpm, tpm=True)
    assert calls[-1][1]["cpus"] == "" and str(tpm / "tpm2-00.permall") in changed[-1]  # a restored file
    assert vm_unit._files_in(str(tmp_path / "missing")) == []


def test_the_door_takes_the_cores_and_shares_the_tpm_state_of_the_machines_own_folder(monkeypatch, tmp_path):
    got = {}
    (tmp_path / "vms" / "vm1").mkdir(parents=True)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: f"{tmp_path}/vms/{vm_id}/{name}")
    monkeypatch.setattr(vm_unit, "start_here", lambda vm_id, argv, log, tpm=False, cpus="": got.update(cpus=cpus) or 5)
    monkeypatch.setattr(vm_unit, "share_tpm_state_here", lambda folder: got.update(folder=folder) or 2)
    assert host_door.OPERATIONS["vm.run_unit"].run("vm1", QEMU, False, "2") == 5 and got["cpus"] == "2"
    op = host_door.OPERATIONS["vm.tpm_share"]
    assert set(op.args) == {"vm_id"} and op.run("vm1") == 2 and got["folder"] == f"{tmp_path}/vms/vm1/tpm"


# ---- the vTPM's state ----


def test_tpm_state_files_get_kibotos_group_with_read_and_write(tmp_path, monkeypatch):
    real_user, real_group = pwd.getpwnam, grp.getgrnam
    me = type("P", (), {"pw_uid": os.getuid()})
    mine = type("G", (), {"gr_gid": os.getgid()})
    monkeypatch.setattr(pwd, "getpwnam", lambda n: me if n == ME else real_user(n))
    monkeypatch.setattr(grp, "getgrnam", lambda n: mine if n == MY_GROUP else real_group(n))
    state = tmp_path / "tpm2-00.permall"
    state.write_text("state")
    state.chmod(0o640)
    (tmp_path / "ok").write_text("x")
    (tmp_path / "ok").chmod(0o660)
    os.symlink(state, tmp_path / "link")
    (tmp_path / "sub").mkdir()
    assert vm_unit.share_tpm_state_here(str(tmp_path), ME, MY_GROUP) == 1
    assert (state.stat().st_mode & 0o777) == 0o660 and state.stat().st_gid == os.getgid()
    assert vm_unit.share_tpm_state_here(str(tmp_path), ME, MY_GROUP) == 0  # once
    assert vm_unit.share_tpm_state_here(str(tmp_path), "no-such-user-av9", MY_GROUP) == 0
    assert vm_unit.share_tpm_state_here(str(tmp_path / "missing"), ME, MY_GROUP) == 0
    assert vm_unit.share_tpm_state_here(str(tmp_path / "link"), ME, MY_GROUP) == 0  # never through a link


def test_the_web_side_asks_the_door_and_carries_on_when_it_cannot(monkeypatch):
    asked = []
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    monkeypatch.setattr(vm_unit.os, "getuid", lambda: 1000)
    monkeypatch.setattr(door, "call", lambda op, **kw: asked.append((op, kw)))
    vm_unit.share_tpm_state("vm1")
    assert asked == [("vm.tpm_share", {"vm_id": "vm1"})]

    def refuse(op, **kw):
        raise door.DoorError("refused")

    monkeypatch.setattr(door, "call", refuse)
    vm_unit.share_tpm_state("vm1")  # said in the log; the copy then says what it could not read


def test_swtpm_keeps_its_state_0660(tmp_path, monkeypatch):
    from backend.services import vm_host

    started = []

    def spawn(vm_id, cmd, tpm=False):
        started.append(cmd)
        open(os.path.join(tmp_path, "tpm", "swtpm.sock"), "w").close()
        return None, 1

    monkeypatch.setattr(vm_host, "_swtpm_binary", lambda: "/usr/bin/swtpm")
    monkeypatch.setattr(vm_qemu, "_spawn", spawn)
    assert vm_qemu._prepare_vtpm("vm1", str(tmp_path))
    assert f"dir={tmp_path}/tpm,mode=0660" in started[0]


def _copy(src, dst, fmt, **kw):
    shutil.copyfile(src, dst)


def _machine(vm_id):
    vm_dir = os.path.dirname(vm_store.vm_file(vm_id, "x"))
    os.makedirs(os.path.join(vm_dir, "tpm"), exist_ok=True)
    with open(os.path.join(vm_dir, "disk.qcow2"), "wb") as f:
        f.write(b"MAIN")
    for name, data in (("tpm2-00.permall", "STATE"), ("swtpm.sock", ""), (".lock", "")):
        with open(os.path.join(vm_dir, "tpm", name), "w") as f:
            f.write(data)
    vm = {"id": vm_id, "name": vm_id, "state": "stopped", "disk_path": os.path.join(vm_dir, "disk.qcow2")}
    return {**vm, "tpm_enabled": True, "ram_gb": 1, "vcpus": 1, "mac": "52:54:00:00:00:09", "bridge": "nat"}


def test_a_backup_carries_the_tpm_state_and_a_restore_puts_it_back(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda path: [])
    asked = []
    monkeypatch.setattr(vm_unit, "share_tpm_state", asked.append)
    vm = _machine("vm-tpmbk")
    vm_qemu._save_vms([vm])
    out = tmp_path / "out"
    record = vm_backup.make_backup(vm, "vbk_tpm1", str(out), "test", False, qmp=None, qga=None, convert=_copy)
    assert asked == ["vm-tpmbk"]
    assert sorted(os.listdir(out / "vm_data" / "tpm")) == ["tpm2-00.permall"]  # no socket, no lock
    res = vm_backup.restore(record["id"], as_new=True, name="tpm-copy")
    restored = vm_store.vm_file(res["vm_id"], os.path.join("tpm", "tpm2-00.permall"))
    with open(restored, encoding="utf-8") as f:
        assert f.read() == "STATE"
    vm_backup.delete(record["id"])


def test_a_backup_says_so_when_the_tpm_state_cannot_be_read(tmp_path, monkeypatch):
    _machine("vm-tpmno")
    monkeypatch.setattr(vm_unit, "share_tpm_state", lambda vm_id: None)

    def denied(src, dst):
        raise PermissionError(13, "Permission denied", src)

    monkeypatch.setattr(vm_backup.shutil, "copyfile", denied)
    with pytest.raises(RuntimeError, match="TPM state"):
        vm_backup._copy_tpm("vm-tpmno", str(tmp_path))
    vm_backup._copy_tpm("vm-none-av9", str(tmp_path))  # no vTPM: nothing to copy


def test_a_clone_shares_the_tpm_state_first_and_says_when_it_cannot_read_it(tmp_path, monkeypatch):
    _machine("vm-tpmcl")
    asked = []
    monkeypatch.setattr(vm_unit, "share_tpm_state", asked.append)
    vm_clone._copy_small_files("vm-tpmcl", str(tmp_path))
    assert asked == ["vm-tpmcl"] and (tmp_path / "tpm" / "tpm2-00.permall").read_text() == "STATE"
    assert not (tmp_path / "tpm" / "swtpm.sock").exists()

    def denied(*a, **kw):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(vm_clone.shutil, "copytree", denied)
    with pytest.raises(vm_clone.CopyRefused, match="TPM state"):
        vm_clone._copy_small_files("vm-tpmcl", str(tmp_path / "other"))


def test_a_test_start_says_when_the_copys_tpm_state_cannot_be_read(tmp_path, monkeypatch):
    from backend.services import vm_backup_test

    folder = tmp_path / "copy"
    (folder / "tpm").mkdir(parents=True)
    (folder / "disk.qcow2").write_bytes(b"x")
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda *a, **kw: None)

    def denied(*a, **kw):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(vm_backup_test.shutil, "copytree", denied)
    cfg = {"disk_path": "/old/disk.qcow2", "tpm_enabled": True}
    with pytest.raises(ValueError, match="TPM state"):
        vm_backup_test.argv_for(cfg, "/old", str(folder), str(tmp_path / "scratch"), "kbtest-vm1", False)


# ---- USB devices given back ----


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _usb(sys_root, dev_root, name, vid, pid, bus, num):
    d = os.path.join(sys_root, "bus", "usb", "devices", name)
    for k, v in {
        "idVendor": vid,
        "idProduct": pid,
        "busnum": str(bus),
        "devnum": str(num),
        "bDeviceClass": "00",
    }.items():
        _w(os.path.join(d, k), v + "\n")
    _w(os.path.join(dev_root, "bus", "usb", f"{bus:03d}", f"{num:03d}"))


def test_a_released_device_loses_its_entry_unless_a_running_machine_holds_it(tmp_path, monkeypatch):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    _usb(sys_root, dev_root, "1-2", "10c4", "ea60", 1, 4)
    _usb(sys_root, dev_root, "1-3", "1050", "0407", 1, 5)
    shrunk = []
    monkeypatch.setattr(vm_passthrough, "SYS", sys_root)
    monkeypatch.setattr(vm_passthrough, "shrink_usb_rule", lambda keep, user, setfacl, run=None: shrunk.append(keep))
    run = Run()
    out = vm_passthrough.release_here(
        ["10c4:ea60@1-2"], ["10c4:ea60", "1050:0407@1-3#YK-1", "bad;item"], "kiboto-vm", sys_root, dev_root, run
    )
    key = os.path.join(dev_root, "bus", "usb", "001", "005")
    assert out == {"usb": [key]}  # the stick stays: another machine holds it
    assert [c for c in run.calls if "-m" in c] == [] and run.calls[0][1:3] == ["-x", "u:kiboto-vm"]
    assert shrunk == [[("10c4", "ea60", "port", "1-2")]]


def test_the_rule_shrinks_to_what_running_machines_hold_and_never_grows(tmp_path):
    rules = tmp_path / "71-kiboto-vm-usb.rules"
    run = Run()
    acl = "/usr/bin/setfacl"
    assert vm_passthrough.keep_usb_rule(
        [("10c4", "ea60"), ("1a86", "7523", "port", "3-1.4")], "kiboto-vm", acl, str(rules), run
    )
    keep = [("10c4", "ea60"), ("dead", "beef")]
    assert vm_passthrough.shrink_usb_rule(keep, "kiboto-vm", acl, str(rules), run) is True
    text = rules.read_text()
    assert 'ATTR{idVendor}=="10c4"' in text and "1a86" not in text and "dead" not in text
    assert vm_passthrough.shrink_usb_rule(keep, "kiboto-vm", acl, str(rules), run) is False  # nothing to drop
    assert vm_passthrough.shrink_usb_rule([], "kiboto-vm", acl, str(rules), run) is True
    assert "ACTION==" not in rules.read_text()
    assert vm_passthrough.shrink_usb_rule([], "kiboto-vm", acl, str(tmp_path / "none.rules"), run) is False


def _stick(port="1-2", serial="ZB-1"):
    return {"vendor_id": "10c4", "product_id": "ea60", "port": port, "serial": serial, "bus": 1, "devnum": 4}


def test_a_stopped_machine_gives_back_its_devices_and_keeps_the_others(monkeypatch):
    sent = []
    entry = {"vendor_id": "10c4", "product_id": "ea60", "match": "port", "port": "1-2"}
    other = {"vendor_id": "1050", "product_id": "0407", "match": "model"}
    vms = [
        {"id": "vm1", "state": "stopped", "usb_passthrough": [entry]},
        {"id": "vm2", "state": "running", "usb_passthrough": [other]},
    ]
    monkeypatch.setattr(vm_usb, "_HOOKS", {"load": lambda: vms, "alive": lambda vm_id: True})
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    monkeypatch.setattr(door, "via", lambda op, here, **kw: sent.append((op, kw)))
    vm_usb.release("vm1", devices=[_stick()])
    assert sent == [("vm.release_devices", {"keep": ["1050:0407"], "drop": ["10c4:ea60@1-2"]})]
    sent.clear()
    vms[0]["state"] = "running"
    vms[0]["usb_passthrough"] = [entry, {**other, "vendor_id": "1a86", "product_id": "7523"}]
    keys = [e["key"] for e in vm_usb.normalize(vms[0]["usb_passthrough"], [_stick()])]
    vm_usb.release("vm1", [keys[0]], devices=[_stick()])  # one device taken from the running machine
    assert sent[0][1]["drop"] == ["10c4:ea60@1-2"] and sorted(sent[0][1]["keep"]) == ["1050:0407", "1a86:7523"]

    def fail(op, here, **kw):
        raise OSError("door down")

    monkeypatch.setattr(door, "via", fail)
    vm_usb.release("vm1", devices=[_stick()])  # said in the log, never raised
    monkeypatch.setattr(vm_unit, "in_units", lambda: False)
    monkeypatch.setattr(door, "via", lambda *a, **kw: pytest.fail("Companion has no door"))
    vm_usb.release("vm1", devices=[_stick()])


def test_the_door_operation_gives_back_only(monkeypatch):
    got = {}
    monkeypatch.setattr(vm_passthrough, "release_here", lambda keep, drop: got.update(keep=keep, drop=drop) or {})
    op = host_door.OPERATIONS["vm.release_devices"]
    assert set(op.args) == {"keep", "drop"}
    op.run(["10c4:ea60"], ["1050:0407"])
    assert got == {"keep": ["10c4:ea60"], "drop": ["1050:0407"]}


# ---- the cores, in the API ----


def test_the_api_keeps_chosen_cores_and_refuses_cores_the_computer_lacks(monkeypatch):
    from backend.api import vms

    monkeypatch.setattr(vms.os, "cpu_count", lambda: 4)
    assert vms._cpu_affinity([3, 1, 1]) == [1, 3]
    assert vms._cpu_affinity([]) is None and vms._cpu_affinity(None) is None
    with pytest.raises(HTTPException) as e:
        vms._cpu_affinity([4])
    assert "0 to 3" in e.value.detail
    target = {"id": "vm1", "cpu_affinity": [1]}
    vms._apply_newer_fields("vm1", target, vms.VmUpdateRequest(cpu_affinity=[]), False)
    assert target["cpu_affinity"] is None
    vms._apply_newer_fields("vm1", target, vms.VmUpdateRequest(cpu_affinity=[2]), False)
    assert target["cpu_affinity"] == [2]
    record = vms._new_vm_record(vms.VmCreateRequest(name="pinned", cpu_affinity=[0, 2]))
    assert record["cpu_affinity"] == [0, 2]
    assert "cpu_affinity" not in vms._new_vm_record(vms.VmCreateRequest(name="free"))
