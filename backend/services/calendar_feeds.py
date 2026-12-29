"""Calendar's subscribed links (iCal feeds): where a link is read from, reading it, and keeping
what was read (calfix-a).

A link is read when someone adds it, and again by the scheduler 6 hours after it was last tried,
never sooner: one link at a time, only links that are on. A link that cannot be read keeps the
events of its last good reading and says when that was (`last_synced`) and why not (`error`).
While the NAS has no way out (no default route), links on the internet wait for the next look;
the office suite's family calendar on this NAS (NFEAT-7) is read all the same.

Every reading goes through safe_fetch: the internet's rules for an outside address (no private,
loopback or link-local address, every redirect checked), at most 10 MB and 12 seconds.
Adheres to AGENTS.md §1.4 Cryptographic Security & SSRF Invariants.
"""

from __future__ import annotations

import http.client
import logging
import os
import time
from collections.abc import Callable
from typing import Any

from backend.logging_config import one_line
from backend.services import calendar_store, family_dav, ical_items
from backend.services.ssrf_guard import validate_public_url

logger = logging.getLogger(__name__)

EVERY_SECS = 6 * 3600  # a link is read again 6 hours after it was last tried, never sooner
MAX_BYTES = 10 * 1024 * 1024
# what one person's subscribed links may hold in the one calendar file (A11-REL-14): links, and the
# events read from all of them together; a link that brings more keeps the first that fit
MAX_FEEDS = 20
TOO_MANY_FEEDS = "At most 20 subscribed calendars each. Remove one you no longer use first."
MAX_PERSON_EVENTS = 20_000
TIMEOUT_S = 12

Fetch = Callable[[str, str], str]


def feed_target(url: str) -> tuple[str | None, str, str]:
    """Where a feed is read from and how: (address or None, safe_fetch context, why not).

    Feeds come from the internet, with one exception: the family calendar in the office suite
    on this NAS, which only its own subscription link reaches (NFEAT-7).
    """
    url = url.strip()
    family = family_dav.family_calendar_url(url)
    if family:
        return family, "lan", ""
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    is_safe, err_msg = validate_public_url(url)
    return (url if is_safe else None), "public", err_msg


def fetch_text(raw_url: str, where: str) -> str:
    """The calendar text at a feed's address (safe_fetch, at most 10 MB). Raises on an answer that
    is not 200."""
    from backend.services.safe_fetch import safe_fetch

    status, hdrs, body = safe_fetch(
        raw_url,
        context=where,
        headers={
            "User-Agent": "Kiboto-Calendar/1.0 (Home Cloud OS; +https://kiboto.local)",
            "Accept": "text/calendar, text/plain, */*",
        },
        timeout=TIMEOUT_S,
        max_bytes=MAX_BYTES,
        follow=where != "lan",  # the office suite on this NAS is read where it is, never sent on (A11-SEC-7)
    )
    if status != 200:
        raise ValueError(f"HTTP {status}")
    ctype = hdrs.get("content-type", "")
    charset = ctype.split("charset=", 1)[1].split(";")[0].strip() if "charset=" in ctype else "utf-8"
    return body.decode(charset or "utf-8", errors="replace")


def read(feed: dict[str, Any], now: float | None = None, fetch: Fetch | None = None) -> list[dict[str, Any]] | None:
    """Reads one feed: its events, or None when it could not be read. `feed` is changed in place:
    `last_tried` always; `last_synced`, `event_count` and no `error` after a good reading, else only
    `error` (the last good reading's time and count stay)."""
    now = time.time() if now is None else now
    feed["last_tried"] = now
    url = str(feed.get("url") or "").strip()
    if not url:
        feed["error"] = "Empty URL"
        return None
    raw_url, where, err_msg = feed_target(url)
    if not raw_url:
        feed["error"] = f"Security blocked: {err_msg}"
        return None
    try:
        text = (fetch or fetch_text)(raw_url, where)
        events = ical_items.feed_items(
            text, str(feed.get("id") or ""), feed.get("name", "Calendar"), feed.get("color", "#00f0ff")
        )
    except (OSError, ValueError, LookupError, TypeError, http.client.HTTPException) as exc:
        # no answer, a refused address, too big, not a calendar: the link says so, its last events stay
        logger.warning("[Calendar] Sync failed for feed %s: %s", one_line(feed.get("name")), one_line(exc))
        feed["error"] = f"Failed fetching calendar: {str(exc)[:120]}"
        return None
    feed["last_synced"] = now
    feed["event_count"] = len(events)
    feed["error"] = None
    return events


_STATE = ("last_tried", "last_synced", "event_count", "error")


def keep(store: dict[str, Any], feed: dict[str, Any], events: list[dict[str, Any]] | None) -> bool:
    """Puts one reading of `feed` into the store: the link's state, and its events when it was read
    (None: the events already there stay). A link removed or given another address while it was
    read is left as it is (False)."""
    live = next((f for f in store.get("feeds", []) if f.get("id") == feed.get("id")), None)
    if live is None or live.get("url") != feed.get("url"):
        return False
    for key in _STATE:
        if key in feed:
            live[key] = feed[key]
    if events is not None:
        others = [ev for ev in store.get("feed_events", []) if ev.get("feed_id") != live.get("id")]
        theirs = {str(f.get("id")) for f in store.get("feeds", []) if f.get("owner") == live.get("owner")}
        room = max(0, MAX_PERSON_EVENTS - sum(1 for ev in others if str(ev.get("feed_id")) in theirs))
        if len(events) > room:
            events = events[:room]
            live["event_count"] = len(events)
        store["feed_events"] = others + events
    return True


