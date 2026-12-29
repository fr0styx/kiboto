"""The way through the questions: what a key does, where it leads, and when an answer counts.

Nothing here touches a disk or a file. `press` changes the state and says what the program has to do, by a
word: look (read the disks again), erase (everything is answered), accept (go on with an install image
somebody built), off, restart, details, keyboard (another one was chosen), code (a new one for the phone),
mine (the machine took the questions back from a phone)."""

from __future__ import annotations

import time
from collections.abc import Callable

from backend.os_installer import pages, phone_side, words
from backend.os_installer.pages import ORDER, State

LONGEST = 128
SETTLE_SECS = 1.0  # a key meant for the page before does not count on one that leads to erasing
SECRETS = {
    "passphrase": ("a", "passphrase"),
    "passphrase2": ("again", "passphrase"),
    "password": ("a", "password"),
    "password2": ("again", "password"),
}


class Talk:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.s, self.clock = State(), clock
        self.shown = clock()
        self.after = ""  # the page that waits behind the question about an install image somebody built
        self.accepted = False
        self.picked = False  # a person chose the disk

    # --- where it stands
    def go(self, where: str) -> None:
        s = self.s
        if s.stick == "14" and not self.accepted and where not in ("own", "refused"):
            self.after, where = where, "own"
        s.where, self.shown = where, self.clock()
        s.reveal = False
        s.focus = self._first()

    def _first(self) -> str:
        s = self.s
        p = pages.page(s)
        there = pages.places(p)
        if s.where == "disk":
            if pages.chosen(s) and "next" in there:
                return "next"
            return next((x for x in there if x.startswith("disk:")), "back" if s.disks is None else "next")
        if s.where == "name":
            return "password" if s.a.name else "name"
        first = {"check": "back", "own": "off"}.get(s.where, "next")
        return first if first in there else there[0] if there else ""

    def disks(self, found: list[pages.Disk]) -> None:
        """What a look at the disks found. Only an SSD on which nothing was recognized is chosen ahead, and only
        when it is the only one. What a person chose stays, as long as the disk is exactly as it was shown."""
        s = self.s
        first, before = s.disks is None, s.a.shown
        if s.where not in ORDER and (s.where != "own" or self.after == "work"):
            s.disks = found if first else s.disks  # to be shown: the choice is made
            return
        s.disks = found
        one, best = pages.chosen(s), [d for d in found if d.best]
        if one is None or one.why or one.sum != s.a.shown or not self.picked:
            self.picked = False
            s.a.disk, s.a.shown = (best[0].id, best[0].sum) if len(best) == 1 else ("", "")
        if s.where in ("name", "check") and s.a.shown != before:
            self.go("disk")  # the disk of these answers changed or went
        elif s.where == "disk" and (first or s.focus not in pages.places(pages.page(s))):
            s.focus = self._first()

    def checked(self, how: str) -> None:
        """How the check of the install stick ended (installer.sh before): ok, or 11 to 14."""
        self.s.stick = how
        if how in ("11", "12", "13"):
            self.go("refused")
        elif how == "14" and not self.accepted and self.s.where in ("work", "check"):
            self.go(self.s.where)

    def stop(self, why: str) -> None:
        self.s.why = why
        self.go("stopped")

    def again(self) -> str:
        """Back to the disks, which are read afresh; nothing was erased."""
        s = self.s
        s.a.disk = s.a.shown = s.why = ""
        s.disks, self.picked = None, False
        self.go("disk")
        return "look"

    def back(self) -> None:
        s = self.s
        if s.where in ORDER and ORDER.index(s.where):
            self.go(ORDER[ORDER.index(s.where) - 1])

    def on(self) -> str:
        """The page's button on the right."""
        s = self.s
        if s.where in ("refused",):
            return "off"
        if s.where in ("stopped",) or (
            s.where == "disk" and s.disks is not None and not any(r["id"] for r in pages.rows(s))
        ):
            return self.again()
        if s.where == "done":
            return "restart"
        if s.where == "stuck":
            return "details"
        if s.where == "own":
            self.accepted = True
            self.go(self.after or "language")
            return "accept"
        if s.where == "check":
            self.go("work")
            return "erase"
        if s.where in ORDER:
            to = pages.PAGES[s.where](s)["next"]
            if to and to[1] != "no":
                self.go(ORDER[ORDER.index(s.where) + 1])
        return ""

    # --- the machine's keyboard
    def press(self, key: str) -> str:
        """key: a sign as typed, or tab, shift-tab, up, down, left, right, enter, esc, wipe (backspace), clear, f2, f3."""
        s = self.s
        if key == "f2" and s.where in ORDER:  # to the page with the code, the only place where it counts
            s.phone = False
            self.go("language")
            return "code"
        if s.phone and s.where in ORDER:
            s.phone = False
            self.go(s.where)
            return "mine"
        if s.where == "work":
            return "details" if key in ("d", "D") else ""
        there = pages.places(pages.page(s))
        if key == "f3":
            s.reveal = not s.reveal
        elif key == "esc":
            self.back()
        elif key in ("tab", "shift-tab"):
            self._step(there, 1 if key == "tab" else -1)
        elif (
            s.focus in ("name", "try", *SECRETS)
            and key in ("wipe", "clear")
            or len(key) == 1
            and s.focus in ("name", "try", *SECRETS)
        ):
            self._type(key)
        elif key in ("up", "down", "left", "right"):
            return self._arrow(key, there)
        elif key in ("enter", " "):
            return self._enter(there)
        return ""

    def _step(self, there: list[str], by: int) -> None:
        if there:
            at = there.index(self.s.focus) if self.s.focus in there else -1 if by > 0 else 0
            self.s.focus = there[(at + by) % len(there)]

    def _arrow(self, key: str, there: list[str]) -> str:
        s = self.s
        if s.focus == "keyboard" and key in ("left", "right"):
            names = list(words.KEYBOARDS)
            s.a.keyboard = names[(names.index(s.a.keyboard) + (1 if key == "right" else -1)) % len(names)]
            s.tried = ""
            return "keyboard"
        if s.focus.startswith("disk:"):  # through all of them, also those there is no room for
            all_of = [f"disk:{r['id']}" for r in pages.rows(s) if r["id"]]
            at = all_of.index(s.focus) + (1 if key in ("down", "right") else -1) if s.focus in all_of else 0
            if 0 <= at < len(all_of):
                s.focus = all_of[at]
                return ""
            there = [x for x in there if not x.startswith("disk:") or x == s.focus]
        self._step(there, 1 if key in ("down", "right") else -1)
        return ""

    def _enter(self, there: list[str]) -> str:
        s, on = self.s, self.s.focus
        if on not in there:
            return ""
        kind, _, which = on.partition(":")
        if kind == "lang":
            s.a.language = which
            before, s.a.keyboard = s.a.keyboard, words.KEYBOARD_OF[which]
            s.focus = "keyboard"
            return "keyboard" if s.a.keyboard != before else ""
        if kind == "disk":
            one = next(d for d in s.disks or [] if d.id == which)
            s.a.disk, s.a.shown, self.picked = one.id, one.sum, True
            s.focus = "next" if not s.a.encrypt else "encrypt"
        elif kind == "change":
            self.go(which)
        elif on == "encrypt":
            s.a.encrypt = not s.a.encrypt
            if s.a.encrypt:
                s.focus = "passphrase"
            else:
                s.a.passphrase, s.again["passphrase"] = "", ""
        elif on == "back":
            self.back()
        elif on == "off":
            return "off"
        elif on == "next":
            if s.where in ("check", "own") and self.clock() - self.shown < SETTLE_SECS:
                return ""
            return self.on()
        else:  # a field
            self._step(there, 1)
        return ""

    def _type(self, key: str) -> None:
        s = self.s

        def new(was: str) -> str:
            return was[:-1] if key == "wipe" else "" if key == "clear" else (was + key)[:LONGEST]

        if s.focus == "try":
            s.tried = new(s.tried)
        elif s.focus == "name":
            s.a.name = new(s.a.name).lower()
        else:
            of, what = SECRETS[s.focus]
            if of == "a":
                setattr(s.a, what, new(getattr(s.a, what)))
            else:
                s.again[what] = new(s.again.get(what, ""))

    # --- the phone
    def phone(self, form: object) -> tuple[str, bool]:
        """What a phone sent: (what the program has to do, whether something in it was wrong)."""
        s = self.s
        said = phone_side.clean(form)
        if said is None or not s.phone:
            return "", True
        before = s.a.keyboard
        how = phone_side.take(s, said)
        if how == "next" and said["do"] == "disk":
            self.picked = True
        if how == "back":
            self.back()
        elif how == "next":
            if s.where == "disk" and pages.chosen(s) is None:
                return "", True
            return self.on() or ("keyboard" if s.a.keyboard != before else ""), False
        return "", how == "wrong"

    def forget(self) -> None:
        """The installer has the passwords: here they go."""
        self.s.a.passphrase = self.s.a.password = ""
        self.s.again.clear()
