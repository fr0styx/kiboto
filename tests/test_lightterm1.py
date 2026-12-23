"""Light machine terminals and desktops (lightterm-1): the password remembered per browser session and its
off switch, light machines as Terminal targets and kept sessions, no shell left behind when a terminal
closes or the machine stops, Add a desktop's fixed steps, and Screen's proxy. Nothing here enters a guest."""

import asyncio
import json
import os
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from backend import door, secret_box
from backend.api import containers as containers_api
from backend.api import elevation_auth, terminal
from backend.errors import ApiError
from backend.services import (
    host_door,
    host_terminal,
    light_pass,
    lxc_desktop,
    lxc_host,
    lxc_machines,
    lxc_screen,
    lxc_terminal,
    terminal_gate,
)
from tests.test_terminal import FakeWebSocket, _principal


def _person(created: float = 1000.0, **extra):
    return _principal("*", created_at=created, **extra)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(host_terminal, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(terminal, "log_security_event", Mock())
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(elevation_auth, "check_person", Mock(return_value=None))
    monkeypatch.setattr(terminal.elevation_password, "has_code", lambda uid: True)
    monkeypatch.setattr(terminal_gate, "_permits", {})
    return _person()


# --- 1. the password, remembered for this browser session, and its switch ----------------------------------


async def test_password_is_remembered_for_this_session_only_and_expires(env, monkeypatch):
    first = await terminal.post_light_permit(
        "lab", terminal.LightPermitRequest(current_password="pw", remember_seconds=900), env
    )
    assert first.permit and first.asked and first.remembered_until
    elevation_auth.check_person.assert_called_once()
    logged = terminal.log_security_event.call_args
    assert logged.args[0] == "terminal.light.remembered" and logged.kwargs["details"]["minutes"] == 15
    assert "pw" not in json.dumps(logged.kwargs["details"])

    elevation_auth.check_person.reset_mock()
    again = await terminal.post_light_permit("lab", terminal.LightPermitRequest(), env)
    assert again.permit and not again.asked
    assert terminal_gate.take(again.permit, env.user_id, "light/lab")
    elevation_auth.check_person.assert_not_called()

    # another sign-in of the same person (another browser) and another administrator are asked
    for other in (_person(created=2000.0), _principal("*", username="sam", created_at=1000.0)):
        assert (await terminal.post_light_permit("lab", terminal.LightPermitRequest(), other)).status_code == 409

    # after the time chosen it is asked again
    real = time.time
    monkeypatch.setattr(light_pass.time, "time", lambda: real() + 901)
    assert (await terminal.post_light_permit("lab", terminal.LightPermitRequest(), env)).status_code == 409


async def test_until_sign_out_and_no_remembering_for_tokens(env):
    reply = await terminal.post_light_permit(
        "lab", terminal.LightPermitRequest(current_password="pw", remember_seconds=0), env
    )
    assert reply.remembered_until == 0.0 and light_pass.has(env, now=time.time() + 10 * 86400)
    light_pass.clear()
    # a stream ticket (the browser's WebSocket) belongs to the session it came from
    ticket = _principal("*", is_stream_ticket=True, session_created=1000.0)
    assert light_pass._session(ticket) == light_pass._session(env)
    with pytest.raises(ApiError):
        await terminal.post_light_permit("lab", terminal.LightPermitRequest(remember_seconds=60), env)
    proxy = _person(is_proxy_sso=True)
    asked = await terminal.post_light_permit(
        "lab", terminal.LightPermitRequest(current_password="pw", remember_seconds=900), proxy
    )
    assert asked.permit and asked.remembered_until is None
    assert (await terminal.post_light_permit("lab", terminal.LightPermitRequest(), proxy)).status_code == 409
    with pytest.raises(ValueError):
        light_pass.grant(env, 7)


async def test_switch_off_asks_the_password_once_is_logged_and_on_again_forgets(env):
    assert light_pass.ask_password()  # on by default: nothing changes on upgrade
    assert (await terminal.get_light_terminal_settings(env)).ask_password
    refused = await terminal.put_light_terminal_settings(terminal.LightTerminalSettingsRequest(ask_password=False), env)
    assert refused.status_code == 409 and light_pass.ask_password()
    terminal.log_security_event.assert_not_called()

    off = await terminal.put_light_terminal_settings(
        terminal.LightTerminalSettingsRequest(ask_password=False, current_password="pw"), env
    )
    assert off.ask_password is False and not light_pass.ask_password()
    elevation_auth.check_person.assert_called_once()
    event = terminal.log_security_event.call_args
    assert event.args[:2] == ("terminal.light.ask_password", "success")
    assert event.kwargs["details"] == {"ask_password": False}

    elevation_auth.check_person.reset_mock()
    other = _principal("*", username="sam", created_at=5.0)  # any administrator, no password
    free = await terminal.post_light_permit("lab", terminal.LightPermitRequest(), other)
    assert free.permit and not free.asked
    elevation_auth.check_person.assert_not_called()

    light_pass.grant(env, 3600)
    on = await terminal.put_light_terminal_settings(terminal.LightTerminalSettingsRequest(ask_password=True), env)
    assert on.ask_password and light_pass.ask_password()
    elevation_auth.check_person.assert_not_called()  # turning it on needs no password
    assert terminal.log_security_event.call_args.kwargs["details"] == {"ask_password": True}
    assert not light_pass.has(env)  # remembered before: asked again
    assert (await terminal.post_light_permit("lab", terminal.LightPermitRequest(), env)).status_code == 409

    for who in (_principal("system:config", role="helper"), _principal("*", is_api_token=True)):
        with pytest.raises((HTTPException, ApiError)):
            await terminal.put_light_terminal_settings(terminal.LightTerminalSettingsRequest(ask_password=True), who)


async def test_host_shell_still_asks_with_light_terminals_remembered_or_off(env, monkeypatch):
    light_pass.set_ask_password(False)
    light_pass.grant(env, 0)
    monkeypatch.setattr(
        host_terminal, "load_settings", lambda: {"host_shell_enabled": True, "idle_timeout_seconds": 900}
    )
    reply = await terminal.post_host_terminal_permit(terminal.HostPermitRequest(), env)
    assert reply.status_code == 409


# --- 2. light machines in the Terminal app ---------------------------------------------------------------


def test_running_light_machines_are_terminal_targets(monkeypatch):
    rows = [
        {"name": "web-1", "state": "running", "terminal": True, "distro": "ubuntu", "release": "24.04"},
        {"name": "debian-1", "state": "running", "terminal": True, "distro": "debian", "release": "13"},
        {"name": "off-1", "state": "stopped", "terminal": False, "distro": "debian", "release": "13"},
        {"name": "Bad name", "state": "running", "terminal": True},
    ]
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(lxc_machines, "containers", lambda: rows)
    assert [m.name for m in terminal._list_running_lights()] == ["debian-1", "web-1"]
    lxc_machines.usable.side_effect = lxc_machines.Unavailable("off")
    assert terminal._list_running_lights() == []


async def test_kept_light_session_needs_its_permit_and_leaves_door_room(env, monkeypatch):
    started = AsyncMock()
    monkeypatch.setattr(terminal, "_start_and_serve", started)
    monkeypatch.setattr(terminal, "_authenticate_ws", AsyncMock(return_value=env))
    monkeypatch.setattr(terminal, "_keeping", AsyncMock(return_value=True))
    monkeypatch.setattr(terminal, "_room_refusal", lambda *a: "")
    broker = SimpleNamespace(sessions={}, ensure_loaded=AsyncMock())
    monkeypatch.setattr(terminal.term_sessions, "broker", lambda: broker)

    ws = FakeWebSocket(query_params={"keep": "1", "permit": "nope"})
    await terminal.websocket_light_terminal(ws, "lab")
    assert ws.closed == [(1008, "Administrator permission required")]
    started.assert_not_awaited()

    ws = FakeWebSocket(query_params={"keep": "1", "permit": terminal_gate.issue(env.user_id, "light/lab")})
    await terminal.websocket_light_terminal(ws, "lab")
    assert ws.accepted
    kwargs = started.await_args.kwargs
    assert kwargs["kind"] == "light" and kwargs["container_id"] == "lab"
    assert isinstance(kwargs["holder"], lxc_terminal.LightHolder) and kwargs["holder"].machine == "lab"

    broker.sessions = {str(i): SimpleNamespace(kind="light", ended="") for i in range(lxc_terminal.DOOR_SLOTS)}
    ws = FakeWebSocket(query_params={"keep": "1", "permit": terminal_gate.issue(env.user_id, "light/lab")})
    await terminal.websocket_light_terminal(ws, "lab")
    assert "light machine sessions" in ws.closed[0][1]
    assert started.await_count == 1


async def test_reattach_to_a_kept_light_session_takes_its_own_permit(env):
    session = SimpleNamespace(kind="light", container_id="lab", id="abcdefghijkl")
    for target, way in (("light/lab", "permit"), ("light/other", ""), ("lab", "")):
        ws = FakeWebSocket(query_params={"permit": terminal_gate.issue(env.user_id, target)})
        assert await terminal._attach_via(ws, env, session) == way


# --- 5. no shell left behind --------------------------------------------------------------------------------


def _children_of_me() -> list[tuple[int, str]]:
    """This process's children and their state (Z: a zombie), zombies included. Linux reads /proc (the CI
    container has no ps); elsewhere (a Mac) ps lists them, itself left out."""
    me = os.getpid()
    if os.path.isdir("/proc/self"):
        out = []
        for entry in os.listdir("/proc"):
            if not entry.isdecimal():
                continue
            try:
                with open(f"/proc/{entry}/stat", encoding="utf-8", errors="replace") as fh:
                    fields = fh.read().rpartition(")")[2].split()  # the name before ")" may hold spaces
            except OSError:
                continue  # ended meanwhile
            if len(fields) >= 2 and int(fields[1]) == me:
                out.append((int(entry), fields[0]))
        return out
    ps = subprocess.Popen(["ps", "-A", "-o", "pid=,ppid=,stat="], stdout=subprocess.PIPE, text=True)
    text, _err = ps.communicate()
    rows = [line.split() for line in text.splitlines() if line.strip()]
    return [(int(r[0]), r[2]) for r in rows if len(r) >= 3 and int(r[1]) == me and int(r[0]) != ps.pid]


def test_closing_a_terminal_ends_and_reaps_its_shell_no_zombie_left(monkeypatch):
    before = {pid for pid, _stat in _children_of_me()}
    attach = subprocess.Popen(["sleep", "30"], start_new_session=True)  # stands for lxc-attach
    shell = subprocess.Popen(["sleep", "30"])  # the guest's shell, re-parented here once lxc-attach ends
    monkeypatch.setattr(lxc_terminal, "_descendants", lambda pid: [shell.pid] if pid == attach.pid else [])
    monkeypatch.setattr(lxc_terminal, "SHELL_WAIT", 0.1)
    master, slave = os.openpty()
    os.close(slave)
    session = lxc_terminal.Session(master, attach)
    with lxc_terminal._lock:
        lxc_terminal._sessions[id(session)] = ("lab", session)
    session.close()
    assert attach.returncode is not None
    with pytest.raises(ChildProcessError):
        os.waitpid(shell.pid, os.WNOHANG)  # already waited for: no zombie
    after = _children_of_me()
    assert {pid for pid, _stat in after} - before == set(), after
    assert not [pid for pid, stat in after if stat.startswith("Z")]
    assert lxc_terminal.open_count("lab") == 0
    session.close()  # twice is harmless


def test_stopping_a_machine_ends_its_open_terminals_first(monkeypatch):
    attach = subprocess.Popen(["sleep", "30"], start_new_session=True)
    monkeypatch.setattr(lxc_terminal, "_descendants", lambda pid: [])
    master, slave = os.openpty()
    os.close(slave)
    session = lxc_terminal.Session(master, attach)
    with lxc_terminal._lock:
        lxc_terminal._sessions[id(session)] = ("lab", session)
    seen = []

    def root(op, here, **args):
        seen.append((op, attach.poll() is not None))

    monkeypatch.setattr(lxc_machines, "_root", root)
    monkeypatch.setattr(lxc_machines, "one", lambda name: {"name": name, "state": "stopped"})
    monkeypatch.setattr(lxc_terminal, "END_WAIT", 0.2)
    monkeypatch.setattr(lxc_terminal.end_all, "__defaults__", (0.2,))
    started = time.monotonic()
    assert lxc_machines.stop("lab", False)["state"] == "stopped"
    assert seen == [("lxc.stop", True)]  # the terminal's attach had ended before the stop
    assert time.monotonic() - started < 5
    session.close()


def test_a_closed_door_terminal_and_a_stop_close_the_socket():
    a, b = __import__("socket").socketpair()
    master, slave = os.openpty()
    os.close(slave)
    session = lxc_terminal.Session(master, a)
    with lxc_terminal._lock:
        lxc_terminal._sessions[id(session)] = ("lab", session)
    session.end()
    assert b.recv(1) == b""  # the door sees the end and ends the shell on its side
    session.kill()  # nothing to kill here: the door does
    session.close()
    assert lxc_terminal.open_count() == 0
    b.close()


def test_light_holder_is_a_pty_holder_that_reports_open_errors_as_os_errors(monkeypatch):
    holder = lxc_terminal.LightHolder("lab")
    assert holder.name == "light" and holder.survives_restart is False
    monkeypatch.setattr(lxc_terminal, "_open", Mock(side_effect=ValueError("Light machine is not running")))
    with pytest.raises(OSError):
        holder._attach()


# --- 3. Add a desktop: fixed steps, never a shell, passwords only on standard input --------------------------


@pytest.fixture
def guest(monkeypatch):
    calls = []
    answers = {}

    def run_bounded(cmd, timeout, input=b"", capture_output=True):
        calls.append({"argv": list(cmd), "input": input})
        inner = cmd[cmd.index("--") + 1 :]
        rc, out = answers.get(inner[0], (0, b""))
        if inner[:2] == ["getent", "passwd"]:
            out = f"{inner[2]}:x:1000:1000::/home/{inner[2]}:/bin/bash\n".encode()
        if inner[0] == "df":
            out = b"Filesystem 1024-blocks Used Available Capacity Mounted on\nrootfs 9000000 1 8000000 1% /\n"
        if inner[0] == "vncpasswd":
            out = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        return subprocess.CompletedProcess(cmd, rc, out, b"")

    from backend import proc

    monkeypatch.setattr(proc, "run_bounded", run_bounded)
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {"distro": "debian"}})
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "running")
    monkeypatch.setattr(lxc_host, "lxcpath", lambda: "/var/lib/kiboto/lxc")
    return SimpleNamespace(calls=calls, answers=answers)


