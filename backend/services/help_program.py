"""Help and repair: Kiboto OS's own menu on the sixth console, for when Kiboto's page does not open.

H on the machine's own screen goes there, and Alt+F6 whatever else is broken. The login manager then starts
autovt@tty6.service, a unit of Kiboto's own in place of a login prompt, and with it this program, as root.
Only a key at the machine opens it: it has no port, no socket and no operation of the root service. What it may
do is short:

- look for the fault (help_checks.py, which only reads);
- start kiboto-door.service and kiboto.service again;
- restart the machine, as Ctrl+Alt+Del does for anyone at the keyboard;
- with a password (help_guard.py, a process of its own): put the network back to automatic, give an
  administrator a one-time password, go back to the version before, let Kiboto's page past the firewall
  until the next restart, or remove old update packages and system logs from a full system disk.
None of it while software is being changed.

It ends when it is left, after three minutes without a key (ten on a page with a result) and when it fails:
its unit then goes back to the first console. packaging/kiboto-help.sh starts it, and tries the version
before where this one cannot start.

    python -m backend.services.help_program"""

from __future__ import annotations

import fcntl
import os
import re
import select
import sys
import termios
import time
from collections.abc import Callable
from typing import Any

from backend.hardware.net import automatic
from backend.machine_screen import draw, help_pages, here
from backend.services import help_checks as checks
from backend.services import help_guard, screen_program

CONSOLE, FIRST, LOGIN = "tty6", 1, screen_program.LOGIN
IDLE_SECS, RESULT_SECS = 180.0, 600.0
WAIT_SECS, FINISH_SECS = 240.0, 600.0  # as long as an update waits for Kiboto; a switch to finish takes longer
LAST_SECS = 1200.0  # and no longer than this, whatever systemd still waits for
GOING_SECS = 120.0  # a restart ends this program within seconds: if it still runs then, the restart hangs
STEP_SECS = 5.0
BACK_SECS = 900.0  # going back, and returning when that version does not start, take no longer
ROOM_SECS = 900.0  # removing old packages and logs takes no longer, on a slow disk either
BEGIN_SECS = 60.0  # without a word from what begins it, it may still begin for so long
DRAW_SECS = 5.0  # a picture takes a tenth of a second; one that needs a disk that hangs becomes text
OLD_SECS = 60.0  # a page shown for longer says how it was: before anything is started, it looks again
HELD_SECS = screen_program.HELD_SECS
SCREEN = "kiboto-screen.service"
UP, DOWN, ESC = b"\033[A", b"\033[B", b"\033"
ENTER = (b"\r", b"\n")
# the pages before a password, and what it is then for
WALL = ("let_in", "close")
ASKED = {"ask_network": "network", "ask_version": "version", "begin": "forgot"}
TAB, WIPE, RUBOUT = b"\t", b"\x15", (b"\x7f", b"\x08")
# 1 to 8, and what those keys give without Shift on a French or Belgian keyboard
_ON = ("1&", "2é", '3"', "4'", "5(", "6-§", "7è", "8_!")
DIGITS = {c.encode(code): i for i, on in enumerate(_ON) for c in on for code in ("utf-8", "latin-1")}
AGAIN_SECS = 1.0  # an Enter meant for the page that has just gone does not count on the one that says so
FIELD_SECS = 60.0  # without a key for so long, what was typed as a password goes
LEASE_STEP_SECS = 3.0
KEYBOARD = "/etc/default/keyboard"
LAYOUTS = {
    "us": "US", "gb": "British", "de": "German", "at": "Austrian", "ch": "Swiss", "fr": "French", "be": "Belgian",
    "es": "Spanish", "latam": "Latin American", "it": "Italian", "pt": "Portuguese", "br": "Brazilian", "nl": "Dutch",
    "dk": "Danish", "se": "Swedish", "no": "Norwegian", "fi": "Finnish", "pl": "Polish", "cz": "Czech", "sk": "Slovak",
    "hu": "Hungarian", "tr": "Turkish", "ru": "Russian", "ua": "Ukrainian", "gr": "Greek", "jp": "Japanese",
}  # fmt: skip
_KEY = re.compile(rb"[\xc2-\xf4][\x80-\xbf]+|\x1b\[\[?[0-9;]*[A-Za-z~]|\x1bO[A-Z]|[\s\S]")


def names(f: checks.Facts) -> None:
    vars(f).update(checks.aside(f, checks.look_at_names, checks.NAMES_SECS).answer() or {})