def owners_gone(feeds: list[dict[str, Any]]) -> set[str]:
    """The owners of these links whose accounts are gone (A11-REL-14): their links are no longer read.
    Nothing when the accounts can't be read, or none are listed (a list that can't be right)."""
    owners = {str(f.get("owner")) for f in feeds if f.get("owner")}
    if not owners:
        return set()
    import sqlite3

    try:
        from backend.users_db import list_users

        known = {str(u.get("id")) for u in list_users()}
    except (OSError, sqlite3.Error, ValueError):  # the accounts can't be read: every link is read as before
        logger.debug("[Calendar] The accounts could not be read for the subscribed links", exc_info=True)
        return set()
    return owners - known if known else set()


def drop_gone(store: dict[str, Any], gone: set[str], now: float) -> None:
    """The events read for links of accounts that are gone leave the file; the links stay, so an
    account put back gets them again at the next reading (marked tried, so not looked at again
    for EVERY_SECS)."""
    ids = set()
    for f in store.get("feeds", []):
        if str(f.get("owner") or "") in gone:
            ids.add(str(f.get("id")))
            f["last_tried"] = now
    if ids:
        store["feed_events"] = [ev for ev in store.get("feed_events", []) if str(ev.get("feed_id")) not in ids]


def _last(feed: dict[str, Any]) -> float:
    return max(float(feed.get("last_tried") or 0), float(feed.get("last_synced") or 0))


def _on(feed: dict[str, Any]) -> bool:
    return bool(feed.get("enabled", True)) and bool(str(feed.get("url") or "").strip())


def due(feed: dict[str, Any], now: float) -> bool:
    """Whether the scheduler reads this link now: it is on and was last tried 6 hours ago or more."""
    return _on(feed) and now - _last(feed) >= EVERY_SECS


def _route_table(name: str) -> str | None:
    """The host's route table (/proc/net/route or ipv6_route), the host's own before the container's."""
    from backend.config import HOST_PROC

    for path in (os.path.join(HOST_PROC, "1/net", name), os.path.join(HOST_PROC, "net", name), f"/proc/net/{name}"):
        if os.path.isfile(path):
            return path
    return None


def online() -> bool:
    """Whether the NAS has a way out: a default route for IPv4 or IPv6 in the route tables (no
    program run, nothing sent). Where the tables cannot be read (not Linux), it is taken as yes."""
    v4 = _route_table("route")
    if not v4:
        return True
    try:
        with open(v4, encoding="utf-8", errors="replace") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[1] == "00000000" and int(parts[3], 16) & 0x2:
                    return True
        v6 = _route_table("ipv6_route")
        if v6:
            with open(v6, encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 10 and parts[0] == "0" * 32 and parts[1] == "00" and parts[9] != "lo":
                        return True
    except (OSError, ValueError):
        return True  # a table that can't be read says nothing: the reading itself will tell
    return False


def refresh_due(now: float | None = None, fetch: Fetch | None = None, is_online: Callable[[], bool] = online) -> int:
    """The scheduler's look: reads each link that is due, one at a time, and keeps what it read.
    Returns how many links were read (well or not)."""
    now = time.time() if now is None else now
    feeds = [dict(f) for f in calendar_store.load().get("feeds", []) if isinstance(f, dict) and due(f, now)]
    if not feeds:
        return 0
    gone = owners_gone(feeds)
    if gone:
        calendar_store.transact(lambda store: drop_gone(store, gone, now))
        feeds = [f for f in feeds if str(f.get("owner") or "") not in gone]
    up = is_online()
    done = 0
    for feed in feeds:
        if not up and feed.get("provider") != "family":
            continue  # no way out: nothing is marked, the next look tries again
        events = read(feed, now, fetch)
        calendar_store.transact(lambda store, feed=feed, events=events: keep(store, feed, events))
        done += 1
    if done:
        logger.info("[Calendar] read %d subscribed link(s) again", done)
    return done


def next_refresh(now: float) -> tuple[int, float | None]:
    """For Jobs' Coming up: how many links are on, and when the next is read (now when one is due)."""
    feeds = [f for f in calendar_store.load().get("feeds", []) if isinstance(f, dict) and _on(f)]
    if not feeds:
        return 0, None
    return len(feeds), max(min(_last(f) + EVERY_SECS for f in feeds), now)


def update_meta(
    store: dict[str, Any],
    feed: dict[str, Any],
    *,
    name: str | None = None,
    color: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Updates a feed's display name, colour, or enabled flag in place and refreshes cached events."""
    feed_id = str(feed.get("id") or "")
    if name is not None:
        feed["name"] = name
        for ev in store.get("feed_events", []):
            if ev.get("feed_id") == feed_id:
                ev["feed_name"] = name
    if color is not None:
        feed["color"] = color
        for ev in store.get("feed_events", []):
            if ev.get("feed_id") == feed_id:
                ev["feed_color"] = color
    if enabled is not None:
        feed["enabled"] = bool(enabled)
    return feed
