"""VM trial (vmfixe 5, server side): a deleted backup's emptied folder goes too, the ISO library lists
the disk images (exports, cloud images) so they can be deleted, and a machine set to the installer
with no disc in it says it starts from its disk."""

import os

from backend.services import app_backup, vm_backup, vm_host, vm_view


def _record(monkeypatch, tmp_path, fmt):
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(tmp_path / "registry.json"))
    folder = tmp_path / ".backups" / "Office_PC_2"
    folder.mkdir(parents=True)
    if fmt == "folder":
        path = folder / "vm-a_1"
        (path / "vm_data").mkdir(parents=True)
        (path / "vm_data" / "disk.qcow2").write_text("D")
    else:
        path = folder / "vm-a_1.tar.gz"
        path.write_text("A")
    rec = {"id": "b1", "type": "vm", "vm_id": "vm-a", "filepath": str(path)}
    if fmt == "folder":
        rec["format"] = "folder"
    app_backup.save_app_backup_record(rec)
    return folder


def test_deleting_the_last_archive_removes_the_machines_folder(monkeypatch, tmp_path):
    folder = _record(monkeypatch, tmp_path, "archive")
    assert vm_backup.delete("b1") is True
    assert not folder.exists() and (tmp_path / ".backups").is_dir()  # the backups' folder itself stays
    assert app_backup.get_app_backups_registry() == []


def test_deleting_a_folder_backup_removes_the_machines_folder(monkeypatch, tmp_path):
    folder = _record(monkeypatch, tmp_path, "folder")
    assert vm_backup.delete("b1") is True
    assert not folder.exists()


def test_a_folder_with_other_backups_stays(monkeypatch, tmp_path):
    folder = _record(monkeypatch, tmp_path, "archive")
    (folder / "vm-a_2.tar.gz").write_text("B")
    assert vm_backup.delete("b1") is True
    assert folder.is_dir() and os.listdir(folder) == ["vm-a_2.tar.gz"]


def test_only_a_folder_directly_in_a_backups_folder_is_removed(tmp_path):
    lone = tmp_path / "elsewhere" / "Office_PC_2"
    lone.mkdir(parents=True)
    vm_backup.drop_empty_folder(str(lone / "x.tar.gz"))
    vm_backup.drop_empty_folder("")
    assert lone.is_dir()
    assert vm_backup.delete("no-such-backup") is False


def test_the_iso_library_lists_disk_images_marked(client, auth_headers, monkeypatch, tmp_path):
    from backend.api import vms
    from backend.services import rag_standby

    isos = tmp_path / "isos"
    (isos / "exports").mkdir(parents=True)
    (isos / "debian.iso").write_text("I")
    (isos / "exports" / "Office PC 2-disk0.qcow2").write_text("Q")
    (isos / "exports" / "Office PC 2.ova").write_text("O")
    (isos / "jammy-server-cloudimg-amd64.qcow2").write_text("C")
    monkeypatch.setattr(vm_host, "iso_dirs", lambda: [str(isos)])
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda dev: False)  # its drive is awake
    # the route itself: the test client's schema check reads GET /api/vms/isos as GET /api/vms/{vm_id}
    plain = vms.get_discovered_isos()
    assert [i["name"] for i in plain] == ["debian.iso"]  # the installer lists keep only discs
    every = vms.get_discovered_isos(with_disks=True)
    assert [(i["name"], i.get("disk_image", False)) for i in every] == [
        ("debian.iso", False),
        ("jammy-server-cloudimg-amd64.qcow2", True),
        ("Office PC 2-disk0.qcow2", True),
        ("Office PC 2.ova", True),
    ]
    gone = client.delete(
        "/api/vms/isos", params={"path": str(isos / "exports" / "Office PC 2.ova")}, headers=auth_headers
    )
    assert gone.status_code == 200 and not (isos / "exports" / "Office PC 2.ova").exists()


def test_set_to_the_installer_without_a_disc_it_starts_from_its_disk():
    assert vm_view.boot_view({"boot_order": "iso"})["order"] == "disk"
    assert vm_view.boot_view({"boot_order": "iso", "iso_path": "/isos/x.iso"})["order"] == "iso"
    assert vm_view.boot_view({"iso_path": "/isos/x.iso"})["order"] == "iso"
    assert vm_view.boot_view({})["order"] == "disk"
