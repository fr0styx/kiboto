"""Kiboto's own music server, music-7: what each person's own players play now (Subsonic's getNowPlaying).

A player says what it plays with scrobble submission=false; a player that never says so is taken at its
word when it starts a stream (once a player has said it, its streams no longer count: players fetch the
next song early). Each entry is one phone password or music key of one person, kept for the song's length
plus GRACE_S, in memory only: never written to a file or a log, gone when the server is turned off or
Kiboto starts again.

Only the person themselves is ever told what their players play; nobody hears another person's
listening, administrators included (backend/api/subsonic.py answers from of(the asking person) only).
"""

from __future__ import annotations

import threading
import time
from typing import Any

GRACE_S = 120.0
LONGEST_S = 6 * 3600.0  # a song's length is taken as at most this, so a bad tag can't keep an entry for days
MAX_PLAYERS = 64  # entries kept per person (each person has at most 20 phone passwords and 20 music keys)
MAX_SAYING = 4096
_NOW: dict[str, dict[str, dict[str, Any]]] = {}  # person -> phone password or key (token id) -> entry
_SAYING: set[str] = set()  # the players (token ids) that say what they play themselves
_LOCK = threading.Lock()


def playing(user: str, player: str, song: str, length: float, said: bool = True, now: float | None = None) -> bool:
    """Notes that one of the person's players plays a song now. said: the player said so (scrobble
    submission=false), else it started a stream. Returns whether it was noted."""
    if not user or not player or not song:
        return False
    now = time.time() if now is None else now
    until = now + max(0.0, min(float(length or 0), LONGEST_S)) + GRACE_S
    with _LOCK:
        if said:
            if len(_SAYING) >= MAX_SAYING:
                _SAYING.clear()
            _SAYING.add(player)
        elif player in _SAYING:
            return False
        mine = _NOW.setdefault(user, {})
        mine[player] = {"song": song, "at": now, "until": until}
        for gone in [p for p, e in mine.items() if e["until"] <= now]:
            del mine[gone]
        while len(mine) > MAX_PLAYERS:
            del mine[min(mine, key=lambda p: mine[p]["at"])]
    return True


def of(user: str, now: float | None = None) -> list[dict[str, Any]]:
    """What the person's own players play now, newest first: [{player, song, at}]."""
    now = time.time() if now is None else now
    with _LOCK:
        mine = dict(_NOW.get(user) or {})
    out = [{"player": p, "song": e["song"], "at": e["at"]} for p, e in mine.items() if e["until"] > now]
    return sorted(out, key=lambda e: -e["at"])


def forget() -> None:
    """Everything goes (the server was turned off)."""
    with _LOCK:
        _NOW.clear()
        _SAYING.clear()
