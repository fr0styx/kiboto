"""Tests for backend.services.host_terminal and backend.api.terminal (Wave 1: Terminal app)."""

from __future__ import annotations

import asyncio
import contextlib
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
from backend.api import elevation_auth, terminal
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
        elevation_auth,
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

    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code: None)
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


# ---- Saved Command Snippets & Container Shell Hardening Tests ----


def test_terminal_snippets_service_crud_isolation_and_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.services import terminal_snippets

    monkeypatch.setattr(terminal_snippets, "DATA_DIR", str(tmp_path))

    # Traversal-like user ID stays confined inside terminal_snippets/ with strict permissions
    tricky_path = terminal_snippets.user_snippets_path("../../etc/passwd")
    assert tricky_path.startswith(str((tmp_path / "terminal_snippets").resolve()) + os.sep)
    assert (os.stat(tmp_path / "terminal_snippets").st_mode & 0o777) == 0o700

    # Empty user ID refused
    with pytest.raises(ValueError, match="User ID"):
        terminal_snippets.safe_user_id("   ")

    # Create, list, update, delete with per-user isolation
    s1 = terminal_snippets.create_snippet("u-alice", "Tail syslog", "journalctl -n 50", "host")
    assert s1["title"] == "Tail syslog"
    assert s1["cmd"] == "journalctl -n 50"
    assert s1["scope"] == "host"
    alice_path = terminal_snippets.user_snippets_path("u-alice")
    assert (os.stat(alice_path).st_mode & 0o777) == 0o600

    assert terminal_snippets.list_snippets("u-bob") == []
    assert len(terminal_snippets.list_snippets("u-alice")) == 1

    updated = terminal_snippets.update_snippet("u-alice", s1["id"], "Tail kernel", "dmesg | tail -n 20\r\n", "both")
    assert updated["title"] == "Tail kernel"
    assert updated["cmd"] == "dmesg | tail -n 20\n"
    assert updated["scope"] == "both"

    with pytest.raises(KeyError):
        terminal_snippets.update_snippet("u-bob", s1["id"], "Steal", "id", "both")

    assert terminal_snippets.delete_snippet("u-bob", s1["id"]) is False
    assert terminal_snippets.delete_snippet("u-alice", s1["id"]) is True
    assert terminal_snippets.list_snippets("u-alice") == []

    # Validation edge cases
    with pytest.raises(ValueError, match="title"):
        terminal_snippets.create_snippet("u-alice", "", "ls", "both")
    with pytest.raises(ValueError, match="control"):
        terminal_snippets.create_snippet("u-alice", "Bad\nTitle", "ls", "both")
    with pytest.raises(ValueError, match="NUL"):
        terminal_snippets.create_snippet("u-alice", "Bad cmd", "echo \x00", "both")
    with pytest.raises(ValueError, match="command"):
        terminal_snippets.create_snippet("u-alice", "Long", "x" * 1001, "both")
    with pytest.raises(ValueError, match="scope"):
        terminal_snippets.create_snippet("u-alice", "Scope", "ls", "invalid")
    with pytest.raises(ValueError, match="snippet ID"):
        terminal_snippets.delete_snippet("u-alice", "../escape")

    # Max 50 snippets cap
    for idx in range(terminal_snippets.MAX_SNIPPETS_PER_USER):
        terminal_snippets.create_snippet("u-cap", f"Cmd {idx}", f"echo {idx}", "both")
    with pytest.raises(terminal_snippets.SnippetLimitError):
        terminal_snippets.create_snippet("u-cap", "Overflow", "echo 51", "both")

    # Corrupt JSON file falls back safely to empty list
    bad_path = terminal_snippets.user_snippets_path("u-corrupt")
    Path(bad_path).write_text("{not-json", encoding="utf-8")
    assert terminal_snippets.list_snippets("u-corrupt") == []


