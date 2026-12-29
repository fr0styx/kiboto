"""The machine's own screen: kiboto-screen.service, on the first console (Kiboto OS), as a user of its
own: the console is that user's, and the web process's user has no part in it.

Once a minute it asks Kiboto how things are (a socket on this machine) and draws the picture again when
something changed; in between it sleeps. R asks for a restart and a second R confirms it, T goes to the
login prompt on the second console, and H to Help and repair on the sixth (help_program.py), where R goes too
while Kiboto does not answer: that program is root's, and nothing is told to it from here. After ten
minutes without a key the kernel turns the screen off, and the key that lights it does nothing else.

Nobody may lose the way in, so: the console stays in text mode (the kernel then switches consoles with
Alt+F2 whatever this program does), the kernel itself lights a dark screen at any key, the picture
device is open only while a picture is written, and this program ends when it cannot do its work: its
unit then puts the login prompt on this console.

    python -m backend.services.screen_program"""

from __future__ import annotations

import fcntl
import json
import os
import select
import signal
import socket
import struct
import sys
import termios
import time
from collections.abc import Callable
from typing import Any

from backend.machine_screen import here, qr

ASK = "/run/kiboto-screen/ask.sock"  # backend/services/machine_screen.py answers there
CURRENT = "/opt/kiboto/current"
UNIT = "kiboto-screen.service"
UNIT_DIR = "/etc/systemd/system"
CONSOLE, LOGIN, HELP = "tty1", 2, 6
IN_FRONT = "/sys/class/tty/tty0/active"  # the console in front; it can be waited on
SERVICES = "/sys/fs/cgroup/system.slice"
VT_ACTIVATE = 0x5606
FBIOGET_VSCREENINFO, FBIOGET_FSCREENINFO = 0x4600, 0x4602
MINUTE, SOON = 60.0, 10.0
DARK_MINUTES = 10
CONFIRM_SECS, SAID_SECS = 15.0, 20.0
HELD_SECS = 0.7  # R again sooner than this is a key held down, not a second press
STARTING_SECS, PATIENCE_SECS = 240.0, 120.0
OTHER_VERSION = 75  # the unit starts the new version's program
AGAIN_SECS = 300.0  # drawn again this often while lit: a message of the kernel's may lie over it
AT_HOME = "On a phone or computer at home, open"
SURE = "Restart now? Press R again. Any other key keeps it running."
GOING = "Restarting. Virtual machines are closed first."
# the machine's own way, which needs nothing of Kiboto's: the kernel tells systemd, and systemd restarts in order
WITHOUT_KIBOTO = "Kiboto cannot do this now. Ctrl+Alt+Del restarts the machine, T signs in."
UPDATING = "Not now: updates are being installed. Try again in a few minutes."


def _answerer(s: socket.socket) -> int:
    """The user of the program that answers on that socket."""
    return struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]


