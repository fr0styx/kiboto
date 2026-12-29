"""What each person silenced in their Notification Center (notifui-2): the ••• on a card, for an hour, a
day, a week or until they turn it back on.

One silence covers what one card is about (event_groups.group_of): the same kind of alert about the same
subject. "Jellyfin keeps restarting" silenced leaves the other apps' cards alone, and one drive is never
all drives. It holds only for the person who made it: such an alert is not a card in their bell and not
counted, and goes neither to their phones nor to their own ntfy topic or e-mail. Everybody else, the
household's shared channels and History get it as before. Nothing here is read by what protects the
machine (fans, switching off when too hot, the safe shutdown).

An alert that is more serious than what was silenced comes through (`rank`): what was silenced is the
card as it stood, so its newest report, not the worst there ever was. What had been reported by then went
with the card, however serious (`covers`; the page decides alike: dock/notifications.js, and
tests/silence_cases.json holds both to it). A failing drive, trouble
with a pool, a strange sign-in and a power cut are silent for WEEK at most (event_groups.week_at_most);
that is checked when a silence is made and again at every send. When a silence ends, what is still unread
is back in the bell as its one card.

The silences live with the account, in preferences["silenced"], next to the notification choices and not
inside them: a page that saves those choices whole never undoes a silence made on another device, and
silencing one alert does not turn a person who never chose anything into one with choices of their own.

A send says what it is about with a `mark` ({"group", "rank", "week"}, from mark_of), which travels with
a message that waits for the morning or for another try. Making, ending and listing silences is my_silences.py.
"""

import sqlite3
import time
from typing import Any

from backend import event_groups
from backend.config import logger

HOUR = 3600
DAY = 24 * HOUR
WEEK = 7 * DAY
# a person's own sign-ins that need a look: every new device, or every row of wrong passwords, of their account
NEW_DEVICE, WRONG_PASSWORDS = "signin.device", "signin.wrong"
SIGNINS = (NEW_DEVICE, WRONG_PASSWORDS)
# how far in the future a silence may have been made: clocks differ by moments. One made while the clock ran
# days ahead would last days too long, so it does not hold (dock/notifications.js has the same)
AHEAD = 5 * 60


def mark_of(entry: dict[str, Any]) -> dict[str, Any]:
    """What a message is about, as an entry of the event log has it (level, title, message, details)."""
    return {
        "group": event_groups.group_of(entry),
        "rank": event_groups.rank_of(entry.get("level")),
        "week": event_groups.week_at_most(entry),
    }


def signin_mark(which: str, username: str = "") -> dict[str, Any]:
    """A sign-in of a person's own. With `username` it is theirs alone: another person who hears of the
    same sign-in, an administrator, has not silenced it."""
    return {"group": which, "rank": 0, "week": True, **({"only": username.lower()} if username else {})}


def _saved(user: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    prefs = (user or {}).get("preferences")
    kept = prefs.get("silenced") if isinstance(prefs, dict) else None
    return {str(k): v for k, v in kept.items() if isinstance(v, dict)} if isinstance(kept, dict) else {}


def number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _runs(silence: dict[str, Any], now: float, week: bool = False) -> bool:
    """Whether a silence holds now; `week`: a week after it was made it does not, whatever it says. The
    longest time with an end is a week too, so an end further away than that is not one that was picked."""
    at, until = number(silence.get("at")), number(silence.get("until"))
    if at > now + AHEAD:
        return False
    if week or silence.get("week") or until:
        until = min(until or at + WEEK, at + WEEK)
    return not until or now < until


def covers(silence: dict[str, Any], rank: float, reported: float = 0) -> bool:
    """Whether what was silenced includes a report of this rank: it is no worse than the card was, or it
    had been reported (whole seconds, as the log has them) before the card was silenced."""
    return rank <= number(silence.get("rank")) or 0 < reported < int(number(silence.get("at")))


def of(user: dict[str, Any] | None, now: float | None = None) -> dict[str, dict[str, Any]]:
    """The silences of an account that hold now, by what they are about."""
    now = time.time() if now is None else now
    return {group: s for group, s in _saved(user).items() if _runs(s, now)}


def holds(user: dict[str, Any] | None, mark: dict[str, Any] | None, now: float | None = None) -> bool:
    """Whether this account silenced what a message is about. One that waited (for the morning, for another
    try) says in its mark when it was `reported`."""
    if not mark:
        return False
    silence = _saved(user).get(str(mark.get("group") or ""))
    if not silence or not covers(silence, number(mark.get("rank")), number(mark.get("reported"))):
        return False
    if mark.get("only") and mark["only"] != str((user or {}).get("username") or "").lower():
        return False
    return _runs(silence, time.time() if now is None else now, bool(mark.get("week")))


def quiet_for(username: str, mark: dict[str, Any] | None) -> bool:
    """holds() for a name. An account that cannot be read has silenced nothing."""
    if not mark:
        return False
    try:
        from backend.users_db import get_user_by_username

        return holds(get_user_by_username(username), mark)
    except (sqlite3.Error, OSError):
        logger.debug("silences: account %s could not be read", username, exc_info=True)
        return False
