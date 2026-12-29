"""Which entries of the event log are about the same thing (notifui-1).

A processor that ran hot 42 times and an app that restarted four times are one thing to look at
each, not 46. Every entry the page gets carries a `group`: entries with the same one are the same
kind of event about the same subject (the app, drive, pool, job or camera), and the bell shows them
as one card with a count. The rule is here, once, so the bell, its number, the phone and whatever
else counts them agree; entries written before this carry it too, as it is worked out when an entry
is read and never stored.

Entries also carry what silencing one says and does (notifui-2, services/silences.py): `about`, the name
of the subject ("Jellyfin"); `exact` where only the very same words count as the same; `week` for the
alerts nobody may silence for longer than a week.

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
# Values that name a subject for a person, the best first. The others only tell two of them apart.
NAMES = ("name", "app", "dev", "pool", "folder", "repo", "disk", "camera", "ip", "user", "file", "slot")
# Values a kind carries that are not its subject: when a run failed is not what failed
NOT_SUBJECT = {"security_updates_failed": ("when",)}
RANKS = {"warning": 1, "warn": 1, "error": 2, "critical": 3, "alert": 3}
WEEK_KINDS = ("ups", "security", "signins")  # a power cut and a strange sign-in, however serious
WEEK_URGENT = ("smart", "storage")  # a failing drive and a pool that lost a copy, not a warning about them
# The alert kind of an entry that was written without one, by the start of its name
KIND_STARTS = (
    ("ups_", "ups"),
    ("guard_", "security"),
    ("malware_", "security"),
    ("ip_blocked", "security"),
    ("default_login", "security"),
    ("two_factor_off", "security"),
    ("lost_device", "security"),
    ("api_access_", "security"),
    ("drive_temp", "temp"),
    ("drive_", "smart"),
    ("smart_", "smart"),
    ("pool.", "storage"),
    ("pool_not_opened", "storage"),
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


def _subject(params: dict[str, Any], kind: str = "") -> dict[str, str]:
    aside = NOT_SUBJECT.get(kind, ())
    named = {
        str(k): _plain(v) for k, v in params.items() if k not in READINGS and k not in aside and v not in (None, "")
    }
    # "asked for refused actions 12 times": a number under `what` is a count
    named = {k: v for k, v in named.items() if not (k == "what" and isinstance(params[k], (int, float)))}
    return {k: v for k, v in named.items() if k not in TELLS} or named


def group_of(entry: dict[str, Any]) -> str:
    """The name of what this entry is about, the same for each report of it."""
    details = entry.get("details")
    kind = str(entry.get("kind") or kind_of(details))
    params = details.get("params") if isinstance(details, dict) else None
    if kind:
        subject: Any = _subject(params, kind) if isinstance(params, dict) else _plain(str(entry.get("message") or ""))
    else:  # written without a text key: the words are all there is
        subject = [_plain(str(entry.get("title") or "")), _plain(str(entry.get("message") or ""))]
    look = "error" if entry.get("level") in ("error", "critical") else ""
    raw = json.dumps([kind, look, subject], sort_keys=True, ensure_ascii=False)
    return hashlib.blake2s(raw.encode("utf-8", "replace"), digest_size=8).hexdigest()


def rank_of(level: Any) -> int:
    """How serious a level is: 0 for news, 1 a warning, 2 an error, 3 critical."""
    return RANKS.get(str(level or ""), 0)


def alert_kind(entry: dict[str, Any]) -> str:
    """The alert kind of an entry (notif_prefs.APPS): the one it was sent as, else by its name."""
    details = entry.get("details")
    sent_as = details.get("alert") if isinstance(details, dict) else ""
    if sent_as:
        return str(sent_as)
    kind = str(entry.get("kind") or kind_of(details))
    return next((alert for start, alert in KIND_STARTS if kind.startswith(start)), "")


def week_at_most(entry: dict[str, Any]) -> bool:
    """A failing drive, a pool that lost a copy, a strange sign-in and a power cut: nobody silences one
    for longer than a week."""
    alert = alert_kind(entry)
    return alert in WEEK_KINDS or (alert in WEEK_URGENT and rank_of(entry.get("level")) >= RANKS["error"])


def about(entry: dict[str, Any]) -> dict[str, Any]:
    """Whom a silence of this entry is about, in words: {"about": "Jellyfin"}; {"exact": True} where only
    the very same words are the same alert; {} for a kind with one subject (the processor)."""
    details = entry.get("details")
    kind = str(entry.get("kind") or kind_of(details))
    params = details.get("params") if isinstance(details, dict) else None
    if kind == "own":  # an alert of the household's own: its title is its name, and the drive or pool with it
        return {}
    if not kind or not isinstance(params, dict):
        return {} if kind and not entry.get("message") else {"exact": True}
    subject = _subject(params, kind)
    names = {k: str(params[k]) for k in subject if k not in TELLS and isinstance(params.get(k), (str, int))}
    best = next((names[k] for k in NAMES if k in names), "") or ", ".join(names.values())
    if best:
        return {"about": best if len(best) <= 60 else best[:59] + "…"}
    return {"exact": True} if subject else {}


def grouped(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry with its group and, for what can ask for attention, what silencing it covers."""
    out = {k: v for k, v in entry.items() if k not in ("about", "exact", "week")}
    out["group"] = group_of(entry)
    if rank_of(entry.get("level")):
        out.update(about(entry))
        if week_at_most(entry):
            out["week"] = True
    return out
