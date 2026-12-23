"""Editing together in Editor (later-editor): one room per open text file, its people and their edits.

A room holds the file's text as the server sees it, a revision number and the recent edits. Every
browser sends its edits against the revision it last saw; the room moves each edit past the edits
that came in meanwhile (operational transformation of plain-text operations), applies it and sends
it on to the others, so nobody's change is lost and every copy ends the same.

An operation is a list of steps over the text: a positive number keeps that many characters, a
negative number deletes that many, a string inserts itself. Positions and lengths count UTF-16 code
units, as the browser's strings do, so the room keeps its text as UTF-16-LE bytes.

Nothing here reads or writes files or speaks to sockets: backend/api/editor_live.py does that.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

MAX_ROOMS = 64
MAX_PEOPLE = 12
MAX_HISTORY = 500
MAX_UNITS = 2 * 1024 * 1024  # the Editor's 2 MB limit, in UTF-16 code units
MAX_STEPS = 20000
MAX_QUEUE = 400  # messages waiting for one slow browser before it is let go
COLOURS = 6

Op = list[int | str]


class OpError(ValueError):
    """An edit that does not fit the text it claims to change."""


def units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def to_bytes(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass")


def to_text(raw: bytes) -> str:
    return raw.decode("utf-16-le", "surrogatepass")


def _push(out: Op, step: int | str) -> None:
    """Adds a step, joining it with the last one of the same kind; an insert goes before a delete."""
    if step == 0 or step == "":
        return
    if not out:
        out.append(step)
        return
    last = out[-1]
    if isinstance(step, str):
        if isinstance(last, str):
            out[-1] = last + step
        elif last < 0:
            if len(out) >= 2 and isinstance(out[-2], str):
                out[-2] = out[-2] + step
            else:
                out.insert(len(out) - 1, step)
        else:
            out.append(step)
    elif isinstance(last, int) and (last > 0) == (step > 0):
        out[-1] = last + step
    else:
        out.append(step)


def parse(raw: Any) -> Op:
    """An operation from a browser, checked for its shape: a list of non-zero whole numbers and strings."""
    if not isinstance(raw, list) or len(raw) > MAX_STEPS:
        raise OpError("bad operation")
    out: Op = []
    for step in raw:
        if isinstance(step, bool) or not isinstance(step, (int, str)):
            raise OpError("bad step")
        if isinstance(step, int) and abs(step) > MAX_UNITS:
            raise OpError("step too long")
        _push(out, step)
    return out


def lengths(op: Op) -> tuple[int, int]:
    """(length the operation applies to, length it leaves)."""
    base = after = 0
    for step in op:
        if isinstance(step, str):
            after += units(step)
        elif step > 0:
            base += step
            after += step
        else:
            base -= step
    return base, after


def apply(doc: bytes, op: Op) -> bytes:
    parts: list[bytes] = []
    pos = 0
    for step in op:
        if isinstance(step, str):
            parts.append(to_bytes(step))
        elif step > 0:
            if (pos + step) * 2 > len(doc):
                raise OpError("keeps past the end")
            parts.append(doc[pos * 2 : (pos + step) * 2])
            pos += step
        else:
            pos -= step
    if pos * 2 != len(doc):
        raise OpError("does not cover the text")
    return b"".join(parts)


def transform(a: Op, b: Op) -> tuple[Op, Op]:
    """(a', b') for two operations on the same text: b' applies after a, a' after b, both reach one text.
    Where both insert at one place, a's text comes first."""
    a2: Op = []
    b2: Op = []
    ia, ib = iter(a), iter(b)
    x = next(ia, None)
    y = next(ib, None)
    while x is not None or y is not None:
        if isinstance(x, str):
            _push(a2, x)
            _push(b2, units(x))
            x = next(ia, None)
            continue
        if isinstance(y, str):
            _push(a2, units(y))
            _push(b2, y)
            y = next(ib, None)
            continue
        if x is None or y is None:
            raise OpError("operations of different lengths")
        n = min(abs(x), abs(y))
        if x > 0 and y > 0:
            _push(a2, n)
            _push(b2, n)
        elif x < 0 and y > 0:
            _push(a2, -n)
        elif x > 0 and y < 0:
            _push(b2, -n)
        # both delete the same text: neither keeps a step for it
        x = _rest(x, n, ia)
        y = _rest(y, n, ib)
    return a2, b2


