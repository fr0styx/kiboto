"""VM R3: "start with the NAS" and the shared start order made a shorter check than the VM page's
Start: a USB or PCI device another running machine held was not looked at, and memory was counted
against what running machines were given, not what is really free. Both now use the page's checks
(vm_start_checks), and a machine refused at boot is told in the activity log in the reader's
language without keeping the next machines from starting."""

import pytest

import backend.api.vms as vms_api
import backend.main as main
from backend.services import start_order, vm_backup, vm_backup_test, vm_host, vm_qemu, vm_start_checks

GB = 1024**3
GPU = [{"slot": "0000:03:00.0", "name": "GPU"}]


@pytest.fixture
def boot(monkeypatch):
    """A NAS starting up with 64 GB and room on disk; machine "game" runs and holds the GPU."""
    started, events = [], []
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: [])
    monkeypatch.setattr(vm_backup_test, "put_back_interrupted", lambda *a, **k: None)
    monkeypatch.setattr(vm_backup, "sweep_interrupted", lambda *a, **k: None)
    monkeypatch.setattr(start_order, "vm_ids", lambda *a, **k: set())
    monkeypatch.setattr(vms_api, "_start_qemu", lambda vm, port, **_kw: started.append(vm["id"]) or (True, None))
    alive = lambda vm_id, **_kw: vm_id == "vm-game"  # noqa: E731
    monkeypatch.setattr(vms_api, "_is_qemu_process_alive", alive)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", alive)  # the list's own check on load
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * GB)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 500 * GB)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(main, "add_event", lambda *a, **k: events.append(a))
    return started, events


def _machines(*vms):
    game = {"id": "vm-game", "name": "game", "state": "running", "ram_gb": 4, "pci_passthrough": GPU}
    vm_qemu._save_vms([game, *vms])


def test_a_machine_whose_device_is_in_use_is_refused_and_the_next_one_starts(boot):
    started, events = boot
    _machines(
        {"id": "vm-media", "name": "media", "state": "stopped", "ram_gb": 2, "autostart": True,
         "autostart_order": 1, "pci_passthrough": GPU},
        {"id": "vm-wiki", "name": "wiki", "state": "stopped", "ram_gb": 2, "autostart": True, "autostart_order": 2},
    )  # fmt: skip
    main.autostart_vms()
    assert started == ["vm-wiki"]
    assert len(events) == 1
    level, title, message, text = events[0]
    assert level == "warning" and title == "Virtual machine did not start"
    assert message == "media was set to start with the NAS and did not start: GPU is in use by game, which is running."
    assert text["msg_key"] == "ev.vm_autostart_held.msg"
    assert text["params"] == {"name": "media", "device": "GPU", "vm": "game"}


def test_memory_is_counted_against_what_is_really_free(boot, monkeypatch):
    """64 GB, game given 4 GB: 53.6 GB left by the allocation count, but only 3 GB is really free."""
    started, events = boot
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: 3 * GB)
    _machines({"id": "vm-big", "name": "big", "state": "stopped", "ram_gb": 8, "autostart": True})
    main.autostart_vms()
    assert started == []
    assert "big needs 8 GB of memory" in events[0][2]
    assert events[0][3]["msg_key"] == "ev.vm_autostart_failed.msg"


def test_the_start_orders_turn_makes_the_same_checks(boot):
    started, events = boot
    _machines({"id": "vm-media", "name": "media", "state": "stopped", "ram_gb": 2, "pci_passthrough": GPU})
    assert main.start_vm_in_turn("vm-media") == "GPU is in use by game, which is running. Shut it down first."
    assert started == [] and events[0][3]["msg_key"] == "ev.vm_autostart_held.msg"


def test_a_machine_whose_checks_break_does_not_stop_the_others(boot, monkeypatch):
    started, _events = boot
    real = vm_start_checks.start_problem

    def broken(vm, vms, alive):
        if vm["id"] == "vm-media":
            raise OSError("the USB bus could not be read")
        return real(vm, vms, alive)

    monkeypatch.setattr(vm_start_checks, "start_problem", broken)
    _machines(
        {"id": "vm-media", "name": "media", "state": "stopped", "ram_gb": 2, "autostart": True, "autostart_order": 1},
        {"id": "vm-wiki", "name": "wiki", "state": "stopped", "ram_gb": 2, "autostart": True, "autostart_order": 2},
    )
    main.autostart_vms()
    assert started == ["vm-wiki"]
    assert main.start_vm_in_turn("vm-media") == "it could not be started: the USB bus could not be read"


def test_the_page_start_and_the_automatic_start_share_one_check(monkeypatch):
    """The VM page's Start refuses through the same helper (no second copy to drift)."""
    seen = []

    def problem(vm, vms, alive):
        seen.append(vm["id"])
        return {"slug": "vm_device_in_use", "text": "x", "text_key": "srv.vmx_device_held", "params": {}}

    monkeypatch.setattr(vm_start_checks, "start_problem", problem)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [])
    with pytest.raises(Exception) as e:
        vms_api._start_checks("vm-x", {"id": "vm-x", "name": "x"})
    assert seen == ["vm-x"] and getattr(e.value, "status_code", None) == 409
