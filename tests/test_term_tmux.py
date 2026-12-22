"""Kept host shells that outlive a Kiboto restart on Kiboto OS: the tmux service (backend/services/term_tmux.py), its
two host door operations, the tmux holder and the broker's reconcile at Kiboto's start (term_sessions)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.services import host_door, host_terminal, term_sessions, term_tmux, web_user
from backend.services.term_sessions import Broker, TmuxHolder
from backend.state import Z_STATE

TMUX = "/usr/bin/tmux"


class FakeTmux:
    """A tmux server behind the socket, as Kiboto's commands see it."""

    def __init__(self, sock: Path) -> None:
        self.sock = sock
        self.sessions: dict[str, tuple[int, int]] = {}
        self.calls: list[list[str]] = []
        self.options: list[tuple[str, ...]] = []
        self.history: dict[str, str] = {}
        self.fail: set[str] = set()
        self.dead: set[str] = set()  # sessions whose pane is dead (remain-on-exit)
        self.next_pid = 4000

    def up(self) -> None:
        self.sock.write_text("")

    def __call__(self, cmd: list[str], timeout: float = 20) -> tuple[int, str]:
        self.calls.append(list(cmd))
        assert cmd[:3] == [TMUX, "-S", str(self.sock)], cmd
        verb, args = cmd[3], cmd[4:]
        if verb in self.fail:
            return 1, "lost server"
        if not self.sock.exists():
            return 1, f"no server running on {self.sock}"
        if verb == "list-sessions":
            assert args == ["-F", "#{session_name}\t#{session_created}\t#{pane_pid}"]
            return 0, "\n".join(f"{n}\t{c}\t{p}" for n, (c, p) in self.sessions.items())
        if verb == "set-option":
            self.options.append(tuple(args))
            return (1, "invalid option") if args[1] == "prefix2" else (0, "")
        if verb == "new-session":
            name = args[args.index("-s") + 1]
            self.sessions[name] = (1_800_000_000, self.next_pid)
            self.next_pid += 1
            return 0, str(self.sessions[name][1])
        target = args[args.index("-t") + 1].removeprefix("=").removesuffix(":") if "-t" in args else ""
        if verb == "kill-session":
            return (0, "") if self.sessions.pop(target, None) else (1, f"can't find session: {target}")
        if verb == "kill-server":
            self.sessions.clear()
            self.sock.unlink()
            return 0, ""
        if verb == "capture-pane":
            return 0, self.history.get(target, "")
        if verb == "list-panes":
            assert args[:2] == ["-s", "-t"] and args[-2:] == ["-F", "#{pane_dead}"], args
            if target not in self.sessions:
                return 1, f"can't find session: {target}"
            return 0, "1" if target in self.dead else "0"
        raise AssertionError(cmd)

    def verbs(self) -> list[str]:
        return [c[3] for c in self.calls]


