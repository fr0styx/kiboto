"""OS10-APPSVM-2: on a managed host VM backups and app archives go to a pool, never the system
disk, with a free-space check before anything is written; what was written on the system disk
before is moved to the pool once."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api import backup as backup_api
from backend.api import vms as vms_api
from backend.auth import AuthenticatedPrincipal
from backend.hardware.pal import system_disk
from backend.services import app_backup, apps_place, backup_place_move, vm_backup, vm_places


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A managed host: the data folder on the system disk, one pool at tmp/pool."""
    data, pool = tmp_path / "data", tmp_path / "pool"
    data.mkdir()
    pool.mkdir()
    monkeypatch.setattr(app_backup, "DATA_DIR", str(data))
    monkeypatch.setattr(backup_place_move, "DATA_DIR", str(data))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(data / "app_backups.json"))
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [{"name": "tank", "mountpoint": str(pool)}])
    monkeypatch.setattr(system_disk, "first_pool", lambda: str(pool))
    monkeypatch.setattr(vm_places, "root", lambda: str(pool / "vms"))
    monkeypatch.setattr(apps_place, "root", lambda: (str(pool / "appdata"), True))
    return SimpleNamespace(data=data, pool=pool)


def test_backups_go_to_the_pools_folders(host):
    assert app_backup.get_vm_backup_base_dir() == str(host.pool / "vms" / ".backups")
    assert app_backup.get_app_backup_base_dir() == str(host.pool / "appdata" / ".backups")
    assert app_backup.get_vm_backup_dir("Win 11") == str(host.pool / "vms" / ".backups" / "Win_11")
    assert os.path.isdir(host.pool / "appdata" / ".backups")


def test_machines_kept_on_the_system_disk_back_up_to_the_first_pool(host, monkeypatch):
    monkeypatch.setattr(vm_places, "root", lambda: str(host.data / "vms"))
    assert app_backup.get_vm_backup_base_dir() == str(host.pool / "vms" / ".backups")


def test_before_a_pool_nothing_is_written_on_the_system_disk(host, monkeypatch):
    monkeypatch.setattr(system_disk, "first_pool", lambda: "")
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [])
    monkeypatch.setattr(apps_place, "root", lambda: (str(host.data / "appdata"), False))
    assert app_backup.get_app_backup_base_dir() == str(host.data / "app_backups")  # the guards still name it
    with pytest.raises(app_backup.NoBackupRoom, match="system disk"):
        app_backup.get_app_backup_dir("jellyfin")
    with pytest.raises(app_backup.NoBackupRoom, match="system disk"):
        app_backup.get_vm_backup_dir("win")
    assert not os.path.exists(host.data / "app_backups") and not os.path.exists(host.data / "vm_backups")


def test_too_little_free_space_says_how_much_is_missing(host, monkeypatch):
    monkeypatch.setattr(app_backup.shutil, "disk_usage", lambda _p: SimpleNamespace(free=1024**3))
    with pytest.raises(app_backup.NoBackupRoom, match="2 GB more"):
        app_backup.get_vm_backup_dir("win", 2 * 1024**3)
    assert not os.path.exists(host.pool / "vms" / ".backups" / "win")
    assert app_backup.get_vm_backup_dir("win", 100)  # what fits is let through


def test_elsewhere_the_main_storage_folder_is_used_when_there(tmp_path, monkeypatch):
    monkeypatch.setattr(system_disk, "applies", lambda: False)
    monkeypatch.setattr(app_backup, "POOL_PATH", str(tmp_path / "user"))
    monkeypatch.setattr(app_backup, "DATA_DIR", str(tmp_path / "data"))
    assert app_backup.get_app_backup_base_dir() == str(tmp_path / "data" / "app_backups")
    (tmp_path / "user" / "vms").mkdir(parents=True)
    assert app_backup.get_vm_backup_base_dir() == str(tmp_path / "user" / "vms" / ".backups")


def test_folders_bytes_counts_files_and_folders(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f").write_bytes(b"x" * 10000)
    (tmp_path / "g").write_bytes(b"y" * 10000)
    assert app_backup.folders_bytes([str(tmp_path / "a"), str(tmp_path / "g"), str(tmp_path / "gone")]) >= 20000


def test_a_vm_backup_is_refused_before_its_job_starts(host, monkeypatch, tmp_path):
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"d" * 4096)
    vm = {"id": "vm-1", "name": "Win", "disk_path": str(disk), "disks": []}
    monkeypatch.setattr(app_backup.shutil, "disk_usage", lambda _p: SimpleNamespace(free=0))
    registered = []
    monkeypatch.setattr("backend.services.jobs.job_manager.register", lambda *a, **_kw: registered.append(a))
    with pytest.raises(app_backup.NoBackupRoom):
        vm_backup.start(vm)
    assert registered == [] and "vm-1" not in vm_backup._RUNNING


