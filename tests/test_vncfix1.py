"""A light machine's screen takes only Kiboto's own connection (vncfix-1): TigerVNC listens on a socket in the
machine's disk and on its loopback, never on its network; Kiboto reaches the socket from this side without
following a link the guest made; desktops added before that are renewed once, with no one asked."""

import asyncio
import os
import socket
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend import secret_box
from backend.services import lxc_desktop, lxc_host, lxc_machines, lxc_screen
from tests.test_terminal import FakeWebSocket

SOCK = lxc_desktop.SCREEN_SOCKET
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="/proc/self/fd and O_PATH are Linux's")


class _ScreenSocket(FakeWebSocket):
    async def accept(self, subprotocol=None):
        await super().accept()


@pytest.fixture
def guest(monkeypatch):
    calls = []

    def run_bounded(cmd, timeout, input=b"", capture_output=True):
        calls.append({"argv": list(cmd), "input": input})
        inner = cmd[cmd.index("--") + 1 :]
        out = b""
        if inner[:2] == ["getent", "passwd"]:
            out = f"{inner[2]}:x:1000:1000::/home/{inner[2]}:/bin/bash\n".encode()
        if inner[0] == "vncpasswd":
            out = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        return subprocess.CompletedProcess(cmd, 0, out, b"")

    from backend import proc

    monkeypatch.setattr(proc, "run_bounded", run_bounded)
    monkeypatch.setattr(lxc_host, "read_record", lambda name: {"spec": {"distro": "debian"}})
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "running")
    monkeypatch.setattr(lxc_host, "lxcpath", lambda: "/var/lib/kiboto/lxc")
    return calls


def _programs(calls):
    return [c["argv"][c["argv"].index("--") + 1 :] for c in calls]


def test_the_screen_listens_on_its_socket_and_loopback_never_on_the_network():
    unit = lxc_desktop.unit_text("sam", "/home/sam")
    start = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
    assert "-localhost yes" in start and "-localhost no" not in start
    assert f"-rfbunixpath {SOCK} -rfbunixmode 0666" in start
    assert SOCK == "/var/lib/kiboto-screen/vnc"
    assert "StateDirectory=kiboto-screen\n" in unit and "StateDirectoryMode=0755\n" in unit  # made for the user
    assert f"ExecStartPre=-/usr/bin/rm -f {SOCK}\n" in unit  # a socket a crash left behind never blocks a start
    assert "-SecurityTypes VncAuth" in start  # still behind its password


def test_adding_restarts_the_screen_so_it_runs_as_written(guest):
    lxc_desktop.step_here("lab", "start", "sam", "")
    programs = _programs(guest)
    assert ["systemctl", "enable", lxc_desktop.UNIT] in programs
    assert ["systemctl", "restart", lxc_desktop.UNIT] in programs
    assert ["systemctl", "enable", "--now", lxc_desktop.UNIT] not in programs


def test_renew_rewrites_the_screen_and_restarts_it_with_its_password_on_stdin_only(guest):
    assert "renew" in lxc_desktop.STEPS and "renew" not in lxc_desktop.ADD_STEPS
    assert lxc_desktop.step_here("lab", "renew", "sam", "Ab3dEf7h") == {"step": "renew"}
    programs = _programs(guest)
    assert ["systemctl", "daemon-reload"] in programs and ["systemctl", "restart", lxc_desktop.UNIT] in programs
    assert not any(p[:2] == ["systemctl", "restart"] and "xrdp" in p for p in programs)  # Remote Desktop untouched
    unit = next(c["input"] for c in guest if c["argv"][-1] == lxc_desktop.UNIT_PATH).decode()
    assert f"-rfbunixpath {SOCK}" in unit
    for c in guest:
        assert "Ab3dEf7h" not in " ".join(c["argv"])
    assert b"Ab3dEf7h\n" in [c["input"] for c in guest]
    with pytest.raises(lxc_desktop.Refused):
        lxc_desktop.step_here("lab", "renew", "sam", "")  # never without the screen's own password


def test_removing_the_desktop_removes_the_screens_folder(guest):
    lxc_desktop.step_here("lab", "stop", "sam", "")
    assert ["rm", "-rf", "/var/lib/kiboto-screen"] in _programs(guest)