FIXED_PROGRAMS = {
    "df", "getent", "apt-get", "id", "useradd", "chpasswd", "vncpasswd", "mkdir", "tee", "chmod", "systemctl",
    "adduser", "rm",
}  # fmt: skip


def test_every_step_runs_fixed_programs_inside_the_machine_only(guest):
    for step in lxc_desktop.ADD_STEPS:
        secret = "s3cret-pass" if step == "user" else "Ab3dEf7h" if step == "screen" else ""
        assert lxc_desktop.step_here("lab", step, "sam", secret) == {"step": step}
    for step in lxc_desktop.REMOVE_STEPS:
        lxc_desktop.step_here("lab", step, "sam", "")
    for call in guest.calls:
        argv = call["argv"]
        assert argv[:5] == ["lxc-attach", "-P", "/var/lib/kiboto/lxc", "-n", "lab"]
        assert "--clear-env" in argv
        inner = argv[argv.index("--") + 1 :]
        program = inner[inner.index("--") + 1] if inner[0] == "runuser" else inner[0]
        assert program in FIXED_PROGRAMS, inner  # never a shell, never a name as a program
        assert "-c" not in inner
        joined = " ".join(argv)
        assert "s3cret-pass" not in joined and "Ab3dEf7h" not in joined  # passwords never in arguments
    programs = [c["argv"][c["argv"].index("--") + 1 :] for c in guest.calls]
    assert ["apt-get", "install", "-y", "--no-install-recommends", *lxc_desktop.PACKAGES] in programs
    assert ["useradd", "-m", "-s", "/bin/bash", "--", "sam"] not in programs  # sam exists (id answered 0)
    stdin = [c["input"] for c in guest.calls if c["input"]]
    assert b"sam:s3cret-pass\n" in stdin and b"Ab3dEf7h\n" in stdin
    unit = next(c["input"] for c in guest.calls if c["argv"][-1] == lxc_desktop.UNIT_PATH).decode()
    assert "User=sam" in unit and "-SecurityTypes VncAuth" in unit and "Ab3dEf7h" not in unit
    assert ["apt-get", "purge", "-y", *lxc_desktop.PACKAGES] in programs