@pytest.mark.asyncio
async def test_terminal_snippets_api_crud_auth_and_audit(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.services import terminal_snippets

    monkeypatch.setattr(terminal_snippets, "DATA_DIR", str(isolated))
    audit_events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        terminal,
        "log_security_event",
        lambda event, status, **kw: audit_events.append((event, kw.get("details") or {})),
    )

    admin = _principal("*")
    member = _principal("system:config", username="bob", role="member")
    api_tok = _principal("*", is_api_token=True)

    # Non-admin & API tokens blocked
    with pytest.raises(HTTPException) as exc_mem:
        await terminal.get_terminal_snippets(member)
    assert exc_mem.value.status_code == 403
    with pytest.raises(ApiError) as exc_tok:
        await terminal.get_terminal_snippets(api_tok)
    assert exc_tok.value.status_code == 403

    # Empty initially
    res0 = await terminal.get_terminal_snippets(admin)
    assert res0.snippets == []
    assert res0.max_snippets == 50

    # Create
    secret_cmd = "echo super_secret_token_never_logged"
    created = await terminal.post_terminal_snippet(
        terminal.TerminalSnippetRequest(title="Check status", cmd=secret_cmd, scope="container"),
        admin,
    )
    assert created.title == "Check status"
    assert created.cmd == secret_cmd
    assert audit_events[-1][0] == "terminal.snippets.updated"
    assert audit_events[-1][1]["action"] == "create"
    assert secret_cmd not in str(audit_events[-1][1])

    # Invalid create returns 400
    with pytest.raises(HTTPException) as exc_bad:
        await terminal.post_terminal_snippet(
            terminal.TerminalSnippetRequest(title="Bad", cmd="a\x00b", scope="both"),
            admin,
        )
    assert exc_bad.value.status_code == 400

    # Update
    updated = await terminal.put_terminal_snippet(
        created.id,
        terminal.TerminalSnippetRequest(title="Check updated", cmd="uname -a", scope="host"),
        admin,
    )
    assert updated.title == "Check updated"
    assert updated.scope == "host"
    assert audit_events[-1][1]["action"] == "update"
    assert "uname" not in str(audit_events[-1][1])

    # Update missing -> 404; invalid id -> 400
    with pytest.raises(HTTPException) as exc_nf:
        await terminal.put_terminal_snippet(
            "missing123",
            terminal.TerminalSnippetRequest(title="X", cmd="id", scope="both"),
            admin,
        )
    assert exc_nf.value.status_code == 404
    with pytest.raises(HTTPException) as exc_bad_id:
        await terminal.put_terminal_snippet(
            "../bad",
            terminal.TerminalSnippetRequest(title="X", cmd="id", scope="both"),
            admin,
        )
    assert exc_bad_id.value.status_code == 400

    # Delete
    deleted = await terminal.delete_terminal_snippet(created.id, admin)
    assert deleted.deleted is True
    assert deleted.id == created.id
    assert audit_events[-1][1]["action"] == "delete"

    # Delete missing -> 404; invalid id -> 400
    with pytest.raises(HTTPException) as exc_del_nf:
        await terminal.delete_terminal_snippet(created.id, admin)
    assert exc_del_nf.value.status_code == 404
    with pytest.raises(HTTPException) as exc_del_bad:
        await terminal.delete_terminal_snippet("bad/id", admin)
    assert exc_del_bad.value.status_code == 400