def test_the_vm_backup_route_answers_507(host, monkeypatch):
    monkeypatch.setattr(vms_api.vm_qemu, "_load_vms", lambda: [{"id": "vm-1", "name": "Win"}])
    monkeypatch.setattr(vms_api.vm_qemu, "_is_qemu_process_alive", lambda _id: False)

    def refuse(*_a, **_kw):
        raise app_backup.NoBackupRoom(app_backup.NO_POOL_FOR_BACKUPS)

    monkeypatch.setattr(vm_backup, "start", refuse)
    with pytest.raises(HTTPException) as e:
        asyncio.run(vms_api.backup_virtual_machine("vm-1", None, AuthenticatedPrincipal(scopes=["*"])))
    assert e.value.status_code == 507


def test_the_app_backup_route_answers_507(monkeypatch):
    def refuse(*_a, **_kw):
        raise app_backup.NoBackupRoom(app_backup.NO_POOL_FOR_BACKUPS)

    monkeypatch.setattr(app_backup, "create_app_backup", refuse)
    with pytest.raises(HTTPException) as e:
        asyncio.run(backup_api.backup_container_app("jellyfin", None))
    assert e.value.status_code == 507


def _old_backups(host):
    vm_folder = host.data / "vm_backups" / "Win" / "Win_on-demand_1"
    (vm_folder / "vm_data").mkdir(parents=True)
    (vm_folder / "vm_data" / "disk0.qcow2").write_bytes(b"q" * 100)
    app_file = host.data / "app_backups" / "jellyfin" / "jellyfin_uninstall_1.tar.gz"
    app_file.parent.mkdir(parents=True)
    app_file.write_bytes(b"t" * 100)
    registry = [
        {"id": "vbk_1", "type": "vm", "filepath": str(vm_folder)},
        {"id": "abk_1", "filepath": str(app_file)},
        {"id": "abk_2", "filepath": "/elsewhere/kept.tar.gz"},
    ]
    (host.data / "app_backups.json").write_text(json.dumps(registry))
    return vm_folder, app_file


def test_old_backups_are_moved_to_the_pool_once(host):
    vm_folder, app_file = _old_backups(host)
    moved = backup_place_move.move_off_system_disk()
    new_vm = host.pool / "vms" / ".backups" / "Win" / "Win_on-demand_1"
    new_app = host.pool / "appdata" / ".backups" / "jellyfin" / "jellyfin_uninstall_1.tar.gz"
    assert sorted(moved) == sorted([str(new_vm), str(new_app)])
    assert (new_vm / "vm_data" / "disk0.qcow2").read_bytes() == b"q" * 100
    assert new_app.read_bytes() == b"t" * 100
    assert not vm_folder.exists() and not app_file.exists()
    assert not (host.data / "vm_backups" / "Win").exists()
    paths = {r["id"]: r["filepath"] for r in app_backup.get_app_backups_registry()}
    assert paths == {"vbk_1": str(new_vm), "abk_1": str(new_app), "abk_2": "/elsewhere/kept.tar.gz"}
    assert backup_place_move.move_off_system_disk() == []  # nothing left to move


def test_a_backup_that_does_not_fit_stays(host, monkeypatch):
    vm_folder, app_file = _old_backups(host)
    monkeypatch.setattr(app_backup.shutil, "disk_usage", lambda _p: SimpleNamespace(free=0))
    assert backup_place_move.move_off_system_disk() == []
    assert vm_folder.exists() and app_file.exists()
    paths = {r["id"]: r["filepath"] for r in app_backup.get_app_backups_registry()}
    assert paths["abk_1"] == str(app_file)


def test_a_move_cut_off_after_its_copy_is_finished(host):
    _vm_folder, app_file = _old_backups(host)
    dest = host.pool / "appdata" / ".backups" / "jellyfin" / app_file.name
    dest.parent.mkdir(parents=True)
    dest.write_bytes(app_file.read_bytes())  # copied and renamed, then the restart came
    (dest.parent / (app_file.name + backup_place_move.MOVING)).write_bytes(b"half")
    backup_place_move.move_off_system_disk()
    assert not app_file.exists() and dest.read_bytes() == b"t" * 100


def test_nothing_moves_elsewhere_or_before_a_pool(host, monkeypatch):
    _old_backups(host)
    monkeypatch.setattr(system_disk, "first_pool", lambda: "")
    assert backup_place_move.move_off_system_disk() == []
    monkeypatch.setattr(system_disk, "applies", lambda: False)
    assert backup_place_move.move_off_system_disk() == []
    t = backup_place_move.start_in_background()
    t.join(10)
    assert (host.data / "app_backups" / "jellyfin").exists()
