"""feat-vm-keptcopy (door3-1): "Go back to the kept copy" after "Free N GB" made a machine's disk
smaller. The disk as it was becomes the machine's disk again, only while it is off, only for an
administrator; the smaller disk is deleted. Kiboto's own files: the web process does it, no root
operation. qemu-img is the stand-in of test_vmcv_g_free_space; no machine runs."""

import os
from pathlib import Path

import pytest

from backend.services import vm_backup, vm_clone, vm_compact, vm_places, vm_qemu, vm_tools
from tests.test_vmcv_g_free_space import Img, _disk, _machine, _read, _write, own_files  # noqa: F401


@pytest.fixture(autouse=True)
def stand_in_qemu_img(monkeypatch):
    monkeypatch.setattr(vm_tools, "run", Img())


def _made_smaller(tmp_path):
    vms = _machine(tmp_path)
    disk = vms[0]["disk_path"]
    before = Path(disk).read_bytes()
    note = vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    return disk, note["paths"][0], before


def test_the_machine_goes_back_to_the_disk_as_it_was(own_files):
    disk, kept, before = _made_smaller(own_files)
    assert Path(disk).read_bytes() != before
    out = vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == before and not os.path.exists(kept)
    assert out["bytes"] == vm_compact.allocated(disk) > 0
    assert sorted(os.listdir(os.path.dirname(disk))) == ["disk.qcow2"]  # no folder, no smaller disk left
    vm = _read(own_files)["vm-a"]
    assert "compact_kept" not in vm and vm["disk_path"] == disk and "reclaim" not in vm
    assert not vm_places.busy("vm-a")


def test_it_goes_back_after_a_start_too(own_files):
    disk, kept, before = _made_smaller(own_files)
    vms = list(_read(own_files).values())
    vms[0]["compact_kept"]["started"] = True
    _write(own_files, vms)
    vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == before


@pytest.mark.parametrize("why", ["running", "copying", "moving", "backup", "none"])
def test_why_it_cannot_go_back_now(own_files, monkeypatch, why):
    disk, kept, before = _made_smaller(own_files)
    vms = list(_read(own_files).values())
    if why == "running":
        monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: True)
    elif why == "copying":
        monkeypatch.setattr(vm_clone, "still_copying", lambda vm: True)
    elif why == "moving":
        assert vm_places.hold("vm-a", "moving")
    elif why == "backup":
        vm_backup._RUNNING.add("vm-a")
    else:
        vms[0].pop("compact_kept")
    _write(own_files, vms)
    try:
        with pytest.raises(vm_compact.BackRefused) as e:
            vm_compact.go_back("vm-a")
    finally:
        vm_places.release("vm-a")
    assert e.value.code == why and str(e.value) == vm_compact.BACK_REASONS[why]
    assert Path(disk).read_bytes() != before and (why == "none" or os.path.exists(kept))


def test_a_machine_whose_qemu_runs_is_refused(own_files, monkeypatch):
    _made_smaller(own_files)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: True)
    with pytest.raises(vm_compact.BackRefused, match="Shut it down"):
        vm_compact.go_back("vm-a")
    with pytest.raises(ValueError, match="gone"):
        vm_compact.go_back("vm-x")


def test_a_link_or_another_file_in_the_kept_copys_place_is_never_used(own_files, tmp_path):
    disk, kept, before = _made_smaller(own_files)
    smaller = Path(disk).read_bytes()
    secret = tmp_path / "kiboto-own.json"
    secret.write_text("{}")
    os.unlink(kept)
    os.symlink(secret, kept)  # the machines' user may write the machine's folder (A11-SEC-5)
    with pytest.raises(vm_compact.BackRefused) as e:
        vm_compact.go_back("vm-a")
    assert e.value.code == "gone" and Path(disk).read_bytes() == smaller and os.path.islink(kept)
    os.unlink(kept)
    with pytest.raises(vm_compact.BackRefused):
        vm_compact.go_back("vm-a")  # gone
    vms = list(_read(own_files).values())
    vms[0]["compact_kept"]["paths"] = [_disk(tmp_path / "elsewhere" / "disk-kept.qcow2")]  # not beside the disk
    _write(own_files, vms)
    with pytest.raises(vm_compact.BackRefused):
        vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == smaller


def test_a_file_swapped_in_after_the_look_goes_back_untouched(own_files, monkeypatch):
    disk, kept, before = _made_smaller(own_files)
    smaller = Path(disk).read_bytes()
    real = vm_compact._kept_file

    def look_then_swap(vm_id, d, k):
        held = real(vm_id, d, k)
        os.unlink(k)
        Path(k).write_bytes(b"planted")  # another file under the kept copy's name
        return held

    monkeypatch.setattr(vm_compact, "_kept_file", look_then_swap)
    with pytest.raises(vm_compact.BackRefused):
        vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == smaller and Path(kept).read_bytes() == b"planted"
    assert sorted(os.listdir(os.path.dirname(disk))) == ["disk-kept.qcow2", "disk.qcow2"]


def test_a_failed_rename_leaves_both_disks(own_files, monkeypatch):
    disk, kept, before = _made_smaller(own_files)
    smaller = Path(disk).read_bytes()

    def no_room(*a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vm_compact.os, "replace", no_room)
    with pytest.raises(OSError):
        vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == smaller and Path(kept).read_bytes() == before
    assert sorted(os.listdir(os.path.dirname(disk))) == ["disk-kept.qcow2", "disk.qcow2"]
    assert "compact_kept" in _read(own_files)["vm-a"] and not vm_places.busy("vm-a")


def test_only_an_administrator_may_go_back(client, auth_headers, own_files, monkeypatch):
    disk, kept, before = _made_smaller(own_files)
    import inspect

    from backend.api import vm_compact as api

    src = inspect.getsource(api)
    assert 'ADMIN = [Depends(require_scope("system:config"))]' in src  # not the machine managers' MANAGE
    assert '@router.post("/{vm_id}/free-space/kept/go-back", dependencies=ADMIN' in src
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-a")
    r = client.post("/api/vms/vm-a/free-space/kept/go-back", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_go_back_refused" and r.json()["why"] == "running"
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    r = client.post("/api/vms/vm-a/free-space/kept/go-back", headers=auth_headers)
    assert r.status_code == 200 and r.json()["bytes"] > 0 and Path(disk).read_bytes() == before
    assert client.post("/api/vms/vm-x/free-space/kept/go-back", headers=auth_headers).status_code == 404


def test_snapshots_or_linked_copies_made_since_are_never_lost(own_files, monkeypatch):
    disk, kept, before = _made_smaller(own_files)
    monkeypatch.setattr(vm_tools, "run", Img({"snapshots": [{"name": "before the update"}]}))
    with pytest.raises(vm_compact.BackRefused) as e:
        vm_compact.go_back("vm-a")
    assert e.value.code == "snapshots" and os.path.exists(kept)
    monkeypatch.setattr(vm_tools, "run", Img())
    vms = list(_read(own_files).values())
    vms[1].update(cloned_from="vm-a", linked_clone=True)
    _write(own_files, vms)
    with pytest.raises(vm_compact.BackRefused) as e:
        vm_compact.go_back("vm-a")
    assert e.value.code == "linked" and Path(disk).read_bytes() != before


def test_a_disk_that_reads_another_still_goes_back(own_files, monkeypatch):
    disk, kept, before = _made_smaller(own_files)
    monkeypatch.setattr(vm_tools, "run", Img({"backing-filename": "/elsewhere/base.qcow2"}))
    vm_compact.go_back("vm-a")
    assert Path(disk).read_bytes() == before
