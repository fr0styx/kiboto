"""How this program and Debian's installer talk: a few files in one folder in memory that only root can open.

The installer's steps (packaging/image/os-image/own.sh) wait for a file and go on only when it is whole. So a
program that ends early leaves them waiting: without the last page there is no file, and none is ever half
written (it is written under another name and then given its own).

    marks     from the steps: one line for each thing that happened
    answers   to the steps: everything they need, in lines; only after the last page
    ask       from the last step before Debian's partitioner writes: a number, and the disk it was given
    yes, no   to that step: the same number
    accept    to the check of the stick: go on with an install image somebody built
    end       to the last step: restart or off
    said      from the program to itself, when it has to be started again: what was chosen, without a password
    shut      the same: the disks it made read-only
    shut-later  the disks own.sh made read-only because they appeared after that"""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass, field

from backend.os_installer.answers import Answers
from backend.os_installer.disks import Disk

KEYS = ("language", "keyboard", "name", "disk", "serial", "encrypt", "root", "passphrase", "whole")


def hashed(password: str) -> str:
    """The password as the installed system keeps it (yescrypt, Debian's own choice), so that it goes no further."""
    lib = ctypes.CDLL("libcrypt.so.1")
    lib.crypt_gensalt.restype = lib.crypt.restype = ctypes.c_char_p
    lib.crypt_gensalt.argtypes = [ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_int]
    lib.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    salt = lib.crypt_gensalt(b"$y$", 0, None, 0)
    made = lib.crypt(password.encode(), salt) if salt else None
    text = made.decode() if made else ""
    if not text.startswith("$y$") or len(text) < 60:
        raise OSError("this system can't hash a password")
    return text


@dataclass
class Folder:
    path: str
    _read: int = 0  # how much of the marks was seen
    asked: str = ""
    _lines: list[str] = field(default_factory=list)

    def write(self, name: str, text: str) -> None:
        """All of it or nothing, and only for root."""
        new = os.path.join(self.path, f".{name}.new")
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        os.rename(new, os.path.join(self.path, name))

    def text(self, name: str) -> str:
        try:
            with open(os.path.join(self.path, name), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def answers(self, a: Answers, d: Disk, root: str) -> None:
        said = {"language": a.language, "keyboard": a.keyboard, "name": a.name, "disk": d.dev, "serial": d.serial,
                "encrypt": "yes" if a.encrypt else "no", "root": root, "passphrase": a.passphrase, "whole": "yes"}  # fmt: skip
        if any("\n" in v or "\r" in v or "\0" in v for v in said.values()):
            raise ValueError("an answer has more than one line")
        self.write("answers", "".join(f"{k} {said[k]}\n" for k in KEYS))

    def clear(self, name: str) -> None:
        if os.path.exists(os.path.join(self.path, name)):
            os.unlink(os.path.join(self.path, name))

    def marks(self) -> list[list[str]]:
        """What happened since the last look: whole lines only."""
        said = self.text("marks")
        new, self._read = said[self._read :], said.rfind("\n") + 1
        return [line.split(" ", 1) for line in new[: new.rfind("\n") + 1].splitlines() if line]

    def ask(self) -> tuple[str, str]:
        """The number of a question that has no answer yet, and the disk it is about with its serial number."""
        n, _, about = self.text("ask").strip().partition(" ")
        done = {self.asked, self.text("yes").strip(), self.text("no").strip()}
        return (n, about) if n.isdigit() and n not in done else ("", "")

    def answer(self, n: str, yes: bool) -> None:
        self.asked = n
        self.write("yes" if yes else "no", f"{n}\n")
