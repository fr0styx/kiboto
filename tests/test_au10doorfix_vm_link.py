"""Kiboto OS with a link in place of the machines' folder (found in a trial): creating a machine gave
a 500 and still wrote its record. It is refused now before anything is recorded, and a machine whose
folder can't be made is never recorded either."""

import os

import pytest

from backend.services import pool_places, vm_host, vm_places, vm_qemu, vm_store


@pytest.fixture
def roomy(monkeypatch):
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_store, "_vm_share_roots", lambda: [])


def _names():
    return {v["name"] for v in vm_qemu._load_vms()}


REQ = {"name": "vl-den", "vcpus": 1, "ram_gb": 1.0, "disk_size_gb": 8, "override_limits": False}


def test_a_link_in_place_of_the_machines_folder_is_refused_before_recording(
    client, auth_headers, roomy, monkeypatch, tmp_path
):
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", tmp_path / "vms")
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(tmp_path / "vms"))
    monkeypatch.setattr(vm_places, "_through_door", lambda: True)
    made = []
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: made.append(vm_id))
    r = client.post("/api/vms", json=REQ, headers=auth_headers)
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "place_not_a_folder" and str(tmp_path / "vms") in body["detail"]
    assert body["text"]["msg_key"] == "srv.place_not_a_folder"  # gitleaks:allow (a text key)
    assert "vl-den" not in _names() and made == [] and os.listdir(tmp_path / "elsewhere") == []


def test_a_machine_whose_folder_was_not_made_is_not_recorded(client, auth_headers, roomy, monkeypatch):
    def broken(vm_id):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(vm_places, "make_own", broken)
    r = client.post("/api/vms", json={**REQ, "name": "vl-sam"}, headers=auth_headers)
    assert r.status_code == 500 and r.json()["error"] == "vm_failed"
    assert "vl-sam" not in _names()


def test_off_kiboto_os_a_link_is_not_asked_about(monkeypatch, tmp_path):
    os.symlink(tmp_path, tmp_path / "vms")
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(tmp_path / "vms"))
    monkeypatch.setattr(vm_places, "_through_door", lambda: False)
    assert vm_places.link_in_place() == ""
    monkeypatch.setattr(vm_places, "_through_door", lambda: True)
    assert vm_places.link_in_place() == str(tmp_path / "vms")


def test_only_a_process_without_root_with_the_root_service_asks(monkeypatch):
    from backend import door

    monkeypatch.setattr(door, "available", lambda sock=None, **_kw: False)
    assert vm_places._through_door() is False
