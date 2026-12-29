"""What the person answered, checked, and how Debian's installer is told of it.

Passwords are here only until the installer has them. They are never printed: `repr` leaves them out."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.os_installer import words

NAME = re.compile(r"[a-z]([a-z0-9-]{0,30}[a-z0-9])?")
SIGNS = re.compile(r"[ -~]*")  # what every keyboard types at the start, before a language is known there
LEAST_PASSPHRASE = 8


@dataclass
class Answers:
    language: str = "en"
    keyboard: str = "us"
    disk: str = ""  # its serial number id (disks.Disk.id)
    shown: str = ""  # and the sum of what was shown about it
    encrypt: bool = False
    name: str = "kiboto"
    passphrase: str = field(default="", repr=False)
    password: str = field(default="", repr=False)


def name_problem(name: str) -> str:
    return "" if NAME.fullmatch(name) and name != "localhost" else "name_bad"


def password_problem(password: str) -> str:
    """The word for why it can't be used; "" when it can."""
    from backend import config
    from backend.password_policy import is_common

    if len(password) < config.MIN_PASSWORD_LENGTH:
        return "pw_short"
    if not SIGNS.fullmatch(password):
        return "pw_signs"
    return "pw_common" if is_common(password) else ""


def passphrase_problem(passphrase: str) -> str:
    if len(passphrase) < LEAST_PASSPHRASE:
        return "pw_short"
    # a space at an end is lost on the way through Debian's installer, and the disk would not open
    return "" if SIGNS.fullmatch(passphrase) and passphrase == passphrase.strip() else "pw_signs"


def problems(a: Answers) -> list[str]:
    """What is not answered, or not in a way that can be used."""
    out = []
    if a.language not in dict(words.LANGUAGES):
        out.append("language")
    if a.keyboard not in words.KEYBOARDS:
        out.append("keyboard")
    if not a.disk or not a.shown:
        out.append("disk")
    if a.encrypt and passphrase_problem(a.passphrase):
        out.append("passphrase")
    if name_problem(a.name):
        out.append("name")
    if password_problem(a.password):
        out.append("password")
    return out
