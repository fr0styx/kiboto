"""VMs decision 5, third preset: Home Assistant OS as a ready-made disk from the catalog."""

import hashlib
import io
import lzma
import os
import subprocess
from pathlib import Path

import pytest

from backend.api import vms
from backend.services import vm_host, vm_qemu, vm_store


def test_unpack_streams_and_removes_the_archive(tmp_path):
    xz = tmp_path / "haos.qcow2.xz"
    xz.write_bytes(lzma.compress(b"QFI\xfb" + b"x" * 100))
    out = vm_store.unpack_xz(str(xz))
    assert out == str(tmp_path / "haos.qcow2") and (tmp_path / "haos.qcow2").read_bytes().startswith(b"QFI")
    assert not xz.exists() and not os.path.exists(out + ".unpacking")


def test_a_broken_archive_leaves_nothing_half_done(tmp_path):
    xz = tmp_path / "bad.qcow2.xz"
    xz.write_bytes(b"not xz at all")
    with pytest.raises(lzma.LZMAError):
        vm_store.unpack_xz(str(xz))
    assert xz.exists() and not (tmp_path / "bad.qcow2").exists() and not (tmp_path / "bad.qcow2.unpacking").exists()
    other = tmp_path / "plain.bin"
    other.write_bytes(lzma.compress(b"y"))
    assert vm_store.unpack_xz(str(other)).endswith("plain.bin.unpacked")


def test_the_first_disk_is_a_grown_copy_of_the_ready_made_disk(tmp_path, monkeypatch):
    image = tmp_path / "haos_ova-18.4.qcow2"
    image.write_bytes(b"QFI")
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        described = '{"format": "qcow2"}' if cmd[1] == "info" and cmd[-1] == str(image) else ""
        if cmd[1] in ("convert", "create"):
            Path(cmd[-1] if cmd[1] == "convert" else cmd[-2]).write_bytes(b"QFI")
        return subprocess.CompletedProcess(cmd, 0, stdout=described, stderr="")

    disk, part = str(tmp_path / "disk.qcow2"), str(tmp_path / "disk.qcow2.part")  # its name only once complete
    vm_store.make_primary_disk({"disk_image_path": str(image), "disk_size_gb": 40}, disk, "qemu-img", run)
    assert calls == [
        ["qemu-img", "info", "-U", "--output=json", str(image)],  # nothing it names is read (AV-4)
        ["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2", str(image), part],
        ["qemu-img", "info", "--output=json", part],  # never shrink (re-audit R8)
        ["qemu-img", "resize", "-f", "qcow2", part, "40G"],
    ]
    assert os.path.exists(disk) and not os.path.exists(part)
    calls.clear()
    empty = str(tmp_path / "d.qcow2")
    vm_store.make_primary_disk({}, empty, "qemu-img", run)
    assert calls == [["qemu-img", "create", "-f", "qcow2", empty + ".part", "32G"]] and os.path.exists(empty)
    with pytest.raises(ValueError):
        vm_store.make_primary_disk({"disk_image_path": str(tmp_path / "gone.qcow2")}, "d.qcow2", "qemu-img", run)
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: None)
    with pytest.raises(ValueError):
        vm_store.make_primary_disk({"disk_image_path": str(image)}, "d.qcow2", "qemu-img", run)


class PowerCut(BaseException):
    """The machine is gone at once: nothing of Kiboto's runs after it."""


