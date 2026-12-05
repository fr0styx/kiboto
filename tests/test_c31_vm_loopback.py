"""C3-1: a guest on private networking reaches nothing on the host's loopback, other machines'
screens among it."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile

from backend.services import console_proxy, vm_qemu, vm_unit


def test_the_unit_closes_loopback_and_keeps_a_local_resolver(tmp_path):
    resolv = tmp_path / "resolv.conf"
    resolv.write_text("# made by systemd-resolved\nnameserver 127.0.0.53\noptions edns0\nnameserver 1.1.1.1\n")
    assert vm_unit.loopback_closed(str(resolv)) == ["IPAddressDeny=localhost", "IPAddressAllow=127.0.0.53"]
    resolv.write_text("nameserver 192.168.1.1\n")
    assert vm_unit.loopback_closed(str(resolv)) == ["IPAddressDeny=localhost"]
    assert vm_unit.loopback_closed(str(tmp_path / "none")) == ["IPAddressDeny=localhost"]


def test_the_machines_unit_gets_it_and_its_vtpm_does_not(monkeypatch):
    monkeypatch.setattr(vm_unit, "loopback_closed", lambda: ["IPAddressDeny=localhost"])
    seen = []

    def run(cmd, timeout=30):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "123\n", "")

    for tpm, prog in ((False, "qemu-system-x86_64"), (True, "swtpm")):
        seen.clear()
        vm_unit.start_here(
            "vm1",
            [f"/usr/bin/{prog}", "-x"],
            "/v/q.log",
            tpm=tpm,
            run=run,
            user="kiboto",
            here="/opt/k",
            find=lambda n: f"/usr/bin/{n}",
        )
        started = next(c for c in seen if c[0] == "systemd-run")
        assert ("IPAddressDeny=localhost" in started) is (not tpm)


def test_the_screen_is_served_on_the_machines_own_socket():
    assert vm_qemu.vnc_socket("vm-abc").endswith("/vm-abc-vnc.sock")


class _WS:
    def __init__(self):
        self.sent, self.closed = [], None
        self._in = asyncio.Queue()

    async def send_bytes(self, data):
        self.sent.append(data)
        await self._in.put({"type": "websocket.disconnect"})

    async def receive(self):
        return await self._in.get()

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


def test_the_console_connects_to_the_unix_socket():
    async def go():
        folder = tempfile.mkdtemp(dir="/tmp")
        path = os.path.join(folder, "s.sock")

        async def serve(reader, writer):
            writer.write(b"RFB 003.008\n")
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(serve, path=path)
        ws = _WS()
        async with server:
            await console_proxy.stream_socket_to_websocket(ws, "127.0.0.1", 1, timeout_sec=1, path=path)
        shutil.rmtree(folder, ignore_errors=True)  # the server may have taken its socket away itself
        return ws

    ws = asyncio.run(go())
    assert ws.sent == [b"RFB 003.008\n"] and ws.closed is None


def test_kib_never_stops_or_restarts_kibotos_own_containers(monkeypatch):
    """C3-9: kiboto-ai answered Kib, and Kib could stop it."""
    from backend.services import chat_nas_tools

    monkeypatch.setattr(chat_nas_tools._core(), "_has_write_permission", lambda principal, scopes: True)
    for name in ("kiboto", "kiboto-ai", "kiboto-ovms", "Kiboto-Ollama"):
        for action in ("stop", "restart"):
            out = chat_nas_tools.tool_control_docker_container(name, action)
            assert out["status"] == "blocked", (name, action)
    monkeypatch.setattr(chat_nas_tools, "test_mode", lambda: True)
    assert chat_nas_tools.tool_control_docker_container("immich", "restart")["status"] == "ok"
    assert chat_nas_tools.tool_control_docker_container("kiboto-ai", "start")["status"] == "ok"


def test_the_console_route_uses_the_socket_and_falls_back_for_a_machine_started_before(client, monkeypatch, tmp_path):
    from backend import auth
    from backend.api import vms

    seen = []

    async def fake_stream(ws, host, port, timeout_sec=3.0, path=None):
        seen.append(path)
        await ws.close()

    sock = tmp_path / "vnc.sock"
    alive = {"v": True}
    monkeypatch.setattr(vms, "_console_credential", lambda ticket, vm_id: {"vm_id": vm_id})
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda ws, is_cookie_auth=False: True)
    monkeypatch.setattr(vms.vm_qemu, "_load_vms", lambda: [{"id": "vm-1", "state": "running"}])
    monkeypatch.setattr(vms.vm_qemu, "_get_qemu_vnc_port", lambda v, vm_id: 5901)
    monkeypatch.setattr(vms.vm_qemu, "_is_qemu_process_alive", lambda vm_id: alive["v"])
    monkeypatch.setattr(vms.vm_qemu, "_start_qemu", lambda target, port: (True, None))
    monkeypatch.setattr(vms.vm_qemu, "vnc_socket", lambda vm_id: str(sock))
    monkeypatch.setattr(console_proxy, "stream_socket_to_websocket", fake_stream)

    def connect():
        with client.websocket_connect("/api/vms/vm-1/console/ws?ticket=t") as ws:
            try:
                ws.receive_bytes()
            except Exception:  # noqa: S110 - closed by the fake stream
                pass

    connect()  # running since before the update: no socket, its screen is still on TCP
    sock.write_text("")
    connect()  # started since: its socket
    sock.unlink()
    alive["v"] = False
    connect()  # started just now by the route: its socket, waited for
    assert seen == [None, str(sock), str(sock)]
