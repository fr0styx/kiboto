"""VMs rebuild: clone (full and linked), export (OVA, qcow2) and import (OVA, disks), eject, and the
shared-folder and USB pickers. qemu-img is faked: it copies files."""

import os
import shutil
import tarfile
import time

import pytest

from backend.services import vm_clone, vm_qemu, vm_store, vm_tools
from tests.vmr_helpers import rec


def _text(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


@pytest.fixture
def tools(monkeypatch):
    calls = []

    def convert(src, dst, fmt="qcow2", **kw):
        calls.append((os.path.basename(src), os.path.basename(dst), fmt, kw.get("options")))
        if kw.get("on_progress"):
            kw["on_progress"](100.0)
        shutil.copyfile(src, dst)

    def run(argv, timeout=60, **kw):
        calls.append(tuple(argv[1:3]) + (os.path.basename(argv[-1]),))
        if argv[1] == "create":
            with open(argv[-1], "w") as f:
                f.write("overlay of " + argv[argv.index("-b") + 1])
        return ""

    monkeypatch.setattr(vm_tools, "convert", convert)
    monkeypatch.setattr(vm_tools, "run", run)
    monkeypatch.setattr(
        vm_tools, "image_info", lambda path, runner=None: {"format": "qcow2", "virtual-size": 10 * 1024**3}
    )
    return calls


def _wait(job_id):
    from backend.services.jobs import job_manager

    for _ in range(300):
        jobs = job_manager.list(everyone=True)
        hit = next((j for j in jobs["history"] if j["id"] == job_id), None)
        if hit:
            return hit
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def _source(vm_id="vm-src", extra=False):
    vm_dir = os.path.dirname(vm_store.vm_file(vm_id, "x"))
    os.makedirs(vm_dir, exist_ok=True)
    disk = os.path.join(vm_dir, "disk.qcow2")
    with open(disk, "w") as f:
        f.write("SYSTEM")
    with open(os.path.join(vm_dir, "OVMF_VARS.qcow2"), "w") as f:
        f.write("VARS")
    disks = []
    if extra:
        data = os.path.join(vm_dir, "data.qcow2")
        with open(data, "w") as f:
            f.write("DATA")
        disks = [{"name": "data", "path": data, "format": "qcow2", "bus": "virtio"}]
    vm = rec(vm_id, "src", disk_path=disk, secondary_disks=disks, firmware="uefi", machine="q35", vnc_port=5901)
    vm_qemu._save_vms([vm])
    return vm


def _saved(new):
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


def test_full_clone_copies_every_disk_as_a_job(tools):
    src = _source(extra=True)
    res = vm_clone.clone(src, vm_qemu.load_vms(), "copy1", False, False, "admin", _saved)
    assert _wait(res["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    assert new["name"] == "copy1" and new["mac"] != src["mac"] and "vnc_port" not in new and "cloning" not in new
    assert _text(new["disk_path"]) == "SYSTEM" and _text(new["secondary_disks"][0]["path"]) == "DATA"
    assert os.path.exists(os.path.join(os.path.dirname(new["disk_path"]), "OVMF_VARS.qcow2"))


def test_clone_refuses_a_running_machine_and_a_taken_name(tools):
    src = _source()
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(src, [src], "copy2", False, True, None, _saved)
    assert e.value.text_key == "srv.vmx_must_be_off"
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(src, [src], "SRC", False, False, None, _saved)
    assert e.value.text_key == "srv.vmx_name_taken"


def test_linked_clone_shares_a_read_only_base(tools):
    src = _source()
    res = vm_clone.clone(src, vm_qemu.load_vms(), "linked1", True, False, None, _saved)
    assert res["job_id"] is None
    vms = {v["id"]: v for v in vm_qemu.load_vms()}
    base = vms[src["id"]]["disk_base"]
    assert vms[res["vm_id"]]["disk_base"] == base and os.path.exists(base) and "_bases" in base
    assert _text(src["disk_path"]) == f"overlay of {base}"  # the original writes to its own disk now
    assert _text(vms[res["vm_id"]]["disk_path"]) == f"overlay of {base}"
    assert vm_clone.prune_bases(list(vms.values())) == []
    assert vm_clone.prune_bases([]) == [os.path.basename(base)] and not os.path.exists(base)


def test_linked_clone_refuses_a_disk_with_snapshots(tools, monkeypatch):
    src = _source()
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None: {"snapshots": [{"name": "s1"}]})
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(src, [src], "linked2", True, False, None, _saved)
    assert e.value.text_key == "srv.vmx_linked_snapshots" and os.path.exists(src["disk_path"])


def test_a_failed_clone_leaves_nothing(tools, monkeypatch):
    src = _source()

    def broken(*a, **k):
        raise vm_tools.ToolError("No space left on device")

    monkeypatch.setattr(vm_tools, "convert", broken)
    res = vm_clone.clone(src, vm_qemu.load_vms(), "copy3", False, False, None, _saved)
    assert _wait(res["job_id"])["status"] == "error"
    assert not any(v["id"] == res["vm_id"] for v in vm_qemu.load_vms())


def test_export_ova_and_import_it_back(tools, monkeypatch, tmp_path):
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_target_iso_dir", lambda: str(tmp_path / "isos"))
    os.makedirs(tmp_path / "isos", exist_ok=True)
    src = _source(extra=True)
    res = vm_clone.export(src, "ova", False, None)
    assert _wait(res["job_id"])["status"] == "done"
    with tarfile.open(res["path"]) as tar:
        names = tar.getnames()
        ovf = tar.extractfile(names[0]).read().decode()
    assert names[0].endswith(".ovf") and names[-1].endswith(".mf") and sum(n.endswith(".vmdk") for n in names) == 2
    assert any(c[3] == "subformat=streamOptimized" for c in tools)
    info = vm_clone.parse_ovf(ovf)
    assert info["vcpus"] == 1 and info["ram_gb"] == 1.0 and info["firmware"] == "uefi" and len(info["disks"]) == 2

    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(tmp_path / "isos")])
    got = vm_clone.import_vm(
        res["path"], "back", vm_qemu.load_vms(), None, _saved, {"bridge": "nat", "state": "stopped"}
    )
    assert _wait(got["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == got["vm_id"])
    assert new["name"] == "back" and new["firmware"] == "uefi" and new["machine"] == "q35"
    assert _text(new["disk_path"]) == "SYSTEM" and len(new["secondary_disks"]) == 1
    assert not os.path.exists(os.path.join(os.path.dirname(new["disk_path"]), "import-unpack"))


def test_import_a_plain_disk_and_refuse_files_elsewhere(tools, monkeypatch, tmp_path):
    isos = tmp_path / "isos"
    isos.mkdir()
    (isos / "old-box.vmdk").write_text("VMDK")
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(isos)])
    monkeypatch.setattr(
        vm_tools, "image_info", lambda path, runner=None: {"format": "vmdk", "virtual-size": 2 * 1024**3}
    )
    got = vm_clone.import_vm(str(isos / "old-box.vmdk"), None, [], None, _saved, {"bridge": "nat"})
    assert _wait(got["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == got["vm_id"])
    assert (
        new["name"] == "old-box" and new["disk_size_gb"] == 2 and ("old-box.vmdk", "disk.qcow2", "qcow2", None) in tools
    )
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.import_vm("/etc/passwd", None, [], None, _saved, {})
    assert e.value.text_key == "srv.vmx_import_where"


def test_ovf_with_entities_is_refused():
    with pytest.raises(vm_clone.CopyRefused):
        vm_clone.parse_ovf('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><Envelope/>')


def test_clone_route_and_still_copying_start(client, auth_headers, tools):
    _source("vm-route")
    res = client.post("/api/vms/vm-route/clone", json={"name": "route-copy"}, headers=auth_headers).json()
    assert res["status"] == "started" and res["vm_id"] and res["job_id"]
    _wait(res["job_id"])
    assert not vm_clone.still_copying({"cloning": "job:gone"})


def test_eject_takes_the_disc_out(client, auth_headers):
    vm_qemu._save_vms([rec("vm-ej", "ej", iso_path="/isos/x.iso", boot_order="iso")])
    res = client.post("/api/vms/vm-ej/eject", headers=auth_headers).json()
    stored = next(v for v in vm_qemu.load_vms() if v["id"] == "vm-ej")
    assert res["boot_order"] == "disk" and stored["iso_path"] is None and stored["boot_order"] == "disk"


def test_share_folder_picker_gives_the_windows_path(client, auth_headers, monkeypatch, tmp_path):
    from backend.hardware.pal.base import NetworkShare

    share_dir = tmp_path / "media"
    share_dir.mkdir()

    class Pal:
        def list_shares(self):
            return [NetworkShare(name="media", mountpoint=str(share_dir)), NetworkShare(name="nowhere", mountpoint="")]

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda *a, **k: Pal())
    monkeypatch.setattr(vm_store, "_vm_share_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr("backend.services.nas_name.config", lambda: {"enabled": True, "name": "kiboto"})
    out = client.get("/api/vms/share-folders", headers=auth_headers).json()
    assert out["host"] == "kiboto" and [f["name"] for f in out["folders"]] == ["media"]
    assert out["folders"][0]["windows_hint"] == "\\\\kiboto\\media" and "9p" in out["folders"][0]["linux_hint"]


def test_usb_picker_route(client, auth_headers, monkeypatch):
    from backend.services import vm_host

    monkeypatch.setattr(
        vm_host,
        "scan_host_usb_devices",
        lambda: [{"vendor_id": "1cf1", "product_id": "0030", "description": "ConBee II"}],
    )
    out = client.get("/api/vms/usb-picker", headers=auth_headers).json()
    assert out[0]["radio"] == "zigbee" and out[0]["ids"] == "1cf1:0030"


def test_import_route_takes_the_page_s_choices(client, auth_headers, tools, monkeypatch, tmp_path):
    isos = tmp_path / "isos"
    isos.mkdir()
    (isos / "box.qcow2").write_text("Q")
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(isos)])
    res = client.post(
        "/api/vms/import",
        json={
            "path": str(isos / "box.qcow2"),
            "name": "boxed",
            "vcpus": 3,
            "ram_gb": 6,
            "bridge": "nat",
            "autostart": True,
        },
        headers=auth_headers,
    ).json()
    _wait(res["job_id"])
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    assert (new["name"], new["vcpus"], new["ram_gb"], new["bridge"], new["autostart"]) == ("boxed", 3, 6, "nat", True)
