"""vmgap: the server side of what the Virtual Machines page now shows. The alert that a machine
stopped by itself names the machine, and a phone's tap on it leads to that machine's "Why it
stopped"; the processor layout (sockets x cores x threads) is stored from the settings, checked
against the processor count, waits for the next start like the other settings, and can be given
back to QEMU."""

import signal

from backend.services import notifications, vm_pending, vm_qemu, web_push
from tests.vmr_helpers import rec


def test_the_stopped_alert_names_the_machine_and_leads_to_why(monkeypatch):
    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda **kw: sent.append(kw) or {})
    vm = {"id": "vm-1a2b3c4d", "name": "Debian server"}
    assert vm_qemu.ended_unasked(vm, -signal.SIGKILL, asked=False) is True
    (alert,) = sent
    assert alert["text"]["params"] == {"name": "Debian server", "vm_id": "vm-1a2b3c4d"}
    assert alert["url"] == "/#/vms/why/vm-1a2b3c4d"
    assert alert["event_type"] == "vm" and "out of memory" in alert["message"]
    assert vm_qemu.ended_unasked(vm, 0, asked=False) is False  # it shut itself down: no alert
    sent.clear()
    assert vm_qemu.ended_unasked({"name": "x"}, 1, asked=False) is True
    assert sent[0]["url"] == "/"  # no id: the page itself


def test_a_phones_push_leads_where_the_alert_says(monkeypatch):
    pushed = []
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"enabled": False, "push_enabled": True})
    monkeypatch.setattr(notifications, "_route_to_people", lambda *a, **k: 0)
    monkeypatch.setattr(web_push, "subscriptions", lambda: [{"user": "sam", "endpoint": "https://push.invalid/1"}])
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: pushed.append(kw) or {"e": 201})
    notifications.send_notification(
        "Debian server stopped by itself", "m", level="warning", event_type="vm", record=False, url="/#/vms/why/vm-a"
    )
    notifications.send_notification({"title": "t", "message": "m", "event_type": "vm", "record": False})
    assert [p["url"] for p in pushed] == ["/#/vms/why/vm-a", "/"]


# the fields the settings' answer documents beyond the shared record
_FULL = {"autostart_order": 0, "autostart_delay_s": 0, "clipboard_channel": False, "secure_boot": False}


def _put(client, auth_headers, body):
    return client.put("/api/vms/vm-lay", json=body, headers=auth_headers)


def test_the_processor_layout_is_kept_checked_and_given_back(client, auth_headers):
    vm_qemu._save_vms([rec("vm-lay", "lay", vcpus=4, **_FULL)])
    ok = _put(client, auth_headers, {"sockets": 1, "cores": 2, "threads": 2})
    assert ok.status_code == 200
    (saved,) = vm_qemu._load_vms()
    assert (saved["sockets"], saved["cores"], saved["threads"]) == (1, 2, 2)

    bad = _put(client, auth_headers, {"sockets": 2, "cores": 2, "threads": 2})
    assert bad.status_code == 400 and "make 8, not the machine's 4" in bad.text
    assert vm_qemu._load_vms()[0]["sockets"] == 1  # nothing stored

    # a new processor count the stored layout does not make is refused; one with a layout that does is kept
    assert _put(client, auth_headers, {"vcpus": 6}).status_code == 400
    assert _put(client, auth_headers, {"vcpus": 6, "sockets": 1, "cores": 3, "threads": 2}).status_code == 200
    assert vm_qemu._load_vms()[0]["vcpus"] == 6

    # all three empty: QEMU lays the processors out itself again, and any count goes
    assert _put(client, auth_headers, {"sockets": None, "cores": None, "threads": None}).status_code == 200
    (saved,) = vm_qemu._load_vms()
    assert not {"sockets", "cores", "threads"} & set(saved)
    assert _put(client, auth_headers, {"vcpus": 3}).status_code == 200
    assert _put(client, auth_headers, {"sockets": 3}).status_code == 200  # cores and threads left out: 1 each
    (saved,) = vm_qemu._load_vms()
    assert (saved["sockets"], saved["cores"], saved["threads"]) == (3, 1, 1)


def test_a_layout_changed_while_it_runs_waits_for_the_next_start():
    vm = {"id": "v", "state": "running", "vcpus": 4, "sockets": None, "cores": None, "threads": None}
    vm["started_with"] = vm_pending.started_with(vm)
    assert vm_pending.changes(vm) == []
    vm.update(sockets=1, cores=2, threads=2)
    assert [c["key"] for c in vm_pending.changes(vm)] == ["sockets", "cores", "threads"]
    assert vm_pending.undo_fields(vm) == {"sockets": None, "cores": None, "threads": None}