class FakeDoor:
    def __init__(self, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmux = tmux
        self.asked: list[str] = []
        self.refuse = False
        monkeypatch.setattr(term_tmux.door, "call", self)
        monkeypatch.setattr(term_tmux.door, "available", lambda sock=None: True)

    def __call__(self, op: str, **args: Any) -> Any:
        assert args == {}  # neither operation takes anything
        self.asked.append(op)
        if self.refuse:
            raise term_tmux.door.DoorError("refused", "runtime")
        if op == "terminal.keep_start":
            self.tmux.up()
        elif op == "terminal.keep_stop" and self.tmux.sock.exists():
            self.tmux.sock.unlink()
            self.tmux.sessions.clear()
        return True


@pytest.fixture
def tm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    sock = tmp_path / "keep.sock"
    monkeypatch.setattr(term_tmux, "SOCKET", str(sock))
    monkeypatch.setattr(term_tmux, "program", lambda dirs=term_tmux.PROGRAM_DIRS: TMUX)
    tmux = FakeTmux(sock)
    monkeypatch.setattr(term_tmux.host_basics, "run", tmux)
    return {"tmux": tmux, "door": FakeDoor(tmux, monkeypatch), "sock": sock}


# ---- the program, where it is used, root's side ----


def test_only_roots_own_tmux_is_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    good, loose = tmp_path / "good", tmp_path / "loose"
    for d in (good, loose):
        d.mkdir()
        (d / "tmux").write_text("#!/bin/sh\n")
    real_stat = os.stat

    def stat(path: Any, *a: Any, **kw: Any) -> Any:
        st = real_stat(path, *a, **kw)
        if str(path).endswith("/tmux"):
            mode = 0o100775 if "loose" in str(path) else 0o100755
            return SimpleNamespace(st_uid=0, st_mode=mode)
        return st

    monkeypatch.setattr(term_tmux.os, "stat", stat)
    assert term_tmux.program((str(loose), str(good))) == os.path.realpath(good / "tmux")
    with pytest.raises(ValueError, match="not installed"):
        term_tmux.program((str(loose), str(tmp_path / "none")))  # one others may change is never run


def test_kept_host_shells_use_tmux_only_on_kiboto_os_with_its_door_and_never_in_tests(monkeypatch: pytest.MonkeyPatch):
    assert term_tmux.usable() is False  # tests
    monkeypatch.setattr(term_tmux.settings, "test_mode", lambda: False)
    monkeypatch.setattr(term_tmux.runtime, "edition", lambda: "os")
    monkeypatch.setattr(term_tmux.door, "available", lambda sock=None: True)
    monkeypatch.setattr(term_tmux, "program", lambda dirs=term_tmux.PROGRAM_DIRS: TMUX)
    assert term_tmux.usable() is True
    assert isinstance(term_sessions.make_host_holder(), TmuxHolder)

    def missing(dirs: Any = None) -> str:
        raise ValueError("tmux is not installed.")

    monkeypatch.setattr(term_tmux, "program", missing)
    assert term_tmux.usable() is False
    holder = term_sessions.make_host_holder()
    assert type(holder) is term_sessions.PtyHolder and holder.survives_restart is False
    monkeypatch.setattr(term_tmux, "program", lambda dirs=term_tmux.PROGRAM_DIRS: TMUX)
    monkeypatch.setattr(term_tmux.runtime, "edition", lambda: "companion")
    assert term_tmux.usable() is False  # Companion: nothing changes


def _props(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln and not ln.startswith(("#", "["))]


def test_the_service_has_exactly_kibotos_user_and_protections_plus_the_extras():
    props = term_tmux.service_properties(True, "/var/lib/kiboto", "/var/lib/kiboto", "/mnt/storage")
    unit = _props(web_user.unit_text("/var/lib/kiboto", "/mnt/storage"))
    assert props[: len(unit)] == unit
    assert props[len(unit) :] == [
        "RuntimeDirectory=kiboto-term",
        "RuntimeDirectoryMode=0700",
        "Restart=no",
        "KillMode=control-group",
        "TasksMax=1024",
        f"Environment=PATH={term_tmux.PATH} LANG=C.UTF-8 COLORTERM=truecolor HOME=/var/lib/kiboto",
    ]
    for must in ("User=kiboto", "NoNewPrivileges=yes", "ProtectSystem=strict", "PrivateTmp=yes"):
        assert must in props
    # where Kiboto itself runs as root (web_user off), the service runs as root too: the extras only
    root = term_tmux.service_properties(False, "")
    assert root == [*term_tmux.EXTRAS, f"Environment=PATH={term_tmux.PATH} LANG=C.UTF-8 COLORTERM=truecolor"]
    assert not any(p.startswith(("User=", "AmbientCapabilities=")) for p in root)


def test_the_command_is_fixed():
    cmd = term_tmux.unit_command(TMUX, ["Restart=no"])
    assert cmd[:7] == ["systemd-run", "--unit", "kiboto-term", "--quiet", "--collect", "--description", cmd[6]]
    assert cmd[7:9] == ["-p", "Restart=no"]
    assert cmd[9:] == ["--", TMUX, "-D", "-S", "/run/kiboto-term/keep.sock", "-f", "/dev/null"]


def test_a_home_a_unit_file_cannot_name_is_left_out(monkeypatch: pytest.MonkeyPatch):
    import pwd

    homes = {"kiboto": "/var/lib/kiboto", "odd": "/home/with space", "rel": "home"}

    def getpwnam(name: str) -> Any:
        if name not in homes:
            raise KeyError(name)
        return SimpleNamespace(pw_dir=homes[name])

    monkeypatch.setattr(pwd, "getpwnam", getpwnam)
    assert term_tmux._home("kiboto") == "/var/lib/kiboto"
    assert term_tmux._home("odd") == term_tmux._home("rel") == term_tmux._home("nobody") == ""


class Systemd:
    def __init__(self, active: str = "inactive", start_code: int = 0) -> None:
        self.active = active
        self.start_code = start_code
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float = 20) -> tuple[int, str]:
        self.calls.append(list(cmd))
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0 if self.active == "active" else 3), self.active
        if cmd[:2] == ["systemctl", "stop"]:
            self.active = "inactive"
            return 0, ""
        if cmd[0] == "systemd-run":
            if self.start_code == 0:
                self.active = "active"
            return self.start_code, "" if self.start_code == 0 else "Failed to start transient service unit"
        return 0, ""