@pytest.mark.asyncio
async def test_docker_terminal_shell_and_user_validation_and_exec_payload(monkeypatch: pytest.MonkeyPatch):
    from backend.api import docker as docker_api
    from backend.services import docker_terminal, terminal_gate

    # Validation unit checks
    assert docker_terminal.validate_container_shell(None) == "/bin/sh"
    assert docker_terminal.validate_container_shell("") == "/bin/sh"
    for sh in ("/bin/sh", "/bin/bash", "/bin/ash", "/bin/zsh"):
        assert docker_terminal.validate_container_shell(sh) == sh
    for bad_sh in ("/bin/rm", "/usr/bin/python3", "/bin/sh -c id", "bash"):
        with pytest.raises(ValueError, match="Unsupported container shell"):
            docker_terminal.validate_container_shell(bad_sh)

    assert docker_terminal.validate_container_user(None) == ""
    assert docker_terminal.validate_container_user("") == ""
    assert docker_terminal.validate_container_user("root") == "root"
    assert docker_terminal.validate_container_user("1000:1000") == "1000:1000"
    assert docker_terminal.validate_container_user("app.user_1-2") == "app.user_1-2"
    for bad_user in ("root;id", "user name", "a" * 65, "../root"):
        with pytest.raises(ValueError, match="Invalid container user"):
            docker_terminal.validate_container_user(bad_user)

    # _docker_create_exec includes User only when non-empty
    captured_reqs: list[bytes] = []

    class FakeReader:
        async def read(self, _n: int = 4096) -> bytes:
            return b'HTTP/1.1 201 Created\r\n\r\n{"Id":"exec-123"}'

    class FakeWriter:
        def write(self, data: bytes) -> None:
            captured_reqs.append(data)

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def fake_open_unix(_path: str):
        return FakeReader(), FakeWriter()

    monkeypatch.setattr(docker_terminal.asyncio, "open_unix_connection", fake_open_unix)
    eid1 = await docker_terminal._docker_create_exec("abc123", "/bin/ash", user="")
    assert eid1 == "exec-123"
    assert b'"Cmd": ["/bin/ash"]' in captured_reqs[-1]
    assert b'"User"' not in captured_reqs[-1]

    eid2 = await docker_terminal._docker_create_exec("abc123", "/bin/zsh", user="1000:1000")
    assert eid2 == "exec-123"
    assert b'"Cmd": ["/bin/zsh"]' in captured_reqs[-1]
    assert b'"User": "1000:1000"' in captured_reqs[-1]

    # websocket_docker_terminal rejects invalid shell & invalid user BEFORE accept with 1008
    admin = _principal("containers:exec", "containers:manage")

    async def fake_auth(_ws: Any, _scopes: Any = ()) -> Any:
        return admin

    monkeypatch.setattr(docker_api, "_authenticate_ws", fake_auth)
    monkeypatch.setattr(terminal_gate, "needs_permit", lambda cid, p: (False, []))

    ws_bad_shell = FakeWebSocket(query_params={"shell": "/bin/evil"})
    await docker_api.websocket_docker_terminal(ws_bad_shell, "abc123")  # type: ignore[arg-type]
    assert ws_bad_shell.accepted is False
    assert ws_bad_shell.closed == [(1008, "Unsupported container shell")]

    ws_bad_user = FakeWebSocket(query_params={"shell": "/bin/sh", "user": "root;rm"})
    await docker_api.websocket_docker_terminal(ws_bad_user, "abc123")  # type: ignore[arg-type]
    assert ws_bad_user.accepted is False
    assert ws_bad_user.closed == [(1008, "Invalid container user")]

    # Valid shell + user passes through, logs shell & user in security event, and streams
    logged: list[dict[str, Any]] = []
    streamed: list[tuple[str, str, str]] = []

    import backend.users_db as users_db

    monkeypatch.setattr(users_db, "log_security_event", lambda ev, st, **kw: logged.append({"ev": ev, **kw}))

    async def fake_stream(ws: Any, cid: str, shell: str = "/bin/sh", user: str = "") -> None:
        streamed.append((cid, shell, user))

    monkeypatch.setattr(docker_terminal, "stream_container_terminal", fake_stream)
    ws_ok = FakeWebSocket(query_params={"shell": "/bin/bash", "user": "1000:1000"})
    await docker_api.websocket_docker_terminal(ws_ok, "abc123")  # type: ignore[arg-type]
    assert ws_ok.accepted is True
    assert streamed == [("abc123", "/bin/bash", "1000:1000")]
    assert logged[-1]["ev"] == "container.terminal"
    assert logged[-1]["details"] == {"container": "abc123", "shell": "/bin/bash", "user": "1000:1000"}


@pytest.mark.asyncio
async def test_stream_container_terminal_fallback_preserves_user(monkeypatch: pytest.MonkeyPatch):
    from backend.services import docker_terminal

    # Socket missing -> sends error and closes 1011
    monkeypatch.setattr(docker_terminal.os.path, "exists", lambda _p: False)
    ws_nosock = FakeWebSocket()
    sent_text: list[str] = []

    async def send_text_nosock(t: str) -> None:
        sent_text.append(t)

    ws_nosock.send_text = send_text_nosock  # type: ignore[attr-defined]
    await docker_terminal.stream_container_terminal(ws_nosock, "abc123", shell="/bin/zsh", user="1000:1000")  # type: ignore[arg-type]
    assert ws_nosock.closed == [(1011, "Docker socket unavailable")]

    # Fallback from /bin/zsh to /bin/sh preserves user
    monkeypatch.setattr(docker_terminal.os.path, "exists", lambda _p: True)
    calls: list[tuple[str, str, str]] = []

    async def fake_create_exec(cid: str, shell: str = "/bin/sh", user: str = "") -> str | None:
        calls.append((cid, shell, user))
        return None

    monkeypatch.setattr(docker_terminal, "_docker_create_exec", fake_create_exec)
    ws_fb = FakeWebSocket()
    ws_fb.send_text = send_text_nosock  # type: ignore[attr-defined]
    await docker_terminal.stream_container_terminal(ws_fb, "abc123", shell="/bin/zsh", user="1000:1000")  # type: ignore[arg-type]
    assert calls == [("abc123", "/bin/zsh", "1000:1000"), ("abc123", "/bin/sh", "1000:1000")]
    assert ws_fb.closed == [(1011, "Exec creation failed")]


