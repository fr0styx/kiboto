"""Help and repair: Kiboto OS's own menu on the sixth console, for when Kiboto's page does not open.

H on the machine's own screen goes there, and Alt+F6 whatever else is broken. The login manager then starts
autovt@tty6.service, a unit of Kiboto's own in place of a login prompt, and with it this program, as root.
Only a key at the machine opens it: it has no port, no socket and no operation of the root service, and
asks nobody for a password. What it may do is short, and stands in this file:

- look for the fault (help_checks.py, which only reads);
- start kiboto-door.service and kiboto.service again;
- restart the machine, as Ctrl+Alt+Del does for anyone at the keyboard.
None of it while software is being changed.

It ends when it is left, after three minutes without a key (ten on a page with a result) and when it fails:
its unit then goes back to the first console. packaging/kiboto-help.sh starts it, and tries the version
before where this one cannot start.

    python -m backend.services.help_program"""

from __future__ import annotations

import fcntl
import os
import select
import sys
import termios
import time
from collections.abc import Callable
from typing import Any

from backend.machine_screen import draw, help_pages, here
from backend.services import help_checks as checks
from backend.services import screen_program

CONSOLE, FIRST, LOGIN = "tty6", 1, screen_program.LOGIN
IDLE_SECS, RESULT_SECS = 180.0, 600.0
WAIT_SECS, FINISH_SECS = 240.0, 600.0  # as long as an update waits for Kiboto; a switch to finish takes longer
STEP_SECS = 5.0
HELD_SECS = screen_program.HELD_SECS
SCREEN = "kiboto-screen.service"
UP, DOWN, ESC = b"\033[A", b"\033[B", b"\033"
ENTER = (b"\r", b"\n")


def look(f: checks.Facts, wall: checks.Wall, step: Callable[[], bool]) -> bool:
    """The four checks, one after the other; `step` shows how far they are and says whether to go on."""
    checks.look_at_names(f)
    for check in (
        checks.look_at_kiboto,
        checks.look_at_disk,
        checks.look_at_network,
        lambda f: checks.look_at_wall(f, wall),
    ):
        if not step():
            return False
        check(f)
    checks.look_at_way_back(f)
    return True


def start_again(f: checks.Facts, run: Callable[..., tuple[int, str]] = checks.run) -> None:
    """Starts what does not run. The root service is left alone where it runs: it holds the encrypted and
    cloud folders open. After an update that did not finish it alone is started: it finishes or undoes it."""
    run(["systemctl", "reset-failed", checks.WEB, checks.DOOR])
    if f.kiboto == "unfinished" or not f.door:
        run(["systemctl", "--no-block", "restart", checks.DOOR])
    if f.kiboto not in ("unfinished", "answers"):
        run(["systemctl", "--no-block", "restart", checks.WEB])


def restart_machine(run: Callable[..., tuple[int, str]] = checks.run) -> bool:
    return run(["systemctl", "--no-block", "reboot"])[0] == 0


def first_screen_there(run: Callable[..., tuple[int, str]] = checks.run) -> bool:
    return run(["systemctl", "is-active", SCREEN])[1].strip() == "active"