def test_the_screen_password_lives_where_tigervnc_115_starts_with_it(guest):
    """Debian 13's TigerVNC (1.15) moves ~/.vnc to ~/.config/tigervnc and exits when it can't: no ~/.vnc is made."""
    lxc_desktop.step_here("lab", "screen", "sam", "Ab3dEf7h")
    programs = [c["argv"][c["argv"].index("--") + 1 :] for c in guest.calls]
    assert ["runuser", "-u", "sam", "--", "mkdir", "-p", "-m", "700", "/home/sam/.config/tigervnc"] in programs
    assert ["runuser", "-u", "sam", "--", "tee", "/home/sam/.config/tigervnc/passwd"] in programs
    assert not any("/home/sam/.vnc" in arg for argv in programs for arg in argv)
    unit = next(c["input"] for c in guest.calls if c["argv"][-1] == lxc_desktop.UNIT_PATH).decode()
    assert "-PasswordFile /home/sam/.config/tigervnc/passwd" in unit
    guest.calls.clear()
    lxc_desktop.step_here("lab", "purge", "sam", "")
    rm = [c["argv"][c["argv"].index("--") + 1 :] for c in guest.calls if "rm" in c["argv"]]
    assert rm and "/home/sam/.config/tigervnc/passwd" in rm[-1] and "/home/sam/.vnc/passwd" in rm[-1]


