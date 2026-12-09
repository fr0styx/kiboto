"""vmui-b: opening the screen or the text console of a machine saved as running whose process is
gone started it straight away, past the start's memory and device checks, and for anyone who may only
open screens. The console now closes with the not-running answer and starts nothing."""

import pytest

from backend import auth
from backend.api import vms
from backend.services import console_proxy


@pytest.fixture
def gone(monkeypatch, tmp_path):
    state = {"alive": False, "started": [], "streamed": [], "saved": "running"}
    monkeypatch.setattr(vms, "_console_credential", lambda ticket, vm_id, **_kw: {"vm_id": vm_id})
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda ws, is_cookie_auth=False, **_kw: True)
    monkeypatch.setattr(vms.vm_qemu, "_load_vms", lambda: [{"id": "vm-1", "name": "Den", "state": state["saved"]}])
    monkeypatch.setattr(vms.vm_qemu, "_get_qemu_vnc_port", lambda v, vm_id, **_kw: 5901)
    monkeypatch.setattr(vms.vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: state["alive"])
    monkeypatch.setattr(vms.vm_qemu, "_start_qemu", lambda *a, **_kw: state["started"].append(a) or (True, None))
    monkeypatch.setattr(vms.vm_qemu, "vnc_socket", lambda vm_id, **_kw: str(tmp_path / "vnc.sock"))

    async def fake_stream(ws, *a, **_kw):
        state["streamed"].append(a)
        await ws.close()

    monkeypatch.setattr(console_proxy, "stream_socket_to_websocket", fake_stream)
    return state


def _closed_with(client, path):
    with client.websocket_connect(path) as ws:
        msg = ws.receive()
    return msg


@pytest.mark.parametrize("kind", ["console", "serial"])
def test_a_machine_whose_process_is_gone_is_not_started(client, gone, kind):
    msg = _closed_with(client, f"/api/vms/vm-1/{kind}/ws?ticket=t")
    assert msg["type"] == "websocket.close" and msg.get("code") == 1011
    assert msg.get("reason") == vms.SCREEN_GONE
    assert gone["started"] == [] and gone["streamed"] == []


def test_a_running_machine_streams_its_screen(client, gone):
    gone["alive"] = True
    _closed_with(client, "/api/vms/vm-1/console/ws?ticket=t")
    assert gone["started"] == [] and len(gone["streamed"]) == 1
