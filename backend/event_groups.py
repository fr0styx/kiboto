"""Which entries of the event log are about the same thing (notifui-1).

A processor that ran hot 42 times and an app that restarted four times are one thing to look at
each, not 46. Every entry the page gets carries a `group`: entries with the same one are the same
kind of event about the same subject (the app, drive, pool, job or camera), and the bell shows them
as one card with a count. The rule is here, once, so the bell, its number, the phone and whatever
else counts them agree; entries written before this carry it too, as it is worked out when an entry
is read and never stored.

It fails towards more cards, never fewer: a value whose name is not known below counts as part of
the subject, so two alerts that might differ stay two. An error never shares a card with a milder
entry, which could hide it.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# What was measured or counted: it changes from one report to the next about the same thing.
READINGS = frozenset(
    [
        "all",
        "cap",
        "charge",
        "count",
        "days",
        "deferred",
        "errors",
        "failed",
        "fine",
        "free",
        "freed",
        "gb",
        "grew",
        "high",
        "hours",
        "indexed",
        "lba",
        "left",
        "level",
        "low",
        "many",
        "max",
        "mb",
        "min",
        "mins",
        "minutes",
        "moved",
        "n",
        "new_devices",
        "pct",
        "quota",
        "risk",
        "rows",
        "runtime",
        "score",
        "secs",
        "sectors",
        "size",
        "temp",
        "test",
        "unchanged",
        "used",
        "value",
        "warn",
        "wrong",
    ]
)
# What an entry says about its subject. It names the subject only where nothing else does
# ("The copy failed: <reason>" with no job named).
TELLS = frozenset(
    [
        "advice",
        "code",
        "commit",
        "detail",
        "error",
        "label",
        "list",
        "log",
        "message",
        "problem",
        "reason",
        "result",
        "status",
        "summary",
        "version",
        "why",
    ]
)
# of bounded length: a text of a hundred thousand digits is read once, not once from each of its digits
_DEGREES = re.compile(r"(?<!\d)\d{1,4}(?:[.,]\d{1,3})?\s?°\s?[CF]")


def kind_of(details: Any) -> str:
    """The name of an entry's text: "ups_power_back" for ev.ups_power_back.title, "pool.fixed" for
    alert.pool.fixed.title. "" for an entry written without a text key."""
    if not isinstance(details, dict):
        return ""
    if isinstance(details.get("kind"), str) and details["kind"]:
        return details["kind"]
    parts = str(details.get("title_key") or details.get("msg_key") or "").split(".")
    return ".".join(parts[1:-1]) if len(parts) >= 3 and parts[0] in ("ev", "alert") else ""


def _plain(value: Any) -> str:
    """A value as text, without the temperatures in it."""
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return _DEGREES.sub("°", text)


def _subject(params: dict[str, Any]) -> dict[str, str]:
    named = {str(k): _plain(v) for k, v in params.items() if k not in READINGS and v not in (None, "")}
    # "asked for refused actions 12 times": a number under `what` is a count
    named = {k: v for k, v in named.items() if not (k == "what" and isinstance(params[k], (int, float)))}
    return {k: v for k, v in named.items() if k not in TELLS} or named


def group_of(entry: dict[str, Any]) -> str:
    """The name of what this entry is about, the same for each report of it."""
    details = entry.get("details")
    kind = str(entry.get("kind") or kind_of(details))
    params = details.get("params") if isinstance(details, dict) else None
    if kind:
        subject: Any = _subject(params) if isinstance(params, dict) else _plain(str(entry.get("message") or ""))
    else:  # written without a text key: the words are all there is
        subject = [_plain(str(entry.get("title") or "")), _plain(str(entry.get("message") or ""))]
    look = "error" if entry.get("level") in ("error", "critical") else ""
    raw = json.dumps([kind, look, subject], sort_keys=True, ensure_ascii=False)
    return hashlib.blake2s(raw.encode("utf-8", "replace"), digest_size=8).hexdigest()


def grouped(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry with its group."""
    return {**entry, "group": group_of(entry)}