def test_new_user_needs_a_password_and_names_never_reach_a_shell(guest):
    guest.answers["id"] = (1, b"")
    with pytest.raises(lxc_desktop.DesktopError, match="give a password"):
        lxc_desktop.step_here("lab", "user", "newbie", "")
    lxc_desktop.step_here("lab", "user", "newbie", "pw")
    assert ["useradd", "-m", "-s", "/bin/bash", "--", "newbie"] in [
        c["argv"][c["argv"].index("--") + 1 :] for c in guest.calls
    ]
    for bad in ("root", "-rf", "sam; reboot", "$(id)", "a b", "Sam", "x" * 40, "", "nobody"):
        with pytest.raises(lxc_rules_refused()):
            lxc_desktop.step_here("lab", "user", bad, "pw")
    with pytest.raises(lxc_rules_refused()):
        lxc_desktop.step_here("lab", "rm -rf /", "sam", "")
    with pytest.raises(lxc_rules_refused()):
        lxc_desktop.check_password("a\nb", required=False)


def lxc_rules_refused():
    return lxc_desktop.Refused


def test_steps_say_why_they_failed(guest, monkeypatch):
    guest.answers["getent"] = (2, b"")
    with pytest.raises(lxc_desktop.DesktopError) as err:
        lxc_desktop.step_here("lab", "check", "sam", "")
    assert lxc_desktop.code_of(err.value) == "no_network"
    guest.answers.pop("getent")
    guest.answers["apt-get"] = (100, b"Temporary failure resolving 'deb.debian.org'")
    with pytest.raises(lxc_desktop.DesktopError) as err:
        lxc_desktop.step_here("lab", "lists", "sam", "")
    assert lxc_desktop.code_of(err.value) == "no_network"
    assert lxc_desktop.words_of(err.value) == "lab could not reach its package servers."
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {"distro": "alpine"}})
    with pytest.raises(lxc_desktop.DesktopError) as err:
        lxc_desktop.step_here("lab", "check", "sam", "")
    assert lxc_desktop.code_of(err.value) == "distro"
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {"distro": "debian"}})
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "stopped")
    with pytest.raises(lxc_desktop.DesktopError) as err:
        lxc_desktop.step_here("lab", "check", "sam", "")
    assert lxc_desktop.code_of(err.value) == "not_running"
    assert lxc_desktop.code_of(RuntimeError("odd")) == "failed"