@pytest.mark.asyncio
async def test_review_regressions_snippet_id_strictness_and_user_compat(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    from backend.api import docker as docker_api
    from backend.services import docker_terminal, terminal_gate, terminal_snippets

    monkeypatch.setattr(terminal_snippets, "DATA_DIR", str(isolated))

    # Strict snippet ID validation rejects leading/trailing whitespace & newlines (no .strip())
    for bad_id in ("abc\n", "\nabc\n", " abc", "abc ", ""):
        with pytest.raises(ValueError, match="Invalid snippet ID"):
            terminal_snippets.validate_snippet_id(bad_id)

    admin = _principal("*")
    with pytest.raises(HTTPException) as exc_nl:
        await terminal.delete_terminal_snippet("abc123\n", admin)
    assert exc_nl.value.status_code == 400

    # Corrupt non-integer timestamps in stored JSON do not crash list_snippets or update_snippet
    spath = terminal_snippets.user_snippets_path("u-ts")
    Path(spath).write_text(
        '{"version":1,"snippets":[{"id":"ok1","title":"T","cmd":"ls","scope":"both","created_at":"bad","updated_at":null}]}',
        encoding="utf-8",
    )
    items = terminal_snippets.list_snippets("u-ts")
    assert len(items) == 1
    assert items[0]["created_at"] == 0
    upd = terminal_snippets.update_snippet("u-ts", "ok1", "T2", "pwd", "both")
    assert upd["created_at"] > 0

    # Tightened container user regex rejects :::, leading -, extra colons, and trailing newline
    for bad_u in (":::", "-root", "1000:-1000", "root:staff:extra", "root\n"):
        with pytest.raises(ValueError, match="Invalid container user"):
            docker_terminal.validate_container_user(bad_u)

    # Empty user calls stream_container_terminal WITHOUT user= kwarg (compat with 3-arg monkeypatches)
    docker_admin = _principal("containers:exec", "containers:manage")

    async def fake_auth(_ws: Any, _scopes: Any = ()) -> Any:
        return docker_admin

    monkeypatch.setattr(docker_api, "_authenticate_ws", fake_auth)
    monkeypatch.setattr(terminal_gate, "needs_permit", lambda cid, p: (False, []))
    import backend.users_db as users_db

    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **kw: None)

    seen: list[tuple[str, str]] = []

    async def three_arg_stream(ws: Any, cid: str, shell: str = "/bin/sh") -> None:
        seen.append((cid, shell))

    monkeypatch.setattr(docker_terminal, "stream_container_terminal", three_arg_stream)
    ws_no_user = FakeWebSocket(query_params={"shell": "/bin/sh"})
    await docker_api.websocket_docker_terminal(ws_no_user, "web1")  # type: ignore[arg-type]
    assert seen == [("web1", "/bin/sh")]