def test_a_copy_cut_short_is_made_again_never_started_from(tmp_path, monkeypatch):
    image, vm_dir = tmp_path / "haos.qcow2", tmp_path / "vm-h"
    image.write_bytes(b"QFI\xfb" + bytes(996))
    vm_dir.mkdir()
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    monkeypatch.setattr(vm_qemu.shutil, "which", lambda name: name)
    ends: list = [PowerCut(), subprocess.TimeoutExpired("qemu-img", 1800), None]
    synced, modes = [], []
    fsync, fchmod = os.fsync, os.fchmod
    monkeypatch.setattr(vm_store.os, "fchmod", lambda fd, m: (modes.append(os.fstat(fd).st_ino), fchmod(fd, m))[1])
    monkeypatch.setattr(vm_store.os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_ino), fsync(fd))[1])

    def run(cmd, **kw):
        if cmd[1] == "convert":
            Path(cmd[-1]).write_bytes(image.read_bytes()[:500])
            end = ends.pop(0)
            if end is not None:
                raise end
            Path(cmd[-1]).write_bytes(image.read_bytes())
        return subprocess.CompletedProcess(cmd, 0, stdout='{"format": "qcow2"}', stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    disk = vm_dir / "disk.qcow2"
    vm = {"id": "vm-h", "disk_image_path": str(image), "disk_path": str(disk), "disk_size_gb": 1}

    def start():
        return vm_qemu._prepare_qemu_primary_disk("vm-h", str(vm_dir), dict(vm), str(vm_dir / "err.log"))[1]

    with pytest.raises(PowerCut):
        start()
    assert not disk.exists()  # nothing under its own name before it is whole
    Path(f"{disk}.part").write_bytes(b"half")  # what the cut left
    assert "Failed to initialize primary disk" in str(start())  # a copy that failed is no disk either
    assert not disk.exists() and not Path(f"{disk}.part").exists()
    assert start() is None and disk.read_bytes() == image.read_bytes()
    assert os.stat(disk).st_ino in synced and os.stat(vm_dir).st_ino in synced  # and it is there after a cut
    assert set(modes) == set(synced)  # with the modes it had: ZFS makes it again without the umask


def test_ready_made_disks_are_listed_apart_from_installers(tmp_path, monkeypatch):
    (tmp_path / "a.iso").write_bytes(b"1")
    (tmp_path / "haos_ova-18.4.qcow2").write_bytes(b"22")
    monkeypatch.setattr(vm_host, "iso_dirs", lambda: [str(tmp_path)])
    awake = lambda d: False  # noqa: E731
    assert [d["name"] for d in vm_host.scan_disk_images(awake)] == ["haos_ova-18.4.qcow2"]
    assert [d["name"] for d in vm_host.scan_isos(awake)] == ["a.iso"]


class _Resp(io.BytesIO):
    status = 200
    headers = {"Content-Length": "0"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_the_download_is_checked_then_unpacked(tmp_path, monkeypatch):
    payload = lzma.compress(b"QFI\xfb disk")
    item = {
        "name": "Home Assistant OS",
        "filename": "haos.qcow2.xz",
        "download_url": "https://github.com/x",
        "unpack": "xz",
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    monkeypatch.setattr("backend.services.safe_fetch.safe_open", lambda url, **kw: _Resp(payload))
    # setitem: removed afterwards; a task left behind broke the jobs list for a later test (random order, seed 629288)
    monkeypatch.setitem(vms._DOWNLOAD_TASKS, "t1", {"status": "downloading"})
    vms._download_iso_worker("t1", item, str(tmp_path))
    assert vms._DOWNLOAD_TASKS["t1"]["status"] == "completed"
    assert vms._DOWNLOAD_TASKS["t1"]["path"] == str(tmp_path / "haos.qcow2")
    assert (tmp_path / "haos.qcow2").read_bytes() == b"QFI\xfb disk" and not (tmp_path / "haos.qcow2.xz").exists()


def test_the_catalog_entry_and_its_present_check(client, auth_headers, tmp_path, monkeypatch):
    item = next(c for c in vm_store.OFFICIAL_ISO_CATALOG if c["id"] == "haos")
    assert item["download_url"].startswith("https://github.com/home-assistant/operating-system/releases/download/")
    assert len(item["sha256"]) == 64 and item["unpack"] == "xz"
    monkeypatch.setattr(vm_host, "_get_target_iso_dir", lambda: str(tmp_path))
    (tmp_path / "haos_ova-18.4.qcow2").write_bytes(b"QFI")
    r = client.post("/api/vms/catalog/haos/download", headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "already_present"
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda: [{"name": "haos_ova-18.4.qcow2", "path": "/x"}])
    # called directly: the test client's schema check reads /vms/disk-images as /vms/{vm_id}
    assert vms.list_disk_images()[0]["name"] == "haos_ova-18.4.qcow2"


def test_create_keeps_the_ready_made_disk(client, auth_headers, monkeypatch):
    monkeypatch.setattr(vm_store, "_validate_vm_inputs", lambda *a, **k: None)
    body = {
        "name": "home-assistant",
        "os_family": "linux",
        "vcpus": 2,
        "ram_gb": 1.0,
        "disk_size_gb": 32,
        "firmware": "uefi",
        "override_limits": True,
        "disk_image_path": "/mnt/user/isos/haos_ova-18.4.qcow2",
    }
    r = client.post("/api/vms", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["disk_image_path"] == "/mnt/user/isos/haos_ova-18.4.qcow2" and r.json()["machine"] == "q35"
    client.delete(f"/api/vms/{r.json()['id']}", headers=auth_headers)
