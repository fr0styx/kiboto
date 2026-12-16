"""Tests for backend.services.host_terminal and backend.api.terminal (Wave 1: Terminal app)."""

from __future__ import annotations

import asyncio
import errno
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.responses import JSONResponse

from backend import helper_access
from backend.api import terminal
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import host_terminal


def _principal(*scopes: str, username: str = "admin", role: str = "admin", **extra: Any) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {"user_id": f"u-{username}", "username": username, "role_id": role, "scopes": list(scopes), **extra}
    )


class FakeWebSocket:
    def __init__(
        self,
        *,
        query_params: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        incoming: list[dict[str, Any]] | None = None,
    ) -> None:
        self.query_params = query_params or {}
        self.cookies = cookies or {}
        self.headers = headers or {}
        self.client = SimpleNamespace(host="192.168.1.50")
        self.accepted = False
        self.sent: list[bytes] = []
        self.closed: list[tuple[int, str]] = []
        self._incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        for item in incoming or []:
            self._incoming.put_nowait(item)

    async def accept(self) -> None:
        self.accepted = True

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def receive(self) -> dict[str, Any]:
        return await self._incoming.get()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed.append((code, reason))


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    host_terminal._permits.clear()
    host_terminal._active_counts.clear()
    monkeypatch.setattr(terminal, "log_security_event", lambda *a, **kw: None)
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda p: False)
    return tmp_path


def test_helper_access_blocks_terminal_routes():
    assert "/api/terminal" in helper_access.NEVER


@pytest.mark.asyncio
async def test_targets_respects_edition_defaults_and_blocks_non_admins(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        terminal.docker_client,
        "request",
        lambda *a, **kw: (
            200,
            [
                {
                    "Id": "abcdef1234567890",
                    "Names": ["/jellyfin"],
                    "Image": "jellyfin/jellyfin",
                    "Status": "Up 2h",
                    "State": "running",
                }
            ],
        ),
    )

    # Companion defaults host_shell_enabled=False
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "beside")
    monkeypatch.setattr(terminal.runtime, "edition", lambda: "beside")
    admin = _principal("*")
    res = await terminal.get_terminal_targets(admin)
    assert res.edition == "beside"
    assert res.host_shell_enabled is False
    assert len(res.containers) == 1
    assert res.containers[0].name == "jellyfin"
    assert len(res.quick_checks) >= 5
    assert any(c.scope == "host" for c in res.quick_checks)
    assert any(c.scope == "both" for c in res.quick_checks)

    # Kiboto OS defaults host_shell_enabled=True
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "os")
    monkeypatch.setattr(terminal.runtime, "edition", lambda: "os")
    res_os = await terminal.get_terminal_targets(admin)
    assert res_os.host_shell_enabled is True

    # Non-admin refused
    member = _principal("system:config", username="bob", role="share_user")
    with pytest.raises(HTTPException) as exc:
        await terminal.get_terminal_targets(member)
    assert exc.value.status_code == 403

    # Non-person tokens (API token, internal system token, stream ticket, console ticket) refused
    for flag in ("is_api_token", "is_system", "is_stream_ticket", "is_console_ticket"):
        bad = _principal("*", **{flag: True})
        with pytest.raises(ApiError) as exc_bad:
            await terminal.get_terminal_targets(bad)
        assert exc_bad.value.status_code == 403

    # Docker unavailable returns empty container list gracefully
    def _boom(*a: Any, **kw: Any) -> Any:
        raise terminal.docker_client.DockerUnavailable("unavailable", "down")

    monkeypatch.setattr(terminal.docker_client, "request", _boom)
    assert terminal._list_running_containers() == []


@pytest.mark.asyncio
async def test_companion_opt_in_requires_password_elevation_and_persists(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "beside")
    monkeypatch.setattr(terminal.runtime, "edition", lambda: "beside")
    admin = _principal("*")

    # Enabling without password returns 409 elevation_needs_password
    resp = await terminal.put_terminal_settings(
        terminal.TerminalSettingsRequest(host_shell_enabled=True, idle_timeout_seconds=600),
        admin,
    )
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 409

    checked: list[tuple[str, str]] = []
    monkeypatch.setattr(
        terminal.elevation_auth,
        "check_person",
        lambda p, pw, code: checked.append((pw, code)),
    )
    saved = await terminal.put_terminal_settings(
        terminal.TerminalSettingsRequest(host_shell_enabled=True, idle_timeout_seconds=600, current_password="secret"),
        admin,
    )
    assert saved.host_shell_enabled is True
    assert saved.idle_timeout_seconds == 600
    assert checked == [("secret", "")]
    assert host_terminal.load_settings() == {"host_shell_enabled": True, "idle_timeout_seconds": 600}

    # Corrupt settings file falls back cleanly to defaults
    Path(host_terminal.settings_path()).write_text("{broken", encoding="utf-8")
    fallback = host_terminal.load_settings()
    assert fallback["host_shell_enabled"] is False
    assert fallback["idle_timeout_seconds"] == host_terminal.DEFAULT_IDLE_TIMEOUT


