"""A machine made with disk_format "raw" got a qcow2 file at its first start (qemu-img create -f qcow2
whatever the record said); QEMU then opened it as raw and the system inside saw the qcow2 container
itself, a disk of about 196 KiB. The disk is now made in the record's format, and a start refuses,
in plain words, a disk file whose format is not the one the machine reads it as."""

import logging
import subprocess

import pytest

from backend.services import vm_host, vm_qemu, vm_start_checks, vm_store, vm_view


def _runner(calls, described=None):
    def run(cmd, **_kw):
        calls.append(cmd)
        out = described if cmd[1] == "info" and described else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    return run


def test_a_raw_machine_gets_a_raw_disk(tmp_path):
    calls = []
    disk = str(tmp_path / "disk.qcow2")  # the name the rest of the code finds the main disk by
    vm_store.make_primary_disk({"disk_format": "raw", "disk_size_gb": 20}, disk, "qemu-img", _runner(calls))
    assert calls == [["qemu-img", "create", "-f", "raw", disk, "20G"]]
    calls.clear()
    vm_store.make_primary_disk({"disk_format": "qcow2", "disk_size_gb": 20}, disk, "qemu-img", _runner(calls))
    assert calls == [["qemu-img", "create", "-f", "qcow2", disk, "20G"]]


def test_a_raw_machine_from_a_ready_made_disk_gets_a_raw_copy(tmp_path, monkeypatch):
    image = tmp_path / "ready.qcow2"
    image.write_bytes(b"QFI\xfb")
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    calls = []
    disk = str(tmp_path / "disk.qcow2")
    vm_store.make_primary_disk(
        {"disk_format": "raw", "disk_image_path": str(image), "disk_size_gb": 40},
        disk,
        "qemu-img",
        _runner(calls, '{"format": "qcow2", "virtual-size": 1}'),
    )
    assert ["qemu-img", "convert", "-f", "qcow2", "-O", "raw", str(image), disk] in calls
    assert calls[-1] == ["qemu-img", "resize", "-f", "raw", disk, "40G"]


@pytest.fixture
def files(tmp_path):
    qcow = tmp_path / "q.img"
    qcow.write_bytes(b"QFI\xfb" + b"\0" * 1020)  # a qcow2 header
    raw = tmp_path / "r.img"
    raw.write_bytes(b"\0" * 1024)
    tiny = tmp_path / "t.img"
    tiny.write_bytes(b"x")
    return str(qcow), str(raw), str(tiny)


def test_a_disk_in_another_format_than_the_record_is_named(files):
    qcow, raw, tiny = files
    said = vm_store.disk_format_problem({"disk_format": "raw"}, qcow)
    assert said and "is a qcow2 image" in said and "read it as raw" in said
    said = vm_store.disk_format_problem({"disk_format": "qcow2"}, raw)
    assert said and "is a raw image" in said and "read it as qcow2" in said
    assert vm_store.disk_format_problem({"disk_format": "qcow2"}, qcow) is None
    assert vm_store.disk_format_problem({"disk_format": "raw"}, raw) is None
    assert vm_store.disk_format_problem({"disk_format": "raw"}, tiny) is None  # QEMU says what is wrong
    assert vm_store.disk_format_problem({"disk_format": "raw"}, qcow + ".gone") is None


def test_the_start_refuses_the_mismatch_in_plain_words(tmp_path, files, monkeypatch):
    qcow, _raw, _tiny = files
    monkeypatch.setattr(vm_store, "_primary_disk_problem", lambda vm, path: None)
    monkeypatch.setattr(vm_store, "main_disk_base", lambda vm, path: (None, None))
    made = []
    monkeypatch.setattr(vm_store, "make_primary_disk", lambda *a, **_kw: made.append(a))
    vm = {"id": "vm-raw", "name": "den", "disk_format": "raw", "disk_path": qcow}
    path, why = vm_qemu._prepare_qemu_primary_disk("vm-raw", str(tmp_path), vm, str(tmp_path / "err.log"))
    assert path == qcow and why and "is a qcow2 image" in why
    assert vm["last_error"] == why and made == []
    # the page words it as a disk problem
    assert any(p.search(why) and key == "srv.vmx_err_disk" for p, key, _ in vm_view._ERROR_KINDS)
    # the same machine with a qcow2 record starts as before
    vm = {"id": "vm-raw", "name": "den", "disk_format": "qcow2", "disk_path": qcow}
    assert vm_qemu._prepare_qemu_primary_disk("vm-raw", str(tmp_path), vm, str(tmp_path / "err.log")) == (qcow, None)


def test_the_mismatch_is_logged_as_a_warning_not_an_error(tmp_path, files, monkeypatch, caplog):
    qcow, _raw, _tiny = files
    monkeypatch.setattr(vm_store, "_primary_disk_problem", lambda vm, path, **_kw: None)
    monkeypatch.setattr(vm_store, "main_disk_base", lambda vm, path, **_kw: (None, None))
    vm = {"id": "vm-raw", "name": "den", "disk_format": "raw", "disk_path": qcow}
    with caplog.at_level(logging.WARNING):
        vm_qemu._prepare_qemu_primary_disk("vm-raw", str(tmp_path), vm, str(tmp_path / "err.log"))
    said = [r for r in caplog.records if "is a qcow2 image" in r.getMessage()]
    assert said and all(r.levelno == logging.WARNING for r in said)


def test_the_start_checks_name_the_mismatch_with_its_own_slug(files, monkeypatch):
    qcow, raw, _tiny = files
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind="file", **_kw: p)
    monkeypatch.setattr(vm_host, "start_refusal", lambda *a, **_kw: "")
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **_kw: -1)
    vm = {"id": "vm-raw", "name": "den", "disk_format": "raw", "disk_path": qcow}
    problem = vm_start_checks.start_problem(vm, [vm], lambda _i: False)
    assert problem and problem["slug"] == "vm_disk_format" and "is a qcow2 image" in problem["text"]
    assert problem["text_key"] == "" and problem["params"] == {}  # worded by its slug (error-text.js)
    assert vm_start_checks.start_problem({**vm, "disk_path": raw}, [vm], lambda _i: False) is None
    # a disk outside the VM and storage folders is not read here: the start refuses it on its own
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind="file", **_kw: None)
    assert vm_start_checks.start_problem(vm, [vm], lambda _i: False) is None
    # a machine whose disk is not made yet has nothing to compare
    assert vm_start_checks.start_problem({"id": "vm-new", "disk_format": "raw"}, [], lambda _i: False) is None


def test_the_start_route_answers_409_with_its_own_slug(client, auth_headers, files, monkeypatch):
    qcow, _raw, _tiny = files
    machine = {"id": "vm-raw", "name": "den", "state": "stopped", "ram_gb": 1, "disk_format": "raw", "disk_path": qcow}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [machine])
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind="file", **_kw: p)
    monkeypatch.setattr(vm_host, "start_refusal", lambda *a, **_kw: "")
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **_kw: -1)
    started = []
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *a, **_kw: started.append(a) or (True, None))
    r = client.post("/api/vms/vm-raw/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "vm_disk_format" and "is a qcow2 image" in r.json()["detail"]
    assert started == []
