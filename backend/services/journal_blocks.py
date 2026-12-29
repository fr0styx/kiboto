"""Secrets that run over several entries of the system's log.

A message with line breaks is one entry, and its secrets are hidden in it as a whole
(logging_config.sanitize_string). What a program prints on its output is not: the journal keeps every
printed line as an entry of its own, so a private key is thirty entries, and none of them says that it
is a piece of one. `pieces` finds them in what journalctl printed, before anything is made of it.
"""

from __future__ import annotations

import bisect
import json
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
# '"password":' at a message's end, as journalctl writes it: its value is the next line
_OPEN_ENDS = tuple(f"{sign}{end}" for sign in ":=>" for end in ('","', '"}'))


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


class _Lines:
    """journalctl's lines, each read once: anybody may write a log full of beginnings and ends."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.known: dict[int, tuple[Any, str]] = {}

    def __getitem__(self, n: int) -> tuple[Any, str]:
        if n not in self.known:
            self.known[n] = _read(self.lines[n])
        return self.known[n]


def _read(line: str) -> tuple[Any, str]:
    """Which program printed it, and its message."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None, ""
    message = entry.get("MESSAGE")
    who = (entry.get("_SYSTEMD_UNIT"), entry.get("SYSLOG_IDENTIFIER"), entry.get("_PID"))
    return who, message if isinstance(message, str) else ""


def _lines_with(out: str, words: tuple[str, ...], starts: list[int]) -> list[int]:
    """The numbers of the lines that have one of the words. Over the whole text at once: it is 8 MB."""
    found = set()
    for word in words:
        at = out.find(word)
        while at >= 0:
            line = bisect.bisect_right(starts, at) - 1
            found.add(line)
            at = out.find(word, starts[line + 1]) if line + 1 < len(starts) else -1
    return sorted(found)


def pieces(out: str, lines: list[str]) -> set[int]:
    """The numbers of the lines to hide whole. `lines` are journalctl's, one JSON entry each, the newest first."""
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1
    hidden: set[int] = set()
    read = _Lines(lines)
    for i in _lines_with(out, (_BLOCK,), starts):
        who, message = read[i]
        begins, ends = ([m.start() for m in mark.finditer(message)] for mark in (_BEGIN, _END))
        # the key's lines after its beginning are newer, so they stand above it; those before its end below
        if begins and (not ends or ends[-1] < begins[-1]):
            _hide_block(read, i, -1, who, hidden)
        if ends and (not begins or ends[0] < begins[0]):
            _hide_block(read, i, 1, who, hidden)
    for i in _lines_with(out, _OPEN_ENDS, starts):
        who, message = read[i]
        if log_secrets.waits_for_value(message):
            newer = (n for n in range(i - 1, max(-1, i - 1 - NEAR), -1) if read[n][0] == who)
            hidden.update([n for n in [next(newer, None)] if n is not None])
    return hidden


def _hide_block(read: _Lines, i: int, step: int, who: Any, hidden: set[int]) -> None:
    if not _only_says_it(read[i][1]):
        hidden.add(i)
    for n in range(i + step, max(-1, i - NEAR) if step < 0 else min(len(read.lines), i + NEAR), step):
        other, message = read[n]
        if other != who:
            continue
        if not _IN_BLOCK.fullmatch(message):
            return
        hidden.add(n)
