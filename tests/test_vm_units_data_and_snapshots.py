"""VM fixes before 2.1.2 (review of r609/r605):

- a machine kept in Kiboto's data folder (no pool, or kept there before one came) starts: its unit
  hides the data folder except the machine's own folders, where the whole folder was hidden and
  QEMU never reached its disk or its log;
- QEMU's socket folder and sockets are the web user's to use (group-shared, setgid, UMask=0007);
- disks and UEFI variables made by qemu-img (0644) are made group-writable before a start, so the
  machine's own user can write them;
- "check again" and a start read KVM and the bridges fresh;
- a UEFI machine's snapshot holds its disk and its variables, or neither; its memory goes into
  the disk (first on the command line), not OVMF_VARS.qcow2.
"""

import os
import stat
import subprocess
import sys

import pytest
from fastapi import HTTPException

from backend.api import vms as vms_api
from backend.services import vm_host, vm_qemu, vm_snapshots, vm_unit
from tests.test_vm_qemu_launch import args, host, vm  # noqa: F401  (host is a fixture)

FIND = {"find": lambda name: "/usr/bin/" + name}


class Run:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, timeout=30):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 0, stdout="4242\n" if cmd[:2] == ["systemctl", "show"] else "", stderr=""
        )


def props_of(run):
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == "-p"]


@pytest.fixture
def data(tmp_path, monkeypatch):
    root = tmp_path / "kiboto"
    for d in ("vms/vm1/tpm", "vms/isos", "keys", "vms/vm2"):
        (root / d).mkdir(parents=True)
    monkeypatch.setattr(vm_unit, "DATA", str(root))
    return os.path.realpath(root)


def test_a_machine_kept_in_the_data_folder_sees_its_own_folder_and_nothing_else(data):
    vm_dir = os.path.join(data, "vms", "vm1")
    argv = [
        "/usr/bin/qemu-system-x86_64",
        "-drive",
        f"file={vm_dir}/disk.qcow2,if=virtio,format=qcow2,id=drive0",
        "-cdrom",
        f"{data}/vms/isos/debian.iso",
        "-drive",
        f"file={data}/keys/data-key,if=none",  # never bound: not a machine's folder
    ]
    run = Run()
    vm_unit.start_here("vm1", argv, f"{vm_dir}/qemu.log", run=run, user="kiboto-vm", **FIND)
    props = props_of(run)
    assert f"TemporaryFileSystem={data}:ro" in props
    binds = next(p for p in props if p.startswith("BindPaths="))[len("BindPaths=") :].split()
    assert sorted(binds) == sorted([vm_dir, os.path.join(data, "vms", "isos")])
    assert not any(p == f"InaccessiblePaths={data}" or p == "InaccessiblePaths=/var/lib/kiboto" for p in props)
    assert "UMask=0002" in props  # what it writes into a shared folder stays the household's (OS9-APPSVM-7)


def test_a_machine_on_a_pool_keeps_the_whole_data_folder_hidden(data, tmp_path):
    pool_vm = tmp_path / "pool" / "vms" / "vm1"
    pool_vm.mkdir(parents=True)
    run = Run()
    argv = ["/usr/bin/qemu-system-x86_64", "-drive", f"file={pool_vm}/disk.qcow2,id=drive0"]
    vm_unit.start_here("vm1", argv, f"{pool_vm}/qemu.log", run=run, user="kiboto-vm", **FIND)
    props = props_of(run)
    assert f"InaccessiblePaths=-{data}" in props
    assert not any(p.startswith(("BindPaths=", "TemporaryFileSystem=")) for p in props)


def test_links_out_of_the_machines_folders_are_not_bound(data):
    vm_dir = os.path.join(data, "vms", "vm1")
    os.symlink(os.path.join(data, "keys"), os.path.join(vm_dir, "keys"))
    binds = vm_unit.data_binds(
        ["/usr/bin/qemu-system-x86_64", "-drive", f"file={vm_dir}/keys/data-key"], f"{data}/vms/vm1/qemu.log"
    )
    assert binds == [vm_dir]  # the log's folder; the link's target (keys) is not


def test_as_root_nothing_of_it_applies(data):
    run = Run()
    vm_dir = os.path.join(data, "vms", "vm1")
    vm_unit.start_here("vm1", ["/usr/bin/qemu-system-x86_64"], f"{vm_dir}/qemu.log", run=run, user="root", **FIND)
    props = props_of(run)
    assert not any(p.startswith(("BindPaths=", "TemporaryFileSystem=", "InaccessiblePaths=", "UMask=")) for p in props)


def test_the_socket_folder_is_group_shared_whatever_the_umask(tmp_path, monkeypatch):
    shared = tmp_path / "kiboto-vms"
    shared.mkdir()
    if sys.platform.startswith("linux"):
        os.chmod(shared, 0o2770)  # as tmpfiles makes it; Linux hands the bit on to folders made in it
    monkeypatch.setattr(vm_unit, "VM_RUN_DIR", str(shared))
    old = os.umask(0o022)
    try:
        path = vm_unit.vm_socket_dir("vm1")
    finally:
        os.umask(old)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert path == os.path.realpath(shared / "vm1") and mode & 0o770 == 0o770
    # sockets in it keep the web user's group: the bit comes from the parent, never from a chmod
    assert bool(mode & stat.S_ISGID) == bool(os.stat(shared).st_mode & stat.S_ISGID)