@pytest.mark.asyncio
async def test_docker_ws_auth_no_fallback_and_alpine_idle_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from backend import auth, page_key, users_db
    from backend.api import docker as docker_api
    from backend.api import terminal as term_api
    from backend.services import docker_terminal

    # 1. docker._authenticate_ws never falls back to validate_user_session or validate_scoped_api_token
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda *a, **kw: True)
    monkeypatch.setattr(page_key, "websocket_refused", lambda *a, **kw: False)
    monkeypatch.setattr(auth, "get_current_session", lambda _tok: None)
    monkeypatch.setattr(
        users_db,
        "validate_user_session",
        lambda _tok: pytest.fail("must not fall back to validate_user_session"),
    )
    monkeypatch.setattr(
        users_db,
        "validate_scoped_api_token",
        lambda _tok: pytest.fail("must not fall back to validate_scoped_api_token"),
    )
    ws_denied = FakeWebSocket(query_params={"ticket": "zst_expired"})
    assert await docker_api._authenticate_ws(ws_denied, ("containers:exec",)) is None  # type: ignore[arg-type]

    # 2. auto shell mode validates and uses /bin/sh -c fallback command
    assert docker_terminal.validate_container_shell("auto") == "auto"

    # 3. Alpine missing-shell fallback & idle timeout on non-kept container terminal
    monkeypatch.setattr(docker_terminal.os.path, "exists", lambda _p: True)
    created_shells: list[str] = []

    async def fake_create(cid: str, shell: str = "/bin/sh", user: str = "") -> str | None:
        created_shells.append(shell)
        return f"exec-{len(created_shells)}"

    class FakeReader:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = list(chunks)

        async def read(self, _n: int = 4096) -> bytes:
            if self._chunks:
                return self._chunks.pop(0)
            await asyncio.sleep(5)
            return b""

    class FakeWriter:
        def write(self, _d: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    hijack_calls = 0

    async def fake_open_unix(_path: str):
        nonlocal hijack_calls
        hijack_calls += 1
        if hijack_calls == 1:
            # Simulate Alpine container where /bin/bash does not exist
            return FakeReader(
                [b"HTTP/1.1 101 UPGRADED\r\n\r\nOCI runtime exec failed: stat /bin/bash: no such file or directory"]
            ), FakeWriter()
        return FakeReader([b"HTTP/1.1 101 UPGRADED\r\n\r\n# "]), FakeWriter()

    monkeypatch.setattr(docker_terminal, "_docker_create_exec", fake_create)
    monkeypatch.setattr(docker_terminal.asyncio, "open_unix_connection", fake_open_unix)

    sent_bytes: list[bytes] = []
    sent_texts: list[str] = []

    ws_idle = FakeWebSocket()

    async def send_b(b: bytes) -> None:
        sent_bytes.append(b)

    async def send_t(t: str) -> None:
        sent_texts.append(t)

    async def slow_recv() -> dict[str, Any]:
        await asyncio.sleep(5)
        return {"type": "websocket.disconnect"}

    ws_idle.send_bytes = send_b  # type: ignore[attr-defined]
    ws_idle.send_text = send_t  # type: ignore[attr-defined]
    ws_idle.receive = slow_recv  # type: ignore[attr-defined]

    await docker_terminal.stream_container_terminal(
        ws_idle,  # type: ignore[arg-type]
        "alpine1",
        shell="/bin/bash",
        idle_timeout_seconds=1,
    )
    assert created_shells == ["/bin/bash", "/bin/sh"]
    assert sent_bytes == [b"# "]
    assert any("inactivity" in t for t in sent_texts)
    assert ws_idle.closed == [(4000, "Idle timeout")]

    # 4. _safe_cwd validates directories inside ALLOWED_BROWSE_ROOTS
    from backend.services import path_access

    sub = tmp_path / "proj"
    sub.mkdir()
    monkeypatch.setattr(path_access, "ALLOWED_BROWSE_ROOTS", (str(tmp_path),))
    assert term_api._safe_cwd(str(sub)) == str(sub.resolve())
    assert term_api._safe_cwd("/etc/passwd") == ""
    assert term_api._safe_cwd("") == ""


@pytest.mark.asyncio
async def test_host_pty_coalesces_burst_and_preserves_order():
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    sent: list[bytes] = []

    class BurstWS:
        async def send_bytes(self, data: bytes) -> None:
            sent.append(data)

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

    expected_parts = [f"line-{i:03d}: output payload\r\n".encode() for i in range(25)]
    expected = b"".join(expected_parts)

    async def writer() -> None:
        for part in expected_parts:
            os.write(w_fd, part)
            await asyncio.sleep(0)
        os.close(w_fd)

    try:
        wt = asyncio.create_task(writer())
        await host_terminal.stream_pty(BurstWS(), r_fd, idle_timeout_seconds=60)  # type: ignore[arg-type]
        await wt
    finally:
        with contextlib.suppress(OSError):
            os.close(r_fd)
        with contextlib.suppress(OSError):
            os.close(w_fd)

    assert b"".join(sent) == expected
    assert len(sent) < len(expected_parts)


@pytest.mark.asyncio
async def test_host_pty_flushes_immediately_at_coalesce_cap():
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    sent: list[bytes] = []

    class CapWS:
        async def send_bytes(self, data: bytes) -> None:
            sent.append(data)

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

    # Write 40 KiB (> 16 KiB coalesce cap) and close
    payload = b"A" * (40 * 1024)

    async def writer() -> None:
        mv = memoryview(payload)
        off = 0
        while off < len(payload):
            n = os.write(w_fd, mv[off : off + 4096])
            off += n
            await asyncio.sleep(0)
        os.close(w_fd)

    try:
        wt = asyncio.create_task(writer())
        await host_terminal.stream_pty(CapWS(), r_fd, idle_timeout_seconds=60)  # type: ignore[arg-type]
        await wt
    finally:
        with contextlib.suppress(OSError):
            os.close(r_fd)
        with contextlib.suppress(OSError):
            os.close(w_fd)

    assert b"".join(sent) == payload
    assert 2 <= len(sent) <= 4


@pytest.mark.asyncio
async def test_docker_terminal_coalesces_burst_output(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from backend.services import docker_terminal

    sock = tmp_path / "docker.sock"
    sock.write_text("")
    monkeypatch.setattr(docker_terminal, "docker_sock", lambda: str(sock))

    chunks = [f"docker-log-{i:02d}\n".encode() for i in range(16)]
    expected = b"".join(chunks)

    class BurstReader:
        def __init__(self, items: list[bytes]) -> None:
            self._items = list(items)

        async def read(self, _n: int = 4096) -> bytes:
            if self._items:
                return self._items.pop(0)
            return b""

    class DummyWriter:
        def write(self, _d: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def fake_open(_cid: str, _shell: str, _user: str):
        return BurstReader(chunks), DummyWriter(), "exec-burst", b""

    monkeypatch.setattr(docker_terminal, "_open_with_fallback", fake_open)

    sent: list[bytes] = []

    class DummyWS:
        async def send_bytes(self, data: bytes) -> None:
            sent.append(data)

        async def send_text(self, _text: str) -> None:
            return None

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

    await docker_terminal.stream_container_terminal(
        DummyWS(),  # type: ignore[arg-type]
        "cid1",
        shell="/bin/sh",
        idle_timeout_seconds=10,
    )
    assert b"".join(sent) == expected
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_host_pty_flushes_single_keystroke_after_coalesce_timeout():
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    sent: list[bytes] = []
    got_first = asyncio.Event()

    class QuietWS:
        async def send_bytes(self, data: bytes) -> None:
            sent.append(data)
            got_first.set()

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

    try:
        task = asyncio.create_task(host_terminal.stream_pty(QuietWS(), r_fd, idle_timeout_seconds=60))  # type: ignore[arg-type]
        os.write(w_fd, b"k")
        # Single keystroke without EOF must flush promptly via the 6 ms coalesce timeout
        await asyncio.wait_for(got_first.wait(), timeout=0.5)
        assert sent == [b"k"]
        os.close(w_fd)
        await asyncio.wait_for(task, timeout=1.0)
    finally:
        with contextlib.suppress(OSError):
            os.close(r_fd)
        with contextlib.suppress(OSError):
            os.close(w_fd)


@pytest.mark.asyncio
async def test_docker_terminal_flushes_single_keystroke_after_coalesce_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    from backend.services import docker_terminal

    sock = tmp_path / "docker.sock"
    sock.write_text("")
    monkeypatch.setattr(docker_terminal, "docker_sock", lambda: str(sock))

    queue: asyncio.Queue[bytes] = asyncio.Queue()
    queue.put_nowait(b"z")

    class QuietReader:
        async def read(self, _n: int = 4096) -> bytes:
            return await queue.get()

    class DummyWriter:
        def write(self, _d: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def fake_open(_cid: str, _shell: str, _user: str):
        return QuietReader(), DummyWriter(), "exec-quiet", b""

    monkeypatch.setattr(docker_terminal, "_open_with_fallback", fake_open)

    sent: list[bytes] = []
    got_first = asyncio.Event()

    class QuietWS:
        async def send_bytes(self, data: bytes) -> None:
            sent.append(data)
            got_first.set()

        async def send_text(self, _text: str) -> None:
            return None

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

    task = asyncio.create_task(
        docker_terminal.stream_container_terminal(QuietWS(), "cid-quiet", shell="/bin/sh", idle_timeout_seconds=10)  # type: ignore[arg-type]
    )
    await asyncio.wait_for(got_first.wait(), timeout=0.5)
    assert sent == [b"z"]
    queue.put_nowait(b"")
    await asyncio.wait_for(task, timeout=1.0)
