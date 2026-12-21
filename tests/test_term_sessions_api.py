"""Terminal sessions that keep running after their tab closes: the routes (backend/api/terminal.py, docker.py)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.responses import JSONResponse

from backend.api import docker as docker_api
from backend.api import elevation_auth, terminal
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import host_terminal, term_sessions, terminal_gate
from backend.services.term_sessions import Broker


def _principal(user: str = "sam", *scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {"user_id": f"u-{user}", "username": user, "role_id": "admin", "scopes": list(scopes or ("*",))}
    )


class FakeHolder:
    name = "pty"
    survives_restart = False

    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.closed = False
        self.on_output: Any = None

    async def start(self, cols: int, rows: int, on_output: Any, on_exit: Any) -> None:
        self.on_output = on_output

    async def write(self, data: bytes) -> bool:
        self.written.append(data)
        return True

    async def resize(self, cols: int, rows: int) -> None:
        return None

    def foreground(self) -> tuple[bool, str]:
        return True, ""

    async def close(self) -> None:
        self.closed = True


class FakeWS:
    def __init__(self, query: dict[str, str] | None = None, cookies: dict[str, str] | None = None) -> None:
        self.query_params = query or {}
        self.cookies = cookies or {}
        self.headers: dict[str, str] = {}
        self.client = SimpleNamespace(host="192.0.2.20")
        self.accepted = False
        self.frames: list[Any] = []
        self.closed: list[tuple[int, str]] = []
        self.incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))

    async def send_bytes(self, data: bytes) -> None:
        self.frames.append(bytes(data))

    async def receive(self) -> dict[str, Any]:
        return await self.incoming.get()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed.append((code, reason))
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": code})

    def note(self, kind: str) -> dict[str, Any]:
        return next(f for f in self.frames if isinstance(f, dict) and f.get("type") == kind)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(term_sessions, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(host_terminal.runtime, "edition", lambda: "os")
    host_terminal._permits.clear()
    host_terminal._active_counts.clear()
    terminal_gate.clear()
    events: list[tuple[str, dict[str, Any]]] = []

    def log(event: str, status: str, **kw: Any) -> None:
        events.append((event, kw.get("details") or {}))

    monkeypatch.setattr(terminal, "log_security_event", log)
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda p: False)
    audit: list[tuple[str, str, dict[str, Any]]] = []

    async def record(event: str, actor_id: str, actor_name: str, ip: str, details: dict[str, Any]) -> None:
        audit.append((event, actor_id, details))

    brk = Broker(audit=record, owner_ok=lambda uid: True, signed_in=lambda t: False)
    term_sessions.reset_for_tests(brk)
    holders: list[FakeHolder] = []

    def new_holder(*_a: Any, **_kw: Any) -> FakeHolder:
        holders.append(FakeHolder())
        return holders[-1]

    monkeypatch.setattr(term_sessions, "make_host_holder", new_holder)
    monkeypatch.setattr(term_sessions, "make_app_holder", new_holder)
    sam = _principal("sam")

    async def authed(_ws: Any) -> AuthenticatedPrincipal:
        return env_state["who"]

    env_state: dict[str, Any] = {"who": sam}
    monkeypatch.setattr(terminal, "_authenticate_ws", authed)
    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code: None)
    return {"broker": brk, "events": events, "audit": audit, "holders": holders, "state": env_state, "sam": sam}


async def _keep_on(sam: AuthenticatedPrincipal) -> None:
    await terminal.put_terminal_settings(
        terminal.TerminalSettingsRequest(keep_sessions=True, current_password="pw"), sam
    )


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


async def _shown(ws: FakeWS) -> None:
    """Waits (threads included) until the screen got its resume token or was closed; raises after 5 s."""
    for _ in range(500):
        if ws.closed or any(isinstance(f, dict) and f.get("type") == "resume" for f in ws.frames):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"the screen never opened: {ws.frames} {ws.closed}")


async def _open_host(env: dict[str, Any], **query: str) -> tuple[FakeWS, asyncio.Task[None]]:
    permit = host_terminal.issue_permit(env["state"]["who"].user_id)
    ws = FakeWS({"keep": "1", "permit": permit, **query}, cookies={"session_token": "tok-sam"})
    task = asyncio.create_task(terminal.websocket_host_terminal(ws))  # type: ignore[arg-type]
    await _shown(ws)
    return ws, task


async def test_keeping_is_off_by_default_and_turning_it_on_needs_the_password(env: dict[str, Any]):
    sam = env["sam"]
    targets = await terminal.get_terminal_targets(sam)
    assert (targets.keep_sessions, targets.background_limit_seconds, targets.keep_survives_restart) == (
        False,
        28800,
        False,
    )
    resp = await terminal.put_terminal_settings(terminal.TerminalSettingsRequest(keep_sessions=True), sam)
    assert isinstance(resp, JSONResponse) and resp.status_code == 409
    assert b"Keeping sessions running" in resp.body
    with pytest.raises(ApiError) as err:
        await terminal.put_terminal_settings(terminal.TerminalSettingsRequest(background_limit_seconds=60), sam)
    assert err.value.status_code == 400
    saved = await terminal.put_terminal_settings(
        terminal.TerminalSettingsRequest(keep_sessions=True, background_limit_seconds=86400, current_password="pw"), sam
    )
    assert (saved.keep_sessions, saved.background_limit_seconds, saved.host_shell_enabled) == (True, 86400, True)
    assert env["events"][-1] == (
        "terminal.settings.updated",
        {
            "host_shell_enabled": True,
            "idle_timeout_seconds": 900,
            "keep_sessions": True,
            "background_limit_seconds": 86400,
        },
    )
    assert "pw" not in json.dumps(env["events"])
    # changing only the idle time leaves keeping as it was, and needs no password
    again = await terminal.put_terminal_settings(terminal.TerminalSettingsRequest(idle_timeout_seconds=600), sam)
    assert (again.keep_sessions, again.idle_timeout_seconds) == (True, 600)
    assert env["events"][-1][1] == {"host_shell_enabled": True, "idle_timeout_seconds": 600}
    targets = await terminal.get_terminal_targets(sam)
    assert targets.keep_sessions is True and targets.background_limit_seconds == 86400


async def test_turning_keeping_or_the_host_shell_off_ends_their_sessions(env: dict[str, Any]):
    sam, brk = env["sam"], env["broker"]
    await _keep_on(sam)
    host = await brk.create(owner_id=sam.user_id, owner_name="sam", kind="host", holder=FakeHolder())
    app = await brk.create(owner_id=sam.user_id, owner_name="sam", kind="container", holder=FakeHolder())
    await terminal.put_terminal_settings(terminal.TerminalSettingsRequest(host_shell_enabled=False), sam)
    assert brk.get(host.id) is None and brk.get(app.id) is not None

    def reasons() -> dict[str, str]:
        return {e["id"]: e["reason"] for e in brk.ended}

    assert reasons() == {host.id: "host_shell_off"}
    await terminal.put_terminal_settings(terminal.TerminalSettingsRequest(keep_sessions=False), sam)
    assert brk.get(app.id) is None and reasons() == {host.id: "host_shell_off", app.id: "keeping_off"}


async def test_kept_host_shell_opens_with_a_permit_and_runs_on_after_the_tab_closes(env: dict[str, Any]):
    sam, brk = env["sam"], env["broker"]
    await _keep_on(sam)
    ws, task = await _open_host(env, name="nightly")
    assert ws.accepted and ws.note("session")["name"] == "nightly"
    sid = ws.note("session")["id"]
    holder = env["holders"][0]
    holder.on_output(b"MARKER-7\r\n")
    ws.incoming.put_nowait({"type": "websocket.receive", "bytes": b"echo hi\r"})
    await _settle()
    assert holder.written == [b"echo hi\r"]
    ws.incoming.put_nowait({"type": "websocket.disconnect", "code": 1001})
    await task
    assert brk.get(sid) is not None and not holder.closed  # still running
    listing = await terminal.get_terminal_sessions(sam)
    assert [r.id for r in listing.sessions] == [sid] and listing.sessions[0].viewers == 0
    token = ws.note("resume")["token"]
    started = [a for a in env["audit"] if a[0] == "terminal.session.started"][0]
    assert started[2] == {"sid": sid, "kind": "host", "app": "", "holder": "pty"}
    assert token not in json.dumps(env["audit"]) and ws.query_params["permit"] not in json.dumps(env["audit"])

    # the same tab comes back with its resume token, no password
    back = FakeWS({"resume": token})
    t2 = asyncio.create_task(terminal.websocket_terminal_session(back, sid))  # type: ignore[arg-type]
    await _shown(back)
    assert back.accepted and b"MARKER-7" in b"".join(f for f in back.frames if isinstance(f, bytes))
    assert ("terminal.session.attached", sam.user_id, {"sid": sid, "via": "resume"}) in env["audit"]
    back.incoming.put_nowait({"type": "websocket.disconnect", "code": 1006})
    await t2

    # another tab: the resume token is used up, so the password (a permit) is needed
    again = FakeWS({"resume": token})
    await terminal.websocket_terminal_session(again, sid)  # type: ignore[arg-type]
    assert again.closed == [(1008, "An administrator's password is needed to open this session")]
    fresh = FakeWS({"permit": host_terminal.issue_permit(sam.user_id)})
    t3 = asyncio.create_task(terminal.websocket_terminal_session(fresh, sid))  # type: ignore[arg-type]
    await _shown(fresh)
    assert fresh.accepted and fresh.note("session")["id"] == sid
    ended = await terminal.delete_terminal_session(sid, sam)
    assert ended.ended is True
    await t3
    assert brk.ended[0]["reason"] == "ended_by_owner" and holder.closed


async def test_kept_host_refusals_keep_the_permit(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    sam, brk = env["sam"], env["broker"]
    await _keep_on(sam)
    no_permit = FakeWS({"keep": "1"})
    await terminal.websocket_host_terminal(no_permit)  # type: ignore[arg-type]
    assert no_permit.closed == [(1008, "An administrator's password is needed for a host shell")]
    permit = host_terminal.issue_permit(sam.user_id)
    bad_name = FakeWS({"keep": "1", "permit": permit, "name": "\x1b]0;x"})
    await terminal.websocket_host_terminal(bad_name)  # type: ignore[arg-type]
    assert bad_name.closed[0][0] == 1008 and "control" in bad_name.closed[0][1]
    for _ in range(term_sessions.MAX_HOST_PER_ADMIN):
        await brk.create(owner_id=sam.user_id, owner_name="sam", kind="host", holder=FakeHolder())
    full = FakeWS({"keep": "1", "permit": permit})
    await terminal.websocket_host_terminal(full)  # type: ignore[arg-type]
    assert "host sessions running" in full.closed[0][1]
    assert host_terminal.take_permit(permit, sam.user_id) is True  # never used up by a refusal
    await brk.end_all("keeping_off")
    monkeypatch.setattr(term_sessions, "attach_allowed", lambda uid, ip: False)
    busy = FakeWS({"keep": "1", "permit": host_terminal.issue_permit(sam.user_id)})
    await terminal.websocket_host_terminal(busy)  # type: ignore[arg-type]
    assert "Too many" in busy.closed[0][1]


async def test_keep_asked_while_keeping_is_off_opens_todays_shell(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    streamed: list[int] = []

    async def fake_stream(ws: Any, *, idle_timeout_seconds: int = 900) -> float:
        streamed.append(idle_timeout_seconds)
        return 0.5

    monkeypatch.setattr(host_terminal, "stream_host_terminal", fake_stream)
    ws = FakeWS({"keep": "1", "permit": host_terminal.issue_permit("u-sam")})
    await terminal.websocket_host_terminal(ws)  # type: ignore[arg-type]
    assert streamed == [900] and env["broker"].sessions == {}
    assert [e[0] for e in env["events"]] == ["terminal.host.opened", "terminal.host.closed"]


async def test_a_shell_that_cannot_start_is_said(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    await _keep_on(env["sam"])

    class Failing(FakeHolder):
        async def start(self, cols: int, rows: int, on_output: Any, on_exit: Any) -> None:
            raise OSError("no pty")

    monkeypatch.setattr(term_sessions, "make_host_holder", Failing)
    ws, task = await _open_host(env)
    await task
    assert ws.frames == [b"\r\n[Host shell is disabled in test mode.]\r\n"] and ws.closed[0][0] == 1008
    monkeypatch.setattr(terminal.settings, "test_mode", lambda: False)
    ws2, task2 = await _open_host(env)
    await task2
    assert ws2.frames == [b"\r\n[Could not start the shell.]\r\n"] and ws2.closed[0][0] == 1011
    assert env["broker"].sessions == {}


async def test_only_the_owner_opens_or_renames_any_administrator_ends(env: dict[str, Any]):
    sam, brk = env["sam"], env["broker"]
    await _keep_on(sam)
    s = await brk.create(owner_id=sam.user_id, owner_name="sam", kind="host", holder=FakeHolder())
    kim = _principal("kim")
    env["state"]["who"] = kim
    other = FakeWS({"permit": host_terminal.issue_permit(kim.user_id)})
    await terminal.websocket_terminal_session(other, s.id)  # type: ignore[arg-type]
    assert other.closed == [(1008, "No such session")]
    listing = await terminal.get_terminal_sessions(kim)
    assert listing.sessions == [] and listing.others[0].owner == "sam" and listing.others[0].id == s.id
    with pytest.raises(ApiError) as err:
        await terminal.patch_terminal_session(s.id, terminal.TerminalSessionRename(name="mine"), kim)
    assert err.value.status_code == 404
    renamed = await terminal.patch_terminal_session(s.id, terminal.TerminalSessionRename(name="copy job"), sam)
    assert renamed.name == "copy job"
    with pytest.raises(ApiError) as err:
        await terminal.patch_terminal_session(s.id, terminal.TerminalSessionRename(name="bad\x07"), sam)
    assert err.value.status_code == 400
    await terminal.delete_terminal_session(s.id, kim)
    listing = await terminal.get_terminal_sessions(sam)
    assert listing.ended[0].reason == "ended_by_admin" and listing.ended[0].by == "kim"
    ended = [a for a in env["audit"] if a[0] == "terminal.session.ended"][0]
    assert ended[1] == kim.user_id and ended[2]["owner"] == "sam"
    with pytest.raises(ApiError) as err:
        await terminal.delete_terminal_session(s.id, sam)
    assert err.value.status_code == 404


async def test_attach_route_refusals(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    sam, brk = env["sam"], env["broker"]
    nobody = FakeWS()

    async def none(_ws: Any) -> None:
        return None

    monkeypatch.setattr(terminal, "_authenticate_ws", none)
    await terminal.websocket_terminal_session(nobody, "x")  # type: ignore[arg-type]
    assert nobody.closed == [(1008, "Unauthorized")] and not nobody.accepted

    async def held(_ws: Any) -> tuple[int, str]:
        return 4401, "Change password first"

    monkeypatch.setattr(terminal, "_authenticate_ws", held)
    await terminal.websocket_terminal_session(nobody, "x")  # type: ignore[arg-type]
    assert nobody.closed[-1] == (4401, "Change password first")

    async def authed(_ws: Any) -> AuthenticatedPrincipal:
        return sam

    monkeypatch.setattr(terminal, "_authenticate_ws", authed)
    missing = FakeWS()
    await terminal.websocket_terminal_session(missing, "nosuchsession")  # type: ignore[arg-type]
    assert missing.closed == [(1008, "No such session")]
    s = await brk.create(owner_id=sam.user_id, owner_name="sam", kind="host", holder=FakeHolder())
    monkeypatch.setattr(term_sessions, "attach_allowed", lambda uid, ip: False)
    limited = FakeWS({"permit": host_terminal.issue_permit(sam.user_id)})
    await terminal.websocket_terminal_session(limited, s.id)  # type: ignore[arg-type]
    assert "Too many" in limited.closed[0][1]
    await brk.end_all("keeping_off")


async def test_kept_app_shell_and_what_its_terminal_asks(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    sam, brk = env["sam"], env["broker"]
    await _keep_on(sam)

    async def fake_auth(_ws: Any, _scopes: Any = ()) -> Any:
        return sam

    monkeypatch.setattr(docker_api, "_authenticate_ws", fake_auth)
    import backend.users_db as users_db

    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **kw: None)
    monkeypatch.setattr(terminal.docker_client, "request", lambda method, path, timeout=0: (200, {"Name": "/photos"}))
    gate = {"needed": False}
    monkeypatch.setattr(terminal_gate, "needs_permit", lambda cid, p: (gate["needed"], []))
    ws = FakeWS({"keep": "1", "shell": "/bin/sh"})
    task = asyncio.create_task(docker_api.websocket_docker_terminal(ws, "abc123"))  # type: ignore[arg-type]
    await _shown(ws)
    session = ws.note("session")
    assert session["kind"] == "container" and session["name"] == "photos"
    ws.incoming.put_nowait({"type": "websocket.disconnect", "code": 1001})
    await task
    sid = session["id"]
    assert brk.get(sid).container_id == "abc123"
    # an administrator opens an app without host powers again with no password, as its terminal does today
    plain = FakeWS()
    t2 = asyncio.create_task(terminal.websocket_terminal_session(plain, sid))  # type: ignore[arg-type]
    await _shown(plain)
    assert plain.accepted and ("terminal.session.attached", sam.user_id, {"sid": sid, "via": "admin"}) in env["audit"]
    plain.incoming.put_nowait({"type": "websocket.disconnect", "code": 1001})
    await t2
    gate["needed"] = True  # an app with host powers asks for the password (a permit) every time
    no = FakeWS()
    await terminal.websocket_terminal_session(no, sid)  # type: ignore[arg-type]
    assert no.closed[0][0] == 1008
    yes = FakeWS({"permit": terminal_gate.issue(sam.user_id, "abc123")})
    t3 = asyncio.create_task(terminal.websocket_terminal_session(yes, sid))  # type: ignore[arg-type]
    await _shown(yes)
    assert yes.accepted
    await brk.end_all("keeping_off")
    await t3
    # a name the page sent that is not a name is refused before anything opens
    bad = FakeWS({"keep": "1", "name": "x" * 41})
    await docker_api.websocket_docker_terminal(bad, "abc123")  # type: ignore[arg-type]
    assert bad.closed[0][0] == 1008 and brk.sessions == {}
    # someone who is not an administrator gets today's terminal, never a kept one
    manager = AuthenticatedPrincipal(
        {
            "user_id": "u-ann",
            "username": "ann",
            "role_id": "appmanager",
            "scopes": ["containers:exec", "containers:manage"],
        }
    )
    assert await terminal.kept_app_allowed(manager) is False


def test_app_name_falls_back_to_the_id(monkeypatch: pytest.MonkeyPatch):
    def gone(*_a: Any, **_kw: Any) -> Any:
        raise terminal.docker_client.DockerUnavailable(0, "no docker")

    monkeypatch.setattr(terminal.docker_client, "request", gone)
    assert terminal._app_name("abc123") == "abc123"
    monkeypatch.setattr(terminal.docker_client, "request", lambda *a, **kw: (404, {}))
    assert terminal._app_name("abc123") == "abc123"