def test_own_mode_never_follows_a_link(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(target)
    vm_unit._own_mode(str(link), 0o2770)
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o700


def test_qemu_img_files_in_the_machines_folder_become_group_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_unit, "_shares_group", lambda path, st: True)
    vm_dir = tmp_path / "vm1"
    vm_dir.mkdir(mode=0o755)
    disk = vm_dir / "disk.qcow2"
    disk.write_bytes(b"")
    os.chmod(disk, 0o644)
    nvram = vm_dir / "OVMF_VARS.qcow2"
    nvram.write_bytes(b"")
    os.chmod(nvram, 0o644)
    outside = tmp_path / "share.iso"
    outside.write_bytes(b"")
    os.chmod(outside, 0o644)
    os.symlink(outside, vm_dir / "link.iso")
    argv = [
        "/usr/bin/qemu-system-x86_64",
        "-drive",
        f"file={disk},if=virtio",
        "-drive",
        f"if=pflash,format=qcow2,file={nvram}",
        "-cdrom",
        str(outside),
        "-drive",
        f"file={vm_dir}/link.iso",
    ]
    # the owner is passed in: CI runs the suite as root, the NAS's gate as a plain user
    changed = vm_unit.let_machine_write(str(vm_dir), vm_unit.named_paths(argv), owner=os.stat(disk).st_uid)
    assert stat.S_IMODE(os.stat(disk).st_mode) == 0o664 and stat.S_IMODE(os.stat(nvram).st_mode) == 0o664
    assert stat.S_IMODE(os.stat(vm_dir).st_mode) == 0o775
    assert stat.S_IMODE(os.stat(outside).st_mode) == 0o644  # not the machine's: left alone
    assert str(outside) not in changed


def test_a_file_reached_neither_by_group_nor_list_is_left(tmp_path, monkeypatch):
    f = tmp_path / "disk.qcow2"
    f.write_bytes(b"")
    st = os.lstat(f)
    monkeypatch.setattr(os, "getgid", lambda: st.st_gid + 1)
    monkeypatch.delattr(os, "getxattr", raising=False)
    assert vm_unit._shares_group(str(f), st) is False
    monkeypatch.setattr(os, "getgid", lambda: st.st_gid)
    assert vm_unit._shares_group(str(f), st) is True


def test_launch_lets_the_machine_write_before_the_door_starts_it(tmp_path, monkeypatch):
    from backend import door
    from backend.services import vm_store

    seen = []
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / vm_id / name))
    monkeypatch.setattr(vm_unit, "let_machine_write", lambda folder, paths, owner: seen.append((folder, paths)) or [])
    monkeypatch.setattr(door, "call", lambda op, **kw: seen.append(op) or 77)
    monkeypatch.setattr(os, "getuid", lambda: 1000)  # the web user, whoever runs the suite
    assert vm_unit.launch("vm1", ["/usr/bin/qemu-system-x86_64", "-drive", "file=/x/d.qcow2"]) == 77
    assert seen[0] == (str(tmp_path / "vm1"), [str(tmp_path / "vm1" / "qemu.log"), "/x/d.qcow2"])
    assert seen[1] == "vm.run_unit"
    seen.clear()
    monkeypatch.setattr(os, "getuid", lambda: 0)  # root (the Companion): nothing is changed
    assert vm_unit.launch("vm1", ["/usr/bin/qemu-system-x86_64"]) == 77 and seen == ["vm.run_unit"]


def test_check_again_reads_kvm_fresh(monkeypatch):
    seen = []
    monkeypatch.setattr(vm_host, "get_kvm_status", lambda **kw: seen.append(kw) or {"state": "ok"})
    assert vms_api.get_kvm_diagnose() == {"state": "ok"}
    assert seen == [{"use_cache": False}]


