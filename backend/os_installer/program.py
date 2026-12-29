"""Kiboto's own face of the install stick (docs/adr/0027-fast-os-install.md): it asks, checks and shows.

Started by packaging/image/os-image/own.sh inside Debian's installer, in the finished system on the stick,
which is open read-only. Debian's installer waits for what is said here (handover.py) and does the writing.

    python3 -I program.py <folder shared with the installer> <disk of the stick> <picture or text>"""

from __future__ import annotations

import fcntl
import json
import os
import queue
import re
import select
import struct
import subprocess
import sys
import syslog
import termios
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.os_installer import answers as given
from backend.os_installer import as_text, disks, pages, stick_imports
from backend.os_installer.disks import Disk
from backend.os_installer.flow import Talk
from backend.os_installer.handover import Folder, hashed
from backend.os_installer.phone import Door, Phones

STEP_SECS, DOOR_SECS = 0.5, 3.0
REST_SECS = 0.15
DONE_SECS = 10
TAKEN_SECS = 5.0
KDSETMODE, KD_TEXT, KD_GRAPHICS = 0x4B3A, 0, 1
VT_ACTIVATE = 0x5606
LOG = 4  # the console where Debian's installer writes its log
DETAILS_SECS, DRAW_SECS = 60.0, 10.0
_KEY = re.compile(r"\x1b\[\[?[0-9;]*[A-Za-z~]|\x1bO[A-Z]|[\s\S]")
NAMES = {
    "\t": "tab", "\x1b[Z": "shift-tab", "\x1b\t": "shift-tab", "\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left",
    "\x1bOA": "up", "\x1bOB": "down", "\x1bOC": "right", "\x1bOD": "left", "\r": "enter", "\n": "enter", "\x1b": "esc",
    "\x7f": "wipe", "\x08": "wipe", "\x15": "clear", "\x1b[[B": "f2", "\x1b[12~": "f2", "\x1bOQ": "f2",
    "\x1b[[C": "f3", "\x1b[13~": "f3", "\x1bOR": "f3",
}  # fmt: skip


def keys(typed: str) -> list[str]:
    """Names of keys, and signs as they were typed; what is neither is left out."""
    out: list[str] = [NAMES.get(k, k) for k in map(str, _KEY.findall(typed))]
    return [k for k in out if k in NAMES.values() or (len(k) == 1 and k.isprintable())]


def typed_at(fd: int) -> str:
    """What was typed. An arrow key is several signs, the first of them Esc's: on a serial line they can come
    one by one, so what may still go on gets a moment."""
    got = os.read(fd, 1024)
    while re.search(rb"\x1b(\[\[?[0-9;]*|O)?$", got) and select.select([fd], [], [], REST_SECS)[0]:
        more = os.read(fd, 1024)
        if not more:
            break
        got += more
    return got.decode("utf-8", "replace")


def say(text: str) -> None:
    """Into the installer's log. Never an answer."""
    print(f"kiboto: {text}", file=sys.stderr, flush=True)
    if os.path.exists("/dev/log"):
        syslog.openlog("kiboto")
        syslog.syslog(text)