def ask(question: str, timeout: float) -> dict[str, Any] | None:
    """What Kiboto says; None when it does not answer."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(ASK)
            if _answerer(s) != os.stat(os.path.dirname(ASK)).st_uid:  # root gave that folder to Kiboto
                print("what answers there is not Kiboto: not asked", file=sys.stderr)
                return None
            s.sendall(question.encode() + b"\n")
            said = b""
            while not said.endswith(b"\n"):
                part = s.recv(65536)
                if not part:
                    return None
                said += part
        found = json.loads(said)
        return found if isinstance(found, dict) else None
    except (OSError, ValueError):
        return None


def notify(said: str) -> None:
    """Tells systemd that the picture is there, and each minute that this program is well."""
    path = os.environ.get("NOTIFY_SOCKET", "")
    if path:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect("\0" + path[1:] if path[0] == "@" else path)
            s.send(said.encode())


def units_at_work(cmd: list[str], timeout: float = 0) -> tuple[int, str]:  # noqa: ARG001 - asked as a program is
    """What `systemctl is-active NAME...` says, read from the kernel: a service has a control group while
    a program of it runs. No program is started from here."""
    return 0, "\n".join("active" if os.path.isdir(f"{SERVICES}/{name}.service") else "inactive" for name in cmd[2:])


def without_kiboto() -> str:
    """What R says while Kiboto does not answer. This program's user may restart nothing; the person at
    the keyboard may, unless software is being changed."""
    from backend.services import package_work

    if package_work.update_at_work():
        return f"Not now: {package_work.UPDATE_SAID}"
    if package_work.debian_at_work(units_at_work):
        return UPDATING
    return WITHOUT_KIBOTO


def _unit_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class Leaving:
    """Another version of Kiboto runs now. Its own screen takes over once the root service has put that
    version's unit in place (the unit says which user it runs as), and in any case after a while."""

    WAIT, SETTLE = 300.0, 5.0

    def __init__(self) -> None:
        self.since = self.ready = 0.0

    def now(self, clock: float) -> int | None:
        """The code to end with, or None to stay for now."""
        if not os.path.exists(f"{CURRENT}/backend/services/screen_program.py"):
            return 0  # an older version has no such screen: the login prompt comes back
        self.since = self.since or clock
        theirs = _unit_text(f"{CURRENT}/packaging/{UNIT}")
        if theirs and theirs == _unit_text(f"{UNIT_DIR}/{UNIT}"):
            self.ready = self.ready or clock  # systemd reads it a moment after it was written
        done = (self.ready and clock - self.ready >= self.SETTLE) or clock - self.since >= self.WAIT
        return OTHER_VERSION if done else None


def updating() -> bool:
    from backend.services import package_work

    return package_work.update_at_work()


def page(st: dict[str, Any] | None, phase: str, last: dict[str, Any], note: str) -> dict[str, Any]:
    """Everything the picture shows. st: Kiboto's answer; without one `phase` says why (starting,
    updating, away) and `last` is what it answered before."""
    card, ip = here.network()
    net = here.network_row(card)
    known = st or last
    short = known.get("short") if known else here.short_address()  # before Kiboto said so: as it looks here
    after = "" if short else f":{known.get('port', 8082)}"
    name = known.get("address", f"{os.uname().nodename.split('.')[0].lower()}.local")
    out: dict[str, Any] = {"boxes": [], "note": note, "lead": AT_HOME}
    if st:
        rows = list(st["rows"])
        out.update({k: st[k] for k in ("title", "sub", "mood", "light", "boxes")}, note=note or st["note"])
        out["rows"] = [rows[0], net, *rows[1:]]
    else:
        out.update(mood="idle", light="a", rows=[net])
        if phase == "starting":
            out.update(title="Kiboto is starting.", sub="This takes a minute or two.")
            out["lead"] = "When Kiboto is ready, open"
        elif phase == "updating":
            out.update(title="Kiboto is being updated.", sub="This takes a few minutes. Please leave the machine on.")
            out["lead"] = "When Kiboto is ready, open"
        else:
            out.update(title="Kiboto does not answer.", mood="unsure", lead="When Kiboto answers again, open")
            out["sub"] = "The machine is on, but Kiboto’s page does not open. If this stays, press H."
            out["rows"].append(["warn", "Storage and backup", "Not known while Kiboto is off"])
    out["keys"] = [["H", "Help and repair"], *([["R", "Restart"]] if st else [])]
    out["bays"] = known.get("bays") or here.drives()
    number = f"{ip}{after}" if ip else ""
    out["name"] = f"{name}{after}" if name and ip else number or "No network yet"
    out["or_address"] = number if out["name"] != number else ""
    # the page itself is always at the address with the number (web_front.with_number)
    out["then"] = f"The browser then shows :{known.get('port', 8082)}." if short and ip else ""
    out["scan"] = qr.encode(f"{known.get('scheme', 'http')}://{number}") if number else None
    return out