@pytest.mark.asyncio
async def test_host_permit_requires_enabled_and_password_and_is_single_use(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "beside")
    admin = _principal("*")

    with pytest.raises(ApiError) as exc:
        await terminal.post_host_terminal_permit(terminal.HostPermitRequest(current_password="pw"), admin)
    assert exc.value.status_code == 403
    assert exc.value.error == "host_shell_disabled"

    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "os")
    r409 = await terminal.post_host_terminal_permit(terminal.HostPermitRequest(), admin)
    assert isinstance(r409, JSONResponse)
    assert r409.status_code == 409

    monkeypatch.setattr(terminal.elevation_auth, "check_person", lambda p, pw, code: None)
    issued = await terminal.post_host_terminal_permit(terminal.HostPermitRequest(current_password="pw"), admin)
    assert issued.permit
    assert host_terminal.take_permit(issued.permit, "u-other") is False
    assert host_terminal.take_permit("", admin.user_id) is False
    p2 = host_terminal.issue_permit(admin.user_id)
    assert host_terminal.take_permit(p2, admin.user_id) is True
    assert host_terminal.take_permit(p2, admin.user_id) is False


def test_concurrency_slot_cap_and_resize_guard(isolated: Path):
    for _ in range(host_terminal.MAX_SESSIONS_PER_USER):
        assert host_terminal.acquire_slot("u-admin") is True
    assert host_terminal.acquire_slot("u-admin") is False
    host_terminal.release_slot("u-admin")
    assert host_terminal.acquire_slot("u-admin") is True
    # Malformed resize inputs must never raise
    host_terminal._resize_pty(-1, "bad", None)
    host_terminal._resize_pty(-1, 120, 40)