def before(f: checks.Facts) -> None:
    """The version to go back to, as it is now."""
    new = checks.Facts()
    f.back, f.before, f.before_version, f.before_day = new.back, new.before, new.before_version, new.before_day
    f.before_helps, f.cut, f.current = new.before_helps, new.cut, new.current
    f.old, f.sealed, f.typed = new.old, new.sealed, new.typed
    f.machines, f.unlisted = new.machines, new.unlisted
    vars(f).update(checks.aside(f, checks.look_at_way_back, checks.FILES_SECS).answer() or {})


def room(f: checks.Facts) -> None:
    """Whether the system disk takes something more."""
    found = checks.aside(f, checks.look_at_disk, checks.DISK_SECS).answer()
    vars(f).update({"disk": "silent"} if found is None else found)


def look(f: checks.Facts, wall: Any, step: Callable[..., bool]) -> bool:
    """The four checks; `step` shows how far they are and says whether to go on, step(False) says only that.
    Each runs in a process of its own with a limit: a disk that hangs must not hang the page."""

    def stop() -> bool:
        return not step(False)

    names(f)
    page = checks.Aside(lambda: checks.answers(f.port), checks.KIBOTO_SECS)
    asked = [
        checks.Aside(checks.ask_systemd, checks.KIBOTO_SECS),
        checks.aside(f, checks.look_at_disk, checks.DISK_SECS),
        checks.aside(f, checks.look_at_network, checks.NET_SECS),
    ]
    try:
        if not step():
            return False
        said, opens = asked[0].answer(stop), page.answer(stop)
        checks.judge(f, said, bool(opens))
        for one, silent in ((asked[1], {"disk": "silent"}), (asked[2], {"net": "unknown"})):
            if not step():
                return False
            found = one.answer(stop)
            vars(f).update(silent if found is None else found)
        asked.append(checks.aside(f, checks.look_at_files, checks.FILES_SECS))
        if not step():
            return False
        checks.look_at_wall(f, wall)
        vars(f).update(asked[-1].answer(stop) or {})
        return step(False)
    finally:
        for one in (page, *asked):
            one.close()


def to_start(f: checks.Facts) -> tuple[bool, bool]:
    """What is started again: (the root service, Kiboto itself). The root service is left alone where it runs: it
    holds the encrypted and cloud folders open. After an update that did not finish it alone is started: it
    finishes or undoes it."""
    return f.kiboto == "unfinished" or not f.door, f.kiboto not in ("unfinished", "answers")


def start_again(f: checks.Facts, run: Callable[..., tuple[int, str]] = checks.run) -> None:
    """Starts what does not run. "start" leaves a root service that came back by itself as it is."""
    door, web = to_start(f)
    run(["systemctl", "reset-failed", checks.WEB, checks.DOOR])
    if door:
        run(["systemctl", "--no-block", "restart" if f.kiboto == "unfinished" else "start", checks.DOOR])
    if web:
        run(["systemctl", "--no-block", "restart", checks.WEB])


def restart_machine(run: Callable[..., tuple[int, str]] = checks.run) -> bool:
    return run(["systemctl", "--no-block", "reboot"])[0] == 0


def start_aside(f: checks.Facts) -> None:
    checks.within(60, lambda: start_again(f), always=True)


def reboot_aside() -> bool:
    return checks.within(25, lambda: restart_machine(), False, always=True)


def first_screen_there(run: Callable[..., tuple[int, str]] = checks.run) -> bool:
    return run(["systemctl", "is-active", SCREEN])[1].strip() == "active"


def near(f: checks.Facts) -> bool:
    """The network alone, aside: whether a router gave this machine its address and answers."""
    f.net, leased = "unknown", False

    def work() -> list[Any]:
        return [checks.look_at_lease(f), vars(f)]

    said = checks.within(checks.NET_SECS, work)
    if said:
        leased = bool(said[0])
        vars(f).update(said[1])
    return leased


def layout() -> str:
    """The name of the keyboard's layout, "" where it is not known."""
    found = re.search(r'^XKBLAYOUT="?([a-z]+)', checks.small(KEYBOARD, 4096), re.M)
    return LAYOUTS.get(found.group(1), "") if found else ""


