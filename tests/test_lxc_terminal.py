"""Light terminals have a single checked target. No test launches a shell or enters an LXC guest."""

import asyncio
import os
import socket
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from backend import door, settings
from backend.api import elevation_auth, terminal
from backend.errors import ApiError
from backend.services import host_door, host_terminal, lxc_host, lxc_machines, lxc_terminal, terminal_gate
from tests.test_terminal import FakeWebSocket, _principal


@pytest.fixture
def env(monkeypatch, tmp_path):
    user = _principal("*")
    monkeypatch.setattr(terminal, "_authenticate_ws", AsyncMock(return_value=user))
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(terminal, "log_security_event", Mock())
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(elevation_auth, "check_person", Mock(return_value=None))
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda uid: True)
    monkeypatch.setattr(terminal_gate, "_permits", {})
    monkeypatch.setattr(host_terminal, "spawn_program_pty", Mock(side_effect=AssertionError("unexpected process")))
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "audit.log"))
    return user


async def test_password_and_second_factor_and_person_required(env):
    req = terminal.LightPermitRequest()
    for user in [_principal("system:config", role="helper"), _principal("*", is_api_token=True)]:
        with pytest.raises((HTTPException, ApiError)):
            await terminal.post_light_permit("lab", req, user)
    with pytest.raises(ApiError):
        await terminal.post_light_permit("not a name", req, env)
    challenge = await terminal.post_light_permit("lab", req, env)
    assert challenge.status_code == 409 and b'"code_needed":true' in challenge.body
    elevation_auth.check_person.assert_not_called()
    lxc_machines.usable.side_effect = lxc_machines.Unavailable("off")
    with pytest.raises(ApiError):
        await terminal.post_light_permit("lab", req, env)
    lxc_machines.usable.side_effect = None
    elevation_auth.check_person.side_effect = ApiError(403, "Denied", "reauth_failed")
    with pytest.raises(ApiError):
        await terminal.post_light_permit("lab", terminal.LightPermitRequest(current_password="wrong"), env)
    assert not terminal_gate._permits


async def test_permit_binds_one_user_and_one_guest_once(env, monkeypatch):
    async def ready(*args, on_ready):
        await on_ready()

    stream = AsyncMock(side_effect=ready)
    monkeypatch.setattr(lxc_terminal, "stream", stream)

    async def permit():
        req = terminal.LightPermitRequest(current_password="password", mfa_code="code")
        reply = await terminal.post_light_permit("lab", req, env)
        elevation_auth.check_person.assert_called_with(env, "password", "code")
        return reply.permit

    async def connect(token, target="lab"):
        ws = FakeWebSocket(query_params={"permit": token})
        await terminal.websocket_light_terminal(ws, target)
        return ws

    assert (await connect(await permit(), "other")).closed[0][0] == 1008
    assert (await connect(terminal_gate.issue("someone-else", "light/lab"))).closed[0][0] == 1008
    assert (await connect(terminal_gate.issue(env.user_id, "lab"))).closed[0][0] == 1008
    assert not host_terminal.take_permit(await permit(), env.user_id)
    stream.assert_not_awaited()
    token = await permit()
    ws = await connect(token)
    assert ws.accepted
    stream.assert_awaited_once()
    assert stream.await_args.args == (ws, "lab", host_terminal.DEFAULT_IDLE_TIMEOUT)
    assert [c.args[0] for c in terminal.log_security_event.call_args_list] == [
        "terminal.light.opened",
        "terminal.light.closed",
    ]
    assert (await connect(token)).closed[0][0] == 1008
    token = await permit()
    lxc_machines.usable.side_effect = lxc_machines.Unavailable("off")
    assert (await connect(token)).closed[0][0] == 1011
    stream.assert_awaited_once()
    lxc_machines.usable.side_effect = None
    terminal.log_security_event.reset_mock()
    stream.side_effect = ValueError("stopped before attach")
    assert (await connect(await permit())).closed[0][0] == 1011
    terminal.log_security_event.assert_not_called()
    for denied in [None, (4403, "Locked")]:
        terminal._authenticate_ws.return_value = denied
        assert not (await connect("bad")).accepted
    terminal._authenticate_ws.return_value = env
    monkeypatch.setattr(host_terminal, "acquire_slot", lambda uid: False)
    assert (await connect("bad")).closed[0][0] == 1008