class Core:
    """Between the questions, the disks and Debian's installer. The screen and the phone only see `talk`."""

    def __init__(
        self,
        folder: Folder,
        stick: str,
        *,
        look: Callable[[str], list[Disk]] = disks.look,
        guard: Any = disks,
        hash_of: Callable[[str], str] = hashed,
        there: Callable[[], str] = disks.there,
        keyboard: Callable[[str], None] = lambda _layout: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.folder, self.stick, self.clock = folder, stick, clock
        self.look, self.guard, self.hash_of, self.keyboard = look, guard, hash_of, keyboard
        self.there = there
        self.paint: Callable[[], None] = lambda: None  # shows the page now, before something that takes a while
        self.talk = Talk(clock)
        self.held = -1
        self.chosen: Disk | None = None
        self.disk: list[Any] = []  # letter, id, serial number, size and kernel media sequence
        self.found: queue.Queue[list[Disk]] = queue.Queue()
        self.looker: threading.Thread | None = None
        self.seen_there = ""  # the disks' names when the last look began
        self.anew = False  # what the look at work finds is out of date already
        self.on_disk = False  # whether the disk page was up a moment ago
        self.gone_on = False  # the installer has the answers
        self.until = 0.0  # when the machine restarts by itself
        self.details = False  # for the screen
        self.phones = Phones(self.talk, self.do)

    # --- what a key or a phone asked for
    def do(self, what: str) -> None:
        if what == "look":
            self.let_go()
            self.anew = self.looker is not None
            self.begin_look()
        elif what == "erase":
            self.erase()
        elif what == "accept":
            self.folder.write("accept", "go\n")
        elif what in ("off", "restart"):
            self.end(what)
        elif what == "keyboard":
            self.keyboard(self.talk.s.a.keyboard)
        elif what == "code":
            self.phones.allow()
        elif what == "mine":
            self.phones.fresh()
        elif what == "details":
            self.details = True

    def end(self, how: str) -> None:
        self.until = 0.0
        self.folder.write("end", f"{how}\n")

    def begin_look(self) -> None:
        if self.looker:
            return
        self.seen_there = self.there()

        def work() -> None:
            seen: list[Disk] = []
            try:
                seen = self.look(self.stick)
            except (OSError, ValueError, TypeError, LookupError, RuntimeError) as e:
                say(f"the disks could not be read: {type(e).__name__}")
            finally:  # whatever it was: then no disk is offered
                self.found.put(seen)

        self.looker = threading.Thread(target=work, daemon=True)
        self.looker.start()

    def erase(self) -> None:
        """The last page was confirmed. The disk is looked at once more, kept open and the others closed for
        writing before the installer hears of it."""
        self.paint()
        if self.looker:  # no other look goes on beside this one, nor while the installer writes
            self.looker.join(disks.DISK_SECS + 5)
        s, one = self.talk.s, pages.chosen(self.talk.s)
        wrong = given.problems(s.a)
        if one is None or one.why or wrong or one.sum != s.a.shown:
            say(f"not everything is answered: {' '.join(wrong) or 'disk'}")
            self.talk.stop("marks")
            return
        self.let_go()
        try:
            self.held = self.guard.hold(one)
            seq = self.guard.sequence(self.held)
        except OSError:
            self.let_go()
            self.talk.stop("other")
            return
        self.chosen, self.disk = one, [one.dev, one.id, one.serial, one.size, seq]
        if not self.right(one):
            return
        root = self.hash_of(s.a.password)
        self.folder.write("said", json.dumps([s.a.language, s.a.keyboard, s.a.name, *self.disk]))
        self.folder.answers(s.a, one, root)
        self.gone_on = True
        say(f"the questions are answered: {one.dev} with the serial number {one.serial}")

    def right(self, one: Disk) -> bool:
        """The chosen disk is as it was shown and the only one that can be written to; else the page says why."""
        self.paint()
        why = self.guard.still(one, self.held, self.stick)
        if not why and not self.same():
            why = "other"
        if not why:
            try:
                more = self.guard.others(one, self.look(self.stick), self.stick)
                for dev in more:
                    record = self.guard.shut(dev)
                    if record:
                        self.folder.write("shut", " ".join([*self.folder.text("shut").split(), record]))
            except OSError as e:
                say(f"another disk could not be made read-only: {e}")
                why = "others"
        # Scanning and protecting the other disks can take a minute. Check again immediately before permission.
        if not why and not self.same():
            why = "other"
        if why:
            say(f"stopped before anything was written: {why}")
            self.talk.stop(why)
        return not why

    def let_go(self) -> None:
        if self.held >= 0:
            os.close(self.held)
            self.held = -1
        self.chosen = None
        for record in f"{self.folder.text('shut')} {self.folder.text('shut-later')}".split():
            try:
                self.guard.free(record)
            except OSError:
                say("a disk is gone, changed or cannot be made writable; leaving it alone")
        self.folder.clear("shut")
        self.folder.clear("shut-later")

    def begin(self) -> None:
        """At its start. When it was started again while Debian's installer is at work it only shows that, and
        a disk that is still to be written to is asked about again (question)."""
        said = self.folder.text("said")
        if said and not self._taken():
            say("it ended before the installer had the answers: the questions begin again")
            self.folder.clear("said")
            said = ""
        if said:
            s = self.talk.s
            s.a.language, s.a.keyboard, s.a.name, *self.disk = json.loads(said)
            s.a.disk = self.disk[1]
            s.where = "work"
        else:
            self.let_go()  # what it had closed before it ended
        self.begin_look()

    def _taken(self) -> bool:
        """Whether the installer has the answers, or finds them. It takes them away a moment before it says so."""
        end = time.monotonic() + TAKEN_SECS
        while not self.folder.text("answers") and not self.folder.text("used"):
            if time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    # --- what happens around it
    def tick(self) -> None:
        """Looks what is new."""
        s = self.talk.s
        if not self.found.empty():
            found, self.looker = self.found.get(), None
            if self.anew:
                self.anew = False
                self.begin_look()
            else:
                self.talk.disks(found)
            say(f"disks: {len(found)}, of which can be used: {sum(not d.why for d in found)}")
        for mark in self.folder.marks():
            self.mark(mark[0], mark[1] if len(mark) > 1 else "")
        n, about = self.folder.ask()
        if n:
            self.question(n, about)
        self.watch()
        if s.where == "done":
            left = max(0, int(self.until - self.clock() + 0.99))
            if self.until and left != s.left:
                s.left = left
            if self.until and not left:
                self.end("restart")

    def watch(self) -> None:
        """While there are questions: the disks are looked at again when their page is opened, and when one
        came or went. A driver can be loaded later than this program starts."""
        s = self.talk.s
        opened = s.where == "disk" and not self.on_disk and s.disks is not None
        self.on_disk = s.where == "disk"
        self.phones.screen()
        if s.where in pages.ORDER and not self.looker and (opened or self.there() != self.seen_there):
            self.begin_look()

    def question(self, n: str, about: str) -> None:
        """Debian's partitioner is about to write. Later writes are the installer's own way with the same disk
        (encryption, then file systems), so only the first one is compared with what was shown."""
        s, one = self.talk.s, self.chosen
        if s.where in ("stopped", "stuck"):
            return  # it waits for whoever stands at the machine
        if self.disk and about != f"{self.disk[0]} {self.disk[2]}":
            say(f"stopped: the partitioner was given another disk than the chosen one: {about}")
            if s.erased:
                self.talk.go("stuck")
            else:
                self.talk.stop("other")
        elif s.erased:
            if self.same():
                self.folder.answer(n, True)
            else:
                say("stopped: the disk is not the one that was chosen")
                self.talk.go("stuck")
        elif one is None or self.held < 0 or not self.gone_on:
            self.talk.stop("again")  # this program began anew after the answers were given: it holds no disk
        elif self.right(one):
            s.erased, s.at = True, "disk"
            self.talk.forget()
            self.folder.answer(n, True)

    def same(self) -> bool:
        """Whether the letter still leads to the chosen disk. What is on it has changed: that was asked for."""
        return bool(self.disk) and self.guard.who(self.disk[0]) == self.disk

    def refuse(self) -> None:
        """Look at the disks again: the step that waits ends, and partitioning begins at its start."""
        self.gone_on = False
        self.folder.clear("said")
        self.folder.clear("answers")
        n = self.folder.ask()[0]
        if n:
            self.folder.answer(n, False)
            end = time.monotonic() + 2.0
            while self.folder.text("used") and time.monotonic() < end:
                time.sleep(0.05)

    def mark(self, what: str, more: str) -> None:
        s = self.talk.s
        if what == "checked":
            self.talk.checked(more)
        elif what in ("disk", "copy", "start", "restart") and s.where == "work":
            s.at, s.copied = what, 0.0
        elif what == "share" and s.where == "work" and more.isdigit():
            s.copied = min(1.0, int(more) / 1000)
        elif what == "done":
            self.until = self.clock() + DONE_SECS
            self.talk.go("done")
        elif what == "failed" and s.where in ("work", "stuck"):
            s.why = more
            self.talk.go("stuck")
        elif what == "written":
            s.erased = True

    def key(self, key: str) -> None:
        was = self.talk.s.where
        what = self.talk.press(key)
        if was == "stopped" and what == "look":
            self.refuse()
        self.do(what)


# --- the machine's screen


class Console:
    """The console this program was started on: keys, and the page as a picture or as text."""

    def __init__(self, fd: int, picture: bool, number: int = 0) -> None:
        self.fd, self.picture, self.number = fd, picture, number
        self.last: dict[str, Any] | None = None
        self.back = 0.0  # when the installer's log makes room for the page again
        old = termios.tcgetattr(fd)
        old[0] &= ~(termios.ICRNL | termios.IXON)
        old[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        os.write(fd, b"\033%G\033[?25l\033[2J\033[H")
        if picture:
            try:  # once here and not again for every page
                from backend.os_installer import picture as _ready  # noqa: F401
            except (ImportError, OSError, ValueError) as e:
                say(f"no picture: {type(e).__name__}")
                self.picture = picture = False
        self._front(number)
        self._mode(KD_GRAPHICS if picture else KD_TEXT)  # the kernel writes none of its lines over a picture

    def show(self, p: dict[str, Any]) -> None:
        if p == self.last or self.back:
            return
        self.last = p
        if self.picture and not self._drawn(p):
            say("the picture can't be drawn: the questions go on as text")
            self.picture = False
            self._mode(KD_TEXT)
        if not self.picture:
            rows, cols = struct.unpack("4H", fcntl.ioctl(self.fd, termios.TIOCGWINSZ, bytes(8)))[:2]
            lines = as_text.text(p, max(40, cols or 80), max(20, rows or 25) - 1)
            os.write(self.fd, ("\033[H" + "".join(f"{line}\033[K\r\n" for line in lines) + "\033[J").encode())

    def details(self) -> None:
        """The installer's own log, on the console where it writes it, for a minute."""
        if self.number:
            self._front(LOG)
            self.back = time.monotonic() + DETAILS_SECS

    def tick(self) -> None:
        if self.back and time.monotonic() >= self.back:
            self.back, self.last = 0.0, None
            self._front(self.number)

    def _drawn(self, p: dict[str, Any]) -> bool:
        """The disk reader can still be running. Never fork Python with a thread active.

        Feed the page through a private pipe. A slow or broken renderer falls back
        to text without printing the page or a traceback to the installer log.
        """
        code = (
            stick_imports()
            + "import json; from backend.os_installer.program import draw_on_screen; draw_on_screen(json.load(sys.stdin))"
        )
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", code],
                input=json.dumps(p).encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=DRAW_SECS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0

    def _front(self, number: int) -> None:
        if number:
            fcntl.ioctl(self.fd, VT_ACTIVATE, number)

    def _mode(self, mode: int) -> None:
        if self.number:
            fcntl.ioctl(self.fd, KDSETMODE, mode)


def draw_on_screen(p: dict[str, Any]) -> None:
    from backend.machine_screen import draw, here
    from backend.os_installer import picture

    with open(here.FB, "r+b", buffering=0) as fb:
        w, h, look = here.look_of(fb.fileno())
        fb.write(draw.raw(picture.picture(p, w, h), look))


def load_keys(layout: str) -> None:
    """The console's keys, as on the installed machine: its keyboard step makes them the same way."""
    code, made = disks.run(["ckbcomp", "-layout", layout])
    if code or disks.run(["loadkeys"], made.encode())[0]:
        say(f"the keyboard {layout} could not be set")


def run(core: Core, console: Console, door: Door | None = None) -> int:
    core.begin()
    core.paint = lambda: console.show(pages.page(core.talk.s))
    next_door, shown = 0.0, ""
    while True:
        if core.talk.s.where != shown:
            shown = core.talk.s.where
            say(f"page: {shown}")
        if door and time.monotonic() >= next_door:
            door.tick()
            next_door = time.monotonic() + DOOR_SECS
        core.paint()
        both = [console.fd, *([door.fileno()] if door and door.fileno() >= 0 else [])]
        ready = select.select(both, [], [], STEP_SECS)[0]
        if console.fd in ready:
            typed = typed_at(console.fd)
            if not typed:
                return 1
            for key in keys(typed):
                core.key(key)
        if door and door.fileno() in ready:
            door.read()
        core.tick()
        console.tick()
        if core.details:
            core.details = False
            console.details()


def where() -> tuple[str, str]:
    """(the machine's address, its network)."""
    from backend.machine_screen import here

    found = here.net()
    return found.address, found.network


def main() -> int:
    folder, stick, how = sys.argv[1:4]
    number = re.fullmatch(r"/dev/tty(\d+)", os.ttyname(0))
    core = Core(Folder(folder), stick, keyboard=load_keys if number else lambda _layout: None)
    return run(core, Console(0, how == "picture", int(number[1]) if number else 0), Door(core.phones, say, where))


if __name__ == "__main__":
    sys.exit(main())
