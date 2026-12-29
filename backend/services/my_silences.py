"""Making, ending and listing what a person silenced in their Notification Center (silences.py has what a
silence is, and who is told what)."""

import json
import sqlite3
import time
from typing import Any

from backend import event_groups, event_store
from backend.config import logger
from backend.services import my_news, notif_prefs, silences
from backend.state import events_snapshot
from backend.users_db import edit_user_preferences

SPANS: dict[str, int] = {"hour": silences.HOUR, "day": silences.DAY, "week": silences.WEEK, "ever": 0}
MOST = 60  # silences one person can have at a time
TEXT_MAX = 1000


class TooLong(ValueError):
    """This alert can be silenced for a week at most."""


class TooMany(ValueError):
    """The person has MOST silences already."""


def _of_the_household(user: dict[str, Any], group: str) -> list[dict[str, Any]]:
    if not notif_prefs.may_get(user, "general"):  # who may not see the household's alerts has none to silence
        return []
    return [e for e in events_snapshot() if e.get("group") == group]


def _of_their_own(user: dict[str, Any], group: str) -> list[dict[str, Any]]:
    return [
        i
        for i in my_news.mine(str(user.get("username") or ""))
        if i["group"] == group and i["details"]["alert"] in my_news.REPEATED
    ]


def _words(entry: dict[str, Any]) -> dict[str, Any]:
    """An alert's name for the list of what is silenced: its English, and the key other languages have."""
    details = entry.get("details")
    text = {k: details[k] for k in ("title_key", "params") if k in details} if isinstance(details, dict) else {}
    if len(json.dumps(text, default=str)) > TEXT_MAX:
        text = {}
    return {"title": str(entry.get("title") or "")[:200], "text": text}


def _when(entry: dict[str, Any]) -> float:
    return silences.number(entry.get("last_ts") or entry.get("ts"))


def _as_shown(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The report that speaks for the card: the newest of those the bell shows (what asks for a look, or a
    person's own news). How bad it was before is over: a drive that is "replace soon" again was
    silenced as that, and "replace now" is worse."""
    look = [e for e in entries if event_groups.rank_of(e.get("level"))]
    return max(look or entries, key=_when)


def _make(user: dict[str, Any], group: str, span: str, now: float) -> dict[str, Any]:
    if group in silences.SIGNINS:
        silence: dict[str, Any] = {"rank": 0, "week": True, "title": "", "text": {}}
    else:
        entries = _of_the_household(user, group) or _of_their_own(user, group)
        if not entries:
            raise LookupError(group)
        newest = _as_shown(entries)
        silence = {
            "rank": event_groups.rank_of(newest.get("level")),
            "week": any(event_groups.week_at_most(e) for e in entries),
            **_words(newest),
            **event_groups.about(newest),
            "kind": str(newest.get("kind") or ""),
            "last": [newest.get("id"), int(newest.get("count") or 1)],
        }
    if silence["week"] and span == "ever":
        raise TooLong(group)
    return {"at": now, "until": now + SPANS[span] if SPANS[span] else 0, **silence}


def silence(username: str, group: str, span: str, now: float | None = None) -> dict[str, dict[str, Any]]:
    """Silences what a card in this person's bell is about; all that holds for them now. LookupError when
    they have no such card, TooLong for a week-at-most alert "until I turn it back on"."""
    now = time.time() if now is None else now
    user = notif_prefs.user_of(username)
    if not user:
        raise LookupError(username)
    made = _make(user, group, span, now)
    return _change(user, now, lambda kept: kept.update({group: made}))


def tell_again(username: str, group: str, now: float | None = None) -> dict[str, dict[str, Any]]:
    """Ends a silence before its time."""
    user = notif_prefs.user_of(username)
    return _change(user, time.time() if now is None else now, lambda kept: kept.pop(group, None)) if user else {}


def _change(user: dict[str, Any], now: float, change: Any) -> dict[str, dict[str, Any]]:
    with edit_user_preferences(user["id"]) as prefs:
        if prefs is None:
            return {}
        kept = silences.of({"preferences": prefs}, now)  # what ended goes
        change(kept)
        if len(kept) > MOST:
            raise TooMany(str(MOST))
        prefs["silenced"] = kept
        return kept


def _since(user: dict[str, Any], group: str, silence: dict[str, Any]) -> int | None:
    """How often a silenced alert was reported since. None for a sign-in, which nobody counts."""
    if group in silences.SIGNINS:
        return None
    at = silences.number(silence.get("at"))
    if silence.get("kind") == "" and (own := _of_their_own(user, group)):
        return sum(1 for i in own if i["ts"] > at)
    entries = {e["id"]: e for e in event_store.reported_since(str(silence.get("kind") or ""), at) if "id" in e}
    entries.update({e["id"]: e for e in events_snapshot() if "id" in e and _when(e) >= int(at)})
    last = silence.get("last")
    before = {last[0]: last[1]} if isinstance(last, list) and len(last) == 2 else {}
    n = 0
    for e in entries.values():
        if e.get("group") != group:
            continue
        count = int(e.get("count") or 1)
        if e["id"] in before:
            n += max(0, count - int(before[e["id"]]))
        elif silences.number(e.get("ts")) >= int(at):
            n += count
    return n


def listed(username: str, now: float | None = None) -> list[dict[str, Any]]:
    """What a person silenced, the newest first, with how often each was reported since."""
    user = notif_prefs.user_of(username)
    if not user:
        return []
    out = []
    for group, s in silences.of(user, now).items():
        try:
            since = _since(user, group, s)
        except (sqlite3.Error, OSError, TypeError, ValueError):
            logger.debug("silences: the reports since could not be counted", exc_info=True)
            since = None
        out.append({**s, "group": group, "since": since})
    return sorted(out, key=lambda s: -silences.number(s.get("at")))