class Help:
    """Which page is shown and what a key does there; everything outside goes through the functions given."""

    def __init__(
        self,
        *,
        look: Callable[[checks.Facts, Callable[[], bool]], bool],
        show: Callable[[dict[str, Any]], object],
        go: Callable[[int], object],
        pressed: Callable[[], bytes] = lambda: b"",
        again: Callable[[checks.Facts], object] = checks.look_again,
        busy: Callable[[], str | None] = checks.busy,
        opens: Callable[[int], bool] = checks.page_opens,
        names: Callable[[checks.Facts], object] = names,
        start: Callable[[checks.Facts], object] = start_again,
        reboot: Callable[[], bool] = restart_machine,
        first_screen: Callable[[], bool] = first_screen_there,
        guard: Callable[..., Any] = lambda _what, _limit, _password="": None,
        near: Callable[[checks.Facts], bool] = near,
        before: Callable[[checks.Facts], object] = before,
        room: Callable[[checks.Facts], object] = room,
        switch: Callable[[], dict[str, Any] | None] = checks.switch,
        keyboard: str = "",
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ):
        self.look, self.draw, self.go, self.pressed = look, show, go, pressed
        self.again, self.busy, self.names = again, busy, names
        self.opens, self.start, self.reboot, self.first_screen = opens, start, reboot, first_screen
        self.guard, self.near, self.keyboard = guard, near, keyboard
        self.before, self.room, self.switch = before, room, switch
        self.clock, self.now = clock, now
        self.wrong: int | None = None
        self.secret, self.shown = bytearray(), False  # what is being typed as a password
        # what the password is for: this, "version", "room", "let_in", "close" or "forgot"; "code" is the code after
        # that one
        self.what = "network"
        self.until = 0.0  # so long the password that was right counts, for a one-time password alone
        self.people: list[list[Any]] = []  # whom that can be for: id, name, whether they have a second sign-in step
        self.more = False  # and there are others
        self.one: list[Any] = []
        self.at = 0  # which of them, or which answer
        self.chosen = 0
        self.last: dict[bytes, float] = {}  # when Enter and R were last seen, also where they did nothing
        self.since, self.was = 0.0, ""  # when Kiboto was started again, and how it was before
        self.started = help_pages.ONLY_KIBOTO
        self.pages = 0
        self.facts = checks.Facts()
        self.ended = False
        self.begun, self.there_at, self.people_too = False, 0.0, False  # going back: seen at work, that version since
        self.moved = False  # the machine has another version now, and with it another menu or none
        self.where = ""
        self.menu()

    # --- pages
    def page(self, where: str, st: dict[str, Any], idle: float = IDLE_SECS) -> None:
        """Shows a page. What was typed before it could be read is not an answer to it."""
        self.where, self.st, self.idle = where, st, idle
        self.pages += 1
        self.show()
        if where not in ("looking", "going_back"):  # there Esc counts, and nothing else (checked)
            self.seen(keys(self.pressed()))
        self.key_at = self.page_at = self.clock()

    def show(self) -> None:
        self.draw(self.st)

    def menu(self) -> None:
        if self.moved:
            self.leave()
            return
        self.drop()
        if self.where != "menu":
            self.before(self.facts)
        self.chosen = min(self.chosen, 4 if self.facts.back else 3)
        self.page("menu", help_pages.menu(self.chosen, self.facts))

    def result(self, st: dict[str, Any]) -> None:
        self.page("result", st, RESULT_SECS)

    def leave(self) -> None:
        self.ended = True
        self.go(FIRST)

    def checked(self) -> bool:
        """Looks, with a page that fills up; False when the person went back meanwhile."""
        self.facts = checks.Facts()
        done, back = 0, False

        def step(show: bool = True) -> bool:
            nonlocal done, back
            typed = keys(self.pressed())
            self.seen(typed)
            back = back or ESC in typed
            if back or not show:
                return not back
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
    def held_up(self, what: str = "") -> bool:
        """Software is being changed: nothing is restarted, nor anything else changed, and the page says so."""
        return self._held_up(self.busy() or "", what)

    def _held_up(self, busy: str, what: str = "") -> bool:
        self.facts.busy = busy
        if busy:
            self.result({**help_pages.not_now(self.facts, what), "enter": what or "look"})
        return bool(busy)

    def restart_kiboto(self) -> None:
        if self.clock() - self.page_at >= OLD_SECS:
            was = (self.facts.kiboto, *to_start(self.facts))
            if not self.checked():
                return
            if (self.facts.kiboto, *to_start(self.facts)) != was or not self.facts.known:
                self.result(help_pages.found(self.facts, self.now()))
                return
        busy = self.busy()
        if busy is None:  # no answer: Kiboto is left as it is. The machine may still be restarted, as with
            if self.checked():  # Ctrl+Alt+Del: with a disk that hangs nothing else is left
                self.facts.busy_known = False  # also when it answered now: the page says what can be done
                self.result(help_pages.found(self.facts, self.now()))
            return
        if self._held_up(busy):
            return
        self.started = to_start(self.facts)
        self.start(self.facts)
        self.since, self.was = self.clock(), self.facts.kiboto
        self.page("waiting", help_pages.restarting(self.facts, 0))

    def ask_machine(self) -> None:
        if self.held_up():
            return
        self.names(self.facts)
        if self.where == "menu" and self.opens(self.facts.port) and self.first_screen():
            self.page("there", help_pages.restart_there())
        else:
            self.page("ask", help_pages.ask_restart())

    def restart_machine(self) -> None:
        if self.held_up():
            return
        self.page("going", help_pages.going(True), RESULT_SECS)  # first: with a slow disk the asking takes a while
        ok = self.reboot()
        self.since = self.clock()
        if not ok:
            self.result(help_pages.going(False))

    def step(self) -> None:
        """While Kiboto starts: is it there, or is the time over?"""
        f, secs = self.facts, self.clock() - self.since
        finishing = self.was == "unfinished"
        self.again(f)
        opens = f.kiboto == "answers"
        ready = f.known and f.door and not f.door_starting and f.door_settled
        at_it = f.kiboto in ("starting", "stopping") or f.door_starting  # closing alone may take 150 seconds
        over = secs >= LAST_SECS or (secs >= (FINISH_SECS if finishing else WAIT_SECS) and not at_it)
        if opens and ready and not (finishing and f.busy):
            self.look_and_say(secs, over=False)
        elif over or f.kiboto == "stops" or f.door_stops >= checks.STOPS:
            self.look_and_say(secs, over=True)
        else:
            self.page("waiting", help_pages.restarting(f, secs, self.was))

    def look_and_say(self, secs: float, over: bool) -> None:
        """The end of the wait, in the words of what is so now."""
        if not self.checked():
            return
        f, now = self.facts, self.now()
        if help_pages.in_order(f) and self.was != "answers":
            self.result(help_pages.worked(f, now))
        elif over and f.known and (f.kiboto != "answers" or not f.door or f.door_starting):
            self.result(help_pages.failed(f, now, secs, self.started, self.was == "unfinished"))
        else:
            self.result(help_pages.found(f, now))

    # --- the network back to automatic
    def ask_network(self) -> None:
        if self.held_up("network"):
            return
        plan = self.guard("plan", 20) or {}
        why = plan.get("why", "unknown")
        if why:
            self.near(self.facts)
            self.result(help_pages.no_network(why, self.facts.address))
        else:
            self.page("ask_network", help_pages.ask_network(plan))

    def network_begun(self, why: str) -> None:
        self.since = self.clock()
        if not why:
            self.page("network", help_pages.network_at_work(0))
        elif why == "failed":
            self.undone(began=False)
        else:
            self.result(help_pages.no_network(why, self.facts.address))

    def undone(self, began: bool) -> None:
        self.names(self.facts)
        self.result(help_pages.network_undone(self.facts, self.now(), began))

    def network_step(self) -> None:
        """Is there an address from the router, or is the time over? Without a word from here the machine itself
        puts the settings back (automatic.TRIAL_SECS)."""
        f, secs = self.facts, self.clock() - self.since
        leased = self.near(f)
        if leased and f.net in ("ok", "no_router"):
            if not self.guard("keep", 30):
                self.undone(began=True)
            elif self.checked():
                fine = help_pages.in_order(self.facts)
                self.result((help_pages.network_done if fine else help_pages.found)(self.facts, self.now()))
        elif secs >= automatic.WAIT_SECS:
            self.guard("back", 60)
            self.undone(began=True)
        else:
            self.page("network", help_pages.network_at_work(secs, f.address if leased else ""))

    # --- the version before
    def ask_version(self) -> None:
        if self.held_up("version"):
            return
        f = self.facts
        self.names(f)
        self.before(f)
        f.disk = "ok"
        self.room(f)
        if f.cut:
            self.result(help_pages.version_cut_off())
        elif not f.back:
            self.result(help_pages.no_version())
        elif f.disk != "ok":
            self.result(help_pages.version_no_disk(f))
        else:
            self.page("ask_version", help_pages.ask_version(f))

    def version_begun(self, why: str) -> None:
        """Without an answer it may have begun: what root's files say decides."""
        if why == "disk":
            self.room(self.facts)
        if why == "disk" and self.facts.disk != "ok":
            self.result(help_pages.version_no_disk(self.facts))
            return
        if why in ("chip", "key"):
            self.result(help_pages.version_locked(why == "chip"))
            return
        if why in ("failed", "disk"):
            if not self.held_up("version"):
                self.result(help_pages.version_not_begun(self.facts))
            return
        self.since, self.there_at, self.people_too = self.clock(), 0.0, False
        self.begun = not why
        self.page("going_back", help_pages.going_back(self.facts, False, 0))

    def version_step(self) -> None:
        """How far it is. That it worked is said only when that version is the current one and nothing is at work."""
        f, now = self.facts, self.clock()
        said = self.switch() or {"busy": True, "marked": True, "current": "", "people": False}  # a disk that hangs
        self.begun = self.begun or said["busy"]
        there = said["current"] == f.before
        self.people_too = self.people_too or (there and said["people"])
        self.there_at = (self.there_at or now) if there else 0.0
        begins = not self.begun and said["current"] == f.current and now - self.since < BEGIN_SECS
        if said["busy"] or (begins and not said["marked"]):
            late = now - self.since >= BACK_SECS
            self.page("going_back", help_pages.going_back(f, there, now - (self.there_at or now), late))
            return
        self.names(f)
        if said["marked"]:
            self.result(help_pages.half_back(f, self.now()))
        elif there:
            self.arrived()
        elif said["current"] != f.current:
            runs = said["current"]
            self.moved = bool(runs)  # and this menu is not that version's
            words = checks.version_of(runs), checks.has_menu(runs), checks.typed_line(runs)
            self.result(help_pages.another_version(f, self.now(), *words))
        elif self.begun:
            self.result(help_pages.not_gone_back(f, self.now()))
        else:
            self.result({**help_pages.version_no_answer(f), "enter": "look"})

    def arrived(self) -> None:
        """That version runs. This menu is the other one's: when it is left, the next is that version's own."""
        gone, self.moved = self.facts, True
        if not self.checked():
            return
        f = self.facts
        f.before_version, f.before_day = gone.before_version, gone.before_day
        page = help_pages.gone_back(f, self.now(), self.people_too)
        self.result(page if f.kiboto == "answers" else help_pages.found(f, self.now()))

    # --- the firewall, and room on the system disk: asked for on the page that names the fault
    def ask_for(self, what: str) -> None:
        if not self.held_up(what):
            self.what = what
            self.ask_password()

    def room_begun(self, why: str) -> None:
        if why:
            self.room_done({})
            return
        self.since = self.clock()
        self.page("room", help_pages.making_room(0))

    def room_step(self) -> None:
        said, secs = self.guard("cleaned", 10), self.clock() - self.since
        if said is None and secs < ROOM_SECS:
            self.page("room", help_pages.making_room(secs))
        else:
            self.room_done(said if isinstance(said, dict) else {}, late=said is None)

    def room_done(self, said: dict[str, Any], late: bool = False) -> None:
        """Whether there is room is asked of the disk; the answer only says what went."""
        f, now, why = self.facts, self.now(), str(said.get("waits") or "")
        self.names(f)
        f.disk = "ok"
        self.room(f)
        if f.disk == "ok":
            self.result({**help_pages.room_made(f, now, said), "enter": "look"})
        elif f.disk != "full":
            self.find()
        elif late:
            self.result({**help_pages.room_takes_long(f, now), "enter": "look"})
        elif why in ("kiboto", "debian"):
            self._held_up("update" if why == "kiboto" else "packages", "room")
        elif said.get("items"):
            self.result(help_pages.still_full(f, now, said))
        else:
            self.result(help_pages.no_room_made(f, now, why))

    def wall_done(self) -> None:
        """What the page says comes from the rules as they are now, not from what was asked for."""
        if not self.checked():
            return
        f, now = self.facts, self.now()
        if self.what == "let_in" and f.let_in:
            self.result(help_pages.page_let_in(f, now) if help_pages.in_order(f) else help_pages.found(f, now))
        elif self.what == "close" and f.wall == "closed":
            self.result(help_pages.page_closed(f, now))
        elif f.wall == ("closed" if self.what == "let_in" else "open"):
            self.result(help_pages.wall_not_changed(f, now))
        else:
            self.result(help_pages.found(f, now))

    # --- a one-time password for an administrator
    def ask_forgot(self) -> None:
        if not self.held_up("forgot"):
            self.page("begin", help_pages.begin_forgot())

    def drop(self) -> None:
        """The password that was right counts for nothing more, and nobody's name stays."""
        if self.until:
            self.guard("drop", 10)
        self.until, self.people, self.one, self.at = 0.0, [], [], 0

    def not_made(self, why: str) -> None:
        self.drop()
        self.result(help_pages.not_made(why))

    def late(self) -> bool:
        """The time of the password that was right is over: the page says so, and it begins again with one."""
        if not self.until or self.clock() < self.until:
            return False
        self.too_late()
        return True

    def too_late(self) -> None:
        self.forget()
        self.drop()
        self.result({**help_pages.too_late(), "enter": "again"})

    def may_go_on(self, said: dict[str, Any]) -> None:
        """What comes after the password for this, or after the code (help_guard.Guard.forgot)."""
        why = str(said.get("why"))
        if why == "late":
            self.too_late()
        elif why == "code":
            self.until, self.what = self.clock() + help_guard.ALLOWED_SECS, "code"
            self.ask_password()
        elif why:
            self.not_made(why)
        else:
            self.until = self.clock() + help_guard.ALLOWED_SECS
            self.people, self.more, self.at = said["people"], said["more"], 0
            self.who() if len(self.people) > 1 else self.sure()

    def who(self) -> None:
        self.page("who", help_pages.who([p[1] for p in self.people], self.at, self.more))

    def sure(self) -> None:
        self.one, self.at = self.people[self.at], 0
        self.page("sure", help_pages.ask_forgot(self.one[1], self.one[2]))

    def lost(self) -> None:
        self.page("lost", help_pages.lost(self.one[1], self.at))

    def step_key(self, key: bytes) -> None:
        """On the pages between the password and the reset."""
        if self.where == "sure":
            if key in ENTER:
                self.lost() if self.one[2] else self.reset(lost=False)
            return
        among = len(self.people) if self.where == "who" else 2
        if key in (UP, DOWN):
            self.at = (self.at + (1 if key == DOWN else -1)) % among
            self.who() if self.where == "who" else self.lost()
        elif key in ENTER or DIGITS.get(key, among) < among:
            self.at = DIGITS.get(key, self.at)
            self.sure() if self.where == "who" else self.reset(lost=self.at == 1)

    def reset(self, lost: bool) -> None:
        if self.held_up("forgot"):
            self.drop()
            return
        one, name, second = self.one
        self.page("making", help_pages.making(name))
        said = self.guard("reset", 170, who=one, lost=lost)
        if not isinstance(said, dict):
            self.not_made("unknown")
        elif said.get("why") == "late":
            self.too_late()
        elif "password" not in said:
            self.not_made(str(said.get("why")))
        else:
            self.drop()
            self.names(self.facts)
            kept = ("gone" if lost else "kept") if second else ""
            f, now = self.facts, self.now()
            self.page("made", help_pages.made(f, now, name, said["password"], kept, said["whole"]), RESULT_SECS)

    # --- a password
    def ask_password(self, wrong: int | None = None) -> None:
        self.forget()
        wait = self.guard("waits", 10)
        if wait is None:
            self.no_answer()
        elif wait:
            self.wait_for_it(wait)
        else:
            self.wrong = wrong
            self.page("password", self.password_page(), FIELD_SECS)

    def no_answer(self, begun: bool = False) -> None:
        """The other half said nothing. A change to the network may have begun: it ends here, or by itself in two
        minutes. Going back too, if that was asked for (`begun`). No password has been made yet."""
        if self.what == "network":
            self.guard("back", 60)
            self.undone(began=False)
        elif self.what == "version":
            self.version_begun("unknown" if begun else "failed")
        elif self.what in WALL:
            self.wall_done()
        elif self.what == "room":  # it may have begun: then its end is still to come
            self.room_begun("" if begun else "failed")
        else:
            self.not_made("failed")

    def wait_for_it(self, secs: float) -> None:
        self.drop()
        self.result(help_pages.wait_for_password(secs, self.what == "code"))

    def password_page(self, busy: bool = False) -> dict[str, Any]:
        text = self.plain()
        if self.what == "code":
            return help_pages.code(text, self.wrong, busy)
        shown = text if self.shown and not busy else ""
        does = {"network": "Put it back", "version": "Go back", "let_in": "Let it in", "close": "Close it again"}
        does["room"] = "Make room"
        button, by = does.get(self.what, "Go on"), "" if self.what in does else help_pages.ANOTHERS
        return help_pages.password(
            button, len(text), self.keyboard, shown, self.wrong, busy, by, self.what == "version"
        )

    def plain(self) -> str:
        try:
            return self.secret.decode()
        except UnicodeDecodeError:  # a console that does not send UTF-8
            return self.secret.decode("latin-1")

    def forget(self) -> None:
        """What was typed goes: with Esc, after a minute, when somebody goes to another console."""
        self.secret[:] = bytes(len(self.secret))
        self.secret.clear()
        self.shown = False

    def away(self) -> None:
        """Somebody went to another console: no password stays, neither typed nor made, and nobody's name."""
        self.forget()
        if self.where == "made":
            self.not_made("away")
        elif self.until:
            self.menu()
        elif self.where == "password":
            self.st = self.password_page()

    def letters(self, raw: bytes) -> None:
        """What was typed into the field. Nothing is thrown away while a page is drawn: people type fast."""
        self.key_at, self.idle = self.clock(), FIELD_SECS
        for key in _KEY.findall(raw):
            if key == ESC:
                self.forget()
                self.menu()
                return
            if key in ENTER:
                if self.seen([key])[0] or not self.secret:
                    continue
                self.with_password()
                return
            if key == TAB:
                self.shown = not self.shown
            elif key in RUBOUT:
                text = self.plain()[:-1].encode()
                self.secret[:] = text
            elif key == WIPE:
                self.forget()
            elif key[:1] >= b" " and len(self.secret) + len(key) <= help_guard.LONGEST:
                self.secret += key
        self.st = self.password_page()
        self.show()

    def with_password(self) -> None:
        """Hands it over, with what it is for; whether it was right and what came of it comes back together."""
        self.st = self.password_page(busy=True)
        self.show()
        text = self.plain()
        self.forget()
        if self.what == "version":
            said = self.guard("version", help_guard.REVERT_SECS + 40, text, shown=self.facts.before)
        elif self.what == "let_in":
            said = self.guard("let_in", 90, text, network=self.facts.network)
        else:
            said = self.guard(self.what, 90, text)
        if not isinstance(said, dict):
            self.no_answer(begun=True)
        elif "wait" in said:
            self.wait_for_it(said["wait"])
        elif "left" in said:
            self.ask_password(said["left"])
        elif self.what == "network":
            self.network_begun(str(said.get("why")))
        elif self.what == "version":
            self.version_begun(str(said.get("why")))
        elif self.what in WALL:
            self.wall_done()
        elif self.what == "room":
            self.room_begun(str(said.get("why")))
        else:
            self.may_go_on(said)

    # --- keys
    def typed(self, raw: bytes) -> None:
        """What was read at once: once a key has changed the page, the rest was not meant for the new one."""
        if self.late() or (self.st.get("enter") == "again" and self.clock() - self.page_at < AGAIN_SECS):
            return
        if self.where == "password":
            self.letters(raw)
            return
        for key in keys(raw):
            pages = self.pages
            self.key(key)
            if self.pages != pages:
                return

    def seen(self, typed: list[bytes]) -> list[bool]:
        """For each key whether it is held down: Enter and R begin something only when pressed anew."""
        out = []
        for key in typed:
            key = b"\r" if key in ENTER else key
            now, before = self.clock(), self.last.get(key, float("-inf"))
            self.last[key] = now
            out.append(key in (b"\r", b"r") and now - before < HELD_SECS)
        return out

    def key(self, key: bytes) -> None:
        self.key_at = self.clock()
        if self.seen([key])[0] or self.where in ("waiting", "going", "network", "making", "room"):
            return
        foot = self.st["foot"]
        if key == b"t":
            self.go(LOGIN)
        elif key == ESC:
            self.leave() if self.where in ("menu", "there", "going_back") else self.menu()
        elif self.where == "menu":
            self.menu_key(key)
        elif key == b"r" and any("R" in k for k in (foot.get("button", []), *foot.get("left", []))):
            self.restart_machine() if self.where == "ask" else self.ask_machine()
        elif key in ENTER and self.st.get("enter") == "look":
            self.find()
        elif key in ENTER and self.st.get("enter") == "restart":
            self.restart_kiboto()
        elif key in ENTER and self.st.get("enter") == "network":
            self.ask_network()
        elif key in ENTER and self.st.get("enter") in (*WALL, "room"):
            self.ask_for(self.st["enter"])
        elif key in ENTER and self.st.get("enter") == "forgot":
            self.ask_forgot()
        elif key in ENTER and self.st.get("enter") == "version":
            self.ask_version()
        elif key in ENTER and (self.where in ASKED or self.st.get("enter") == "again"):
            self.what = ASKED.get(self.where, "forgot")
            self.ask_password()
        elif self.where in ("who", "sure", "lost"):
            self.step_key(key)

    def menu_key(self, key: bytes) -> None:
        does = [self.find, self.ask_forgot, self.ask_network, self.ask_machine]
        does += [self.ask_version] if self.facts.back else []
        if key in (UP, DOWN):
            self.chosen = (self.chosen + (1 if key == DOWN else -1)) % len(does)
            self.menu()
        elif key in ENTER or DIGITS.get(key, len(does)) < len(does):
            self.chosen = DIGITS.get(key, self.chosen)
            does[self.chosen]()

    def tick(self) -> None:
        """Does what is due, also while a key is held down."""
        if self.late() or self.wait() > 0:
            return
        if self.where == "waiting":
            self.step()
        elif self.where == "going":
            self.result(help_pages.going(False, late=True))
        elif self.where == "network":
            self.network_step()
        elif self.where == "going_back":
            self.version_step()
        elif self.where == "room":
            self.room_step()
        elif self.where == "password" and self.idle == FIELD_SECS:
            self.forget()  # the page itself stays as long as any other
            self.idle, self.st = IDLE_SECS, self.password_page()
            self.show()
        else:
            self.ended = True

    def wait(self) -> float:
        """The seconds until something is due."""
        due = {"waiting": self.page_at + STEP_SECS, "going": self.since + GOING_SECS}
        due["network"], due["going_back"] = self.page_at + LEASE_STEP_SECS, self.page_at + STEP_SECS
        due["room"] = self.page_at + STEP_SECS
        due["made"] = self.page_at + RESULT_SECS  # whatever is pressed meanwhile
        at = due.get(self.where, self.key_at + self.idle)
        return max(0.0, (min(at, self.until) if self.until else at) - self.clock())