def test_a_start_reads_the_bridges_fresh_and_puts_the_disk_before_the_uefi_variables(host, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(vm_host, "scan_bridges", lambda **kw: seen.append(kw) or [])
    code = host["tmp"] / "OVMF_CODE.fd"
    code.write_text("")
    tpl = host["tmp"] / "OVMF_VARS.fd"
    tpl.write_text("x")
    monkeypatch.setattr(vm_host, "_find_ovmf_firmware", lambda: (str(code), str(tpl)))
    monkeypatch.setattr(vm_host, "ovmf_for", lambda secure: (str(code), str(tpl)))  # not the host's own firmware files

    def convert(argv, **kw):
        open(argv[-1], "w").close()  # qemu-img convert made the qcow2 variables
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(vm_qemu, "_run_qemu_img", convert)
    target = vm(host["tmp"], firmware="uefi")
    assert vm_qemu._start_qemu(target, 5911)[0]
    assert {"use_cache": False} in seen
    cmd = host["started"][0]
    disk_at = next(i for i, a in enumerate(cmd) if a.startswith(f"file={target['disk_path']},"))
    vars_at = next(i for i, a in enumerate(cmd) if "OVMF_VARS.qcow2" in a)
    code_at = next(i for i, a in enumerate(cmd) if a.startswith("if=pflash,format=raw,readonly=on"))
    assert disk_at < vars_at and code_at < vars_at


class Img:
    """qemu-img snapshot on two files; fails where asked."""

    def __init__(self, fail=(), have=("s1",)):
        self.calls, self.fail, self.have = [], set(fail), have

    def __call__(self, cmd):
        self.calls.append((cmd[2], cmd[-1]))
        if cmd[2] == "-l":
            rows = "\n".join(f"1 {n} 0 B 2026-12-02 10:00:00 00:00:00.000 0" for n in self.have)
            return 0, "Snapshot list:\nID TAG VM SIZE DATE VM CLOCK ICOUNT\n" + rows, ""
        if (cmd[2], os.path.basename(cmd[-1])) in self.fail:
            return 1, "", "boom"
        return 0, "", ""


@pytest.fixture
def images(tmp_path):
    disk = tmp_path / "elsewhere" / "disk.qcow2"
    disk.parent.mkdir()
    disk.write_bytes(b"")
    nvram = tmp_path / "vm1" / "OVMF_VARS.qcow2"
    nvram.parent.mkdir()
    nvram.write_bytes(b"")
    return str(disk), str(nvram)


def test_a_snapshot_takes_the_variables_first_then_the_disk(images):
    disk, nvram = images
    img = Img()
    vm_snapshots.snapshot_images("-c", "s1", disk, nvram, img)
    assert img.calls == [("-c", nvram), ("-c", disk)]


def test_a_disk_that_fails_takes_the_variables_snapshot_back(images):
    disk, nvram = images
    img = Img(fail={("-c", "disk.qcow2")})
    with pytest.raises(RuntimeError, match="boom"):
        vm_snapshots.snapshot_images("-c", "s1", disk, nvram, img)
    assert img.calls == [("-c", nvram), ("-c", disk), ("-d", nvram)]


def test_variables_that_fail_make_no_snapshot_at_all(images):
    disk, nvram = images
    img = Img(fail={("-c", "OVMF_VARS.qcow2")})
    with pytest.raises(RuntimeError, match="UEFI variables"):
        vm_snapshots.snapshot_images("-c", "s1", disk, nvram, img)
    assert img.calls == [("-c", nvram)]


def test_going_back_restores_the_variables_only_when_they_have_that_snapshot(images):
    disk, nvram = images
    img = Img(have=())
    vm_snapshots.snapshot_images("-a", "s1", disk, nvram, img)
    assert img.calls == [("-a", disk), ("-l", nvram)]
    img = Img(have=("s1",))
    vm_snapshots.snapshot_images("-a", "s1", disk, nvram, img)
    assert img.calls == [("-a", disk), ("-l", nvram), ("-a", nvram)]
    img = Img(fail={("-a", "OVMF_VARS.qcow2")})
    with pytest.raises(RuntimeError, match="disk went back"):
        vm_snapshots.snapshot_images("-a", "s1", disk, nvram, img)


def test_deleting_leaves_no_error_for_the_variables(images):
    disk, nvram = images
    img = Img(fail={("-d", "OVMF_VARS.qcow2")})
    vm_snapshots.snapshot_images("-d", "s1", disk, nvram, img)
    assert img.calls == [("-d", disk), ("-l", nvram), ("-d", nvram)]


def test_scheduled_snapshots_find_the_variables_in_the_machines_folder(images, monkeypatch, tmp_path):
    disk, nvram = images
    from backend.services import pool_places

    monkeypatch.setattr(pool_places, "vms_root", lambda data_dir: str(tmp_path))
    img = Img()
    monkeypatch.setattr("backend.machine_key.run", img)
    vm_snapshots.live_create_snapshot("vm1", "auto-1", disk_path=disk, is_running=False)
    assert img.calls == [("-c", nvram), ("-c", disk)]  # not beside the disk, which is elsewhere


def test_the_api_says_when_no_snapshot_was_made(images, monkeypatch):
    import asyncio

    disk, nvram = images
    calls = []

    def run(cmd, **kw):
        calls.append((cmd[2], cmd[-1]))
        bad = cmd[2] == "-c" and cmd[-1] == disk
        return subprocess.CompletedProcess(cmd, 1 if bad else 0, "", "disk is locked" if bad else "")

    monkeypatch.setattr(vms_api.subprocess, "run", run)
    with pytest.raises(HTTPException) as e:
        asyncio.run(vms_api._qemu_img_snapshot("-c", "s1", disk, "made", ovmf_vars_path=nvram))
    assert e.value.status_code == 502 and "disk is locked" in e.value.detail
    assert calls == [("-c", nvram), ("-c", disk), ("-d", nvram)]