def _rest(step: int, used: int, it: Any) -> int | str | None:
    left = abs(step) - used
    if left:
        return left if step > 0 else -left
    return next(it, None)


def move_index(op: Op, index: int) -> int:
    """Where a position in the text before op ends up after it (an insert at the position pushes it on)."""
    new = index
    for step in op:
        if isinstance(step, str):
            new += units(step)
        elif step > 0:
            index -= step
        else:
            new -= min(index, -step)
            index += step
        if index < 0:
            break
    return new


def clamp_sel(sel: Any, size: int) -> tuple[int, int]:
    if not isinstance(sel, (list, tuple)) or len(sel) != 2:
        return 0, 0
    a, h = sel
    if isinstance(a, bool) or isinstance(h, bool) or not isinstance(a, int) or not isinstance(h, int):
        return 0, 0
    return max(0, min(a, size)), max(0, min(h, size))


@dataclass
class Person:
    cid: str
    ck: str
    user_id: str
    name: str
    colour: int
    sel: tuple[int, int] = (0, 0)
    dropped: bool = False
    close_code: int = 4408
    close_reason: str = "Fell behind"
    out: asyncio.Queue[dict[str, Any] | None] = field(default_factory=lambda: asyncio.Queue(MAX_QUEUE))

    @property
    def client_key(self) -> tuple[str, str]:
        return (self.user_id, self.ck)

    def card(self) -> dict[str, Any]:
        return {"cid": self.cid, "name": self.name, "colour": self.colour, "sel": list(self.sel)}


