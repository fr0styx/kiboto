"""Re-audit 4 Dec, virtual machines: a restored linked clone never reads its old base (AV-2), an
import or an attached image never reads a host file (AV-4), PCI passthrough is an administrator's
choice and never takes a drive in use (AV-9), backup plans reach only known NASes (AV-10), a pending
memory restore gives way to a hardware change (AV-13), the start order's machine turns survive a bad
walk and a restarted thread (AV-15), scheduled snapshots leave sleeping drives and a person's change
alone (AV-16), one USB device is never claimed twice (AV-21), and a card kept for machines is
undone when its start-up image can't be made (AV-22)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import tarfile
import types

import pytest
from fastapi import HTTPException

from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import vm_backup, vm_clone, vm_devices, vm_qemu, vm_snapshots, vm_store, vm_tools, vm_usb
from backend.services import vm_passthrough as vp
from tests.test_vm3_backup_plans import machines  # noqa: F401  (the plans fixture)
from tests.vmr_helpers import rec


def qcow2(path, backing: str = "", data_file: bool = False) -> str:
    """A qcow2 header (version 3) naming a backing file or an external data file."""
    head = bytearray(512)
    head[0:4] = b"QFI\xfb"
    head[4:8] = (3).to_bytes(4, "big")
    if backing:
        name = backing.encode()
        head[8:16] = (112).to_bytes(8, "big")
        head[16:20] = len(name).to_bytes(4, "big")
        head[112 : 112 + len(name)] = name
    if data_file:
        head[72:80] = (4).to_bytes(8, "big")
    path.write_bytes(bytes(head))
    return str(path)


def sparse_vmdk(path, descriptor: str) -> str:
    """A sparse VMDK (KDMV) with its descriptor in the second sector."""
    head = bytearray(1024)
    head[0:4] = b"KDMV"
    head[28:36] = (1).to_bytes(8, "little")
    head[36:44] = (1).to_bytes(8, "little")
    text = descriptor.encode()
    head[512 : 512 + len(text)] = text
    path.write_bytes(bytes(head))
    return str(path)


def flat_vmdk(path, extent: str) -> str:
    path.write_text(
        f'# Disk DescriptorFile\nversion=1\ncreateType="monolithicFlat"\nRW 2048 FLAT "{extent}" 0\n', encoding="utf-8"
    )
    return str(path)


# ---- AV-4: what an image names outside itself ----


def test_the_header_says_which_other_files_an_image_reads(tmp_path):
    assert vm_tools.header_refs(qcow2(tmp_path / "a.qcow2")) == []
    assert vm_tools.header_refs(qcow2(tmp_path / "b.qcow2", "/etc/shadow")) == [("backing", "/etc/shadow")]
    assert vm_tools.header_refs(qcow2(tmp_path / "c.qcow2", data_file=True)) == [("data-file", "")]
    assert vm_tools.header_refs(flat_vmdk(tmp_path / "d.vmdk", "/dev/sda")) == [("extent", "/dev/sda")]
    desc = 'createType="monolithicSparse"\nparentCID=1\nparentFileNameHint="/root/x.vmdk"\nRW 8 SPARSE "e.vmdk"\n'
    assert vm_tools.header_refs(sparse_vmdk(tmp_path / "e.vmdk", desc)) == [
        ("extent", "e.vmdk"),
        ("parent", "/root/x.vmdk"),
    ]
    (tmp_path / "f.raw").write_bytes(b"\xeb\x63\x90" + b"\0" * 509)
    assert vm_tools.header_refs(str(tmp_path / "f.raw")) == []


def test_only_extents_beside_the_image_pass(tmp_path):
    (tmp_path / "disk-flat.vmdk").write_bytes(b"\0" * 16)
    vm_tools.check_header(flat_vmdk(tmp_path / "ok.vmdk", "disk-flat.vmdk"))
    for bad in ("/etc/shadow", "../x", "sub/x", "nbd://h/x", "json:{}"):
        with pytest.raises(vm_tools.NotStandalone):
            vm_tools.check_header(flat_vmdk(tmp_path / "bad.vmdk", bad))
    os.symlink("/etc/hosts", tmp_path / "link-flat.vmdk")
    with pytest.raises(vm_tools.NotStandalone):  # a link out of the folder
        vm_tools.check_header(flat_vmdk(tmp_path / "link.vmdk", "link-flat.vmdk"))
    with pytest.raises(vm_tools.NotStandalone):
        vm_tools.check_header(qcow2(tmp_path / "b.qcow2", "base.qcow2"))  # any backing, even beside it


def test_qemu_img_s_own_answer_is_checked_too(tmp_path):
    img = tmp_path / "x.vmdk"
    img.write_bytes(b"\0" * 512)  # nothing in the header: qemu-img's description decides

    def answer(info):
        return lambda argv, timeout=60: __import__("json").dumps(info)

    assert vm_tools.standalone_info(str(img), runner=answer({"format": "vmdk"}))["format"] == "vmdk"
    for info in (
        {"format": "qcow2", "backing-filename": "/etc/shadow"},
        {"format": "qcow2", "format-specific": {"data": {"data-file": "/dev/sda"}}},
        {"format": "vmdk", "format-specific": {"data": {"extents": [{"filename": "/dev/sdb"}]}}},
        {"format": "raw", "filename": 'json:{"driver":"file"}'},
    ):
        with pytest.raises(vm_tools.NotStandalone):
            vm_tools.standalone_info(str(img), runner=answer(info))
    own = {"format": "vmdk", "format-specific": {"data": {"extents": [{"filename": str(img)}]}}}
    assert vm_tools.standalone_info(str(img), runner=answer(own))


@pytest.fixture
def isos(monkeypatch, tmp_path):
    folder = tmp_path / "isos"
    folder.mkdir()
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(folder)])
    converted = []
    monkeypatch.setattr(vm_tools, "convert", lambda src, dst, fmt="qcow2", **kw: converted.append((src, kw)))
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None: {"format": "vmdk", "virtual-size": 1})
    return types.SimpleNamespace(folder=folder, converted=converted)


def _saved(new):
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


def _job(job_id):
    import time

    from backend.services.jobs import job_manager

    for _ in range(500):
        hit = next((j for j in job_manager.list(everyone=True)["history"] if j["id"] == job_id), None)
        if hit:
            return hit
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def test_an_image_with_a_backing_file_is_not_imported(isos):
    qcow2(isos.folder / "evil.qcow2", "/var/lib/kiboto/data.key")
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.import_vm(str(isos.folder / "evil.qcow2"), None, [], None, _saved, {})
    assert e.value.text_key == "srv.vmx_import_outside" and not isos.converted


def test_an_ova_disk_naming_a_host_file_is_never_converted(isos, tmp_path):
    flat_vmdk(tmp_path / "d1.vmdk", "/etc/shadow")
    ovf = (
        '<?xml version="1.0"?><Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" '
        'xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1"><References><File ovf:href="d1.vmdk" ovf:id="f1"/>'
        '</References><DiskSection><Disk ovf:diskId="d" ovf:fileRef="f1"/></DiskSection></Envelope>'
    )
    (tmp_path / "x.ovf").write_text(ovf)
    with tarfile.open(isos.folder / "box.ova", "w") as tar:
        tar.add(tmp_path / "x.ovf", arcname="x.ovf")
        tar.add(tmp_path / "d1.vmdk", arcname="d1.vmdk")
    got = vm_clone.import_vm(str(isos.folder / "box.ova"), "box", [], None, _saved, {"bridge": "nat"})
    job = _job(got["job_id"])
    assert job["status"] == "error" and "outside the import" in job["error"] and not isos.converted
    assert not any(v["id"] == got["vm_id"] for v in vm_qemu.load_vms())  # nothing left behind


def test_an_ovf_disk_that_is_a_link_out_is_refused_and_a_good_one_gets_its_format(isos, tmp_path):
    ovf = (
        '<?xml version="1.0"?><Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" '
        'xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1"><References><File ovf:href="d.vmdk" ovf:id="f1"/>'
        '</References><DiskSection><Disk ovf:diskId="d" ovf:fileRef="f1"/></DiskSection></Envelope>'
    )
    (isos.folder / "m.ovf").write_text(ovf)
    os.symlink("/etc/hosts", isos.folder / "d.vmdk")
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.plan_import(str(isos.folder / "m.ovf"))
    assert e.value.text_key == "srv.vmx_import_outside"
    os.remove(isos.folder / "d.vmdk")
    (isos.folder / "d.vmdk").write_bytes(b"\0" * 512)
    got = vm_clone.import_vm(str(isos.folder / "m.ovf"), "mbox", [], None, _saved, {"bridge": "nat"})
    assert _job(got["job_id"])["status"] == "done"
    assert isos.converted[0][1]["src_fmt"] == "vmdk"  # never guessed again by the conversion


def test_an_attached_image_that_reads_another_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    bad = qcow2(tmp_path / "extra.qcow2", "/etc/shadow")
    good = qcow2(tmp_path / "good.qcow2")
    with pytest.raises(HTTPException) as e:
        vm_store.new_disks_problem([{"path": good}, {"path": bad, "format": "qcow2"}])
    assert e.value.status_code == 400 and "Secondary disk 2" in e.value.detail
    vm_store.new_disks_problem([{"path": bad}], known=[{"path": bad}])  # had already: not read again
    vm_store.new_disks_problem([{"path": bad, "format": "raw"}])  # raw: QEMU reads nothing else
    assert vm_store.reads_other_file(bad, "qcow2") and not vm_store.reads_other_file(good, "qcow2")
    assert not vm_store.reads_other_file(str(tmp_path / "missing.qcow2"), "qcow2")


def test_the_start_skips_an_extra_disk_that_reads_another_file(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(vm_usb, "plugged", lambda scan=None: [])
    bad = qcow2(tmp_path / "extra.qcow2", "/etc/shadow")
    good = qcow2(tmp_path / "good.qcow2")
    vm = rec("vm-x", "x", secondary_disks=[{"path": bad, "format": "qcow2"}, {"path": good, "format": "qcow2"}])
    c: list[str] = []
    vm_qemu._append_qemu_shares_disks_and_passthrough(c, "vm-x", str(tmp_path), vm)
    line = " ".join(c)
    assert good in line and bad not in line


def test_a_ready_made_disk_that_reads_another_file_is_not_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(tmp_path)])
    src = qcow2(tmp_path / "haos.qcow2", "/etc/shadow")
    ran = []
    with pytest.raises(vm_tools.NotStandalone):
        vm_store.make_primary_disk({"disk_image_path": src}, str(tmp_path / "d.qcow2"), "qemu-img", ran.append)
    assert ran == []


# ---- AV-2: a restored linked clone stands alone ----


def test_a_restore_in_place_names_no_base(tmp_path):
    cfg = {"id": "vm-l", "disk_base": "/vms/.bases/vm-o-1.qcow2", "linked_clone": True, "secondary_disks": []}
    vm_backup._point_disks_home(cfg, str(tmp_path), {"disks": [{"role": "main", "index": 0, "file": "disk.qcow2"}]})
    assert "disk_base" not in cfg and "linked_clone" not in cfg and cfg["disk_path"] == str(tmp_path / "disk.qcow2")


def test_the_base_is_named_only_when_the_disk_itself_names_it(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    base = tmp_path / "base.qcow2"
    base.write_bytes(b"")
    clone = qcow2(tmp_path / "clone.qcow2", str(base))
    restored = qcow2(tmp_path / "restored.qcow2")  # convert made it whole
    vm = {"disk_base": str(base)}
    assert vm_store.main_disk_base(vm, clone) == (os.path.realpath(base), None)
    assert vm_store.main_disk_base(vm, restored) == (None, None)
    c: list[str] = []
    vm_qemu._append_qemu_uefi_and_boot_disks(c, "vm-r", str(tmp_path), vm, restored)
    assert "backing" not in " ".join(c)  # the old base never shows through
    other = qcow2(tmp_path / "other.qcow2", "/etc/shadow")
    base_of, why = vm_store.main_disk_base(vm, other)
    assert base_of is None and "backing file" in why
    assert vm_store.main_disk_base({}, clone)[1]  # a base nobody recorded is not read either


def test_a_main_disk_naming_an_unknown_base_does_not_start(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    disk = qcow2(tmp_path / "disk.qcow2", "/etc/shadow")
    vm = rec("vm-u", "u", disk_path=disk)
    path, err = vm_qemu._prepare_qemu_primary_disk("vm-u", str(tmp_path), vm, str(tmp_path / "err.log"))
    assert path == disk and "backing file" in err and vm["last_error"] == err


# ---- AV-9: PCI passthrough ----


def test_pci_passthrough_needs_system_config_to_add_or_change(monkeypatch):
    import backend.api.vms as vms_api

    vm_qemu._save_vms([rec("vm-p", "p", pci_passthrough=[{"slot": "0000:01:00.0"}])])
    machines_only = AuthenticatedPrincipal(username="op", scopes=["vms:manage"])
    req = vms_api.VmUpdateRequest(pci_passthrough=[{"slot": "0000:02:00.0"}])
    with pytest.raises(ApiError) as e:
        vms_api.update_vm("vm-p", req, principal=machines_only)
    assert e.value.status_code == 403 and e.value.error == "vmpci_needs_admin"
    same = vms_api.VmUpdateRequest(description="x", pci_passthrough=[{"slot": "0000:01:00.0"}])
    assert vms_api.update_vm("vm-p", same, principal=machines_only)["description"] == "x"  # unchanged: fine
    admin = AuthenticatedPrincipal(username="ad", scopes=["system:config"])
    vms_api.update_vm("vm-p", req, principal=admin)
    assert next(v for v in vm_qemu.load_vms() if v["id"] == "vm-p")["pci_passthrough"][0]["slot"] == "02:00.0"
    with pytest.raises(ApiError):
        vms_api._pci_needs_admin(machines_only)


def test_create_with_a_pci_device_needs_system_config():
    import backend.api.vms as vms_api

    req = vms_api.VmCreateRequest(name="gpu-box", pci_passthrough=[{"slot": "0000:01:00.0"}])
    with pytest.raises(ApiError) as e:
        vms_api.create_vm(req, principal=AuthenticatedPrincipal(username="op", scopes=["vms:manage"]))
    assert e.value.status_code == 403


def _block(sys_root, slot, *names):
    dev = os.path.join(sys_root, "devices", "pci0000:00", slot)
    for name in names:
        path = os.path.join(dev, "nvme", "block", *name.split("/"))
        os.makedirs(path, exist_ok=True)
        os.makedirs(os.path.join(sys_root, "class", "block"), exist_ok=True)
        os.symlink(path, os.path.join(sys_root, "class", "block", os.path.basename(name)))


def test_every_drive_in_use_is_found(tmp_path, monkeypatch):
    from backend.services import spare_copy

    sys_root = str(tmp_path / "sys")
    os.makedirs(os.path.join(sys_root, "class", "block", "sdf", "holders", "md0"))  # an md member
    os.makedirs(os.path.join(sys_root, "class", "block", "sdh", "holders"))  # holds nothing
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "swaps").write_text("Filename Type Size Used Priority\n/dev/sde2 partition 1 0 -2\n/swapfile file 1 0 -3\n")
    monkeypatch.setattr(vp, "PROC", str(proc))
    monkeypatch.setattr(spare_copy, "copies", lambda: {"tank": {"state": "running", "spare_dev": "/dev/sdg"}})

    def run(cmd, timeout=30):
        out = ""
        if cmd[0] == "findmnt":
            out = "/dev/nvme1n1p1 u-docker\n/dev/sda2[/@rootfs] u-root\noverlay \ntmpfs \n/dev/sdc1 u-multi\n"
        elif cmd[0] == "lsblk":
            out = "sdb linux_raid_member r1\nsdd btrfs u-multi\nsdi ext4 u-other\nsdj zfs_member z\nsdk\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    names = vp._busy_names(sys_root, run)
    # sdb and sdj only carry an array's or a pool's signature the NAS has not assembled (R5-APPSVM-5)
    assert set(names) == {"nvme1n1p1", "sda2", "sdc1", "sde2", "sdf", "sdd", "sdg"}


def test_the_controller_of_docker_s_drive_is_refused(tmp_path, monkeypatch):
    from tests.test_a6_passthrough import _pci, _w

    sys_root = str(tmp_path / "sys")
    _w(os.path.join(sys_root, "bus", "pci", "drivers_probe"))
    _pci(sys_root, "0000:00:17.0", "0x010601", 3)  # the system disk's
    _block(sys_root, "0000:00:17.0", "sda/sda2")
    _pci(sys_root, "0000:05:00.0", "0x010802", 30)  # an NVMe drive with Docker's data on it
    _block(sys_root, "0000:05:00.0", "nvme1n1/nvme1n1p1")
    _pci(sys_root, "0000:06:00.0", "0x010802", 31)  # an NVMe drive nobody uses
    _block(sys_root, "0000:06:00.0", "nvme2n1")
    monkeypatch.setattr(vp, "pool_disk_slots", lambda sys_root=vp.SYS, run=None: set())
    monkeypatch.setattr(vp, "PROC", str(tmp_path / "noproc"))

    def run(cmd, timeout=30):
        out = "/dev/sda2 u1\n/dev/nvme1n1p1 u2\n" if cmd[0] == "findmnt" and "SOURCE,UUID" in cmd else ""
        out = out or ("/dev/sda2\n" if cmd[0] == "findmnt" else "")
        return subprocess.CompletedProcess(cmd, 0, out, "")

    assert vp.check_pci("0000:05:00.0", sys_root, run) == "busy_disk"
    assert vp.check_pci("0000:06:00.0", sys_root, run) == ""
    assert vp._PCI_WHY["busy_disk"][1] == "vm_pci_busy_disk"


# ---- AV-10: backup plans ----


class _Engine:
    def __init__(self, jobs):
        self.jobs = jobs

    def list_jobs(self):
        return self.jobs


def test_a_plan_reaches_only_a_nas_a_replication_job_reaches(machines, monkeypatch):
    from backend.services import replication_engine as re_
    from backend.services import vm_backup_plans as plans

    nas = {"type": "remote_ssh", "pool": "tank", "host": "nas2", "user": "root", "port": 22}
    monkeypatch.setattr(re_, "get_replication_engine", lambda: _Engine([]))
    with pytest.raises(plans.PlanRefused, match="Replication page"):
        plans.create({"name": "Off", "vms": ["vm-aaa"], "target": nas})
    job = {"target_type": "remote_ssh", "target_host": "nas2", "target_port": 22, "target_user": "root"}
    monkeypatch.setattr(re_, "get_replication_engine", lambda: _Engine([{**job, "target_pool": "tank"}]))
    plan = plans.create({"name": "Off", "vms": ["vm-aaa"], "target": nas})
    assert plans.job_for(plan, "vm-aaa")["target_host"] == "nas2"
    for other in ({"host": "evil"}, {"pool": "rpool"}, {"user": "admin"}, {"port": 2222}):
        with pytest.raises(plans.PlanRefused):
            plans.create({"name": "Off", "vms": ["vm-aaa"], "target": {**nas, **other}})
    monkeypatch.setattr(re_, "get_replication_engine", lambda: _Engine([]))  # the job was removed since
    with pytest.raises(plans.PlanRefused):
        plans.job_for(plan, "vm-aaa")
    assert plans.create({"name": "Here", "vms": ["vm-aaa"], "target": {"type": "local", "pool": "usb"}})


# ---- AV-13: memory of a live snapshot after a hardware change ----


def test_a_hardware_change_drops_the_pending_memory_restore(monkeypatch):
    import backend.api.vms as vms_api

    events = []
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: events.append(a))
    vm_qemu._save_vms([rec("vm-m", "m", loadvm_next_start="before", ram_gb=2)])
    admin = AuthenticatedPrincipal(username="ad", scopes=["system:config"])
    vms_api.update_vm("vm-m", vms_api.VmUpdateRequest(description="notes", ram_gb=2.0), principal=admin)
    assert next(v for v in vm_qemu.load_vms() if v["id"] == "vm-m")["loadvm_next_start"] == "before"
    vms_api.update_vm("vm-m", vms_api.VmUpdateRequest(ram_gb=4), principal=admin)
    assert next(v for v in vm_qemu.load_vms() if v["id"] == "vm-m")["loadvm_next_start"] is None
    dropped = [e for e in events if e[1] == "VM memory not restored"]
    assert dropped and dropped[0][3]["title_key"] == "ev.vm_loadvm_dropped.title"


def test_a_start_whose_memory_can_t_load_starts_once_more_without_it(monkeypatch):
    events, saved, spawned = [], [], []
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: events.append(a))
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, f, *a: saved.append(f))
    answers = iter([(None, 0, "qemu: Error -22 while loading VM state"), ("proc", 42, None)])
    monkeypatch.setattr(vm_qemu, "_spawn_with_fallback", lambda *a: spawned.append(a[2]) or next(answers))
    vm = {"id": "vm-m", "name": "m", "loadvm_next_start": "before"}

    def build(force_slirp=False):
        return ["qemu", *vm_qemu._extra_channels(vm)]

    got = vm_qemu._spawn_or_without_memory(vm, build(), build, False, "/x/qemu.log")
    assert got == ("proc", 42, None) and "-loadvm" in spawned[0] and "-loadvm" not in spawned[1]
    assert {"loadvm_next_start": None} in saved and events[0][1] == "VM memory not restored"
    other = {"id": "vm-n", "name": "n", "loadvm_next_start": "before"}
    monkeypatch.setattr(vm_qemu, "_spawn_with_fallback", lambda *a: (None, 0, "Address already in use"))
    assert vm_qemu._spawn_or_without_memory(other, ["q"], build, False, "/x")[2] == "Address already in use"
    assert other["loadvm_next_start"] == "before"  # another failure keeps it


# ---- AV-15: the start order ----


def _so_machines():
    from tests.test_adr12_start_order import Machines

    return Machines(agent_after=0)


def test_a_bad_docker_answer_or_a_failing_app_never_keeps_the_machines_off(monkeypatch):
    from backend.services import start_order as so
    from tests.test_adr12_start_order import _order, _walk

    _order({"kind": "app", "name": "web"}, {"kind": "vm", "name": "vm-1"})

    def flapping(method, path, body=None, headers=None):
        return 500, {}

    machines = _so_machines()
    assert _walk(flapping, machines=machines, boot=True)["started"] == ["vm-1"]

    class Docker:
        def __call__(self, method, path, body=None, headers=None):
            if path == "/containers/json?all=1":
                return 200, [
                    {"Id": "w", "Names": ["/web"], "State": "running", "Labels": {"com.docker.compose.project": "web"}}
                ]
            return 200, {"State": {"Running": True, "StartedAt": "2026-12-03T10:00:00Z"}}

    monkeypatch.setattr(so, "_wait_app", lambda *a: (_ for _ in ()).throw(ConnectionResetError("reset")))
    machines = _so_machines()
    assert _walk(Docker(), machines=machines, boot=True)["started"] == ["vm-1"]


def test_a_restarted_order_thread_does_not_start_machines_again(monkeypatch):
    from backend.services import start_order as so
    from tests.test_adr12_start_order import _order

    _order({"kind": "vm", "name": "vm-1"})
    monkeypatch.setattr(so, "_BOOT", {"done": False})
    walks = []
    monkeypatch.setattr(so, "walk", lambda request, machines, boot=False: walks.append(boot))

    def crash(s):
        raise RuntimeError("the thread died")

    for _ in range(2):  # the supervisor starts the thread again
        with pytest.raises(RuntimeError):
            so.keep_watching(sleep=crash)
    assert walks == [True, False]


def test_an_app_operator_moving_an_app_around_a_machine_is_not_refused(monkeypatch):
    from backend.api import start_order as route
    from backend.services import docker_stacks
    from tests.test_adr12_start_order import FakeDocker

    monkeypatch.setattr(docker_stacks, "list_all_stacks", lambda: [{"name": "web"}, {"name": "db"}])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-1", "name": "HA"}, {"id": "vm-2", "name": "B"}])
    monkeypatch.setattr("backend.services.container_mutator.docker_request", FakeDocker({}))
    both = AuthenticatedPrincipal(username="p", scopes=["containers:manage", "vms:manage"])
    E = route.OrderEntry
    first = [E(kind="app", name="web"), E(kind="vm", name="vm-1"), E(kind="vm", name="vm-2")]
    asyncio.run(route.put_start_order(route.OrderBody(entries=first), both))
    apps_only = AuthenticatedPrincipal(username="p", scopes=["containers:manage"])
    moved = [E(kind="vm", name="vm-1"), E(kind="app", name="db"), E(kind="vm", name="vm-2")]  # web out, db in
    assert len(asyncio.run(route.put_start_order(route.OrderBody(entries=moved), apps_only))["entries"]) == 3
    swapped = [E(kind="vm", name="vm-2"), E(kind="app", name="db"), E(kind="vm", name="vm-1")]
    with pytest.raises(HTTPException) as e:
        asyncio.run(route.put_start_order(route.OrderBody(entries=swapped), apps_only))
    assert e.value.status_code == 403
    waits = [E(kind="vm", name="vm-1", wait="seconds", seconds=30), E(kind="app", name="db"), E(kind="vm", name="vm-2")]
    with pytest.raises(HTTPException):
        asyncio.run(route.put_start_order(route.OrderBody(entries=waits), apps_only))


# ---- AV-16: scheduled snapshots ----


@pytest.fixture
def scheduled(tmp_path, monkeypatch):
    vm_dir = tmp_path / "vms" / "vm-s"
    vm_dir.mkdir(parents=True)
    disk = vm_dir / "disk.qcow2"
    disk.write_bytes(b"disk")
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / "vms" / vm_id / name))
    monkeypatch.setattr(vm_snapshots, "vars_of", lambda vm_id: str(tmp_path / "vms" / vm_id / "OVMF_VARS.qcow2"))
    vm_snapshots.delete_schedule("vm-s")
    vm_snapshots.save_schedule("vm-s", enabled=True, cadence="hourly", keep=3)
    vm = rec("vm-s", "s", disk_path=str(disk))
    made = []

    def snap(vm_id, name, *, disk_path, is_running, quiesce):
        made.append(name)
        os.utime(disk_path, (os.stat(disk_path).st_mtime + 5,) * 2)  # qemu-img writes its table
        return {"name": name, "mode": "live" if is_running else "offline", "quiesced": True}

    yield types.SimpleNamespace(vm=vm, disk=disk, made=made, snap=snap, vm_dir=vm_dir)
    vm_snapshots.delete_schedule("vm-s")


def _run(s, now, running=False, asleep=lambda p: False, snap=None):
    return vm_snapshots.run_due_schedules(
        now=now,
        vms_loader=lambda: [s.vm],
        running_checker=lambda vm_id: running,
        snapshot_fn=snap or s.snap,
        list_snaps_fn=lambda dp: list(s.made),
        delete_snap_fn=lambda n, dp: None,
        asleep=asleep,
    )


def test_a_stopped_machine_waits_for_its_sleeping_drives_and_an_unchanged_one_is_not_copied(scheduled):
    from backend.services import sleep_wait

    t0 = 1_900_000_000.0
    assert _run(scheduled, t0)[0]["ok"] and len(scheduled.made) == 1
    assert _run(scheduled, t0 + 3600, asleep=lambda p: True)[0]["status"] == "waiting"
    assert len(scheduled.made) == 1 and vm_snapshots.get_schedule("vm-s")["last_run"] == t0  # still owed
    out = _run(scheduled, t0 + 3700)
    assert out[0]["unchanged"] and len(scheduled.made) == 1  # nothing changed: no identical snapshot
    os.utime(scheduled.disk, (t0 + 9999, t0 + 9999))  # the machine ran in between
    assert _run(scheduled, t0 + 7400)[0]["snapshot"] and len(scheduled.made) == 2
    sleep_wait.done_waiting("vm_snap:vm-s")


def test_a_schedule_turned_off_during_a_run_stays_off(scheduled):
    def slow(vm_id, name, **kw):
        vm_snapshots.save_schedule("vm-s", enabled=False, cadence="daily", keep=5)  # the person, meanwhile
        return scheduled.snap(vm_id, name, **kw)

    _run(scheduled, 1_900_000_000.0, running=True, snap=slow)
    after = vm_snapshots.get_schedule("vm-s")
    assert after["enabled"] is False and after["cadence"] == "daily" and after["keep"] == 5
    assert after["last_status"] == "ok" and after["last_snapshot"] == scheduled.made[0]


def test_a_scheduled_live_snapshot_is_noted_as_live(scheduled):
    import json

    _run(scheduled, 1_900_000_000.0, running=True)
    meta = json.loads((scheduled.vm_dir / "snapshots.json").read_text())
    assert meta[scheduled.made[0]]["mode"] == "live" and meta[scheduled.made[0]]["state"] == "running"
    vm_snapshots.note_snapshots("vm-s", "auto-2", {"mode": "offline"}, [scheduled.made[0]])
    meta = json.loads((scheduled.vm_dir / "snapshots.json").read_text())
    assert list(meta) == ["auto-2"] and meta["auto-2"]["state"] == "stopped"  # the pruned one's note went


# ---- AV-21: one USB device, one machine ----


def _dev(port, serial="S1", vid="10c4", pid="ea60"):
    return {"vendor_id": vid, "product_id": pid, "serial": serial, "port": port, "description": "stick"}


def test_a_device_by_serial_and_the_same_one_by_socket_clash():
    plugged = [_dev("1-2")]
    by_serial = {"vendor_id": "10c4", "product_id": "ea60", "match": "serial", "serial": "S1", "label": "Zigbee"}
    by_port = {"vendor_id": "10c4", "product_id": "ea60", "match": "port", "port": "1-2"}
    a = {"id": "a", "name": "ha", "state": "running", "usb_passthrough": [by_serial]}
    b = {"id": "b", "name": "lab", "usb_passthrough": [by_port]}
    found = vm_devices.conflict(b, [a, b], lambda i: True, plugged)
    assert found and found["params"]["vm"] == "ha"
    elsewhere = {"id": "c", "name": "c", "usb_passthrough": [{**by_port, "port": "1-3"}]}
    assert vm_devices.conflict(elsewhere, [a, elsewhere], lambda i: True, plugged) is None  # another socket


def test_a_running_entry_by_model_holds_every_device_of_it():
    model = {"vendor_id": "10c4", "product_id": "ea60"}
    a = {"id": "a", "name": "ha", "state": "running", "usb_passthrough": [model]}
    b = {"id": "b", "name": "lab", "usb_passthrough": [{**model, "match": "serial", "serial": "S2"}]}
    assert vm_devices.conflict(b, [a, b], lambda i: True, [_dev("1-2"), _dev("1-3", "S2")])["params"]["vm"] == "ha"
    other = {"id": "c", "name": "c", "usb_passthrough": [{"vendor_id": "1234", "product_id": "5678"}]}
    assert vm_devices.conflict(other, [a, other], lambda i: True, []) is None


def test_hot_attach_sees_a_machine_that_takes_the_whole_model(monkeypatch):
    # its own tables: a machine another file built a command for (r585's vm1) stays in the module's
    monkeypatch.setattr(vm_usb, "_ATTACHED", {})
    monkeypatch.setattr(vm_usb, "_MODELS", {})
    monkeypatch.setattr(vm_usb, "_grant", lambda item: None)
    monkeypatch.setattr(vm_usb, "_qmp", lambda *a, **k: {"return": {}})
    vm_usb.qemu_args("vm-model", {"usb_passthrough": [{"vendor_id": "10c4", "product_id": "ea60"}]}, [])
    assert vm_usb.held_elsewhere("vm-other", "3-1", "10c4:ea60") == "vm-model"
    assert vm_usb.held_elsewhere("vm-other", "3-1", "1234:5678") == ""
    entry = {"vendor_id": "10c4", "product_id": "ea60", "match": "port", "port": "3-1"}
    vm = {"id": "vm-other", "usb_passthrough": vm_usb.normalize([entry], [])}
    with pytest.raises(Exception) as e:
        vm_usb.attach(vm, vm["usb_passthrough"][0]["key"], [_dev("3-1")])
    assert e.value.text["msg_key"] == "srv.vmusb_in_use"


# ---- AV-22: keeping a card ----


def test_a_failed_start_up_image_puts_the_files_back(tmp_path, monkeypatch):
    from backend.services import vm_pci

    for name in ("VFIO_EARLY", "VFIO_HOOK", "RESERVED"):
        monkeypatch.setattr(vm_pci, name, str(tmp_path / name.lower()))
    (tmp_path / "reserved").write_text('{"slots": ["0000:03:00.0"], "at": 1}')
    (tmp_path / "vfio_early").write_text("options vfio-pci ids=1:2\n")
    monkeypatch.setattr(vm_pci, "early_text", lambda keep, sys_root: "options vfio-pci ids=1:2,3:4\n")
    calls = []

    def broken(cmd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "no space left on /boot")

    with pytest.raises(RuntimeError, match="no space"):
        vm_pci._write_early(["0000:03:00.0", "0000:04:00.0"], str(tmp_path), broken)
    assert vm_pci.reserved_slots() == ["0000:03:00.0"]  # the page does not show the new card as kept
    assert (tmp_path / "vfio_early").read_text() == "options vfio-pci ids=1:2\n"
    assert not (tmp_path / "vfio_hook").exists()
    # every kernel's image, the running kernel's alone, then every kernel's again from the old files
    assert calls == [vm_pci.INITRAMFS, vm_pci.INITRAMFS_NOW, vm_pci.INITRAMFS] and vm_pci.INITRAMFS[-2:] == [
        "-k",
        "all",
    ]

    def timed_out(cmd, timeout=30):
        raise subprocess.TimeoutExpired(cmd, timeout)

    with pytest.raises(RuntimeError):
        vm_pci._write_early(["0000:04:00.0"], str(tmp_path), timed_out)
    assert vm_pci.reserved_slots() == ["0000:03:00.0"]
