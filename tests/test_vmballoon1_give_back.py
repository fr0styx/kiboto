"""vmballoon-1: memory give-back. An idle machine hands memory it does not use back to the NAS.

- QEMU's command: a machine with the setting on gets a virtio balloon with free-page reporting, after
  every other device; off, with a PCI device passed through, or on a QEMU older than 5.1, none.
- New machines get it on (off with a PCI device); machines made before keep what they had: no field,
  which reads as off, until someone changes it. Asked on beside a PCI device is refused.
- A change waits for the next start (pending) and drops a live snapshot's memory waiting to be
  restored, since the device set changed; a machine made before that is saved unchanged keeps it.
- The memory bar: what running give-back machines hold less than their size, from their QEMU RSS.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.auth import AuthenticatedPrincipal
from backend.services import vm_balloon, vm_host, vm_pending, vm_qemu, vm_usb, vm_virtiofs
from tests.vmr_helpers import rec

ADMIN = AuthenticatedPrincipal(username="sam", scopes=["system:config", "vms:manage"])
PCI = [{"slot": "01:00.0", "name": "Graphics card"}]
GB = 1024**3


@pytest.fixture(autouse=True)
def qemu_10(monkeypatch):
    """This NAS's QEMU is Debian 13's (10.0); no test asks the machine's own."""
    monkeypatch.setattr(vm_virtiofs, "qemu_version", lambda qemu_bin: (10, 0))


@pytest.fixture
def room(monkeypatch):
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)


def _cmd(tmp_path, monkeypatch, **fields):
    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])  # never the real USB bus
    monkeypatch.setattr(vm_host, "_sanitize_pci_list", lambda items: list(items or []))  # no real PCI bus
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = rec("vm-b1", "Den", **fields)
    return vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm-b1",
        vm_dir=str(tmp_path),
        target_vm=vm,
        ram_mb=2048,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=3,
        sock_path=str(tmp_path / "serial.sock"),
        qmp_path=str(tmp_path / "qmp.sock"),
        qga_path=str(tmp_path / "qga.sock"),
        use_bridge=False,
        bridge_name="nat",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )


def _balloons(cmd):
    return [a for a in cmd if a.startswith("virtio-balloon-pci")]


# ---- QEMU's command ----


def test_a_machine_that_gives_memory_back_gets_the_balloon_after_every_other_device(tmp_path, monkeypatch):
    cmd = _cmd(tmp_path, monkeypatch, memory_give_back=True)
    assert _balloons(cmd) == ["virtio-balloon-pci,id=balloon0,free-page-reporting=on,deflate-on-oom=on"]
    last_device = max(i for i, a in enumerate(cmd) if a == "-device")
    assert cmd[last_device + 1].startswith("virtio-balloon-pci")


@pytest.mark.parametrize("fields", [{}, {"memory_give_back": False}])
def test_off_or_a_machine_made_before_gets_no_balloon(tmp_path, monkeypatch, fields):
    assert _balloons(_cmd(tmp_path, monkeypatch, **fields)) == []


def test_a_machine_with_a_pci_device_gets_no_balloon(tmp_path, monkeypatch):
    cmd = _cmd(tmp_path, monkeypatch, memory_give_back=True, pci_passthrough=PCI)
    assert _balloons(cmd) == []
    assert "vfio-pci,host=01:00.0,id=vfio_pass_0" in cmd


@pytest.mark.parametrize(("version", "has"), [((5, 0), False), ((5, 1), True), (None, False)])
def test_a_qemu_without_free_page_reporting_gets_no_balloon(tmp_path, monkeypatch, version, has):
    monkeypatch.setattr(vm_virtiofs, "qemu_version", lambda qemu_bin: version)
    assert bool(_balloons(_cmd(tmp_path, monkeypatch, memory_give_back=True))) is has


# ---- new machines and machines made before ----


def test_the_setting_for_a_new_machine():
    assert vm_balloon.for_new(None, []) is True
    assert vm_balloon.for_new(False, []) is False
    assert vm_balloon.for_new(True, []) is True
    assert vm_balloon.for_new(None, PCI) is False
    assert vm_balloon.for_new(False, PCI) is False
    with pytest.raises(ValueError, match="PCI device"):
        vm_balloon.for_new(True, PCI)


def _create(**kw):
    import backend.api.vms as vms_api

    req = vms_api.VmCreateRequest(name=kw.pop("name", "box"), ram_gb=1.0, disk_size_gb=10, **kw)
    return vms_api.create_vm(req, principal=ADMIN)


def _stored(vm_id):
    return next(v for v in vm_qemu.load_vms() if v["id"] == vm_id)


def test_new_machines_give_memory_back_unless_asked_not_to(room):
    vm_qemu._save_vms([])
    assert _stored(_create(name="box a")["id"])["memory_give_back"] is True
    assert _stored(_create(name="box b", memory_give_back=False)["id"])["memory_give_back"] is False


