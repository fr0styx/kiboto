"""C3: a running VM whose process died unasked (killed for memory, or an error) is told."""

import signal

from backend.services import vm_qemu


def test_a_vm_killed_or_failing_unasked_is_told_once(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda **k: sent.append(k))
    vm = {"id": "vm-1", "name": "Home Assistant"}
    assert vm_qemu.ended_unasked(vm, -signal.SIGKILL, asked=False) is True
    assert "run out of memory" in sent[0]["message"] and sent[0]["event_type"] == "vm"
    assert sent[0]["text"]["title_key"] == "alert.vm_stopped.title"
    assert vm_qemu.ended_unasked(vm, 1, asked=False) is True and "memory" not in sent[1]["message"]


def test_a_shutdown_asked_for_or_done_by_the_guest_is_not_an_alert(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda **k: sent.append(k))
    vm = {"id": "vm-1", "name": "Home Assistant"}
    assert vm_qemu.ended_unasked(vm, -signal.SIGKILL, asked=True) is False
    assert vm_qemu.ended_unasked(vm, 0, asked=False) is False  # the guest shut itself down
    assert vm_qemu.ended_unasked(vm, -signal.SIGTERM, asked=False) is False  # Kiboto stopped it
    assert vm_qemu.ended_unasked(vm, None, asked=False) is False  # not watched (Kiboto restarted)
    assert sent == []


def test_a_stop_kiboto_asked_for_is_never_by_itself(monkeypatch):
    """Review of C3: a stop escalated to SIGKILL while the record still said running was alerted."""
    from backend.services import vm_store

    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda **k: sent.append(k))
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    vm_store._STOP_ASKED.add("vm-9")
    vm_store._LAST_EXIT_CODES["vm-9"] = -signal.SIGKILL
    vms = [{"id": "vm-9", "name": "HA", "state": "running"}]
    assert vm_qemu._reconcile_vm_states(vms) is True
    assert sent == [] and vms[0]["state"] == "stopped" and "vm-9" not in vm_store._STOP_ASKED