def test_only_fixed_unprivileged_attach_for_running_managed_record(env, monkeypatch):
    with pytest.raises(PermissionError):
        lxc_terminal._open("lab")
    with pytest.raises(PermissionError):
        lxc_terminal._start_here("lab")
    monkeypatch.setattr(settings, "test_mode", lambda: False)
    monkeypatch.setattr(lxc_host, "companion", lambda: True)
    monkeypatch.setattr(lxc_host, "lxcpath", lambda: "/data/lxc")
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {}} if name == "lab" else None)
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "stopped")
    for name in ["not ours", "other", "lab"]:
        with pytest.raises(ValueError):
            lxc_terminal._open(name)
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "running")
    proc = Mock(pid=0)
    monkeypatch.setattr(host_terminal, "terminate_proc", Mock())
    fd = os.open(os.devnull, os.O_RDONLY)
    monkeypatch.setattr(host_terminal, "spawn_program_pty", Mock(return_value=(fd, proc)))
    session = lxc_terminal._open("lab")
    session.close()
    host_terminal.spawn_program_pty.assert_called_once_with(
        [
            "/usr/bin/lxc-attach",
            "-P",
            "/data/lxc",
            "-n",
            "lab",
            "--clear-env",
            "--set-var",
            "TERM=xterm-256color",
            "--set-var",
            "HOME=/root",
            "--",
            "/bin/sh",
            "-l",
        ]
    )
    host_terminal.terminate_proc.assert_called_once_with(proc)


@pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="the door reads peer credentials (Linux only)")
def test_os_door_checks_arguments_passes_only_pty_and_reclaims_it(env, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "test_mode", lambda: False)
    monkeypatch.setattr(lxc_host, "companion", lambda: False)
    monkeypatch.setattr(door, "SOCK", str(tmp_path / "door"))
    for args in [{"name": "lab", "argv": []}, {"name": 1}, {"name": "lab"}]:
        assert not host_door.handle({"op": "lxc.terminal", "args": args}, os.getuid())["ok"]
    with pytest.raises(OSError):
        lxc_terminal._open("lab")
    fd = os.open(os.devnull, os.O_RDONLY)
    proc = Mock(pid=0)  # closing reads the attach's pid to end its shell first (no process 0 to find)
    start = Mock(return_value=lxc_terminal.Session(fd, proc))
    monkeypatch.setattr(lxc_terminal, "_start_here", start)
    monkeypatch.setattr(host_terminal, "terminate_proc", Mock())
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.bind(door.SOCK)
        sock.listen()

        def receive():
            host_door._serve_one(sock.accept()[0], {os.getuid()})

        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        current = lxc_terminal._open("lab")
        try:
            assert current.master != fd and os.fstat(current.master) == os.fstat(fd)
            assert not os.get_inheritable(current.master)
            start.assert_called_once_with("lab")
        finally:
            current.close()
        worker.join(2)
        assert not worker.is_alive()
        host_terminal.terminate_proc.assert_called_once_with(proc)
        start.side_effect = ValueError("stopped")
        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        with pytest.raises(OSError):
            lxc_terminal._open("lab")
        worker.join(2)
        assert not worker.is_alive()


async def test_disconnect_and_cancel_reclaim_terminal(env, monkeypatch):
    session = SimpleNamespace(master=100, close=Mock())
    monkeypatch.setattr(lxc_terminal, "_open", lambda name: session)
    relay = AsyncMock()
    monkeypatch.setattr(host_terminal, "stream_pty", relay)
    ws = FakeWebSocket()
    ready = AsyncMock()
    await lxc_terminal.stream(ws, "lab", 60, on_ready=ready)
    ready.assert_awaited_once()
    relay.assert_awaited_once_with(ws, 100, 60)
    session.close.assert_called_once()
    session.close.reset_mock()
    began = threading.Event()
    finish = threading.Event()

    def opening(name):
        began.set()
        finish.wait(2)
        return session

    monkeypatch.setattr(lxc_terminal, "_open", opening)
    task = asyncio.create_task(lxc_terminal.stream(ws, "lab", 60))
    assert await asyncio.to_thread(began.wait, 2)
    task.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    session.close.assert_called_once()