def test_a_new_machine_asked_to_give_back_beside_a_pci_device_is_refused(room):
    import backend.api.vms as vms_api

    vm_qemu._save_vms([])
    req = vms_api.VmCreateRequest(name="box", ram_gb=1.0, disk_size_gb=10, memory_give_back=True, pci_passthrough=PCI)
    with pytest.raises(HTTPException) as e:
        vms_api._new_give_back(req)
    assert e.value.status_code == 400


def _update(vm_id, **body):
    import backend.api.vms as vms_api

    return vms_api.update_vm(vm_id, vms_api.VmUpdateRequest.model_validate(body), principal=ADMIN)


def test_a_machine_made_before_keeps_no_field_until_it_is_changed():
    vm_qemu._save_vms([rec("vm-old", "old")])
    _update("vm-old", description="x")
    assert "memory_give_back" not in _stored("vm-old")
    _update("vm-old", memory_give_back=True)  # the one-click hint on its page
    assert _stored("vm-old")["memory_give_back"] is True
    _update("vm-old", memory_give_back=False)
    assert _stored("vm-old")["memory_give_back"] is False


def test_not_now_on_a_machine_made_before_is_kept_as_off():
    vm_qemu._save_vms([rec("vm-old", "old")])
    _update("vm-old", memory_give_back=False)
    assert _stored("vm-old")["memory_give_back"] is False


def test_turning_it_on_beside_a_pci_device_is_refused_and_a_device_added_turns_it_off():
    vm_qemu._save_vms([rec("vm-gpu", "gpu", pci_passthrough=PCI), rec("vm-b", "b", memory_give_back=True)])
    with pytest.raises(HTTPException) as e:
        _update("vm-gpu", memory_give_back=True)
    assert e.value.status_code == 400
    assert "memory_give_back" not in _stored("vm-gpu")
    _update("vm-b", pci_passthrough=PCI)
    assert _stored("vm-b")["memory_give_back"] is False


# ---- the next start ----


def test_a_change_while_it_runs_waits_for_the_next_start():
    vm = rec("vm-r", "r", state="running")
    vm["started_with"] = vm_pending.started_with(vm)
    assert vm_pending.changes(vm) == []
    vm["memory_give_back"] = False  # none and off are the same
    assert vm_pending.changes(vm) == []
    vm["memory_give_back"] = True
    assert vm_pending.changes(vm) == [{"key": "memory_give_back", "was": None, "now": True}]


def test_a_snapshot_memory_waiting_to_be_restored_is_dropped_when_the_device_set_changes(monkeypatch):
    import backend.api.vms as vms_api

    monkeypatch.setattr(vm_qemu, "_drop_save", lambda vm, snap: None)
    vm_qemu._save_vms([rec("vm-s", "s", loadvm_next_start="before-update")])
    _update("vm-s", memory_give_back=False)  # a machine made before, saved off: the same hardware
    assert _stored("vm-s")["loadvm_next_start"] == "before-update"
    _update("vm-s", memory_give_back=True)
    assert _stored("vm-s")["loadvm_next_start"] is None
    assert vms_api._hardware({"memory_give_back": None}) == vms_api._hardware({"memory_give_back": False})


# ---- the memory bar ----


def test_what_running_give_back_machines_hand_back():
    vms = [
        rec("a", "a", state="running", ram_gb=8, memory_give_back=True),  # holds 3 GB: 5 back
        rec("b", "b", state="running", ram_gb=4),  # made before: holds all of it in the count
        rec("c", "c", state="stopped", ram_gb=4, memory_give_back=True),  # not running
        rec("d", "d", state="paused", ram_gb=2, memory_give_back=True, pci_passthrough=PCI),  # pinned
        rec("e", "e", state="running", ram_gb=2, memory_give_back=True),  # RSS not readable: nothing back
        rec("f", "f", state="running", ram_gb=1, memory_give_back=True),  # QEMU's own share over its size
    ]
    rss = {"a": 3 * GB, "b": 1 * GB, "c": 0, "d": GB // 2, "e": 0, "f": GB + GB // 4}
    assert vm_balloon.given_back_bytes(vms, lambda vm: rss[vm["id"]]) == 5 * GB


def test_the_budget_says_what_was_given_back(monkeypatch):
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 32 * GB)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "_rss_of", lambda vm: 2 * GB)
    vms = [rec("a", "a", state="running", ram_gb=8, memory_give_back=True), rec("b", "b", state="running", ram_gb=4)]
    budget = vm_host.budget_now(vms)
    assert budget["allocated_vm_ram_gb"] == 12.0  # the room for new machines still counts all of it
    assert budget["given_back_gb"] == 6.0


def test_rss_of_reads_the_machine_s_process(monkeypatch):
    from backend.services import vm_stats

    monkeypatch.setattr(vm_stats, "machine_pid", lambda vm_id: 4321 if vm_id == "a" else 0)
    monkeypatch.setattr(vm_stats, "rss_bytes", lambda pid: 7 * GB)
    assert vm_host._rss_of({"id": "a"}) == 7 * GB
    assert vm_host._rss_of({"id": "b"}) == 0