@pytest.mark.asyncio
async def test_authenticate_ws_enforces_sec16_page_key_origin_signin_hours_and_role(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    admin_sess = {
        "user_id": "u-admin",
        "username": "admin",
        "role_id": "admin",
        "scopes": ["*"],
        "is_stream_ticket": True,
    }
    monkeypatch.setattr(terminal, "validate_websocket_origin", lambda ws, is_cookie_auth: True)
    monkeypatch.setattr(terminal.page_key, "websocket_refused", lambda tok, is_cookie: False)
    monkeypatch.setattr(terminal, "websocket_held_back", _async_none)
    monkeypatch.setattr(terminal, "get_current_session", lambda tok: admin_sess if tok == "zst_ok" else None)

    # 1. Missing token -> None
    assert await terminal._authenticate_ws(FakeWebSocket()) is None  # type: ignore[arg-type]

    # 2. Long-lived session token in ?token= must be ignored (SEC-16 / ADR 0025)
    ws_long = FakeWebSocket(query_params={"token": "zks_long_lived_session"})
    assert await terminal._authenticate_ws(ws_long) is None  # type: ignore[arg-type]

    # 3. VM console ticket in query param rejected
    monkeypatch.setattr(terminal, "query_credential_allowed", lambda v: v if v.startswith(("zst_", "zct_")) else "")
    ws_zct = FakeWebSocket(query_params={"ticket": "zct_console"})
    assert await terminal._authenticate_ws(ws_zct) is None  # type: ignore[arg-type]

    # 4. Valid zst_ stream ticket accepted
    ws_ok = FakeWebSocket(query_params={"ticket": "zst_ok"})
    principal = await terminal._authenticate_ws(ws_ok)  # type: ignore[arg-type]
    assert isinstance(principal, AuthenticatedPrincipal)
    assert principal.user_id == "u-admin"

    # 5. Page-keyed cookie refused (ADR 0025)
    monkeypatch.setattr(terminal.page_key, "websocket_refused", lambda tok, is_cookie: is_cookie)
    ws_cookie = FakeWebSocket(cookies={"session_token": "zks_cookie"})
    assert await terminal._authenticate_ws(ws_cookie) is None  # type: ignore[arg-type]
    monkeypatch.setattr(terminal.page_key, "websocket_refused", lambda tok, is_cookie: False)

    # 6. Bad origin rejected
    monkeypatch.setattr(terminal, "validate_websocket_origin", lambda ws, is_cookie_auth: False)
    assert await terminal._authenticate_ws(ws_ok) is None  # type: ignore[arg-type]
    monkeypatch.setattr(terminal, "validate_websocket_origin", lambda ws, is_cookie_auth: True)

    # 7. Internal system token (is_system=True) rejected even with superadmin/*
    sys_sess = {"user_id": "sys", "username": "sys", "role_id": "superadmin", "scopes": ["*"], "is_system": True}
    monkeypatch.setattr(terminal, "get_current_session", lambda tok: sys_sess)
    assert await terminal._authenticate_ws(ws_ok) is None  # type: ignore[arg-type]

    # 8. signin_hours enforced: get_current_session returning None is NOT bypassed
    monkeypatch.setattr(terminal, "get_current_session", lambda tok: None)
    assert await terminal._authenticate_ws(ws_ok) is None  # type: ignore[arg-type]


async def _async_none(*_a: Any, **_kw: Any) -> None:
    return None


@pytest.mark.asyncio
async def test_websocket_host_terminal_gates_and_slot_before_permit(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    admin = _principal("*")
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "os")
    monkeypatch.setattr(terminal.runtime, "edition", lambda: "os")

    # Unauthorized -> closed 1008 without accept
    monkeypatch.setattr(terminal, "_authenticate_ws", _async_none)
    ws_unauth = FakeWebSocket()
    await terminal.websocket_host_terminal(ws_unauth)  # type: ignore[arg-type]
    assert ws_unauth.accepted is False
    assert ws_unauth.closed == [(1008, "Unauthorized")]

    # Held-back tuple forwarded cleanly
    async def _held_back(_ws: Any) -> tuple[int, str]:
        return (4401, "Change password first")

    monkeypatch.setattr(terminal, "_authenticate_ws", _held_back)
    ws_held = FakeWebSocket()
    await terminal.websocket_host_terminal(ws_held)  # type: ignore[arg-type]
    assert ws_held.closed == [(4401, "Change password first")]

    async def _authed(_ws: Any) -> AuthenticatedPrincipal:
        return admin

    monkeypatch.setattr(terminal, "_authenticate_ws", _authed)

    # Host shell disabled -> closed 1008
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "beside")
    ws_off = FakeWebSocket()
    await terminal.websocket_host_terminal(ws_off)  # type: ignore[arg-type]
    assert ws_off.closed[-1][0] == 1008

    # Slot cap checked BEFORE permit is consumed (permit stays valid!)
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "os")
    permit = host_terminal.issue_permit(admin.user_id)
    for _ in range(host_terminal.MAX_SESSIONS_PER_USER):
        assert host_terminal.acquire_slot(admin.user_id) is True
    ws_cap = FakeWebSocket(query_params={"permit": permit})
    await terminal.websocket_host_terminal(ws_cap)  # type: ignore[arg-type]
    assert ws_cap.closed[-1] == (1008, "Too many open host terminal tabs")
    # Free one slot and verify the same permit STILL opens a session and logs opened+closed
    host_terminal.release_slot(admin.user_id)
    events: list[str] = []
    monkeypatch.setattr(terminal, "log_security_event", lambda ev, *a, **kw: events.append(ev))

    async def _fake_stream(ws: Any, *, idle_timeout_seconds: int = 900) -> float:
        return 1.25

    monkeypatch.setattr(host_terminal, "stream_host_terminal", _fake_stream)
    ws_good = FakeWebSocket(query_params={"permit": permit})
    await terminal.websocket_host_terminal(ws_good)  # type: ignore[arg-type]
    assert ws_good.accepted is True
    assert events == ["terminal.host.opened", "terminal.host.closed"]

    # Invalid/reused permit closes 1008 and does NOT log opened/closed
    events.clear()
    ws_bad_permit = FakeWebSocket(query_params={"permit": permit})
    await terminal.websocket_host_terminal(ws_bad_permit)  # type: ignore[arg-type]
    assert ws_bad_permit.closed[-1][0] == 1008
    assert events == []