def keys(typed: bytes) -> list[bytes]:
    """The keys in what was read at once: an arrow or a function key arrives as one group."""
    return [k if len(k) > 1 else k.lower() for k in _KEY.findall(typed)]


def painted(st: dict[str, Any], console: str) -> bool:
    """Draws the page aside, with a limit. Why it was not drawn stands in the unit's log."""

    def say(why: str) -> None:
        print(f"the picture was not drawn: {why}", file=sys.stderr, flush=True)

    def work() -> bool:
        try:
            screen_program.picture(st, console)
            return True
        finally:
            e = sys.exc_info()[1]
            if e is not None:
                say(type(e).__name__ if st.get("secret") else f"{type(e).__name__}: {e}")  # not what stood on it

    begun = time.monotonic()
    drawn = checks.within(DRAW_SECS, work, False)
    if not drawn and time.monotonic() - begun >= DRAW_SECS:
        say("no answer in time")
    return drawn


def ready_pictures() -> None:
    """Reads what the pages are drawn with once, while the disk answers: the kernel then has it in memory."""
    for folder in ("screen", "fonts"):
        for name in os.listdir(f"{draw.BRAND}/{folder}"):
            with open(f"{draw.BRAND}/{folder}/{name}", "rb") as f:
                f.read()


class Paper:
    """The page on the console: a picture, or text where no picture can be drawn."""

    def __init__(self, bays: list[list[str]], paint: Callable[..., bool] | None = None) -> None:
        self.bays, self.paint = bays, paint or painted
        self.picture = os.path.exists(here.FB) and here.screen_there()

    def show(self, st: dict[str, Any]) -> None:
        if self.picture and screen_program.in_front() != CONSOLE:
            return  # as text, a page is there also when nobody looks: the new one has to take its place
        if self.picture and self.paint({**st, "bays": self.bays}, CONSOLE):
            return
        self.picture = False
        text = help_pages.as_text(st, time.time())
        os.write(1, b"\033[2J\033[H" + text.encode("utf-8", "replace").replace(b"\n", b"\r\n"))