@dataclass
class Room:
    path: str
    doc: bytes
    etag: str
    eol: str
    encoding: str
    sig: tuple[int, int]
    id: str = field(default_factory=lambda: secrets.token_urlsafe(9))
    rev: int = 0
    saved: bytes = b""
    saved_rev: int = 0
    history: list[tuple[Op, tuple[str, str], int]] = field(default_factory=list)
    people: dict[str, Person] = field(default_factory=dict)
    seqs: dict[tuple[str, str], int] = field(default_factory=dict)
    disk_changed: bool = False
    saving: bool = False
    watcher: asyncio.Task | None = None

    def __post_init__(self) -> None:
        self.saved = self.doc
        self.saved_rev = self.rev

    @property
    def size(self) -> int:
        return len(self.doc) // 2

    @property
    def first_rev(self) -> int:
        return self.rev - len(self.history)

    def text(self) -> str:
        return to_text(self.doc)

    def add(self, cid: str, ck: str, user_id: str, name: str) -> Person:
        if len(self.people) >= MAX_PEOPLE:
            raise OpError("room full")
        used = [0] * COLOURS
        for p in self.people.values():
            used[p.colour] += 1
        colour = used.index(min(used))  # the least used colour, so a seventh person shares one as late as can be
        person = Person(cid=cid, ck=ck, user_id=user_id, name=name, colour=colour)
        self.people[cid] = person
        return person

    def hello(self, person: Person) -> dict[str, Any]:
        return {
            "t": "hello",
            "room": self.id,
            "rev": self.rev,
            "doc": self.text(),
            "saved": None if self.saved == self.doc else to_text(self.saved),
            "saved_rev": self.saved_rev,
            "etag": self.etag,
            "eol": self.eol,
            "encoding": self.encoding,
            "me": person.cid,
            "people": self.cards(),
            "disk": self.disk_changed,
        }

    def cards(self) -> list[dict[str, Any]]:
        return [p.card() for p in self.people.values()]

    def replay(self, person: Person, since: int) -> list[dict[str, Any]] | None:
        """The edits a browser that saw revision `since` missed, its own as acknowledgements; None when
        they are no longer kept (it starts again from the room's text)."""
        if since < self.first_rev or since > self.rev:
            return None
        out: list[dict[str, Any]] = []
        for i, (op, ck, _seq) in enumerate(self.history[since - self.first_rev :]):
            rev = since + i + 1
            out.append({"t": "ack", "rev": rev} if ck == person.client_key else {"t": "op", "rev": rev, "op": op})
        return out

    def edit(self, person: Person, rev: Any, raw: Any, seq: Any, sel: Any) -> tuple[Op, int] | None:
        """Applies one browser's edit made at revision `rev`; (the edit as applied, new revision), or None
        when that edit (by its sequence number) was applied already."""
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < self.first_rev or rev > self.rev:
            raise OpError("unknown revision")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise OpError("bad sequence")
        if seq <= self.seqs.get(person.client_key, 0):
            return None
        op = parse(raw)
        base, _after = lengths(op)
        if base != self._size_at(rev):
            raise OpError("does not fit that revision")
        size_after = lengths(op)[1]
        a, h = clamp_sel(sel, size_after)
        for past, _ck, _s in self.history[rev - self.first_rev :]:
            op, past2 = transform(op, past)
            a, h = move_index(past2, a), move_index(past2, h)
        new_doc = apply(self.doc, op)
        if len(new_doc) // 2 > MAX_UNITS:
            raise OpError("too long")
        self.doc = new_doc
        self.rev += 1
        self.seqs[person.client_key] = seq
        self.history.append((op, person.client_key, seq))
        if len(self.history) > MAX_HISTORY:
            del self.history[: len(self.history) - MAX_HISTORY]
        for other in self.people.values():
            if other is not person:
                other.sel = (move_index(op, other.sel[0]), move_index(op, other.sel[1]))
        person.sel = clamp_sel([a, h], self.size)
        return op, self.rev

    def _size_at(self, rev: int) -> int:
        size = self.size
        for op, _ck, _s in reversed(self.history[rev - self.first_rev :]):
            base, after = lengths(op)
            size += base - after
        return size

    def select(self, person: Person, rev: Any, sel: Any) -> None:
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < self.first_rev or rev > self.rev:
            raise OpError("unknown revision")
        a, h = clamp_sel(sel, self._size_at(rev))
        for past, _ck, _s in self.history[rev - self.first_rev :]:
            a, h = move_index(past, a), move_index(past, h)
        person.sel = (a, h)

    def reset(self, doc: bytes, etag: str, eol: str, encoding: str, sig: tuple[int, int]) -> None:
        """The file as read from disk again: everyone starts over from it."""
        self.doc = self.saved = doc
        self.etag, self.eol, self.encoding, self.sig = etag, eol, encoding, sig
        self.rev += 1
        self.saved_rev = self.rev
        self.history.clear()
        self.disk_changed = False
        for p in self.people.values():
            p.sel = (0, 0)

    def mark_saved(self, doc: bytes, rev: int, etag: str, sig: tuple[int, int], eol: str, encoding: str) -> None:
        self.saved, self.saved_rev, self.etag, self.sig = doc, rev, etag, sig
        self.eol, self.encoding = eol, encoding
        self.disk_changed = False

    def send(self, msg: dict[str, Any], but: Person | None = None) -> list[Person]:
        """Queues a message for everyone (but one); returns who could not keep up."""
        return [p for p in self.people.values() if p is not but and not tell(p, msg)]


def tell(person: Person, msg: dict[str, Any]) -> bool:
    """Queues a message for one person; False when they have fallen too far behind."""
    try:
        person.out.put_nowait(msg)
    except asyncio.QueueFull:
        return False
    return True


ROOMS: dict[str, Room] = {}


def room_for(path: str) -> Room | None:
    return ROOMS.get(path)


def open_room(path: str, make: Callable[[], Room]) -> Room:
    room = ROOMS.get(path)
    if room is not None:
        return room
    if len(ROOMS) >= MAX_ROOMS:
        raise OpError("too many rooms")
    room = make()
    ROOMS[path] = room
    return room


def close_if_empty(room: Room) -> bool:
    """Removes an empty room from ROOMS and cancels its watcher if running."""
    if room.people:
        return False
    if ROOMS.get(room.path) is room:
        del ROOMS[room.path]
    if room.watcher is not None:
        room.watcher.cancel()
        room.watcher = None
    return True


def leave(room: Room, person: Person) -> bool:
    """Takes a person out (if still in); True when the room is now empty and gone."""
    room.people.pop(person.cid, None)
    return close_if_empty(room)


def reset_for_tests() -> None:
    for room in list(ROOMS.values()):
        if room.watcher is not None:
            room.watcher.cancel()
    ROOMS.clear()