def test_root_lists_where_each_machines_disk_is_and_the_page_never_shows_it(monkeypatch):
    rec = {"spec": {"name": "lab"}, "disk": {"rootfs": "/mnt/tank/lxc/lab"}}
    assert lxc_host.view(rec)["rootfs"] == "/mnt/tank/lxc/lab"
    assert lxc_host.view({"spec": {"name": "old"}})["rootfs"] == ""
    monkeypatch.setattr(lxc_machines, "_root", lambda op, here, **kw: [{"name": "x"}, {"name": "lab", "rootfs": "/d"}])
    assert lxc_machines.disk_of("lab") == "/d" and lxc_machines.disk_of("gone") == ""
    assert "rootfs" not in lxc_machines._shown({"name": "lab", "rootfs": "/d"}, {})


# --- reaching the socket from this side --------------------------------------------------------------------------


def _disk(tmp_path):
    folder = tmp_path / "var" / "lib" / "kiboto-screen"
    folder.mkdir(parents=True)
    return folder


def test_a_link_the_guest_made_is_never_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "vnc").write_text("")
    disk = tmp_path / "disk"
    (disk / "var" / "lib").mkdir(parents=True)
    (disk / "var" / "lib" / "kiboto-screen").symlink_to(outside)  # the folder swapped for a link
    with pytest.raises(OSError):
        lxc_screen.socket_fd(str(disk), SOCK)
    (disk / "var" / "lib" / "kiboto-screen").unlink()
    (disk / "var" / "lib" / "kiboto-screen").mkdir()
    (disk / "var" / "lib" / "kiboto-screen" / "vnc").symlink_to(outside / "vnc")  # the socket swapped for a link
    with pytest.raises((OSError, lxc_screen.ScreenError)):  # Linux opens the link itself (O_PATH): not a socket
        lxc_screen.socket_fd(str(disk), SOCK)
    with pytest.raises(lxc_screen.ScreenError):
        lxc_screen.socket_fd(str(disk), "/var/lib/../../etc/vnc")
    with pytest.raises(lxc_screen.ScreenError):
        lxc_screen.socket_fd(str(disk), "/")


def test_anything_but_a_socket_is_refused(tmp_path, monkeypatch):
    folder = _disk(tmp_path)
    (folder / "vnc").write_text("not a socket")
    opened = []
    real_open = os.open
    monkeypatch.setattr(lxc_screen.os, "open", lambda *a, **kw: opened.append(real_open(*a, **kw)) or opened[-1])
    with pytest.raises(lxc_screen.ScreenError):
        lxc_screen.socket_fd(str(tmp_path), SOCK)
    with pytest.raises(OSError):
        os.fstat(opened[-1])  # closed again


async def test_serve_says_when_the_socket_is_not_there(tmp_path):
    browser = FakeWebSocket()
    await lxc_screen.serve(browser, str(tmp_path), SOCK, "x")
    assert browser.closed == [(1011, "The screen of this machine does not answer")]


@linux_only
async def test_kiboto_signs_in_on_the_screens_socket_through_the_disk(tmp_path):
    folder = _disk(tmp_path)
    challenge = bytes(range(16))
    got = []

    async def vnc(reader, writer):
        writer.write(b"RFB 003.008\n" + bytes([1, 2]))
        await reader.readexactly(13)
        writer.write(challenge)
        got.append(await reader.readexactly(16))
        writer.write((0).to_bytes(4, "big"))
        await writer.drain()
        writer.close()

    server = await asyncio.start_unix_server(vnc, path=str(folder / "vnc"))
    async with server:
        fd = lxc_screen.socket_fd(str(tmp_path), SOCK)
        os.close(fd)
        reader, writer = await lxc_screen.open_socket(str(tmp_path), SOCK)
        await lxc_screen.server_login(reader, writer, "Ab3dEf7h")
        writer.close()
    assert got == [lxc_screen.vnc_response("Ab3dEf7h", challenge)]


