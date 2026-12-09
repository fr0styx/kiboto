"""A machine's name is what people read; its id (vm-xxxxxxxx) names its folder, unit and sockets.

Names may hold spaces ("Mum's Windows", "Home Assistant"). The id is made once from a random number
and never from the name, so a name is free text with a short rule: 2 to 64 characters, no control
characters and none of / \\ < > " ` (a name still lands in an export's file name, the start
command's -name and a few messages). Machines made before keep their id; nothing is renamed.
"""

from __future__ import annotations

import re

NAME_MIN = 2
NAME_MAX = 64
_BAD = re.compile(r'[\x00-\x1f\x7f/\\<>"`]')
RULE = 'A name has 2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.'
RULE_KEY = "srv.vmx_name_bad"


class NameRefused(ValueError):
    """A name that breaks the rule; str() is the rule in words, text_key its locale key."""

    text_key = RULE_KEY


def checked(name: object) -> str:
    """The name as stored: trimmed at both ends. NameRefused when it breaks the rule."""
    clean = str(name or "").strip()
    if not NAME_MIN <= len(clean) <= NAME_MAX or _BAD.search(clean):
        raise NameRefused(RULE)
    return clean


def file_stem(name: object, fallback: str = "machine") -> str:
    """A file name part from a machine's name: letters, digits, dots, - and _ only (spaces and the
    rest become one -), never empty, never a hidden file."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or "")).strip("-.")[:60]
    return stem or fallback


def qemu_name(name: object) -> str:
    """QEMU's -name value: guest=<name>, a comma doubled (QEMU's option list would split on it)."""
    return "guest=" + str(name or "").replace(",", ",,")