def waiting_key() -> bytes:
    """What was pressed while the checks ran or a page was drawn."""
    typed = b""
    while len(typed) < 4096 and select.select([0], [], [], 0)[0]:
        part = os.read(0, 64)
        if not part:
            break  # the console was taken away
        typed += part
    return typed


def main() -> int:
    line = help_guard.Line()  # first of all: from here on this process cannot change the network
    screen_program.keyboard()
    os.write(1, b"\033[?25l\033[2J\033[H")
    time.sleep(0.2)  # the kernel draws its text first
    checks.within(DRAW_SECS, ready_pictures)
    paper = Paper(here.drives())

    def go(console: int) -> None:
        fcntl.ioctl(0, screen_program.VT_ACTIVATE, console)

    menu = Help(  # none of its questions may hold the page up
        look=lambda f, step: look(f, line, step),
        show=paper.show,
        go=go,
        pressed=waiting_key,
        busy=lambda: checks.within(2 * checks.ASK_SECS, checks.busy),
        opens=lambda port: checks.within(checks.PAGE_SECS + 1, lambda: checks.page_opens(port), False),
        start=start_aside,
        reboot=reboot_aside,
        first_screen=lambda: checks.within(checks.ASK_SECS, first_screen_there, False),
        guard=line.ask,
        switch=lambda: checks.within(checks.ASK_SECS, checks.switch),
        keyboard=checks.within(checks.ASK_SECS, layout, ""),
    )
    with open(screen_program.IN_FRONT, "rb", buffering=0) as active:
        active.read()
        ready = select.poll()
        ready.register(0, select.POLLIN)
        ready.register(active, select.POLLPRI | select.POLLERR)
        while not menu.ended:
            events = ready.poll(menu.wait() * 1000 + 1)
            for fd, event in events:
                if fd == active.fileno():
                    active.seek(0)
                    active.read()
                    time.sleep(0.2)
                    if screen_program.in_front() != CONSOLE:
                        menu.away()
                    menu.show()
                elif event & select.POLLIN:
                    menu.typed(os.read(0, 64))
                else:
                    return 0  # the console was taken away
            if not menu.ended:
                menu.tick()
    if screen_program.in_front() == CONSOLE:
        go(FIRST)
    termios.tcflush(0, termios.TCIFLUSH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