@linux_only
def test_the_socket_is_held_by_its_descriptor_not_looked_up_again(tmp_path):
    folder = _disk(tmp_path)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(folder / "vnc"))
    listener.listen(1)
    fd = lxc_screen.socket_fd(str(tmp_path), SOCK)
    try:
        os.rename(folder / "vnc", folder / "moved")
        (folder / "vnc").symlink_to("/run/elsewhere.sock")  # swapped after the check: the descriptor still names it
        c = socket.socket(socket.AF_UNIX)
        c.connect(f"/proc/self/fd/{fd}")
        c.close()
    finally:
        os.close(fd)
        listener.close()


# --- desktops added before: renewed once, with no one asked ------------------------------------------------------


@pytest.fixture
def notes(monkeypatch, tmp_path):
    monkeypatch.setattr(lxc_machines, "PATH", str(tmp_path / "lxc_machines.json"))
    steps = []
    monkeypatch.setattr(lxc_desktop, "_step", lambda name, step, user, secret: steps.append((name, step, user, secret)))
    monkeypatch.setattr(lxc_desktop.time, "sleep", lambda s: None)
    return SimpleNamespace(steps=steps)


def _old_desktop(name="lab", **extra):
    lxc_machines.note_desktop(name, {"state": "on", "user": "sam", "vnc": secret_box.seal("Ab3dEf7h"), **extra})


def test_an_older_desktop_is_renewed_once_with_its_own_user_and_password(notes, caplog):
    _old_desktop()
    assert lxc_desktop.needs_renew("lab")
    assert lxc_desktop.renew("lab") is True
    assert notes.steps == [("lab", "renew", "sam", "Ab3dEf7h")]
    assert lxc_machines.desktop_note("lab")["screen"] == lxc_desktop.SCREEN_FORM
    assert not lxc_desktop.needs_renew("lab")
    assert lxc_desktop.renew("lab") is False and len(notes.steps) == 1  # never twice
    assert "Ab3dEf7h" not in caplog.text