def test_too_little_space_and_system_accounts_are_refused(guest, monkeypatch):
    from backend import proc

    real = proc.run_bounded

    def small(cmd, timeout, input=b"", capture_output=True):
        if "df" in cmd:
            return subprocess.CompletedProcess(cmd, 0, b"h\nrootfs 1 1 1000 1% /\n", b"")
        if "passwd" in cmd:
            return subprocess.CompletedProcess(cmd, 0, b"sam:x:5:5::/home/sam:/bin/sh\n", b"")
        return real(cmd, timeout, input=input, capture_output=capture_output)

    monkeypatch.setattr(proc, "run_bounded", small)
    with pytest.raises(lxc_desktop.DesktopError) as err:
        lxc_desktop.step_here("lab", "check", "sam", "")
    assert lxc_desktop.code_of(err.value) == "disk"
    with pytest.raises(lxc_desktop.DesktopError, match="system account"):
        lxc_desktop.step_here("lab", "user", "sam", "")


def test_the_door_takes_one_fixed_shaped_desktop_step():
    op = host_door.OPERATIONS["lxc.desktop"]
    assert set(op.args) == {"name", "step", "user", "secret"}
    assert op.at_once <= 2 and door.LONG["lxc.desktop"] >= 1800


def test_add_and_remove_run_as_a_job_and_keep_the_screen_password_sealed(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(lxc_machines, "PATH", str(tmp_path / "lxc_machines.json"))
    monkeypatch.setattr(lxc_machines, "one", lambda name: {"name": name, "distro": "debian", "state": "running"})
    steps = []
    done = []

    def step(name, step, user, secret):
        steps.append((step, user, bool(secret)))

    monkeypatch.setattr(lxc_desktop, "_step", step)
    monkeypatch.setattr(lxc_desktop.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    from backend.services.jobs import job_manager

    monkeypatch.setattr(job_manager, "finish", lambda job_id, status, **kw: done.append((status, kw)))
    lxc_desktop.start_add("lab", "sam", "s3cret-pass", "admin")
    assert [s[0] for s in steps] == list(lxc_desktop.ADD_STEPS)
    assert ("user", "sam", True) in steps and ("screen", "sam", True) in steps
    note = lxc_machines.desktop_note("lab")
    assert note["state"] == "on" and secret_box.is_sealed(note["vnc"])
    screen = lxc_desktop.screen_password("lab")
    assert len(screen) == 8 and screen.isalnum()
    raw = (tmp_path / "lxc_machines.json").read_text()
    assert screen not in raw and "s3cret-pass" not in raw
    view = lxc_machines._desktop_view(
        {"distro": "debian", "state": "running", "ips": ["192.0.2.12"]}, {"desktop": note}
    )
    assert "vnc" not in view and view["state"] == "on" and view["user"] == "sam"

    steps.clear()
    monkeypatch.setattr(lxc_desktop, "_step", Mock(side_effect=RuntimeError("no_network: lab could not reach")))
    lxc_desktop.start_remove("lab", "admin")
    failed = lxc_machines.desktop_note("lab")
    assert failed["state"] == "failed" and failed["code"] == "no_network" and failed["was"] == "remove"
    assert done[-1][0] == "error"
    assert lxc_desktop.screen_password("lab") == ""  # no Screen while it is not on
    monkeypatch.setattr(lxc_desktop, "_step", step)
    lxc_desktop.start_remove("lab", "admin")
    assert lxc_machines.desktop_note("lab") is None
    assert "s3cret-pass" not in caplog.text and screen not in caplog.text


def test_add_is_refused_on_other_systems_stopped_or_busy_machines(monkeypatch, tmp_path):
    monkeypatch.setattr(lxc_machines, "PATH", str(tmp_path / "lxc_machines.json"))
    rows = {"name": "lab", "distro": "alpine", "state": "running"}
    monkeypatch.setattr(lxc_machines, "one", lambda name: rows)
    with pytest.raises(lxc_desktop.Refused, match="Debian and Ubuntu"):
        lxc_desktop.start_add("lab", "sam", "", "admin")
    rows.update(distro="debian", state="stopped")
    with pytest.raises(lxc_desktop.Refused, match="Start lab"):
        lxc_desktop.start_add("lab", "sam", "", "admin")
    rows.update(state="running")
    lxc_machines.note_desktop("lab", {"state": "adding", "user": "sam"})
    with pytest.raises(lxc_desktop.Refused, match="being changed"):
        lxc_desktop.start_add("lab", "sam", "", "admin")


def test_remote_desktop_address_only_on_the_home_network():
    note = {"desktop": {"state": "on", "user": "sam"}}
    bridged = {"distro": "debian", "state": "running", "ips": ["192.0.2.12"], "network": "br0"}
    assert lxc_machines._desktop_view(bridged, note)["rdp"] == "192.0.2.12:3389"
    nat = {**bridged, "network": "nat", "ips": ["10.0.3.14"]}
    assert lxc_machines._desktop_view(nat, note)["rdp"] == ""
    assert lxc_machines._desktop_view({**bridged, "distro": "alpine"}, {})["can"] is False


async def test_desktop_routes_are_admin_only_and_never_echo_the_password(monkeypatch):
    log = Mock()
    monkeypatch.setattr(containers_api, "log_security_event", log)
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(lxc_desktop, "start_add", Mock(return_value="job-1"))
    monkeypatch.setattr(lxc_desktop, "start_remove", Mock(return_value="job-2"))
    admin = _person()
    light_pass.grant(admin, 900)  # the password remembered (asking it: tests/test_lxcsec2.py)
    body = containers_api.LightDesktopIn(user="sam", password="s3cret-pass")
    assert await containers_api.add_desktop("lab", body, admin) == {"job_id": "job-1"}
    assert log.call_args.args[0] == "lxc.desktop.add"
    assert "s3cret-pass" not in json.dumps(log.call_args.kwargs["details"])
    assert await containers_api.remove_desktop("lab", None, admin) == {"job_id": "job-2"}
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        containers_api.LightDesktopIn(user="sam", password="x", extra="y")


# --- Screen: Kiboto's VNC proxy ------------------------------------------------------------------------------


def test_vnc_password_answer_matches_the_rfb_reference():
    # RFB's VNC authentication: DES of the challenge, keyed by the password with each byte's bits mirrored
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes

    challenge = bytes(range(16))
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in b"secret\0\0")
    enc = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()
    assert lxc_screen.vnc_response("secret", challenge) == enc.update(challenge) + enc.finalize()
    assert lxc_screen._des_key("abcdefghXYZ") == bytes(int(f"{b:08b}"[::-1], 2) for b in b"abcdefgh")


def test_a_screen_ticket_opens_one_machine_for_one_person_once():
    ticket = lxc_screen.issue("u-admin", "lab")
    assert not lxc_screen.take(ticket, "u-admin", "other")  # another machine never opens
    ticket = lxc_screen.issue("u-admin", "lab")
    assert not lxc_screen.take(ticket, "u-sam", "lab")
    ticket = lxc_screen.issue("u-admin", "lab")
    assert lxc_screen.take(ticket, "u-admin", "lab")
    assert not lxc_screen.take(ticket, "u-admin", "lab")  # used up
    assert not lxc_screen.take("", "u-admin", "lab")
    old = lxc_screen.issue("u-admin", "lab")
    lxc_screen._tickets[old] = ("u-admin", "lab", time.time() - 1)
    assert not lxc_screen.take(old, "u-admin", "lab")


async def test_screen_socket_refuses_another_machines_ticket(monkeypatch):
    admin = _person()
    import backend.api.terminal as term_api

    monkeypatch.setattr(term_api, "_authenticate_ws", AsyncMock(return_value=admin))
    served = AsyncMock()
    monkeypatch.setattr(lxc_screen, "serve", served)
    ticket = lxc_screen.issue(admin.user_id, "lab")
    ws = FakeWebSocket(query_params={"screen": ticket})
    await containers_api.screen_ws(ws, "other")
    assert ws.closed[0][0] == 1008 and not ws.accepted
    served.assert_not_awaited()


class _Pipe:
    """A VNC server's side, scripted: what it sends, and what it was sent."""

    def __init__(self, script: bytes):
        self.data = script
        self.sent = b""

    async def readexactly(self, n):
        if len(self.data) < n:
            raise asyncio.IncompleteReadError(self.data, n)
        out, self.data = self.data[:n], self.data[n:]
        return out

    def write(self, b):
        self.sent += b

    async def drain(self):
        pass


async def test_proxy_answers_the_servers_password_and_asks_the_browser_none():
    challenge = bytes(range(16))
    server = _Pipe(b"RFB 003.008\n" + bytes([1, 2]) + challenge + (0).to_bytes(4, "big"))
    await lxc_screen.server_login(server, server, "Ab3dEf7h")
    assert server.sent == lxc_screen.VERSION + bytes([2]) + lxc_screen.vnc_response("Ab3dEf7h", challenge)
    refused = _Pipe(b"RFB 003.008\n" + bytes([1, 1]))
    with pytest.raises(lxc_screen.ScreenError):
        await lxc_screen.server_login(refused, refused, "x")
    wrong = _Pipe(b"RFB 003.008\n" + bytes([1, 2]) + challenge + (1).to_bytes(4, "big"))
    with pytest.raises(lxc_screen.ScreenError):
        await lxc_screen.server_login(wrong, wrong, "x")

    browser = FakeWebSocket(
        incoming=[
            {"type": "websocket.receive", "bytes": b"RFB 003.008\n"},
            {"type": "websocket.receive", "bytes": bytes([1]) + b"\x01"},
        ]
    )
    rest = await lxc_screen.browser_login(browser)
    assert rest == b"\x01"  # ClientInit, passed on unchanged
    assert browser.sent[1] == bytes([1, lxc_screen.NONE]) and browser.sent[2] == b"\0\0\0\0"
    assert b"Ab3dEf7h" not in b"".join(browser.sent)


async def test_proxy_relays_both_ways_until_the_browser_leaves(monkeypatch):
    challenge = bytes(range(16))
    got = []

    async def vnc(reader, writer):  # a VNC server on this machine, asking its password
        writer.write(b"RFB 003.008\n")
        await reader.readexactly(12)
        writer.write(bytes([1, 2]))
        await reader.readexactly(1)
        writer.write(challenge)
        got.append(await reader.readexactly(16))
        writer.write((0).to_bytes(4, "big") + b"SERVERINIT")
        await writer.drain()
        got.append(await reader.readexactly(6))
        writer.close()

    server = await asyncio.start_server(vnc, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    browser = FakeWebSocket(
        incoming=[
            {"type": "websocket.receive", "bytes": b"RFB 003.008\n"},
            {"type": "websocket.receive", "bytes": bytes([1])},
            {"type": "websocket.receive", "bytes": b"\x01"},
            {"type": "websocket.receive", "text": "hello"},
        ]
    )
    monkeypatch.setattr(lxc_screen, "open_socket", lambda disk, path: asyncio.open_connection("127.0.0.1", port))
    async with server:
        await asyncio.wait_for(lxc_screen.serve(browser, "/disk", "/var/lib/kiboto-screen/vnc", "Ab3dEf7h"), 10)
    assert got[0] == lxc_screen.vnc_response("Ab3dEf7h", challenge)
    assert got[1] == b"\x01hello"  # ClientInit and what followed, unchanged
    assert b"SERVERINIT" in b"".join(browser.sent)
    assert b"Ab3dEf7h" not in b"".join(browser.sent)


async def test_proxy_says_when_the_screen_does_not_answer(monkeypatch, tmp_path):
    browser = FakeWebSocket()
    await lxc_screen.serve(browser, str(tmp_path), "/var/lib/kiboto-screen/vnc", "x")  # no socket there
    assert browser.closed[0][0] == 1011

    async def not_vnc(reader, writer):
        writer.write(b"HTTP/1.1 400\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(not_vnc, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(lxc_screen, "open_socket", lambda disk, path: asyncio.open_connection("127.0.0.1", port))
    browser = FakeWebSocket()
    async with server:
        await lxc_screen.serve(browser, "/disk", "/var/lib/kiboto-screen/vnc", "x")
    assert browser.closed[0] == (1011, "That is not a VNC screen.")


class _ScreenSocket(FakeWebSocket):
    async def accept(self, subprotocol=None):
        self.subprotocol = subprotocol
        await super().accept()


async def test_screen_token_and_socket_for_a_machine_with_a_desktop(monkeypatch):
    admin = _person()
    import backend.api.terminal as term_api

    monkeypatch.setattr(lxc_machines, "usable", Mock())
    row = {"name": "lab", "state": "running", "ips": ["192.0.2.12"], "desktop": {"state": "none"}}
    monkeypatch.setattr(lxc_machines, "one", lambda name: row)
    with pytest.raises(ApiError) as err:
        await containers_api.screen_token("lab", None, admin)
    assert err.value.status_code == 409
    row["desktop"] = {"state": "on"}
    with pytest.raises((HTTPException, ApiError)):
        await containers_api.screen_token("lab", None, _principal("system:config", role="helper"))
    light_pass.grant(admin, 900)  # the password remembered (asking it: tests/test_lxcsec2.py)
    reply = await containers_api.screen_token("lab", None, admin)
    assert reply["ws_url"] == f"/api/containers/lab/screen/ws?screen={reply['ticket']}"

    monkeypatch.setattr(term_api, "_authenticate_ws", AsyncMock(return_value=admin))
    monkeypatch.setattr(containers_api, "log_security_event", Mock())
    monkeypatch.setattr(lxc_desktop, "screen_password", lambda name: "Ab3dEf7h")
    monkeypatch.setattr(lxc_machines, "disk_of", lambda name: "/mnt/tank/lxc/lab")
    monkeypatch.setattr(lxc_desktop, "renew_later", Mock())
    served = AsyncMock()
    monkeypatch.setattr(lxc_screen, "serve", served)
    ws = _ScreenSocket(query_params={"screen": reply["ticket"]}, headers={"sec-websocket-protocol": "binary"})
    await containers_api.screen_ws(ws, "lab")
    assert ws.accepted and ws.subprotocol == "binary"
    assert served.await_args.args[1:] == ("/mnt/tank/lxc/lab", lxc_desktop.SCREEN_SOCKET, "Ab3dEf7h")
    assert containers_api.log_security_event.call_args.args[0] == "lxc.screen.opened"
    assert "Ab3dEf7h" not in json.dumps(containers_api.log_security_event.call_args.kwargs["details"])

    row["state"] = "stopped"  # stopped meanwhile: nothing to show
    ws = _ScreenSocket(query_params={"screen": lxc_screen.issue(admin.user_id, "lab")})
    await containers_api.screen_ws(ws, "lab")
    assert ws.closed[0][0] == 1011
    served.assert_awaited_once()
    monkeypatch.setattr(term_api, "_authenticate_ws", AsyncMock(return_value=(1008, "No")))
    ws = FakeWebSocket(query_params={"screen": lxc_screen.issue(admin.user_id, "lab")})
    await containers_api.screen_ws(ws, "lab")
    assert ws.closed == [(1008, "No")]


async def test_light_holder_reports_the_program_in_front_and_closes_its_session(monkeypatch):
    holder = lxc_terminal.LightHolder("lab")
    master, slave = os.openpty()
    holder.fd = master
    monkeypatch.setattr(lxc_terminal.os, "tcgetpgrp", lambda fd: 4242)
    monkeypatch.setattr(lxc_terminal, "_comm", lambda pid: "vim")
    assert holder.foreground() == (False, "vim")
    monkeypatch.setattr(lxc_terminal, "_comm", lambda pid: "bash")
    assert holder.foreground() == (True, "")
    monkeypatch.setattr(lxc_terminal.os, "tcgetpgrp", Mock(side_effect=OSError("gone")))
    assert holder.foreground() == (True, "")
    closed = []
    holder.session = SimpleNamespace(close=lambda: closed.append(True))
    holder._loop = asyncio.get_running_loop()
    await holder.close()
    await holder.close()  # once
    assert closed == [True] and holder.fd == -1
    os.close(master)
    os.close(slave)


def test_attach_opens_a_registered_session_and_the_door_count(monkeypatch):
    opened = lxc_terminal.Session(-1, Mock(pid=0, poll=Mock(return_value=0)))
    monkeypatch.setattr(lxc_terminal, "_open", lambda name: opened)
    holder = lxc_terminal.LightHolder("lab")
    assert holder._attach() == (-1, None)
    assert lxc_terminal.open_count("lab") == 1 and lxc_terminal.open_count("other") == 0
    monkeypatch.setattr(lxc_terminal, "_comm", lambda pid: "")
    monkeypatch.setattr(lxc_terminal, "_descendants", lambda pid: [])
    monkeypatch.setattr(host_terminal, "terminate_proc", Mock())
    opened.close()
    assert lxc_terminal.open_count() == 0
