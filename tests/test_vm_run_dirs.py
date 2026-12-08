"""A deleted machine's and a finished test start's socket folder goes from /run/kiboto-vms once it is
empty (VM trial A, 8 Dec: empty folders stayed for deleted and test machines)."""

import json
import os

import pytest

from backend.services import vm_backup_test, vm_qemu, vm_unit


@pytest.fixture
def run_dirs(monkeypatch, tmp_path):
    shared, own = tmp_path / "run", tmp_path / "tmp"
    shared.mkdir()
    own.mkdir()
    monkeypatch.setattr(vm_unit, "VM_RUN_DIR", str(shared))
    monkeypatch.setattr(vm_unit, "_tmp_base", lambda: str(own))
    return shared, own


def test_an_empty_socket_folder_goes_and_one_with_a_socket_stays(run_dirs):
    shared, own = run_dirs
    (shared / "vm-a").mkdir()
    (own / "vm-a").mkdir()
    assert vm_unit.drop_socket_dir("vm-a") is True
    assert not (shared / "vm-a").exists() and not (own / "vm-a").exists()
    assert vm_unit.drop_socket_dir("vm-a") is True  # nothing there: nothing to do
    (shared / "vm-b").mkdir()
    (shared / "vm-b" / "vm-b-qmp.sock").write_text("")
    assert vm_unit.drop_socket_dir("vm-b") is False and (shared / "vm-b" / "vm-b-qmp.sock").exists()
    assert vm_unit.drop_socket_dir("../run") is False and shared.is_dir()


def test_deleting_a_machine_takes_its_socket_folder_away(client, auth_headers, monkeypatch):
    dropped = []
    monkeypatch.setattr(vm_unit, "drop_socket_dir", lambda vm_id, **_kw: dropped.append(vm_id) or True)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda vm_id, force=False, **_kw: True)
    vms = vm_qemu._load_vms()
    vm_qemu._save_vms([*vms, {"id": "vm-runx1", "name": "Den-run", "state": "stopped"}])
    res = client.delete("/api/vms/vm-runx1?purge_disks=false", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert dropped == ["vm-runx1"]


def test_a_test_start_takes_its_socket_folder_away_after_it(run_dirs, monkeypatch, tmp_path):
    shared, _own = run_dirs
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "kiboto-machine.json").write_text(json.dumps({"vm": {"id": "vm-aaa", "ram_gb": 1}, "vm_dir": "/p/vm-aaa"}))
    test_id = vm_backup_test.test_id_of("vm-aaa")
    monkeypatch.setattr(vm_backup_test, "_room_for", lambda cfg: "")
    monkeypatch.setattr(vm_backup_test, "argv_for", lambda *a, **_kw: os.makedirs(shared / test_id) or ["qemu"])
    monkeypatch.setattr(vm_qemu, "_spawn", lambda vm_id, argv, **_kw: (None, 0))
    monkeypatch.setattr(vm_backup_test, "watch", lambda *a, **_kw: ({"result": "passed"}, b""))
    monkeypatch.setattr("backend.services.vm_store.vm_file", lambda vm_id, name: str(tmp_path / "scratch" / vm_id))
    res = vm_backup_test.start_copy(
        {}, "s1", {"id": "vm-aaa"}, str(tmp_path / "shot.png"), lambda op, job, **kw: str(copy)
    )
    assert res["result"] == "passed" and not (shared / test_id).exists()