def test_new_desktops_need_no_renewing(notes, monkeypatch):
    monkeypatch.setattr(lxc_machines, "one", lambda name: {"name": name, "distro": "debian", "state": "running"})
    monkeypatch.setattr(lxc_desktop.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    from backend.services.jobs import job_manager

    monkeypatch.setattr(job_manager, "finish", lambda job_id, status, **kw: None)
    lxc_desktop.start_add("lab", "sam", "pw", "admin")
    assert lxc_machines.desktop_note("lab")["screen"] == lxc_desktop.SCREEN_FORM
    assert not lxc_desktop.needs_renew("lab")


def test_renewing_tries_again_while_the_machine_starts_then_waits_for_the_next_start(notes, monkeypatch, caplog):
    _old_desktop()
    tries = []

    def failing(name, step, user, secret):
        tries.append(step)
        raise RuntimeError("failed: systemctl failed inside lab (exit 1).")

    monkeypatch.setattr(lxc_desktop, "_step", failing)
    assert lxc_desktop.renew("lab", tries=3, wait=0) is False
    assert tries == ["renew"] * 3 and lxc_desktop.needs_renew("lab")
    assert "tried again at the next start" in caplog.text and "Ab3dEf7h" not in caplog.text

    calls = iter([RuntimeError("not yet"), None])

    def second_time(name, step, user, secret):
        if (e := next(calls)) is not None:
            raise e

    monkeypatch.setattr(lxc_desktop, "_step", second_time)
    assert lxc_desktop.renew("lab", tries=3, wait=0) is True and not lxc_desktop.needs_renew("lab")


def test_renewing_stops_for_a_desktop_removed_or_changed_meanwhile(notes, monkeypatch):
    _old_desktop()

    def removed(name, step, user, secret):
        lxc_machines.note_desktop(name, {"state": "removing", "user": "sam"})
        raise RuntimeError("gone")

    monkeypatch.setattr(lxc_desktop, "_step", removed)
    assert lxc_desktop.renew("lab", tries=3, wait=0) is False
    assert "screen" not in lxc_machines.desktop_note("lab")
    lxc_machines.note_desktop("lab", None)
    assert lxc_desktop.renew("lab") is False  # no desktop: nothing to do
    monkeypatch.setattr(lxc_desktop, "_step", lambda *a: notes.steps.append(a))
    sealed = secret_box.seal("Ab3dEf7h")
    _old_desktop(vnc=sealed[:-8] + ("A" * 8 if not sealed.endswith("A" * 8) else "B" * 8))
    assert lxc_desktop.renew("lab") is False and lxc_desktop.needs_renew("lab")  # unreadable: left as it was
    assert notes.steps == []

    _old_desktop()

    def changed(name, step, user, secret):
        note = lxc_machines.desktop_note(name)
        lxc_machines.note_desktop(name, {**note, "state": "removing"})

    monkeypatch.setattr(lxc_desktop, "_step", changed)
    assert lxc_desktop.renew("lab") is True
    assert "screen" not in lxc_machines.desktop_note("lab")  # the removal's note is kept as it is


def test_one_renewal_at_a_time_per_machine(notes):
    _old_desktop()
    lxc_desktop._renewing.add("lab")
    try:
        assert lxc_desktop.renew("lab") is False and notes.steps == []
    finally:
        lxc_desktop._renewing.discard("lab")


async def test_a_start_or_restart_from_machines_renews_an_older_desktop(monkeypatch):
    from backend.api import containers as containers_api

    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(lxc_machines, "start", lambda name: {"name": name, "state": "running"})
    monkeypatch.setattr(lxc_machines, "restart", lambda name: {"name": name, "state": "running"})
    renew_later = Mock()
    monkeypatch.setattr(lxc_desktop, "renew_later", renew_later)
    assert (await containers_api.start_container("lab"))["state"] == "running"
    assert (await containers_api.restart_container("lab"))["state"] == "running"
    assert renew_later.call_args_list == [(("lab",),), (("lab",),)]


def test_renewing_happens_at_kibotos_start_and_when_screen_opens(notes, monkeypatch):
    started = []
    monkeypatch.setattr(
        lxc_desktop.threading,
        "Thread",
        lambda target, args=(), **kw: SimpleNamespace(start=lambda: started.append((target, args))),
    )
    lxc_desktop.renew_later("lab")
    assert started == []  # nothing to renew
    _old_desktop()
    lxc_desktop.renew_later("lab")
    assert started == [(lxc_desktop.renew, ("lab",))]

    started.clear()
    monkeypatch.setattr(lxc_machines, "usable", Mock(side_effect=lxc_machines.Unavailable("off")))
    lxc_desktop.renew_all()
    assert started == []
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    lxc_desktop.renew_all()
    assert started == [(lxc_desktop.renew_running, ())]

    _old_desktop("off")
    lxc_machines.note_desktop("new", {"state": "on", "user": "sam", "vnc": "x", "screen": lxc_desktop.SCREEN_FORM})
    rows = [
        {"name": "lab", "state": "running"},
        {"name": "off", "state": "stopped"},
        {"name": "new", "state": "running"},
    ]
    monkeypatch.setattr(lxc_machines, "containers", lambda: rows)
    lxc_desktop.renew_running()
    assert [s[0] for s in notes.steps] == ["lab"]
    monkeypatch.setattr(lxc_machines, "containers", Mock(side_effect=RuntimeError("door")))
    lxc_desktop.renew_running()  # says so in the log, never raises


async def test_screen_never_opens_without_the_machines_disk(monkeypatch):
    from unittest.mock import AsyncMock

    import backend.api.terminal as term_api
    from backend.api import containers as containers_api
    from tests.test_terminal import _principal

    admin = _principal("*", created_at=1000.0)
    monkeypatch.setattr(term_api, "_authenticate_ws", AsyncMock(return_value=admin))
    monkeypatch.setattr(lxc_machines, "usable", Mock())
    monkeypatch.setattr(lxc_machines, "one", lambda name: {"name": name, "state": "running", "ips": ["192.0.2.12"]})
    monkeypatch.setattr(lxc_desktop, "screen_password", lambda name: "Ab3dEf7h")
    monkeypatch.setattr(lxc_machines, "disk_of", lambda name: "")
    served = AsyncMock()
    monkeypatch.setattr(lxc_screen, "serve", served)
    ws = _ScreenSocket(query_params={"screen": lxc_screen.issue(admin.user_id, "lab")})
    await containers_api.screen_ws(ws, "lab")
    assert ws.closed[0][0] == 1011
    served.assert_not_awaited()  # never the machine's network address instead
