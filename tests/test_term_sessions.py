"""Terminal sessions that keep running after their tab closes: the broker (backend/services/term_sessions.py)."""

from __future__ import annotations

import asyncio
import json
import math
import os
import pty
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from backend.services import host_terminal, term_sessions
from backend.services.term_sessions import Broker, SessionError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeHolder:
    name = "pty"
    survives_restart = False

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.written: list[bytes] = []
        self.sizes: list[tuple[int, int]] = []
        self.closed = False
        self.front: tuple[bool, str] = (True, "")
        self.on_output: Any = None
        self.on_exit: Any = None

    async def start(self, cols: int, rows: int, on_output: Any, on_exit: Any) -> None:
        if self.fail:
            raise OSError("no shell")
        self.sizes.append((cols, rows))
        self.on_output, self.on_exit = on_output, on_exit

    async def write(self, data: bytes) -> bool:
        self.written.append(data)
        return True

    async def resize(self, cols: int, rows: int) -> None:
        self.sizes.append((cols, rows))

    def foreground(self) -> tuple[bool, str]:
        return self.front

    async def close(self) -> None:
        self.closed = True


class FakeWS:
    def __init__(self) -> None:
        self.frames: list[Any] = []
        self.closed: list[tuple[int, str]] = []
        self.incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))

    async def send_bytes(self, data: bytes) -> None:
        self.frames.append(bytes(data))

    async def receive(self) -> dict[str, Any]:
        return await self.incoming.get()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed.append((code, reason))
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": code})

    def leave(self, code: int = 1001) -> None:
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": code})

    def notes(self, kind: str) -> list[dict[str, Any]]:
        return [f for f in self.frames if isinstance(f, dict) and f.get("type") == kind]

    def output(self) -> bytes:
        return b"".join(f for f in self.frames if isinstance(f, bytes))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(term_sessions, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(term_sessions, "boot_id", lambda: "boot-a")
    cfg = {
        "host_shell_enabled": True,
        "idle_timeout_seconds": 900,
        "keep_sessions": True,
        "background_limit_seconds": 3600,
    }
    audit: list[tuple[str, str, dict[str, Any]]] = []
    owners: dict[str, bool] = {}
    clock = Clock()

    async def record(event: str, actor_id: str, actor_name: str, ip: str, details: dict[str, Any]) -> None:
        audit.append((event, actor_id, details))

    brk = Broker(
        clock=clock,
        wall=lambda: 1_800_000_000.0 + clock.now,
        audit=record,
        owner_ok=lambda uid: owners.get(uid, True),
        signed_in=lambda token: token == "still-signed-in",
        load_settings=lambda: dict(cfg),
    )
    return {"broker": brk, "cfg": cfg, "audit": audit, "owners": owners, "clock": clock, "dir": tmp_path}


async def _settle() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


async def _make(brk: Broker, owner: str = "u-sam", kind: str = "host", **kw: Any) -> tuple[Any, FakeHolder]:
    holder = kw.pop("holder", None) or FakeHolder()
    s = await brk.create(owner_id=owner, owner_name=owner[2:], kind=kind, holder=holder, **kw)
    return s, holder


async def _open(brk: Broker, s: Any, ws: FakeWS, **kw: Any) -> asyncio.Task[str]:
    task = asyncio.create_task(
        brk.serve(s, ws, via=kw.pop("via", "permit"), user_id=s.owner_id, user_name=s.owner_name, **kw)
    )
    await _settle()
    return task


def test_ring_keeps_the_last_bytes_cut_after_a_line_end():
    ring = bytearray()
    term_sessions.ring_add(ring, b"first line\nsecond line\nthird", limit=16)
    assert bytes(ring) == b"third"  # cut after the first line end inside the kept window
    ring = bytearray()
    term_sessions.ring_add(ring, b"x" * 40, limit=16)
    assert bytes(ring) == b"x" * 16  # no line end: cut at the size
    ring = bytearray(b"ab")
    term_sessions.ring_add(ring, b"cd", limit=16)
    assert bytes(ring) == b"abcd"


def test_session_names_are_short_printable_text():
    assert term_sessions.clean_name("  backup copy ") == "backup copy"
    for bad in ("", "   ", "x" * 41, "a\x1b[31mb", "line\nbreak", "zero\u200bwidth"):
        with pytest.raises(SessionError) as err:
            term_sessions.clean_name(bad)
        assert err.value.code == "bad_name"


async def test_create_names_limits_and_a_failed_start(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s1, _ = await _make(brk)
    s2, _ = await _make(brk)
    app, _ = await _make(brk, kind="container", container_id="abc", container_name="photos")
    assert (s1.name, s2.name, app.name) == ("Host 1", "Host 2", "photos")
    named, _ = await _make(brk, name="backup copy")
    assert named.name == "backup copy"
    assert len(s1.id) == 12 and s1.id.isalnum() and s1.id.islower()
    assert env["audit"][0] == (
        "terminal.session.started",
        "u-sam",
        {"sid": s1.id, "kind": "host", "app": "", "holder": "pty"},
    )
    await _make(brk)
    with pytest.raises(SessionError) as err:  # four host sessions per administrator
        await _make(brk)
    assert err.value.code == "too_many_host"
    for _ in range(3):
        await _make(brk, kind="container", container_id="abc", container_name="photos")
    with pytest.raises(SessionError) as err:  # eight in all
        await _make(brk, kind="container", container_id="abc")
    assert err.value.code == "too_many"
    for n in range(16):
        await _make(brk, owner=f"u-other{n}", kind="container", container_id="abc")
    with pytest.raises(SessionError) as err:  # twenty-four on the box
        await _make(brk, owner="u-late", kind="container", container_id="abc")
    assert err.value.code == "box_full"
    await brk.end_all("keeping_off")
    with pytest.raises(OSError):
        await _make(brk, holder=FakeHolder(fail=True))
    assert brk.sessions == {}  # the slot taken for it is given back


async def test_a_screen_gets_the_replay_then_live_output_and_its_input_reaches_the_shell(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk)
    holder.on_output(b"before the screen\r\n")
    ws = FakeWS()
    task = await _open(brk, s, ws)
    kinds = [f["type"] if isinstance(f, dict) else "bytes" for f in ws.frames[:5]]
    assert kinds == ["session", "replay", "bytes", "live", "resume"]
    assert ws.frames[1]["bytes"] == len(b"before the screen\r\n")
    assert ws.frames[0] == {"type": "session", "id": s.id, "name": "Host 1", "kind": "host"}
    assert holder.sizes[-2:] == [(100, 29), (100, 30)]  # full-screen programs draw again
    holder.on_output(b"live bytes")
    await _settle()
    assert ws.output().endswith(b"live bytes")
    ws.incoming.put_nowait(
        {"type": "websocket.receive", "text": json.dumps({"type": "resize", "cols": 120, "rows": 40})}
    )
    ws.incoming.put_nowait({"type": "websocket.receive", "bytes": b"ls\r"})
    ws.incoming.put_nowait({"type": "websocket.receive", "text": "not json"})
    ws.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": "resize", "cols": "x"})})
    await _settle()
    assert holder.written == [b"ls\r"] and (s.cols, s.rows) == (120, 40)
    assert ws.notes("viewers")[-1] == {"type": "viewers", "n": 1}
    ws.leave(1001)
    assert await task == "tab_closed"
    assert s.viewers == {} and s.detached_since == env["clock"].now
    assert ("terminal.session.detached", "u-sam", {"sid": s.id, "reason": "tab_closed"}) in env["audit"]
    assert ("terminal.session.attached", "u-sam", {"sid": s.id, "via": "permit"}) in env["audit"]


async def test_resume_token_is_single_use_same_person_same_session_and_only_after_the_screen_went(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws)
    token = ws.notes("resume")[0]["token"]
    assert brk.resume[token][2] == math.inf
    assert brk.take_resume(token, "u-sam", s.id) is False  # the screen is still open: not usable (and used up)
    ws2 = FakeWS()
    task2 = await _open(brk, s, ws2)
    token2 = ws2.notes("resume")[0]["token"]
    ws.leave(1006)
    assert await task == "network"
    ws2.leave()
    await task2
    assert brk.take_resume(token2, "u-other", s.id) is False
    ws3 = FakeWS()
    task3 = await _open(brk, s, ws3)
    token3 = ws3.notes("resume")[0]["token"]
    ws3.leave()
    await task3
    assert brk.take_resume(token3, "u-sam", "another") is False
    ws4 = FakeWS()
    task4 = await _open(brk, s, ws4)
    token4 = ws4.notes("resume")[0]["token"]
    ws4.leave()
    await task4
    env["clock"].now += term_sessions.RESUME_SECONDS - 1
    assert brk.take_resume(token4, "u-sam", s.id) is True
    assert brk.take_resume(token4, "u-sam", s.id) is False  # used up
    ws5 = FakeWS()
    task5 = await _open(brk, s, ws5)
    token5 = ws5.notes("resume")[0]["token"]
    ws5.leave()
    await task5
    env["clock"].now += term_sessions.RESUME_SECONDS + 1
    assert brk.take_resume(token5, "u-sam", s.id) is False  # too late
    assert brk.take_resume("", "u-sam", s.id) is False


async def test_a_slow_screen_is_dropped_never_the_shell_and_too_many_screens_are_refused(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk)
    slow = FakeWS()
    s.viewers["v"] = term_sessions.Viewer(id="v", ws=slow)
    holder.on_output(b"x" * (term_sessions.VIEWER_QUEUE_BYTES + 1))
    assert s.viewers["v"].close_with == (4408, "Reconnecting") and s.viewers["v"].detach_reason == "slow"
    holder.on_output(b"more")  # a closing screen gets nothing more
    assert not s.viewers["v"].queue
    assert len(s.ring) == term_sessions.RING_BYTES
    s.viewers.clear()
    tasks = []
    for _ in range(term_sessions.MAX_VIEWERS):
        tasks.append(await _open(brk, s, FakeWS()))
    extra = FakeWS()
    assert await brk.serve(s, extra, via="permit", user_id="u-sam", user_name="sam") == "too_many_screens"
    assert extra.closed[0][0] == 1008
    await brk.end(s.id, "ended_by_owner", by_id="u-sam", by_name="sam")
    assert await asyncio.gather(*tasks) == ["ended"] * term_sessions.MAX_VIEWERS


async def test_ending_tells_the_screens_why_closes_the_holder_and_lists_it(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws)
    token = ws.notes("resume")[0]["token"]
    assert await brk.end(s.id, "ended_by_admin", by_id="u-kim", by_name="kim") is True
    assert await task == "ended"
    assert ws.notes("ended") == [{"type": "ended", "reason": "ended_by_admin"}]
    assert ws.closed == [(1000, "Session ended")]
    assert holder.closed and token not in brk.resume
    assert await brk.end(s.id, "exited") is False
    listing = brk.listing("u-sam")
    assert listing["sessions"] == [] and listing["ended"][0]["reason"] == "ended_by_admin"
    assert listing["ended"][0]["by"] == "kim"
    ended = [a for a in env["audit"] if a[0] == "terminal.session.ended"][0]
    assert ended[1] == "u-kim" and ended[2]["reason"] == "ended_by_admin" and ended[2]["owner"] == "sam"
    assert not [a for a in env["audit"] if a[0] == "terminal.session.detached"]


async def test_the_shell_exiting_ends_the_session(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk)
    holder.on_exit("exited")
    await _settle()
    assert brk.get(s.id) is None and brk.ended[0]["reason"] == "exited"
    holder.on_exit("exited")  # a second report changes nothing
    await _settle()
    assert len(brk.ended) == 1


async def test_rename_owner_only_and_told_to_the_screens(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws)
    await brk.rename(s.id, "u-sam", "sam", "  nightly copy ")
    await _settle()
    assert s.name == "nightly copy" and ws.notes("session")[-1]["name"] == "nightly copy"
    assert ("terminal.session.renamed", "u-sam", {"sid": s.id}) in env["audit"]
    with pytest.raises(SessionError) as err:
        await brk.rename(s.id, "u-kim", "kim", "mine now")
    assert err.value.code == "not_found"
    with pytest.raises(SessionError):
        await brk.rename(s.id, "u-sam", "sam", "\x07")
    ws.leave()
    await task
    await brk.end_all("keeping_off")


async def test_sweep_background_limit_counts_only_at_the_prompt(env: dict[str, Any]):
    brk: Broker = env["broker"]
    clock = env["clock"]
    s, holder = await _make(brk)
    holder.front = (False, "rsync")
    clock.now += 7200
    await brk.sweep_once()
    assert brk.get(s.id) is not None  # a program runs: it keeps running
    row = brk.listing("u-sam")["sessions"][0]
    assert row["busy"] == "rsync" and row["background_left_s"] is None
    holder.front = (True, "")
    await brk.sweep_once()  # back at its prompt: the countdown starts now
    clock.now += 1800
    assert brk.listing("u-sam")["sessions"][0]["background_left_s"] == 1800
    await brk.sweep_once()
    assert brk.get(s.id) is not None
    clock.now += 1801
    await brk.sweep_once()
    assert brk.get(s.id) is None and brk.ended[0]["reason"] == "background_limit"


async def test_sweep_idle_screen_closes_but_the_session_runs_on(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws)
    env["clock"].now += 901
    await brk.sweep_once()
    assert await task == "idle"
    assert ws.notes("idle") == [{"type": "idle", "minutes": 15}]
    assert ws.closed == [(4000, "Closed after a time without typing")]
    assert brk.get(s.id) is not None
    assert ("terminal.session.detached", "u-sam", {"sid": s.id, "reason": "idle"}) in env["audit"]


async def test_sweep_life_limit_warns_then_ends(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws)
    clock = env["clock"]
    for v in s.viewers.values():
        v.last_input = clock.now + term_sessions.LIFE_SECONDS  # typing all along
    clock.now += term_sessions.LIFE_SECONDS - 300
    await brk.sweep_once()
    await _settle()
    assert ws.notes("ending") == [{"type": "ending", "in_s": 300, "reason": "life_limit"}]
    await brk.sweep_once()
    assert len(ws.notes("ending")) == 1  # once
    clock.now += 300
    await brk.sweep_once()
    assert await task == "ended" and brk.ended[0]["reason"] == "life_limit"


@pytest.mark.parametrize(
    ("change", "kind", "reason"),
    [
        ({"keep_sessions": False}, "container", "keeping_off"),
        ({"host_shell_enabled": False}, "host", "host_shell_off"),
        ({"owner": False}, "container", "owner_removed"),
    ],
)
async def test_sweep_ends_sessions_whose_switch_or_owner_went(
    env: dict[str, Any], change: dict[str, Any], kind: str, reason: str
):
    brk: Broker = env["broker"]
    s, _ = await _make(brk, kind=kind, container_id="abc" if kind == "container" else "")
    other, _ = await _make(brk, kind="container", container_id="abc") if kind == "host" else (None, None)
    if change.pop("owner", True) is False:
        env["owners"]["u-sam"] = False
    env["cfg"].update(change)
    await brk.sweep_once()
    assert brk.get(s.id) is None and brk.ended[0]["reason"] == reason
    if other is not None:
        assert brk.get(other.id) is not None  # the host shell switch ends host sessions only
        await brk.end_all("keeping_off")


async def test_metadata_file_lists_names_never_output_and_a_restart_marks_them_ended(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk, name="copy job")
    holder.on_output(b"SECRET-OUTPUT-MARKER password=hunter2\r\n")
    text = (env["dir"] / "terminal_sessions.json").read_text()
    assert "copy job" in text and "SECRET-OUTPUT-MARKER" not in text and "hunter2" not in text
    data = json.loads(text)
    assert data["boot_id"] == "boot-a" and data["running"][0]["id"] == s.id

    later = Broker(load_settings=lambda: dict(env["cfg"]), wall=lambda: 1_800_000_100.0)
    later.load()
    assert later.ended[0]["id"] == s.id and later.ended[0]["reason"] == "kiboto_restarted"
    assert json.loads((env["dir"] / "terminal_sessions.json").read_text())["running"] == []

    (env["dir"] / "terminal_sessions.json").write_text(json.dumps({"boot_id": "boot-old", "running": [{"id": "x1"}]}))
    rebooted = Broker(wall=lambda: 1_800_000_100.0)
    rebooted.load()
    rebooted.load()  # once per process
    assert [e["reason"] for e in rebooted.ended] == ["machine_restarted"]

    (env["dir"] / "terminal_sessions.json").write_text("[not a dict]")
    broken = Broker()
    broken.load()
    assert broken.ended == []

    # the list's first request reads the file off the event loop, once
    (env["dir"] / "terminal_sessions.json").write_text(json.dumps({"boot_id": "boot-a", "running": [{"id": "y1"}]}))
    fresh = Broker(wall=lambda: 1_800_000_100.0)
    await fresh.ensure_loaded()
    await fresh.ensure_loaded()
    assert [(e["id"], e["reason"]) for e in fresh.ended] == [("y1", "kiboto_restarted")]


async def test_ended_list_keeps_a_day_and_twenty_per_administrator(env: dict[str, Any]):
    brk: Broker = env["broker"]
    now = brk.wall()
    brk.ended = [{"id": f"o{n}", "owner_id": "u-sam", "ended_at": now - n} for n in range(25)]
    brk.ended.append({"id": "old", "owner_id": "u-kim", "ended_at": now - 86401})
    brk.ended.append({"id": "kim", "owner_id": "u-kim", "ended_at": now})
    brk._prune_ended()
    ids = [e["id"] for e in brk.ended]
    assert "old" not in ids and "kim" in ids
    assert len([e for e in brk.ended if e["owner_id"] == "u-sam"]) == 20 and "o0" in ids and "o24" not in ids


async def test_listing_shows_others_without_a_way_in(env: dict[str, Any]):
    brk: Broker = env["broker"]
    mine, _ = await _make(brk)
    theirs, _ = await _make(brk, owner="u-kim", kind="container", container_id="abc", container_name="photos")
    listing = brk.listing("u-sam")
    assert [r["id"] for r in listing["sessions"]] == [mine.id]
    assert listing["others"] == [
        {"id": theirs.id, "owner": "kim", "kind": "container", "started_at": theirs.created_wall, "viewers": 0}
    ]
    row = listing["sessions"][0]
    assert row["background_left_s"] == 3600 and row["survives_restart"] is False and row["holder"] == "pty"
    await brk.end_all("keeping_off")


async def test_sign_out_everywhere_ends_host_sessions_not_shown_by_a_signed_in_browser(env: dict[str, Any]):
    brk: Broker = env["broker"]
    assert brk.end_signed_out("u-sam") == 0  # nothing yet
    background, _ = await _make(brk)
    shown, _ = await _make(brk)
    stolen, _ = await _make(brk)
    app, _ = await _make(brk, kind="container", container_id="abc")
    other, _ = await _make(brk, owner="u-kim")
    ws_ok, ws_gone = FakeWS(), FakeWS()
    t1 = await _open(brk, shown, ws_ok, sign_in_token="still-signed-in")
    t2 = await _open(brk, stolen, ws_gone, sign_in_token="revoked")
    await asyncio.to_thread(brk.end_signed_out, "u-sam")
    await _settle()
    await asyncio.sleep(0.05)
    await _settle()
    assert brk.get(background.id) is None and brk.get(stolen.id) is None and brk.get(app.id) is None
    assert brk.get(shown.id) is not None and brk.get(other.id) is not None
    assert {e["reason"] for e in brk.ended} == {"signed_out_everywhere"}
    assert await t2 == "ended"
    ws_ok.leave()
    await t1
    await brk.end_all("keeping_off")


async def test_the_users_db_hook_reaches_the_broker(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    from backend import users_db

    seen: list[str] = []
    monkeypatch.setattr(users_db, "_SESSIONS_ENDED_HOOKS", [])
    term_sessions.register_hooks()
    term_sessions.register_hooks()  # once
    assert len(users_db._SESSIONS_ENDED_HOOKS) == 1
    assert users_db.sessions_ended("u-sam") == 0  # no broker yet
    brk: Broker = env["broker"]
    monkeypatch.setattr(brk, "end_signed_out", lambda uid: seen.append(uid) or 0)
    term_sessions.reset_for_tests(brk)
    assert term_sessions.broker() is brk
    users_db.sessions_ended("u-sam")
    assert seen == ["u-sam"]


async def test_focus_claims_the_size_and_typing_takes_it_from_another_screen(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, holder = await _make(brk)
    a, b = FakeWS(), FakeWS()
    ta = await _open(brk, s, a)
    tb = await _open(brk, s, b)
    a.incoming.put_nowait(
        {"type": "websocket.receive", "text": json.dumps({"type": "resize", "cols": 200, "rows": 50})}
    )
    await _settle()
    assert (s.cols, s.rows) == (200, 50)  # the first screen to size it owns the size
    b.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": "resize", "cols": 80, "rows": 24})})
    await _settle()
    assert (s.cols, s.rows) == (200, 50)  # another screen's size waits until it types
    b.incoming.put_nowait({"type": "websocket.receive", "bytes": b"x"})
    await _settle()
    assert (s.cols, s.rows) == (80, 24) and a.notes("size")[-1] == {"type": "size", "cols": 80, "rows": 24}
    a.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": "focus"})})
    await _settle()
    assert (s.cols, s.rows) == (200, 50)
    a.incoming.put_nowait({"type": "websocket.receive", "text": "[1]"})
    await _settle()
    await brk.end(s.id, "ended_by_owner")
    await asyncio.gather(ta, tb)


async def test_a_screen_whose_socket_breaks_is_detached(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)

    class Broken(FakeWS):
        async def send_text(self, text: str) -> None:
            raise RuntimeError("socket gone")

    assert await brk.serve(s, Broken(), via="resume", user_id="u-sam", user_name="sam") == "network"
    assert s.viewers == {} and s.detached_since is not None
    await brk.end_all("keeping_off")


async def test_the_sweep_loop_runs_while_sessions_run(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    brk: Broker = env["broker"]
    monkeypatch.setattr(term_sessions, "SWEEP_SECONDS", 0.01)
    looks: list[int] = []

    async def look() -> None:
        looks.append(1)
        if len(looks) == 2:
            raise OSError("settings unreadable")
        if len(looks) >= 3:
            await brk.end_all("keeping_off")

    monkeypatch.setattr(brk, "sweep_once", look)
    await _make(brk)
    assert brk._sweep is not None
    await asyncio.wait_for(brk._sweep, 2)
    assert len(looks) == 3


def test_attach_rate_limits_per_person_and_per_address():
    for _ in range(term_sessions.ATTACH_PER_USER):
        assert term_sessions.attach_allowed("u-sam", "192.0.2.10")
    assert term_sessions.attach_allowed("u-sam", "192.0.2.10") is False
    for n in range(term_sessions.ATTACH_PER_IP - term_sessions.ATTACH_PER_USER):
        assert term_sessions.attach_allowed(f"u-{n}", "192.0.2.10")
    assert term_sessions.attach_allowed("u-new", "192.0.2.10") is False
    assert term_sessions.attach_allowed("u-new", "") is True


def test_proc_readers_tolerate_a_missing_or_odd_proc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    files = {
        "/proc/7/stat": "7 (bash) S 1 7 7 34816 9 4194560",
        "/proc/9/comm": "rsync\n",
        "/proc/8/stat": "8 (bash) S 1 8 8 34816 8 0",
        "/proc/6/stat": "6 (bash) S 1 6 6 0 -1 0",
    }
    real_open = open

    def fake_open(path: str, *a: Any, **kw: Any) -> Any:
        if path in files:
            p = tmp_path / path.strip("/").replace("/", "_")
            p.write_text(files[path])
            return real_open(p, *a, **kw)
        raise FileNotFoundError(path)

    monkeypatch.setattr(term_sessions, "open", fake_open, raising=False)
    assert term_sessions._stat_front(7) == (False, "rsync")
    assert term_sessions._stat_front(8) == (True, "")
    assert term_sessions._stat_front(6) == (True, "")
    assert term_sessions._stat_front(5) == (True, "")
    assert term_sessions._proc_name(5) == ""
    assert term_sessions.boot_id() == ""


def _cat_spawn() -> tuple[int, subprocess.Popen[bytes]]:
    return host_terminal.spawn_program_pty(["/bin/cat"])


def test_pty_launch_has_a_controlling_terminal_without_a_fork_callback(monkeypatch: pytest.MonkeyPatch):
    # Never run Python between fork and exec in a threaded web process.
    popen = subprocess.Popen

    def checked(*args, **kwargs):
        assert kwargs.get("preexec_fn") is None
        return popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", checked)
    fd, proc = _cat_spawn()
    try:
        assert os.getsid(proc.pid) == proc.pid == os.tcgetpgrp(fd)
        assert not os.get_blocking(fd)
    finally:
        host_terminal.terminate_proc(proc)
        os.close(fd)


def test_a_missing_pty_program_is_reported_to_the_caller(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        host_terminal.spawn_program_pty([str(tmp_path / "missing")])


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals")
async def test_pty_holder_with_a_real_program():
    out: list[bytes] = []
    exits: list[str] = []
    holder = term_sessions.PtyHolder(spawn=_cat_spawn)
    await holder.start(80, 24, out.append, exits.append)
    assert await holder.write(b"marker-42\n") is True
    for _ in range(200):
        if b"marker-42" in b"".join(out):
            break
        await asyncio.sleep(0.01)
    assert b"marker-42" in b"".join(out)
    await holder.resize(120, 40)
    at_prompt, _busy = holder.foreground()
    assert at_prompt is True  # cat is the session leader in front
    await holder.close()
    await holder.close()  # once
    assert await holder.write(b"x") is False
    assert exits == []  # ended by us, not by the shell


async def test_pty_holder_reports_the_shell_exiting():
    exits: list[str] = []

    def short() -> tuple[int, subprocess.Popen[bytes]]:
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            ["/bin/sh", "-c", "exit 0"], stdin=slave, stdout=slave, stderr=slave, start_new_session=True
        )
        os.close(slave)
        os.set_blocking(master, False)
        return master, proc

    holder = term_sessions.PtyHolder(spawn=short)
    await holder.start(80, 24, lambda _b: None, exits.append)
    for _ in range(200):
        if exits:
            break
        await asyncio.sleep(0.01)
    assert exits == ["exited"]
    await holder.close()


async def test_pty_holder_never_starts_a_real_host_shell_in_test_mode():
    holder = term_sessions.make_host_holder()
    assert isinstance(holder, term_sessions.PtyHolder) and holder.survives_restart is False
    with pytest.raises(OSError):
        await holder.start(80, 24, lambda _b: None, lambda _w: None)
    assert holder.foreground() == (True, "")
    await holder.resize(80, 24)  # nothing open: nothing happens


class _Writer:
    def __init__(self, *, broken: bool = False) -> None:
        self.data = b""
        self.closed = False
        self.broken = broken

    def write(self, data: bytes) -> None:
        if self.broken:
            raise ConnectionResetError("gone")
        self.data += data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


async def test_docker_holder_pumps_the_exec_stream(monkeypatch: pytest.MonkeyPatch):
    from backend.services import docker_terminal

    reader = asyncio.StreamReader()
    writer = _Writer()
    sizes: list[tuple[str, int, int]] = []

    async def fake_open(cid: str, shell: str, user: str) -> Any:
        assert (cid, shell, user) == ("abc", "/bin/bash", "1000")
        return reader, writer, "exec1", b"hello "

    async def fake_resize(exec_id: str, cols: int, rows: int) -> None:
        sizes.append((exec_id, cols, rows))

    monkeypatch.setattr(docker_terminal, "open_exec_stream", fake_open)
    monkeypatch.setattr(docker_terminal, "resize_exec", fake_resize)
    monkeypatch.setattr(docker_terminal, "exec_pid", lambda exec_id: 0)
    out: list[bytes] = []
    exits: list[str] = []
    holder = term_sessions.make_app_holder("abc", "/bin/bash", "1000")
    await holder.start(90, 20, out.append, exits.append)
    assert sizes == [("exec1", 90, 20)]
    reader.feed_data(b"world")
    await _settle()
    assert b"".join(out) == b"hello world"
    assert await holder.write(b"id\r") is True and writer.data == b"id\r"
    assert holder.foreground() == (True, "")
    reader.feed_eof()
    await _settle()
    assert exits == ["app_stopped"]
    await holder.close()
    await holder.close()
    assert writer.closed and await holder.write(b"x") is False


async def test_docker_holder_closed_by_us_and_failing(monkeypatch: pytest.MonkeyPatch):
    from backend.services import docker_terminal

    async def no_exec(cid: str, shell: str, user: str) -> None:
        return None

    monkeypatch.setattr(docker_terminal, "open_exec_stream", no_exec)
    holder = term_sessions.DockerHolder("abc", "/bin/sh")
    with pytest.raises(OSError):
        await holder.start(80, 24, lambda _b: None, lambda _w: None)
    await holder.resize(80, 24)  # no exec yet: nothing happens

    reader = asyncio.StreamReader()
    writer = _Writer(broken=True)

    async def some_exec(cid: str, shell: str, user: str) -> Any:
        return reader, writer, "exec2", b""

    async def no_resize(*_a: Any) -> None:
        return None

    monkeypatch.setattr(docker_terminal, "open_exec_stream", some_exec)
    monkeypatch.setattr(docker_terminal, "resize_exec", no_resize)
    monkeypatch.setattr(docker_terminal, "exec_pid", lambda exec_id: 4242)
    monkeypatch.setattr(term_sessions, "_stat_front", lambda pid: (False, "top") if pid == 4242 else (True, ""))
    exits: list[str] = []
    holder = term_sessions.DockerHolder("abc", "/bin/sh")
    await holder.start(80, 24, lambda _b: None, exits.append)
    assert holder.foreground() == (False, "top")
    assert await holder.write(b"x") is False  # the stream broke
    await holder.close()
    assert exits == []  # closed by us: not "the app stopped"


def test_keep_settings_default_off_and_survive_the_other_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    assert host_terminal.load_keep_settings() == {"keep_sessions": False, "background_limit_seconds": 28800}
    host_terminal.save_keep_settings(True, 86400)
    assert host_terminal.save_settings(True, 600) == {"host_shell_enabled": True, "idle_timeout_seconds": 600}
    assert host_terminal.load_keep_settings() == {"keep_sessions": True, "background_limit_seconds": 86400}
    assert host_terminal.load_settings() == {"host_shell_enabled": True, "idle_timeout_seconds": 600}
    with pytest.raises(ValueError):
        host_terminal.save_keep_settings(True, 5)
    (tmp_path / "terminal_settings.json").write_text('{"keep_sessions": "yes", "background_limit_seconds": 7}')
    assert host_terminal.load_keep_settings() == {"keep_sessions": False, "background_limit_seconds": 28800}
    (tmp_path / "terminal_settings.json").write_text("[]")
    assert host_terminal.load_keep_settings()["keep_sessions"] is False


async def test_resume_token_not_burned_while_screen_open_and_revoked_viewer_kicked(env: dict[str, Any]):
    brk: Broker = env["broker"]
    s, _ = await _make(brk)
    ws = FakeWS()
    task = await _open(brk, s, ws, sign_in_token="revoked")
    token = ws.notes("resume")[0]["token"]
    # Premature resume before old socket closes returns False WITHOUT burning the token
    assert brk.take_resume(token, "u-sam", s.id) is False
    assert token in brk.resume
    ws.leave(1006)
    await task
    # Once armed, the same token succeeds!
    assert brk.take_resume(token, "u-sam", s.id) is True

    # sweep_once actively disconnects attached viewers whose sign_in_token was revoked
    ws_revoked = FakeWS()
    t_rev = await _open(brk, s, ws_revoked, sign_in_token="revoked")
    await brk.sweep_once()
    assert await t_rev == "signed_out"
    assert ws_revoked.closed[-1][0] == 1008

    # end_signed_out ends light sessions and disconnects revoked co-viewers on surviving sessions
    light, _ = await _make(brk, kind="light", container_id="box1")
    ws_ok, ws_bad = FakeWS(), FakeWS()
    t_ok = await _open(brk, s, ws_ok, sign_in_token="still-signed-in")
    t_bad = await _open(brk, s, ws_bad, sign_in_token="revoked")
    await asyncio.to_thread(brk.end_signed_out, "u-sam")
    await _settle()
    await asyncio.sleep(0.05)
    await _settle()
    assert brk.get(light.id) is None
    assert brk.get(s.id) is not None
    assert await t_bad == "signed_out"
    ws_ok.leave()
    await t_ok
    await brk.end_all("keeping_off")


async def test_send_loop_coalesces_bytes_preserves_str_order_and_accounts_queued(env: dict[str, Any]):
    brk: Broker = env["broker"]
    ws = FakeWS()
    v = term_sessions.Viewer(id="v-coalesce", ws=ws)
    big_chunk = b"X" * (20 * 1024)  # > 16 KiB coalesce cap
    items: list[bytes | str] = [
        b"one-",
        b"two-",
        b"three",
        json.dumps({"type": "viewers", "n": 2}),
        b"after-note-1",
        b"after-note-2",
        big_chunk,
        b"tail",
    ]
    for it in items:
        v.queue.append(it)
        if isinstance(it, bytes):
            v.queued += len(it)
    v.close_with = (1000, "done")
    v.wake.set()

    await brk._send_loop(v)
    assert v.queued == 0
    assert ws.frames == [
        b"one-two-three",
        {"type": "viewers", "n": 2},
        b"after-note-1after-note-2",
        big_chunk,
        b"tail",
    ]
    assert ws.closed == [(1000, "done")]
