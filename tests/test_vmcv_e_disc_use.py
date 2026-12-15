"""Disc images page (VMDiscs board): which machines use each image, read from their saved settings
only, and no deleting a disc a machine still has in its CD drive."""

import os
from unittest.mock import patch

import pytest

from backend.services import vm_disc_use, vm_host


@pytest.fixture
def folder(tmp_path, monkeypatch):
    iso_dir = tmp_path / "vms" / "isos"
    (iso_dir / "exports").mkdir(parents=True)
    for name in ("win11.iso", "virtio-win.iso", "spare.iso", "haos.qcow2", "exports/old.ova"):
        (iso_dir / name).write_bytes(b"x")
    awake = vm_host.scan_isos  # a temp folder counts as asleep on some machines: never asked here
    monkeypatch.setattr(
        vm_host, "scan_isos", lambda asleep=None, exts=(".iso", ".img"), **_kw: awake(lambda _d: False, exts)
    )
    with patch.object(vm_host, "VM_ISO_DIR", str(iso_dir)):
        yield iso_dir


def machines(iso_dir):
    return [
        {"id": "vm-win", "name": "Windows 11", "iso_path": str(iso_dir / "win11.iso"),
         "driver_iso_path": str(iso_dir / "virtio-win.iso")},
        {"id": "vm-ha", "name": "Home Assistant", "disk_image_path": str(iso_dir / "haos.qcow2"), "iso_path": None},
        {"id": "vm-old", "name": "Old Windows", "imported_from": "old.ova"},
    ]  # fmt: skip


def test_each_use_is_named(folder):
    table = vm_disc_use.uses(machines(folder))
    assert vm_disc_use.used_by(str(folder / "win11.iso"), table) == [
        {"id": "vm-win", "name": "Windows 11", "how": "cd"}
    ]
    assert vm_disc_use.used_by(str(folder / "virtio-win.iso"), table)[0]["how"] == "drivers"
    assert vm_disc_use.used_by(str(folder / "haos.qcow2"), table)[0]["how"] == "copy"
    assert vm_disc_use.used_by(str(folder / "exports" / "old.ova"), table)[0]["name"] == "Old Windows"
    assert vm_disc_use.used_by(str(folder / "spare.iso"), table) == []


def test_the_same_machine_twice_is_listed_once_cd_first(folder):
    vm = {
        "id": "vm-x",
        "name": "X",
        "iso_path": str(folder / "win11.iso"),
        "disk_image_path": str(folder / "win11.iso"),
    }
    table = vm_disc_use.uses([vm, {**vm}])
    assert [u["how"] for u in vm_disc_use.used_by(str(folder / "win11.iso"), table)] == ["cd", "copy"]


def test_a_copy_does_not_hold_the_file(folder):
    vms = machines(folder)
    assert vm_disc_use.in_a_drive(str(folder / "haos.qcow2"), vms) == []
    assert vm_disc_use.in_a_drive(str(folder / "virtio-win.iso"), vms) == ["Windows 11"]


def test_the_list_says_who_uses_each(client, auth_headers, folder, monkeypatch):
    monkeypatch.setattr(vm_disc_use, "_machines", lambda: machines(folder))
    res = client.get("/api/vms/isos?with_disks=true", headers=auth_headers)
    assert res.status_code == 200, res.text
    by = {os.path.basename(i["path"]): i["used_by"] for i in res.json()}
    assert by["win11.iso"][0]["how"] == "cd"
    assert by["haos.qcow2"][0]["name"] == "Home Assistant"
    assert by["spare.iso"] == []
    plain = client.get("/api/vms/isos", headers=auth_headers).json()  # the installer lists stay as they were
    assert all("used_by" not in i for i in plain)


def test_a_disc_in_a_cd_drive_is_not_deleted(client, auth_headers, folder, monkeypatch):
    monkeypatch.setattr(vm_disc_use, "_machines", lambda: machines(folder))
    res = client.delete(f"/api/vms/isos?path={folder / 'win11.iso'}", headers=auth_headers)
    assert res.status_code == 409
    assert "Windows 11" in res.json()["detail"]
    assert (folder / "win11.iso").exists()
    res = client.delete(f"/api/vms/isos?path={folder / 'haos.qcow2'}", headers=auth_headers)
    assert res.status_code == 200, res.text  # the machine runs from its own copy
    assert not (folder / "haos.qcow2").exists()


def test_the_saved_list_is_read_without_a_machine_file(monkeypatch, tmp_path):
    from backend.services import vm_store

    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "none.json"))
    assert vm_disc_use._machines() == []
    (tmp_path / "vms.json").write_text('[{"id": "vm-a", "name": "A"}, "junk", {"name": "no id"}]')
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    assert [v["id"] for v in vm_disc_use._machines()] == ["vm-a"]