class Help:
    """Which page is shown and what a key does there; everything outside goes through the functions given."""

    def __init__(
        self,
        *,
        look: Callable[[checks.Facts, Callable[[], bool]], bool],
        show: Callable[[dict[str, Any]], object],
        go: Callable[[int], object],
        pressed: Callable[[], bytes] = lambda: b"",
        again: Callable[[checks.Facts], object] = checks.look_at_kiboto,
        busy: Callable[[], str] = checks.busy,
        opens: Callable[[int], bool] = checks.page_opens,
        start: Callable[[checks.Facts], object] = start_again,
        reboot: Callable[[], bool] = restart_machine,
        first_screen: Callable[[], bool] = first_screen_there,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ):
        self.look, self.draw, self.go, self.pressed = look, show, go, pressed
        self.again, self.busy = again, busy
        self.opens, self.start, self.reboot, self.first_screen = opens, start, reboot, first_screen
        self.clock, self.now = clock, now
        self.chosen = 0
        self.last_r = float("-inf")
        self.since, self.was = 0.0, ""  # when Kiboto was started again, and how it was before
        self.facts = checks.Facts()
        self.ended = False
        self.menu()

    # --- pages
    def page(self, where: str, st: dict[str, Any], idle: float = IDLE_SECS) -> None:
        self.where, self.st, self.idle = where, st, idle
        self.key_at = self.clock()
        self.show()

    def show(self) -> None:
        self.draw(self.st)

    def menu(self) -> None:
        self.page("menu", help_pages.menu(self.chosen))

    def result(self, st: dict[str, Any]) -> None:
        self.page("result", st, RESULT_SECS)

    def leave(self) -> None:
        self.ended = True
        self.go(FIRST)

    def checked(self) -> bool:
        """Looks, with a page that fills up; False when the person went back meanwhile."""
        self.facts = checks.Facts()
        done = 0

        def step() -> bool:
            nonlocal done
            if ESC in keys(self.pressed()):
                return False
            self.page("looking", help_pages.looking(help_pages.rows(self.facts)[:done]))
            done += 1
            return True

        if self.look(self.facts, step):
            return True
        self.menu()
        return False

    def find(self) -> None:
        if self.checked():
            self.result(help_pages.found(self.facts, self.now()))

    # --- the two things it does
    def held_up(self) -> bool:
        """Software is being changed: nothing is restarted, and the page says so."""
        self.facts.busy = self.busy()
        if self.facts.busy:
            self.result({**help_pages.not_now(self.facts), "enter": "look"})
        return bool(self.facts.busy)

    def restart_kiboto(self) -> None:
        if self.held_up():
            return
        self.start(self.facts)
        self.since, self.was = self.clock(), self.facts.kiboto
        self.page("waiting", help_pages.restarting(self.facts, 0))

    def ask_machine(self) -> None:
        if self.held_up():
            return
        checks.look_at_names(self.facts)
        if self.where == "menu" and self.opens(self.facts.port) and self.first_screen():
            self.page("there", help_pages.restart_there())
        else:
            self.page("ask", help_pages.ask_restart())

    def restart_machine(self) -> None:
        if self.held_up():
            return
        ok = self.reboot()
        self.page("going" if ok else "result", help_pages.going(ok), RESULT_SECS)

    def step(self) -> None:
        """While Kiboto starts: is it there, or is the time over?"""
        secs = self.clock() - self.since
        finishing = self.was == "unfinished"
        self.again(self.facts)
        if self.was in ("unfinished", "answers"):  # the page goes on saying what it waits for
            self.facts.kiboto = self.was
        if self.opens(self.facts.port) and self.facts.door and not (finishing and self.facts.busy):
            if self.checked():
                again = self.was != "answers" and help_pages.in_order(self.facts)
                self.result((help_pages.worked if again else help_pages.found)(self.facts, self.now()))
        elif secs >= (FINISH_SECS if finishing else WAIT_SECS) or self.facts.stops >= checks.STOPS:
            if self.checked():
                self.result(help_pages.failed(self.facts, self.now(), secs))
        else:
            self.page("waiting", help_pages.restarting(self.facts, secs))

    # --- keys
    def key(self, key: bytes) -> None:
        self.key_at = self.clock()
        if self.where in ("waiting", "going"):
            return
        held = key == b"r" and self.key_at - self.last_r < HELD_SECS
        if key == b"r":
            self.last_r = self.key_at
        if key == b"t":
            self.go(LOGIN)
        elif key == ESC:
            self.leave() if self.where in ("menu", "there") else self.menu()
        elif self.where == "menu":
            self.menu_key(key)
        elif key == b"r" and not held and "R" in self.st["foot"].get("button", []):
            self.restart_machine() if self.where == "ask" else self.ask_machine()
        elif key in ENTER and self.st.get("enter") == "look":
            self.find()
        elif key in ENTER and self.st.get("enter") == "restart":
            self.restart_kiboto()

    def menu_key(self, key: bytes) -> None:
        if key in (UP, DOWN):
            self.chosen = 1 - self.chosen
            self.menu()
        elif key in (b"1", b"2", *ENTER):
            self.chosen = self.chosen if key in ENTER else int(key) - 1
            self.ask_machine() if self.chosen else self.find()

    def tick(self) -> None:
        """Nothing was pressed for as long as wait() said."""
        if self.where == "waiting":
            self.step()
        elif self.where != "going" and self.clock() - self.key_at >= self.idle:
            self.ended = True

    def wait(self) -> float:
        if self.where == "waiting":
            return STEP_SECS
        return max(0.2, self.key_at + self.idle - self.clock())


def keys(typed: bytes) -> list[bytes]:
    """The keys in what was read at once: an arrow or a function key arrives as one group."""
    if typed[:1] == ESC:
        return [typed[:3] if len(typed) > 1 else typed]
    return [typed[i : i + 1].lower() for i in range(len(typed))]


class Paper:
    """The page on the console: a picture, or text where no picture can be drawn."""

    def __init__(self, bays: list[list[str]], paint: Callable[..., bool] = screen_program.paint) -> None:
        self.bays, self.paint = bays, paint
        self.picture = os.path.exists(here.FB) and here.screen_there()

    def show(self, st: dict[str, Any]) -> None:
        if screen_program.in_front() != CONSOLE:
            return
        if self.picture and self.paint({**st, "bays": self.bays}, CONSOLE):
            return
        self.picture = False
        text = help_pages.as_text(st, time.time())
        os.write(1, b"\033[2J\033[H" + text.encode("ascii", "replace").replace(b"\n", b"\r\n"))


def waiting_key() -> bytes:
    """What was pressed while the checks ran."""
    return os.read(0, 64) if select.select([0], [], [], 0)[0] else b""


def main() -> int:
    wall = checks.Wall()  # first of all: from here on this process cannot change the network
    screen_program.keyboard()
    os.write(1, b"\033[?25l\033[2J\033[H")
    time.sleep(0.2)  # the kernel draws its text first
    paper = Paper(here.drives())

    def go(console: int) -> None:
        fcntl.ioctl(0, screen_program.VT_ACTIVATE, console)

    menu = Help(look=lambda f, step: look(f, wall, step), show=paper.show, go=go, pressed=waiting_key)
    with open(screen_program.IN_FRONT, "rb", buffering=0) as active:
        active.read()
        ready = select.poll()
        ready.register(0, select.POLLIN)
        ready.register(active, select.POLLPRI | select.POLLERR)
        while not menu.ended:
            events = ready.poll(menu.wait() * 1000)
            for fd, event in events:
                if fd == active.fileno():
                    active.seek(0)
                    active.read()
                    time.sleep(0.2)
                    menu.show()
                elif event & select.POLLIN:
                    for key in keys(os.read(0, 64)):
                        menu.key(key)
                else:
                    return 0  # the console was taken away
            if not events:
                menu.tick()
    if screen_program.in_front() == CONSOLE:
        go(FIRST)
    termios.tcflush(0, termios.TCIFLUSH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