def _look(fd: int) -> tuple[int, int, tuple[int, int, bool]]:
    """(width, height, (bytes per row, bits per pixel, red first)) of what the screen shows."""
    var = fcntl.ioctl(fd, FBIOGET_VSCREENINFO, bytes(160))
    fix = fcntl.ioctl(fd, FBIOGET_FSCREENINFO, bytes(128))
    w, h, _xv, _yv, _xo, _yo, bpp, _gray, red = struct.unpack_from("@9I", var)
    stride = struct.unpack_from("@16sLIIIIHHHI", fix)[-1]
    if bpp not in (16, 24, 32) or w * (bpp // 8) > stride:
        raise ValueError(f"a screen of {w}x{h} with {bpp} bits cannot be drawn on")
    return w, h, (stride, bpp, red == 0 and bpp != 16)


def in_front() -> str:
    try:
        with open(IN_FRONT, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def picture(st: dict[str, Any], console: str) -> None:
    """Draws a page and writes it on the screen, in one go: the kernel does not show single lines of it."""
    from backend.machine_screen import draw

    with open(here.FB, "r+b", buffering=0) as fb:
        w, h, look = _look(fb.fileno())
    data = draw.raw((draw.help_page if "blocks" in st else draw.page)(st, w, h), look)
    if in_front() == console:  # not over the login prompt someone went to meanwhile
        with open(here.FB, "r+b", buffering=0) as fb:
            fb.write(data)


def paint(st: dict[str, Any], console: str = CONSOLE) -> bool:
    """Draws in a child process, so that the drawing library's memory goes when the picture is there."""
    pid = os.fork()
    if pid:
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    code = 3
    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        picture(st, console)
        code = 0
    finally:  # a child must end here, whatever happened; the parent reads its code
        e = sys.exc_info()[1]
        if e is not None:
            print(f"the picture was not drawn: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        os._exit(code)


class Screen:
    """What is shown and what a key does; reads and writes go through the functions given."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        tell: Callable[[str, float], dict[str, Any] | None] = ask,
        draw: Callable[[dict[str, Any]], bool] = paint,
        write: Callable[[str], object] = lambda s: os.write(0, s.encode()),
        go: Callable[[int], object] = lambda console: fcntl.ioctl(0, VT_ACTIVATE, console),
        alone: Callable[[], str] = without_kiboto,
    ):
        self.clock, self.tell, self.draw, self.write = clock, tell, draw, write
        self.go, self.alone = go, alone
        self.started = self.pressed_at = clock()
        self.shown: dict[str, Any] | None = None
        self.drawn_at = self.answered_at = float("-inf")
        self.last: dict[str, Any] = {}
        self.state: dict[str, Any] | None = None
        self.phase = "starting"
        self.note, self.note_until = "", 0.0
        self.sure = False  # R was pressed once
        self.last_r = float("-inf")
        self.front = True
        self.dark_after: int | None = None
        self.next_look = 0.0

    # --- dark after ten minutes: the kernel's own console blanking, which any key and every change of
    # console ends, also when this program hangs
    def blanking(self) -> None:
        minutes = DARK_MINUTES if self.front and not self.last.get("stay_lit") else 0
        if minutes != self.dark_after:
            self.write(f"\033[14;0]\033[9;{minutes}]")
            self.dark_after, self.pressed_at = minutes, self.clock()

    def dark(self) -> bool:
        return bool(self.dark_after) and self.clock() - self.pressed_at >= DARK_MINUTES * 60 - 1

    def look(self) -> None:
        """Asks Kiboto, and decides what an answer that does not come means."""
        now = self.clock()
        said = self.tell("state", 10.0)
        if said and "title" in said:
            self.state, self.last, self.phase, self.answered_at = said, said, "", now
        elif updating():
            self.state, self.phase = None, "updating"
        elif not self.last and now - self.started < STARTING_SECS:
            self.state, self.phase = None, "starting"
        elif now - self.answered_at >= PATIENCE_SECS:  # a restart of Kiboto alone is over before this
            self.state, self.phase = None, "away"
        self.next_look = self.clock() + (MINUTE if self.state and said else SOON)
        self.blanking()

    def show(self, again: bool = False) -> bool:
        if not self.front or self.dark():
            return True
        now = self.clock()
        if self.note and now >= self.note_until:
            self.note, self.sure = "", False
        want = page(self.state, self.phase, self.last, self.note)
        if again or want != self.shown or now - self.drawn_at >= AGAIN_SECS:
            if not self.draw(want):
                return False
            self.shown, self.drawn_at = want, now
        return True

    def say(self, note: str, secs: float) -> None:
        self.note, self.note_until = note, self.clock() + secs

    def keys(self, typed: bytes) -> None:
        """Every key pressed since the last look. An arrow or a function key arrives as one group."""
        was_dark = self.dark()
        self.pressed_at = self.clock()
        self.shown = None  # any key draws the picture again
        if was_dark:
            self.next_look = 0.0
            return
        for key in [typed[:1]] if typed[:1] == b"\033" else [typed[i : i + 1] for i in range(len(typed))]:
            self.key(key.lower())

    def key(self, key: bytes) -> None:
        now = self.clock()
        if key == b"r":
            held = now - self.last_r < HELD_SECS
            self.last_r = now
            if self.sure and not held:
                self.restart()
            elif not self.sure and not held and self.state is None:
                self.go(HELP)  # it looks for the reason first, and can restart without Kiboto
            elif not self.sure and not held:
                self.sure = True
                self.say(SURE, CONFIRM_SECS)
            return
        if self.sure:
            self.sure, self.note = False, ""
        if key in (b"t", b"h"):
            self.go(LOGIN if key == b"t" else HELP)

    def restart(self) -> None:
        self.sure = False
        said = self.tell("restart", 90.0)
        why = self.alone() if said is None else "" if said.get("ok") else str(said.get("why") or "")
        self.say(why or GOING, SAID_SECS if why else 300.0)

    def console(self, front: str) -> None:
        """Another console came to the front, or this one again."""
        self.front = front == CONSOLE
        self.sure, self.note = False, "" if self.sure else self.note
        self.shown = None
        self.blanking()

    def wait(self) -> float:
        """Seconds until something is due."""
        now = self.clock()
        due = [now + MINUTE if self.dark() or not self.front else self.next_look]
        if self.note and not self.dark():
            due.append(self.note_until)
        return max(0.2, min(MINUTE, min(due) - now))


def keyboard() -> None:
    """Keys as they are pressed, none of them shown or taken as a signal."""
    old = termios.tcgetattr(0)
    old[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
    old[6][termios.VMIN], old[6][termios.VTIME] = 1, 0
    termios.tcsetattr(0, termios.TCSADRAIN, old)


def main() -> int:
    if not here.screen_there():
        print("no screen here: the login prompt stays", file=sys.stderr)
        notify("READY=1")  # to systemd an end before it is a failure, tried again and again
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    version = os.path.realpath(CURRENT)
    keyboard()
    screen, leaving = Screen(), Leaving()
    os.write(0, b"\033[?25l\033[2J\033[H")
    active = open(IN_FRONT, "rb", buffering=0)  # noqa: SIM115 - watched until the end
    active.read()
    screen.front = in_front() == CONSOLE
    waiting = select.poll()
    waiting.register(0, select.POLLIN)
    waiting.register(active, select.POLLPRI | select.POLLERR)
    try:
        first = True
        while True:
            if first or (screen.clock() >= screen.next_look and screen.front and not screen.dark()):
                screen.look()
            if not screen.show():
                return 0 if not here.screen_there() else 3
            notify("READY=1\nWATCHDOG=1" if first else "WATCHDOG=1")
            first = False
            for fd, event in waiting.poll(min(screen.wait(), 5.0 if leaving.since else MINUTE) * 1000):
                if fd == active.fileno():
                    active.seek(0)
                    front = active.read().decode().strip()
                    time.sleep(0.2)  # the kernel draws its text first
                    screen.console(front)
                elif event & select.POLLIN:
                    screen.keys(os.read(0, 64))
                else:
                    return 1  # the console was taken away
            if os.path.realpath(CURRENT) != version:
                code = leaving.now(screen.clock())
                if code is not None:
                    return code
            if not screen.dark() and not here.screen_there():
                print("the screen is gone: the login prompt comes back", file=sys.stderr)
                return 0
    finally:
        os.write(0, b"\033[9;0]\033[?25h")


if __name__ == "__main__":
    sys.exit(main())
