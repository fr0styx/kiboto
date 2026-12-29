"""Each person's own news in their bell (notifcv-d): "Sam shared “House projects” with you" and "Files
came in through your upload link", next to the household's entries.

notifications.tell_about_me writes one line here for the person it tells, when the kind is one of
Files' own (notif_prefs.SUBKINDS) or an invitation to an event (caldav4), and the person's In the
bell tick for it is on. Each person's lines
are theirs only: the API reads and marks the caller's own, never anyone else's. A line is kept 30
days, at most PER_PERSON per person, in notification_mine.json in the data folder (the system disk,
never a pool). A person's lines go when their account is deleted.

The English words are kept for the log, with the message keys the page translates them by
(notifications.alert_text), so each reader sees their own language.
"""

import os
import secrets
import time
from typing import Any

from backend import event_groups
from backend.config import DATA_DIR, logger
from backend.event_groups import group_of
from backend.fsutil import atomic_write_json, json_locked, read_json

FEED_FILE = os.path.join(DATA_DIR, "notification_mine.json")
KEEP_S = 30 * 86400
PER_PERSON = 100
LINKS = {"files_shared": "files", "files_upload": "files", "calendar_invite": "calendar"}
# besides Files' own kinds: an invitation to an event (calendar_invites.tell), by the Calendar row's tick
OTHER_KINDS = ("calendar_invite",)
# news that comes again about the same thing: a person can silence it (services/silences.py). A shared folder
# and an invitation come once
REPEATED = ("files_upload",)


def _key(username: str) -> str:
    return str(username or "").strip().lower()


def _fresh(items: Any, now: float) -> list[dict[str, Any]]:
    """The lines that are still kept: dicts no older than KEEP_S, the newest PER_PERSON."""
    kept = [i for i in items or [] if isinstance(i, dict) and now - float(i.get("ts") or 0) <= KEEP_S]
    return kept[-PER_PERSON:]


def wanted(username: str, kind: str) -> bool:
    """Whether a line of this kind goes into the person's bell: one of Files' own kinds, an active
    account that may be told of it (notif_prefs.may_get; a kid only of what is theirs), and their
    In the bell tick for it on (on unless they took it off)."""
    from backend.services import notif_prefs

    if kind not in (*notif_prefs.SUBKINDS, *OTHER_KINDS) or not _key(username):
        return False
    user = notif_prefs.user_of(username)
    if not notif_prefs.may_get(user, kind):
        return False
    prefs = notif_prefs.saved(user)
    return prefs is None or notif_prefs.channel_on(prefs, notif_prefs.app_of(kind), "bell", kind)


@json_locked(lambda *a, **k: FEED_FILE)
def add(
    username: str,
    kind: str,
    title: str,
    message: str,
    text: dict[str, Any] | None = None,
    now: float | None = None,
) -> str:
    """Writes one line into a person's bell; its id, or "" when it does not go there (wanted)."""
    if not wanted(username, kind):
        return ""
    from backend.services import silences

    now = time.time() if now is None else now
    data = read_json(FEED_FILE, {}) or {}
    people = data.setdefault("people", {})
    item = {
        "id": "me-" + secrets.token_hex(6),
        "ts": now,
        "kind": kind,
        "title": str(title)[:200],
        "message": str(message)[:500],
        "text": text or {},
        # what they silenced is no card and not counted: it goes where read news is
        "read": silences.quiet_for(username, mark_of(kind, title, message, text)),
    }
    people[_key(username)] = _fresh([*(people.get(_key(username)) or []), item], now)
    atomic_write_json(FEED_FILE, data)
    return str(item["id"])


def _group(kind: str, line_id: str, words: dict[str, str], text: dict[str, Any]) -> str:
    """What a line is about (event_groups): files that came into the same folder three times are one card.
    An invitation is answered by itself, so each is its own."""
    if kind == "calendar_invite":
        return line_id
    return group_of({**words, "kind": kind, "level": "info", "details": {"params": text.get("params")}})


def mark_of(kind: str, title: str, message: str, text: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a person's own news is about, for silences.py; None for news that comes only once."""
    if kind not in REPEATED:
        return None
    words = {"title": str(title)[:200], "message": str(message)[:500]}
    return {"group": _group(kind, "", words, text or {}), "rank": 0, "week": False}


def read_marks(username: str) -> dict[str, Any]:
    """What the person marked read in the bell, as their account keeps it: another device of theirs asks
    here once a minute and follows."""
    from backend.services import notif_prefs

    user = notif_prefs.user_of(username) or {}
    prefs = user.get("preferences") or {}
    marks = prefs.get("events_read")
    return {
        "events_seen": float(prefs.get("events_seen") or 0),
        "events_read": marks if isinstance(marks, dict) else {},
    }


def mine(username: str, now: float | None = None) -> list[dict[str, Any]]:
    """A person's own lines, newest first, as the bell draws an entry (its link, level and the
    message keys under details)."""
    from backend.services import notif_prefs

    now = time.time() if now is None else now
    items = _fresh(((read_json(FEED_FILE, {}) or {}).get("people") or {}).get(_key(username)), now)
    user = notif_prefs.user_of(username) if items else None
    out = []
    for i in reversed(items):
        kind = str(i.get("kind") or "")
        if not notif_prefs.may_get(user, kind):  # a role that changed since: not theirs to see now
            continue
        raw = i.get("text")
        text: dict[str, Any] = raw if isinstance(raw, dict) else {}
        words = {"title": str(i.get("title") or ""), "message": str(i.get("message") or "")}
        out.append(
            {
                "id": str(i.get("id") or ""),
                "ts": float(i.get("ts") or 0),
                "level": "info",
                "link": LINKS.get(kind, ""),
                **words,
                "read": bool(i.get("read")),
                "group": _group(kind, str(i.get("id") or ""), words, text),
                "about": event_groups.about({**words, "kind": kind, "details": {"params": text.get("params")}}).get(
                    "about", ""
                ),
                "details": {"alert": kind, **{k: text[k] for k in ("title_key", "msg_key", "params") if k in text}},
            }
        )
    return out


@json_locked(lambda *a, **k: FEED_FILE)
def mark_read(username: str, ids: list[str] | None = None, now: float | None = None) -> int:
    """Marks a person's own lines read: those named, or all of them when `ids` is None. How many
    changed (another person's ids change nothing)."""
    now = time.time() if now is None else now
    data = read_json(FEED_FILE, {}) or {}
    people = data.get("people") or {}
    items = _fresh(people.get(_key(username)), now)
    wanted_ids = None if ids is None else {str(x) for x in ids}
    changed = 0
    for i in items:
        if not i.get("read") and (wanted_ids is None or str(i.get("id")) in wanted_ids):
            i["read"] = True
            changed += 1
    if changed:
        people[_key(username)] = items
        atomic_write_json(FEED_FILE, data)
    return changed


@json_locked(lambda *a, **k: FEED_FILE)
def forget_person(username: str) -> bool:
    """A deleted account's lines go with it."""
    data = read_json(FEED_FILE, {}) or {}
    if (data.get("people") or {}).pop(_key(username), None) is None:
        return False
    atomic_write_json(FEED_FILE, data)
    logger.info("[Notify] the bell lines of a deleted account were removed")
    return True
