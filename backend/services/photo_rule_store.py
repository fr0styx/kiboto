"""Photo rules as they are kept: each person's own list in data/photo_rules.json
({username: [rule, ...]}). photo_rules.py runs them; photo_library reads only `hidden_ids` (the
photos a rule hid from the person's Library timeline), so this module imports neither of them.

A rule: {id, when, value, then, target, since, seen, done, matched, note, made}
- when: screenshot | folder (value: the folder) | phone (value: whose Phone uploads) | person
  (value: a person's id in People); then: album (target: a shared album's id) | favourite | hide.
- since: the newest photo in Kib's index when the rule was made: a rule acts on photos read after
  that only. seen: the newest photo looked at for every kind but person (whose faces are found later).
- done: the photos it acted on (once each); matched: how many. A hide rule's done photos are the
  ones the Library leaves out: deleting the rule shows them again. Nothing is ever deleted.
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

WHEN = ("screenshot", "folder", "phone", "person")
THEN = ("album", "favourite", "hide")
MAX_RULES = 20
MAX_DONE = 20000  # photos one rule remembers acting on (a hide rule: the photos it hides)
MAX_VALUE = 4096
NOTES = ("", "album_gone", "favourites_full")


def _file() -> str:
    return os.path.join(config.DATA_DIR, "photo_rules.json")


def _all() -> dict[str, Any]:
    data = read_json(_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _who(username: str) -> str:
    return str(username or "").lower()


def _clean(rule: Any) -> dict[str, Any] | None:
    """A kept rule with every value checked; None when it is not one."""
    if not isinstance(rule, dict) or rule.get("when") not in WHEN or rule.get("then") not in THEN:
        return None
    rid = str(rule.get("id") or "")
    if not rid.isalnum() or len(rid) > 32:
        return None
    done = [int(i) for i in rule.get("done") or [] if isinstance(i, int) and not isinstance(i, bool)][-MAX_DONE:]

    def number(key: str) -> int:
        v = rule.get(key)
        return int(v) if isinstance(v, int | float) and not isinstance(v, bool) and v >= 0 else 0

    return {
        "id": rid,
        "when": rule["when"],
        "value": str(rule.get("value") or "")[:MAX_VALUE],
        "then": rule["then"],
        "target": str(rule.get("target") or "")[:64],
        "since": number("since"),
        "seen": number("seen"),
        "done": done,
        "matched": max(number("matched"), len(done)),
        "note": rule.get("note") if rule.get("note") in NOTES else "",
        "made": float(rule.get("made") or 0) if isinstance(rule.get("made"), int | float) else 0.0,
    }


def rules(username: str) -> list[dict[str, Any]]:
    """The person's rules, oldest first."""
    kept = _all().get(_who(username))
    return [r for r in (_clean(x) for x in kept) if r] if isinstance(kept, list) else []


def people_with_rules() -> list[str]:
    """Who has at least one rule (the scheduler looks at nothing else)."""
    return sorted(k for k, v in _all().items() if isinstance(v, list) and v)


def hidden_ids(username: str) -> set[int]:
    """The photos (file ids) the person's hide rules took out of their Library."""
    return {i for r in rules(username) if r["then"] == "hide" for i in r["done"]}


class TooMany(ValueError):
    """The person has MAX_RULES rules already."""


def add(username: str, when: str, value: str, then: str, target: str, since: int) -> dict[str, Any]:
    """Keeps a new rule (checked by photo_rules.make first) and answers it."""
    who = _who(username)
    rule = _clean(
        {
            "id": secrets.token_hex(6),
            "when": when,
            "value": value,
            "then": then,
            "target": target,
            "since": since,
            "seen": since,
            "done": [],
            "matched": 0,
            "made": time.time(),
        }
    )
    if rule is None:
        raise ValueError("not a rule")
    with locked_json(_file()):
        data = _all()
        mine = [r for r in (_clean(x) for x in data.get(who) or []) if r] if isinstance(data.get(who), list) else []
        if len(mine) >= MAX_RULES:
            raise TooMany(f"at most {MAX_RULES} rules")
        data[who] = [*mine, rule]
        atomic_write_json(_file(), data)
    return rule


def delete(username: str, rule_id: str) -> bool:
    """Deletes one rule (photos it hid show in the Library again); whether it was there."""
    who = _who(username)
    with locked_json(_file()):
        data = _all()
        kept = data.get(who)
        mine: list[Any] = kept if isinstance(kept, list) else []
        left = [r for r in mine if not (isinstance(r, dict) and r.get("id") == rule_id)]
        if len(left) == len(mine):
            return False
        if left:
            data[who] = left
        else:
            data.pop(who, None)
        atomic_write_json(_file(), data)
    return True


def record(username: str, rule_id: str, done: list[int], seen: int | None = None, note: str = "") -> None:
    """What a run of a rule did: the photos it acted on now, the newest photo it looked at, and a
    note (an album gone, favourites full; "" clears it). A rule deleted meanwhile stays deleted."""
    who = _who(username)
    with locked_json(_file()):
        data = _all()
        kept = data.get(who)
        mine: list[Any] = kept if isinstance(kept, list) else []
        out = []
        for raw in mine:
            r = _clean(raw)
            if r is None:
                continue
            if r["id"] == rule_id:
                have = set(r["done"])
                fresh = [i for i in done if i not in have]
                r["done"] = (r["done"] + fresh)[-MAX_DONE:]
                r["matched"] += len(fresh)
                if seen is not None:
                    r["seen"] = max(r["seen"], int(seen))
                r["note"] = note if note in NOTES else ""
            out.append(r)
        data[who] = out
        atomic_write_json(_file(), data)


def forget_person(username: str) -> None:
    """A deleted person's rules go."""
    who = _who(username)
    with locked_json(_file()):
        data = _all()
        if data.pop(who, None) is not None:
            atomic_write_json(_file(), data)