def test_keep_start_runs_the_service_once_as_kibotos_user(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(term_tmux, "program", lambda dirs=term_tmux.PROGRAM_DIRS: TMUX)
    monkeypatch.setattr(web_user, "is_on", lambda drop_in=web_user.DROP_IN: True)
    monkeypatch.setattr(term_tmux, "_home", lambda user: "/var/lib/kiboto" if user == "kiboto" else "/root")
    sd = Systemd()
    assert term_tmux.keep_start_here(sd) is True
    started = next(c for c in sd.calls if c[0] == "systemd-run")
    assert ["systemctl", "reset-failed", "kiboto-term"] in sd.calls
    assert "User=kiboto" in started and started[-7:] == term_tmux.unit_command(TMUX, [])[-7:]
    assert any(p.endswith("HOME=/var/lib/kiboto") for p in started)
    before = len(sd.calls)
    assert term_tmux.keep_start_here(sd) is True  # running already: nothing started again
    assert [c[0] for c in sd.calls[before:]] == ["systemctl"]

    monkeypatch.setattr(web_user, "is_on", lambda drop_in=web_user.DROP_IN: False)
    root = Systemd()
    assert term_tmux.keep_start_here(root) is True
    started = next(c for c in root.calls if c[0] == "systemd-run")
    assert not any(p.startswith("User=") for p in started) and any(p.endswith("HOME=/root") for p in started)

    failing = Systemd(start_code=1)
    assert term_tmux.keep_start_here(failing) is False

    going = Systemd(active="deactivating")
    waits: list[float] = []

    def pause(secs: float) -> None:
        waits.append(secs)
        going.active = "inactive"  # the server that ended its last session has gone

    assert term_tmux.keep_start_here(going, pause=pause) is True
    assert waits == [0.2] and any(c[0] == "systemd-run" for c in going.calls)

    def missing(dirs: Any = None) -> str:
        raise ValueError("tmux is not installed.")

    monkeypatch.setattr(term_tmux, "program", missing)
    with pytest.raises(ValueError):  # the door refuses: nothing is started
        term_tmux.keep_start_here(Systemd())


def test_keep_stop_stops_the_service_and_may_be_asked_again():
    sd = Systemd(active="active")
    assert term_tmux.keep_stop_here(sd) is True
    assert term_tmux.keep_stop_here(sd) is True
    assert ["systemctl", "stop", "kiboto-term"] in sd.calls

    class Stuck(Systemd):
        def __call__(self, cmd: list[str], timeout: float = 20) -> tuple[int, str]:
            self.calls.append(list(cmd))
            return (0, "active") if cmd[1] == "is-active" else (1, "")

    assert term_tmux.keep_stop_here(Stuck()) is False


def test_the_two_door_operations_take_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    for op in ("terminal.keep_start", "terminal.keep_stop"):
        assert host_door.OPERATIONS[op].args == {}
    done: list[str] = []
    monkeypatch.setattr(term_tmux, "keep_start_here", lambda: done.append("start") or True)
    monkeypatch.setattr(term_tmux, "keep_stop_here", lambda: done.append("stop") or True)
    assert host_door.handle({"op": "terminal.keep_start", "args": {}}, 999) == {"ok": True, "result": True}
    assert host_door.handle({"op": "terminal.keep_stop"}, 999) == {"ok": True, "result": True}
    refused = host_door.handle({"op": "terminal.keep_start", "args": {"user": "root"}}, 999)
    assert refused["ok"] is False and "takes nothing" in refused["error"]
    assert done == ["start", "stop"]
    audit = (tmp_path / "door-audit.log").read_text()
    assert "terminal.keep_start" in audit and "terminal.keep_stop" in audit


# ---- the web process's side, through the socket ----


def test_a_server_is_started_through_the_door_and_set_up(tm: dict[str, Any]):
    tmux, door = tm["tmux"], tm["door"]
    pid = term_tmux.new_session("abc123", 120, 40, "/bin/bash", "/var/lib/kiboto")
    assert door.asked == ["terminal.keep_start"]
    assert pid == 4000 and tmux.sessions == {"kb-abc123": (1_800_000_000, 4000)}
    names = [o[1] for o in tmux.options]
    assert names == [o[1] for o in term_tmux.OPTIONS] + ["default-terminal"]
    assert ("-as", "terminal-features", "xterm*:RGB") in tmux.options
    assert ("-g", "prefix", "None") in tmux.options and ("-s", "exit-empty", "off") in tmux.options
    made = next(c for c in tmux.calls if c[3] == "new-session")
    assert made[4:] == [
        "-d",
        "-P",
        "-F",
        "#{pane_pid}",
        "-s",
        "kb-abc123",
        "-x",
        "120",
        "-y",
        "40",
        "-c",
        "/var/lib/kiboto",
        "/bin/bash",
        "-i",
    ]
    # a second session finds the server running: the door is not asked again
    term_tmux.new_session("def456", 80, 24, "/bin/bash", "")
    assert door.asked == ["terminal.keep_start"]
    assert "-c" not in next(c for c in reversed(tmux.calls) if c[3] == "new-session")
    assert term_tmux.attach_argv("abc123") == [TMUX, "-S", str(tm["sock"]), "attach-session", "-t", "=kb-abc123"]


def test_no_server_no_session(tm: dict[str, Any]):
    tm["door"].refuse = True
    with pytest.raises(OSError, match="did not start"):
        term_tmux.new_session("abc123", 80, 24, "/bin/bash", "")
    tm["door"].refuse = False
    tm["tmux"].fail.add("new-session")
    with pytest.raises(OSError, match="did not start the shell"):
        term_tmux.new_session("abc123", 80, 24, "/bin/bash", "")


def test_a_service_that_never_answers(tm: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(term_tmux.door, "call", lambda op, **a: True)  # "started", yet no socket comes
    now = [0.0]

    def pause(secs: float) -> None:
        now[0] += secs

    with pytest.raises(OSError, match="did not answer"):
        term_tmux.ensure_server(clock=lambda: now[0], pause=pause)


def test_the_clients_questions_to_the_terminal_are_taken_out():
    attach = b"\x1b[?1h\x1b=\x1b[H\x1b[2J\x1b[1;24r\x1b[c\x1b[>c\x1b[>q\x1b]10;?\x1b\\\x1b]11;?\x1b\\\x1b[1;19H$ "
    assert term_tmux.without_queries(attach) == b"\x1b[?1h\x1b=\x1b[H\x1b[2J\x1b[1;24r\x1b[1;19H$ "
    assert term_tmux.without_queries(b"\x1b]4;12;?\x07ok\x1b[0c") == b"ok"
    kept = b"\x1b[31mred\x1b[0m \x1b[2;5H\x1b]0;title\x07"
    assert term_tmux.without_queries(kept) == kept and term_tmux.without_queries(b"plain") == b"plain"


def test_default_terminal_follows_the_terminfo_there(tmp_path: Path):
    assert term_tmux._default_terminal((str(tmp_path),)) == "screen-256color"
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "tmux-256color").write_text("")
    assert term_tmux._default_terminal((str(tmp_path),)) == "tmux-256color"


def test_listing_the_servers_sessions(tm: dict[str, Any]):
    tmux = tm["tmux"]
    assert term_tmux.list_sessions() is None  # no socket: no server
    tmux.up()
    assert term_tmux.list_sessions() == {}
    tmux.sessions = {"kb-a": (10, 11), "kb-b": (20, 21)}
    assert term_tmux.list_sessions() == {"kb-a": (10, 11), "kb-b": (20, 21)}
    tmux.fail.add("list-sessions")
    assert term_tmux.list_sessions() is None

    def no_sessions(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
        return 1, "no sessions"

    assert term_tmux.list_sessions(run=no_sessions) == {}

    def garbled(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
        return 0, "kb-a\t10\t11\nnot a line\nkb-c\tx\t1"

    assert term_tmux.list_sessions(run=garbled) == {"kb-a": (10, 11)}


def test_without_tmux_nothing_is_run(tm: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    def missing(dirs: Any = None) -> str:
        raise ValueError("tmux is not installed.")

    monkeypatch.setattr(term_tmux, "program", missing)
    tm["tmux"].up()
    assert term_tmux.list_sessions() is None and tm["tmux"].calls == []
    with pytest.raises(OSError):
        term_tmux.attach_argv("abc")


def test_capture_brings_back_history_as_a_screen_shows_it(tm: dict[str, Any]):
    tmux = tm["tmux"]
    tmux.up()
    tmux.history["kb-abc"] = "\x1b[32m$\x1b[0m ping\nreply 1\nreply 2"
    assert term_tmux.capture("abc") == b"\x1b[32m$\x1b[0m ping\r\nreply 1\r\nreply 2\r\n"
    call = tmux.calls[-1]
    assert call[3:] == ["capture-pane", "-p", "-e", "-J", "-S", "-10000", "-t", "=kb-abc:"]
    assert term_tmux.capture("other") == b""  # nothing printed

    def not_text(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    assert term_tmux.capture("abc", run=not_text) == b""


def test_ending_sessions_ends_the_server_with_the_last(tm: dict[str, Any]):
    tmux, door = tm["tmux"], tm["door"]
    term_tmux.new_session("a", 80, 24, "/bin/bash", "")
    term_tmux.new_session("b", 80, 24, "/bin/bash", "")
    term_tmux.end_session("a")
    assert "kill-server" not in tmux.verbs() and list(tmux.sessions) == ["kb-b"]
    term_tmux.end_session("b")
    assert tmux.verbs()[-1] == "kill-server" and not tm["sock"].exists()
    assert door.asked == ["terminal.keep_start"]
    term_tmux.end_session("b")  # gone already, no server: nothing more
    assert door.asked == ["terminal.keep_start"]


def test_a_server_that_stops_answering_is_stopped_by_the_door(tm: dict[str, Any]):
    tmux, door = tm["tmux"], tm["door"]
    term_tmux.new_session("a", 80, 24, "/bin/bash", "")
    tmux.fail |= {"kill-session", "list-sessions"}
    term_tmux.end_session("a")
    assert door.asked == ["terminal.keep_start", "terminal.keep_stop"] and not tm["sock"].exists()


def test_stop_server_is_the_backstop(tm: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    assert term_tmux.stop_server() is True and tm["door"].asked == []  # nothing runs
    tm["tmux"].up()
    assert term_tmux.stop_server() is True and tm["door"].asked == ["terminal.keep_stop"]
    tm["tmux"].up()
    tm["door"].refuse = True
    assert term_tmux.stop_server() is False
    monkeypatch.setattr(term_tmux.door, "available", lambda sock=None: False)
    assert term_tmux.stop_server() is False  # a socket, and no door to stop it


def test_tidy_ends_what_kiboto_does_not_list(tm: dict[str, Any]):
    tmux, door = tm["tmux"], tm["door"]
    assert term_tmux.tidy(set()) == [] and door.asked == []  # no server at all
    tmux.up()
    tmux.sessions = {"kb-keep": (1, 2), "kb-orphan": (1, 3), "other": (1, 4)}
    assert term_tmux.tidy({"kb-keep"}) == ["kb-orphan", "other"]
    assert list(tmux.sessions) == ["kb-keep"] and tm["sock"].exists()
    assert term_tmux.tidy(set()) == ["kb-keep"] and not tm["sock"].exists()  # none kept: the server goes
    tmux.up()
    tmux.fail.add("list-sessions")
    assert term_tmux.tidy(set()) == [] and door.asked == ["terminal.keep_stop"]


# ---- the tmux holder and the broker ----


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tm: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(term_sessions, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(term_sessions, "boot_id", lambda: "boot-a")
    # Kiboto's tmux client: a real program on a real pseudo-terminal (cat), as host_terminal starts it
    monkeypatch.setattr(term_tmux, "attach_argv", lambda sid: ["/bin/cat"])
    cfg = {"host_shell_enabled": True, "idle_timeout_seconds": 900, "keep_sessions": True}
    clock = Clock()
    audit: list[tuple[str, dict[str, Any]]] = []

    async def record(event: str, actor_id: str, actor_name: str, ip: str, details: dict[str, Any]) -> None:
        audit.append((event, details))

    def make() -> Broker:
        return Broker(
            clock=clock,
            wall=lambda: 1_800_000_000.0 + clock.now,
            audit=record,
            owner_ok=lambda uid: True,
            signed_in=lambda token: False,
            load_settings=lambda: dict(cfg, background_limit_seconds=3600),
        )

    return {**tm, "make": make, "clock": clock, "audit": audit, "dir": tmp_path, "cfg": cfg}


def _meta(env: dict[str, Any]) -> dict[str, Any]:
    return json.loads((env["dir"] / "terminal_sessions.json").read_text())


async def test_a_kept_host_shell_in_tmux(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    tmux = env["tmux"]
    fronts: list[int] = []
    monkeypatch.setattr(term_sessions, "_stat_front", lambda pid: fronts.append(pid) or (False, "rsync"))
    brk: Broker = env["make"]()
    s = await brk.create(owner_id="u-sam", owner_name="sam", kind="host", holder=TmuxHolder(), cols=90, rows=20)
    try:
        assert s.holder.name == "tmux" and s.holder.survives_restart is True
        assert list(tmux.sessions) == [f"kb-{s.id}"]  # named after the session
        made = next(c for c in tmux.calls if c[3] == "new-session")
        assert made[made.index("-x") + 1 : made.index("-x") + 4] == ["90", "-y", "20"]
        assert env["audit"][0] == (
            "terminal.session.started",
            {"sid": s.id, "kind": "host", "app": "", "holder": "tmux"},
        )
        assert _meta(env)["running"][0]["holder"] == "tmux"
        assert await s.holder.write(b"\x1b[>qthrough-the-client\n") is True
        for _ in range(200):
            if b"through-the-client" in bytes(s.ring):
                break
            await asyncio.sleep(0.01)
        assert b"through-the-client" in bytes(s.ring)  # the client's pty, both ways
        assert b"\x1b[>q" not in bytes(s.ring)  # the client's questions to the terminal never reach a screen
        listing = brk.listing("u-sam")["sessions"][0]
        assert (listing["busy"], listing["survives_restart"], listing["holder"]) == ("rsync", True, "tmux")
        assert fronts and set(fronts) == {4000}  # the shell's own terminal, not the client's
    finally:
        await brk.end(s.id, "ended_by_owner")
    assert tmux.verbs()[-2:] == ["list-sessions", "kill-server"] and tmux.sessions == {}
    await s.holder.close()  # once


# ---- Kiboto's own client going is not the shell ending (trialfix-2) ----


async def _client_lost(holder: TmuxHolder) -> None:
    """Kiboto's tmux client ends (as systemd ends it with kiboto.service); waits until the holder has looked."""
    first = getattr(holder, "_looking", None)
    holder.proc.kill()
    for _ in range(300):
        looking = getattr(holder, "_looking", None)
        if looking is not None and looking is not first and looking.done():
            return
        await asyncio.sleep(0.01)


async def test_kiboto_stopping_leaves_a_kept_shell_running_and_the_next_start_opens_it(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
):
    tmux = env["tmux"]
    monkeypatch.setattr(Z_STATE, "shutting_down", True)
    brk: Broker = env["make"]()
    s = await brk.create(owner_id="u-sam", owner_name="sam", kind="host", holder=TmuxHolder(), cols=90, rows=20)
    assert isinstance(s.holder, TmuxHolder)
    old = s.holder.proc
    await _client_lost(s.holder)
    assert brk.get(s.id) is s and s.ended == ""  # still listed, still running
    assert list(tmux.sessions) == [f"kb-{s.id}"] and "kill-session" not in tmux.verbs()
    assert "kill-server" not in tmux.verbs() and env["sock"].exists()
    assert s.holder.proc is old  # Kiboto is stopping: no new client
    assert [r["id"] for r in _meta(env)["running"]] == [s.id] and not _meta(env).get("ended")
    # the next Kiboto (same boot) opens it again
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    tmux.history[f"kb-{s.id}"] = "$ make\nbuilding"
    later: Broker = env["make"]()
    await later.ensure_loaded()
    try:
        back = later.get(s.id)
        assert back is not None and back.holder.name == "tmux" and b"building" in bytes(back.ring)
        assert later.listing("u-sam")["sessions"][0]["id"] == s.id
    finally:
        await later.end_all("keeping_off")
        await s.holder.close()
    assert tmux.sessions == {}


async def test_a_lost_client_is_started_again_while_kiboto_runs(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    tmux = env["tmux"]
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    brk: Broker = env["make"]()
    s = await brk.create(owner_id="u-sam", owner_name="sam", kind="host", holder=TmuxHolder(), cols=90, rows=20)
    holder = s.holder
    assert isinstance(holder, TmuxHolder)
    try:
        first = holder.proc
        await _client_lost(holder)
        assert brk.get(s.id) is s and not s.ended
        assert holder.proc is not None and holder.proc is not first and holder.fd >= 0  # a new client
        await holder.resize(70, 22)
        assert holder._size == (70, 22)
        assert await holder.write(b"after-the-new-client\n") is True
        for _ in range(200):
            if b"after-the-new-client" in bytes(s.ring):
                break
            await asyncio.sleep(0.01)
        assert b"after-the-new-client" in bytes(s.ring)
        for _ in range(TmuxHolder.REATTACH_MAX - 1):
            await _client_lost(holder)
        last = holder.proc
        await _client_lost(holder)  # once too often in a minute: it is left running, unseen
        assert holder.proc is last and brk.get(s.id) is s and list(tmux.sessions) == [f"kb-{s.id}"]
    finally:
        await brk.end(s.id, "ended_by_owner")
    assert tmux.sessions == {}


async def test_a_client_that_cannot_start_again_leaves_the_shell(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    brk: Broker = env["make"]()
    s = await brk.create(owner_id="u-sam", owner_name="sam", kind="host", holder=TmuxHolder(), cols=90, rows=20)
    holder = s.holder
    assert isinstance(holder, TmuxHolder)

    def broken(argv: list[str]) -> Any:
        raise OSError("no pty")

    monkeypatch.setattr(host_terminal, "spawn_program_pty", broken)
    try:
        await _client_lost(holder)
        assert holder.fd == -1 and brk.get(s.id) is s and list(env["tmux"].sessions) == [f"kb-{s.id}"]
        assert await holder.write(b"x") is False
    finally:
        await brk.end(s.id, "ended_by_owner")


@pytest.mark.parametrize("how", ["gone", "dead"])
async def test_a_shell_that_exits_still_ends_its_session(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, how: str
):
    tmux = env["tmux"]
    monkeypatch.setattr(Z_STATE, "shutting_down", True)  # even while Kiboto stops
    brk: Broker = env["make"]()
    s = await brk.create(owner_id="u-sam", owner_name="sam", kind="host", holder=TmuxHolder(), cols=90, rows=20)
    assert isinstance(s.holder, TmuxHolder)
    name = f"kb-{s.id}"
    if how == "gone":
        tmux.sessions.pop(name)  # the shell exited: tmux ended its session
    else:
        tmux.dead.add(name)  # a dead pane kept on
    await _client_lost(s.holder)
    for _ in range(300):
        if s.ended:
            break
        await asyncio.sleep(0.01)
    assert s.ended == "exited" and brk.get(s.id) is None
    assert [e["reason"] for e in brk.ended] == ["exited"] and _meta(env)["running"] == []
    assert tmux.sessions == {} and not env["sock"].exists()  # cleaned up: the server went with its last session


def test_session_alive(tm: dict[str, Any]):
    tmux = tm["tmux"]
    assert term_tmux.session_alive("a") is False  # no server
    tmux.up()
    assert term_tmux.session_alive("a") is False
    tmux.sessions["kb-a"] = (1, 4100)
    assert term_tmux.session_alive("a") is True
    tmux.dead.add("kb-a")
    assert term_tmux.session_alive("a") is False
    tmux.fail.add("list-panes")
    assert term_tmux.session_alive("a") is False


def test_the_kept_sessions_service_is_not_part_of_kibotos():
    """kiboto.service stopping (KillMode=control-group) ends its own processes only: the tmux server runs in its own
    transient unit, with nothing that binds it to kiboto.service."""
    cmd = term_tmux.unit_command(TMUX, term_tmux.service_properties(True, "/var/lib/kiboto", "/var/lib/kiboto"))
    assert cmd[:3] == ["systemd-run", "--unit", "kiboto-term"] and "--scope" not in cmd
    props = [cmd[i + 1] for i, word in enumerate(cmd) if word == "-p"]
    assert not [p for p in props if p.split("=")[0] in ("PartOf", "BindsTo", "Requires", "Requisite", "Slice")]
    unit = (Path(__file__).resolve().parents[1] / "packaging" / "kiboto.service").read_text(encoding="utf-8")
    assert "kiboto-term" not in unit and "KillMode" not in unit


async def test_without_the_service_the_shell_is_held_in_memory(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    env["door"].refuse = True
    holder = TmuxHolder()
    with pytest.raises(OSError, match="test mode"):  # held in memory as before: never a real shell in tests
        await holder.start(80, 24, lambda _b: None, lambda _w: None)
    assert (holder.name, holder.survives_restart) == ("pty", False)
    assert holder.foreground() == (True, "")
    await holder.close()
    assert "kill-session" not in env["tmux"].verbs()


async def test_a_client_that_cannot_start_ends_its_tmux_session(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    def broken(argv: list[str]) -> Any:
        raise OSError("no pty")

    monkeypatch.setattr(host_terminal, "spawn_program_pty", broken)
    holder = TmuxHolder("abc")
    with pytest.raises(OSError):
        await holder.start(80, 24, lambda _b: None, lambda _w: None)
    assert env["tmux"].sessions == {} and "kill-session" in env["tmux"].verbs()


def _running(sid: str, holder: str, **kw: Any) -> dict[str, Any]:
    row = {
        "id": sid,
        "owner_id": "u-sam",
        "owner_name": "sam",
        "kind": "host",
        "name": f"job {sid}",
        "app": "",
        "started_at": 1_800_000_000.0 + 1000.0 - 7200,
        "holder": holder,
    }
    return {**row, **kw}


async def test_kiboto_start_opens_the_sessions_tmux_kept(env: dict[str, Any]):
    tmux, clock = env["tmux"], env["clock"]
    tmux.up()
    tmux.sessions = {"kb-alive": (1, 4100), "kb-orphan": (1, 4101)}
    tmux.history["kb-alive"] = "$ ping 192.0.2.1\n64 bytes from 192.0.2.1"
    rows = [
        _running("alive", "tmux"),
        _running("gone", "tmux"),
        _running("inmem", "pty"),
        _running("odd", "tmux", kind="container"),
        _running("bell", "tmux", name="ring\x07"),
        {"holder": "tmux"},
    ]
    tmux.sessions["kb-odd"] = (1, 4102)
    tmux.sessions["kb-bell"] = (1, 4103)
    (env["dir"] / "terminal_sessions.json").write_text(json.dumps({"boot_id": "boot-a", "running": rows}))
    brk: Broker = env["make"]()
    brk.load()  # the first look keeps the tmux rows listed until the reconcile has looked
    assert {r.get("id") for r in _meta(env)["running"]} == {"alive", "gone", "odd", "bell"}
    await brk.ensure_loaded()
    try:
        s = brk.get("alive")
        assert s is not None and s.holder.name == "tmux" and s.name == "job alive"
        assert bytes(s.ring).startswith(b"$ ping 192.0.2.1\r\n64 bytes from 192.0.2.1\r\n")
        assert clock.now - s.created_at == pytest.approx(7200)  # its 7 days count from its real start
        reasons = {e["id"]: e["reason"] for e in brk.ended}
        assert reasons == {"gone": "ended_away", "inmem": "kiboto_restarted", "odd": "ended_away", "bell": "ended_away"}
        assert set(tmux.sessions) == {"kb-alive"}  # what Kiboto does not list ended
        assert [r["id"] for r in _meta(env)["running"]] == ["alive"]
        await brk.ensure_loaded()  # once
        assert brk._sweep is not None  # its limits count again
    finally:
        await brk.end_all("keeping_off")
    assert tmux.sessions == {} and not env["sock"].exists()


async def test_after_the_machine_restarted_nothing_is_looked_for(env: dict[str, Any]):
    rows = [_running("alive", "tmux")]
    (env["dir"] / "terminal_sessions.json").write_text(json.dumps({"boot_id": "boot-old", "running": rows}))
    brk: Broker = env["make"]()
    await brk.ensure_loaded()
    assert [(e["id"], e["reason"]) for e in brk.ended] == [("alive", "machine_restarted")]
    assert env["tmux"].calls == []


async def test_a_kept_session_that_cannot_be_opened_again(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    tmux = env["tmux"]
    tmux.up()
    tmux.sessions = {"kb-alive": (1, 4100)}
    rows = [_running("alive", "tmux")]
    (env["dir"] / "terminal_sessions.json").write_text(json.dumps({"boot_id": "boot-a", "running": rows}))

    def broken(argv: list[str]) -> Any:
        raise OSError("no pty")

    monkeypatch.setattr(host_terminal, "spawn_program_pty", broken)
    brk: Broker = env["make"]()
    await brk.ensure_loaded()
    assert brk.sessions == {} and [e["reason"] for e in brk.ended] == ["ended_away"]
    assert tmux.sessions == {} and not env["sock"].exists()


async def test_resume_at_start(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    term_sessions.resume_at_start()
    assert term_sessions._BROKER is None  # no tmux service: nothing at all
    env["tmux"].up()
    brk: Broker = env["make"]()
    term_sessions.reset_for_tests(brk)
    term_sessions.resume_at_start()
    assert brk._resume_task is not None
    await brk._resume_task
    assert brk._loaded and not env["sock"].exists()  # nothing kept: the empty server went

    async def fails() -> None:
        raise OSError("disk")

    later: Broker = env["make"]()
    monkeypatch.setattr(later, "ensure_loaded", fails)
    await term_sessions._resume(later)  # said, never raised


async def test_turning_keeping_off_stops_the_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from backend.api import elevation_auth, terminal
    from backend.auth import AuthenticatedPrincipal

    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(term_sessions, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(terminal, "log_security_event", lambda *a, **k: None)
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda p: False)
    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code: None)
    term_sessions.reset_for_tests(Broker(audit=_no_audit, owner_ok=lambda uid: True, signed_in=lambda t: False))
    stops: list[int] = []
    monkeypatch.setattr(term_tmux, "stop_server", lambda: stops.append(1) or True)
    sam = AuthenticatedPrincipal({"user_id": "u-sam", "username": "sam", "role_id": "admin", "scopes": ["*"]})
    req = terminal.TerminalSettingsRequest
    await terminal.put_terminal_settings(req(keep_sessions=True, host_shell_enabled=True, current_password="pw"), sam)
    assert stops == []
    await terminal.put_terminal_settings(req(keep_sessions=False), sam)
    assert stops == [1]
    await terminal.put_terminal_settings(req(idle_timeout_seconds=600), sam)
    assert stops == [1]
    await terminal.put_terminal_settings(req(host_shell_enabled=False), sam)
    assert stops == [1, 1]


async def _no_audit(*_a: Any) -> None:
    return None


def test_the_install_brings_tmux_on_kiboto_os_only():
    from backend.services import native_update

    root = Path(__file__).resolve().parents[1]
    assert "tmux" in native_update.tools_of(str(root))  # installs and updates add it; the offline pool carries it
    assert "tmux" not in (root / "Dockerfile").read_text(encoding="utf-8")  # Companion: nothing changes