@pytest.mark.asyncio
async def test_stream_host_terminal_refuses_in_test_mode(isolated: Path):
    ws = FakeWebSocket()
    dur = await host_terminal.stream_host_terminal(ws)  # type: ignore[arg-type]
    assert dur == 0.0
    assert ws.sent and b"disabled in test mode" in ws.sent[0]
    assert ws.closed and ws.closed[0][0] == 1008


@pytest.mark.asyncio
async def test_stream_host_terminal_io_backpressure_resize_and_eof(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    """Verifies non-blocking PTY read/write, backpressure, malformed resize resilience, and EOF."""
    monkeypatch.setattr(host_terminal.settings, "test_mode", lambda: False)
    master_fd, slave_fd = os.openpty()
    os.set_blocking(master_fd, False)
    os.set_blocking(slave_fd, False)
    terminated: list[bool] = []

    class DummyProc:
        pid = 999999

        def poll(self) -> int | None:
            return 0

    monkeypatch.setattr(host_terminal, "_spawn_shell_pty", lambda: (master_fd, DummyProc()))
    monkeypatch.setattr(host_terminal, "_terminate_proc", lambda proc: terminated.append(True))

    # Exercise BlockingIOError retry in _write_pty
    orig_write = os.write
    calls = {"n": 0}

    def _flaky_write(fd: int, data: Any) -> int:
        if fd == master_fd and calls["n"] == 0:
            calls["n"] += 1
            raise BlockingIOError(errno.EAGAIN, "try again")
        return orig_write(fd, data)

    monkeypatch.setattr(os, "write", _flaky_write)

    ws = FakeWebSocket(
        incoming=[
            {"type": "websocket.receive", "text": '{"type":"resize","cols":"bad","rows":null}'},
            {"type": "websocket.receive", "text": '{"type":"resize","cols":120,"rows":40}'},
            {"type": "websocket.receive", "bytes": b"hello-pty\n"},
        ]
    )

    async def _driver() -> None:
        # Wait until client bytes arrive on slave_fd
        received = b""
        deadline = time.monotonic() + 2.0
        while b"hello-pty\n" not in received and time.monotonic() < deadline:
            try:
                received += os.read(slave_fd, 4096)
            except BlockingIOError:
                await asyncio.sleep(0.02)
        assert b"hello-pty\n" in received
        # Push burst output (> _HIGH_WATER chunks) then close slave_fd to signal EOF
        for i in range(140):
            while True:
                try:
                    os.write(slave_fd, f"line-{i:03d}\n".encode())
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.005)
        os.close(slave_fd)

    driver_task = asyncio.create_task(_driver())
    dur = await host_terminal.stream_host_terminal(ws, idle_timeout_seconds=60)  # type: ignore[arg-type]
    await driver_task

    joined = b"".join(ws.sent)
    assert b"line-000" in joined
    assert b"line-139" in joined
    assert dur >= 0.0
    assert terminated == [True]
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_stream_host_terminal_idle_timeout_and_spawn_error(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(host_terminal.settings, "test_mode", lambda: False)

    # Spawn failure closes with 1011
    def _fail_spawn() -> Any:
        raise OSError("no pty")

    monkeypatch.setattr(host_terminal, "_spawn_shell_pty", _fail_spawn)
    ws_err = FakeWebSocket()
    await host_terminal.stream_host_terminal(ws_err)  # type: ignore[arg-type]
    assert ws_err.closed and ws_err.closed[0][0] == 1011

    # Idle timeout closes cleanly
    master_fd, slave_fd = os.openpty()
    os.set_blocking(master_fd, False)

    class DummyProc:
        pid = 999998

        def poll(self) -> int | None:
            return 0

    monkeypatch.setattr(host_terminal, "_spawn_shell_pty", lambda: (master_fd, DummyProc()))
    monkeypatch.setattr(host_terminal, "_terminate_proc", lambda proc: None)
    monkeypatch.setattr(host_terminal, "_IDLE_POLL_SECONDS", 0.02)
    monkeypatch.setattr(host_terminal, "MIN_IDLE_TIMEOUT", 0)

    ws_idle = FakeWebSocket()
    try:
        await host_terminal.stream_host_terminal(ws_idle, idle_timeout_seconds=0)  # type: ignore[arg-type]
    finally:
        os.close(slave_fd)
    assert any(b"inactivity timeout" in chunk for chunk in ws_idle.sent)
    assert any(reason == "Idle timeout" for _code, reason in ws_idle.closed)
