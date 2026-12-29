"""Secrets that run over several entries of the system's log.

A message with line breaks is one entry, and its secrets are hidden in it as a whole
(logging_config.sanitize_string). What a program prints on its output is not: the journal keeps every
printed line as an entry of its own, so a private key is thirty entries, and none of them says that it
is a piece of one. `pieces` finds them in what journalctl printed, before anything is made of it.
"""

from __future__ import annotations

import bisect
import json
import mmap
import re
from typing import Any

from backend import log_secrets

NEAR = 100  # a block's other lines are looked for so many entries around it (of other programs too)
_BLOCK = "PRIVATE KEY-----"
_BEGIN = re.compile(r"-----BEGIN[ A-Z0-9_-]{0,40}PRIVATE KEY-----")
_END = re.compile(r"-----END[ A-Z0-9_-]{0,40}PRIVATE KEY-----")
_KEY_ROW = re.compile(r"[A-Za-z0-9+/=]{20}")
_IN_BLOCK = re.compile(r"[A-Za-z0-9+/=_-]{1,200}|(?:Proc-Type|DEK-Info|Comment|Version): .{0,200}|")
# a line that is nothing but a key's letters: the middle of one, when neither end is in sight
_BARE = re.compile(r"(?![0-9a-f]+\Z)(?=[^0-9+/]*[0-9+/])(?=[^A-Z]*[A-Z])(?=[^a-z]*[a-z])[A-Za-z0-9+/]{20,}={0,2}")
# '"password": ' at a message's end, as journalctl writes it: its value is the next line
_OPEN_ENDS = tuple(f"{sign}{end}" for sign in (*":=> ", "\\t", "\\n") for end in ('","', '"}'))
# a message with a colour or another sign that can't be printed comes as a list of its bytes
_AS_BYTES = '"MESSAGE":['
_COLOURS = re.compile(
    r"\x1b(?:\[[0-?]{0,30}[ -/]{0,3}[@-~]|\][^\x07\x1b]{0,300}(?:\x07|\x1b\\)|[ -/]{1,3}[0-~])"
    r"|[\x00-\x08\x0b-\x1f\x7f]"
)


def _only_says_it(message: str) -> bool:
    """A sentence with a key's beginning or end in it, and nothing of a key: it stays. SSH writes down the name a
    stranger tries, and nobody shall make their own sign-in go from the log with such a name."""
    if any(message[m.end() :][:1].strip() for m in _BEGIN.finditer(message)):
        return False  # a key's letters follow at once
    if any(message[: m.start()][-1:].strip() for m in _END.finditer(message)):
        return False
    rest = _END.sub("", _BEGIN.sub("", message))
    return " " in rest.strip() and not _KEY_ROW.search(rest)


def bare(message: str) -> bool:
    """Whether a message alone looks like a line out of the middle of a key."""
    return len(message) >= 20 and " " not in message and _BARE.fullmatch(message) is not None


def text_of(raw: Any) -> str:
    """The text of an entry's message, without colours: one longer than 4 kB does not come at all."""
    if isinstance(raw, list):
        raw = bytes(b for b in raw if isinstance(b, int) and 0 <= b < 256).decode("utf-8", "replace")
    if not isinstance(raw, str):
        return ""
    return raw if raw.isprintable() else _COLOURS.sub("", raw)


class Printed:
    """What journalctl printed: one JSON entry a line, the newest first. The lines stay in the memory they were read
    into and are taken out one by one, and what `read` made of one is kept: anybody may write a log full of
    beginnings and ends."""

    def __init__(self, raw: bytes | mmap.mmap, size: int) -> None:
        self.raw, self.size = raw, size
        self.starts = [0] if size else []
        at = raw.find(b"\n", 0, size) + 1
        while 0 < at < size:
            self.starts.append(at)
            at = raw.find(b"\n", at, size) + 1
        self._known: dict[int, tuple[Any, str]] = {}

    def __len__(self) -> int:
        return len(self.starts)

    def __getitem__(self, n: int) -> str:
        end = self.starts[n + 1] if n + 1 < len(self.starts) else self.size
        return self.raw[self.starts[n] : end].decode("utf-8", "replace").rstrip("\n")

    def read(self, n: int) -> tuple[Any, str]:
        """Which program printed line `n`, and its message."""
        if n not in self._known:
            self._known[n] = _read(self[n])
        return self._known[n]

    def with_one_of(self, *words: str) -> list[int]:
        """The numbers of the lines that have one of the words. Over all of it at once: it is 8 MB."""
        found = set()
        for word in (w.encode() for w in words):
            at = self.raw.find(word, 0, self.size)
            while at >= 0:
                line = bisect.bisect_right(self.starts, at) - 1
                found.add(line)
                at = self.raw.find(word, self.starts[line + 1], self.size) if line + 1 < len(self) else -1
        return sorted(found)

    def close(self) -> None:
        """Gives the memory back at once: the root service runs for months."""
        self._known.clear()
        if isinstance(self.raw, mmap.mmap):
            self.raw.close()


def _read(line: str) -> tuple[Any, str]:
    """Which program printed it, and its message as a person sees it: without the blanks around it."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None, ""
    # not the unit: it is missing in some lines of a program that ends quickly
    who = (entry.get("SYSLOG_IDENTIFIER"), entry.get("_PID") or entry.get("_SYSTEMD_UNIT"))
    return who, text_of(entry.get("MESSAGE")).strip()


def pieces(printed: Printed) -> set[int]:
    """The numbers of the lines to hide whole."""
    hidden: set[int] = set()
    unread = printed.with_one_of(_AS_BYTES)  # what is in them shows only when they are read
    for i in sorted({*printed.with_one_of(_BLOCK), *(n for n in unread if _BLOCK in printed.read(n)[1])}):
        who, message = printed.read(i)
        begins, ends = ([m.start() for m in mark.finditer(message)] for mark in (_BEGIN, _END))
        # the key's lines after its beginning are newer, so they stand above it; those before its end below
        if begins and (not ends or ends[-1] < begins[-1]):
            _hide_block(printed, i, -1, who, hidden)
        if ends and (not begins or ends[0] < begins[0]):
            _hide_block(printed, i, 1, who, hidden)
    for i in sorted({*printed.with_one_of(*_OPEN_ENDS), *unread}):
        who, message = printed.read(i)
        if log_secrets.waits_for_value(message):
            newer = (n for n in range(i - 1, max(-1, i - 1 - NEAR), -1) if printed.read(n)[0] == who)
            hidden.update([n for n in [next(newer, None)] if n is not None])
    return hidden


def _hide_block(printed: Printed, i: int, step: int, who: Any, hidden: set[int]) -> None:
    if not _only_says_it(printed.read(i)[1]):
        hidden.add(i)
    for n in range(i + step, max(-1, i - NEAR) if step < 0 else min(len(printed), i + NEAR), step):
        other, message = printed.read(n)
        if other != who:
            continue
        if not _IN_BLOCK.fullmatch(message):
            return
        hidden.add(n)
