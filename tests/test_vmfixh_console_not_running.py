"""vmfixh: the console's not-running answer never showed. Reading the list reconciles a machine saved
as running whose process is gone to "stopped" before the screen checks it, so the check never fired and
the page looped on a socket error. The screen and the text console now open only for a machine that is
on and whose process lives; anything else closes with the not-running answer. These tests read the
real list file through the real reconcile."""

import json

import pytest

from backend import auth
from backend.api import vms
from backend.services import console_proxy, vm_qemu, vm_store


@pytest.fixture
def real_list(monkeypatch, tmp_path):
    state = {"alive": False, "started": [], "streamed": []}
    path = tmp_path / "vms.json"
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vms, "_console_credential", lambda ticket, vm_id, **_kw: {"vm_id": vm_id})
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda ws, is_cookie_auth=False, **_kw: True)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: state["alive"])
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id, **_kw: None)
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *a, **_kw: state["started"].append(a) or (True, None))
    monkeypatch.setattr(vm_qemu, "vnc_socket", lambda vm_id, **_kw: str(tmp_path / "vnc.sock"))
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda **_kw: None)

    async def fake_stream(ws, *a, **_kw):
        state["streamed"].append(a)
        await ws.close()

    monkeypatch.setattr(console_proxy, "stream_socket_to_websocket", fake_stream)
    monkeypatch.setattr(console_proxy, "stream_unix_socket_to_websocket", fake_stream)

    def save(saved):
        path.write_text(json.dumps([{"id": "vm-1", "name": "Den", "state": saved, "vnc_port": 5901}]))

    state["save"] = save
    return state


def _close(client, path):
    with client.websocket_connect(path) as ws:
        return ws.receive()


@pytest.mark.parametrize("kind", ["console", "serial"])
def test_a_dead_running_machine_gets_the_not_running_words_through_the_real_reconcile(client, real_list, kind):
    real_list["save"]("running")
    msg = _close(client, f"/api/vms/vm-1/{kind}/ws?ticket=t")
    assert msg["type"] == "websocket.close" and msg.get("code") == 1011
    assert msg.get("reason") == vms.SCREEN_GONE
    assert real_list["started"] == [] and real_list["streamed"] == []
    assert vm_qemu._load_vms()[0]["state"] == "stopped"  # the reconcile ran, and the words still came


@pytest.mark.parametrize("kind", ["console", "serial"])
def test_a_stopped_or_missing_machine_gets_the_same_words(client, real_list, kind):
    real_list["save"]("stopped")
    assert _close(client, f"/api/vms/vm-1/{kind}/ws?ticket=t").get("reason") == vms.SCREEN_GONE
    assert _close(client, f"/api/vms/vm-gone/{kind}/ws?ticket=t").get("reason") == vms.SCREEN_GONE
    assert real_list["streamed"] == []


@pytest.mark.parametrize("kind", ["console", "serial"])
def test_a_live_machine_still_streams(client, real_list, kind):
    real_list["save"]("running")
    real_list["alive"] = True
    _close(client, f"/api/vms/vm-1/{kind}/ws?ticket=t")
    assert len(real_list["streamed"]) == 1 and real_list["started"] == []
