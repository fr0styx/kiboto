"""Friends' boxes in the host's Headscale policy (ADR 0028 batch F3; ADR 0029 H7).

A friend's box on another network joins this box's Headscale as one tagged node, `tag:kb-fed-<8 hex>`
(fed_headscale). This module writes only what concerns those tags into the policy file and leaves
every other rule as it is:

- each friend's tag in `tagOwners` (no owner: only a key Kiboto makes on this machine can carry it),
  and this NAS's own tag (`tag:nas`, headscale_join) kept or added the same way;
- two grants per friend and nothing else: from its tag to this NAS on the federation port (and the
  ports later batches add), and from this NAS to its tag on the federation port. Never an ACL `*`.

It refuses a policy that would let a friend's node reach more than that: one that lets everything
through (no `grants` and no `acls` section: Headscale reads that as "allow all"), and any other rule
whose source is `*` or every tagged device (both would include the friends' nodes). Pure functions:
reading, checking and writing the text."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

TAG_PREFIX = "tag:kb-fed-"
HOST_TAG = "tag:nas"  # this NAS on its own server (headscale_join.TAG)
PORT = 8095  # the federation listener (peer_link.PORT)
_SHORT = re.compile(r"^[a-f0-9]{8}$")
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
HEAD = (
    "// Written by Kiboto. The tag:kb-fed-* lines are friends' boxes (Friends' Kiboto): Kiboto writes them\n"
    "// again each time a friend's box is invited, paired or unpaired.\n"
)
WIDE_SOURCES = ("*", "autogroup:tagged")


class PolicyRefused(ValueError):
    """The policy cannot take friends' boxes safely, in words the page shows."""


def tag(short: str) -> str:
    """The tag of one friend's box: tag:kb-fed- and 8 hex signs."""
    if not _SHORT.match(str(short or "")):
        raise ValueError("Not a friend's box tag.")
    return TAG_PREFIX + short


def short_of(name: str) -> str:
    """The 8 hex signs of a friend's tag ("" for any other tag)."""
    rest = str(name or "")[len(TAG_PREFIX) :] if str(name or "").startswith(TAG_PREFIX) else ""
    return rest if _SHORT.match(rest) else ""


def read(text: str) -> dict[str, Any]:
    """The policy's JSON: lines that are only a // comment are left out, and a comma before } or ] is
    forgiven (huJSON). PolicyRefused for anything else (a hand-written policy Kiboto cannot read)."""
    lines = [line for line in str(text or "").splitlines() if not line.lstrip().startswith("//")]
    body = "\n".join(lines)
    try:
        doc = json.loads(body)
    except ValueError:
        try:
            doc = json.loads(_TRAILING_COMMA.sub(r"\1", body))
        except ValueError:
            raise PolicyRefused(
                "The private network's rules were changed by hand and Kiboto cannot read them."
            ) from None
    if not isinstance(doc, dict):
        raise PolicyRefused("The private network's rules were changed by hand and Kiboto cannot read them.")
    return doc


def _names(rule: dict[str, Any], key: str) -> list[str]:
    found = rule.get(key)
    return [str(n) for n in found] if isinstance(found, list) else []


def ours(rule: Any) -> bool:
    """A rule Kiboto wrote for a friend's box (its tag is its source or destination)."""
    if not isinstance(rule, dict):
        return False
    return any(short_of(n) for n in _names(rule, "src") + _names(rule, "dst"))


def refused(doc: dict[str, Any]) -> str:
    """Why friends' boxes must not be added to this policy ("" when they may)."""
    grants, acls = doc.get("grants"), doc.get("acls")
    if not isinstance(grants, list) and not isinstance(acls, list):
        return "The private network's rules let every device reach every other: a friend's box would too."
    for rule in [*(grants if isinstance(grants, list) else []), *(acls if isinstance(acls, list) else [])]:
        if ours(rule):
            continue
        if not isinstance(rule, dict):
            return "The private network's rules have an entry Kiboto cannot read."
        wide = [n for n in _names(rule, "src") if n in WIDE_SOURCES]
        if wide:
            return f"A rule of the private network lets {wide[0]} reach devices: a friend's box would be in it too."
    return ""


def friends_in(doc: dict[str, Any]) -> set[str]:
    """The friends' boxes this policy holds (their 8 hex signs)."""
    owners = doc.get("tagOwners")
    tags = set(owners) if isinstance(owners, dict) else set()
    for rule in doc.get("grants") or []:
        if isinstance(rule, dict):
            tags |= set(_names(rule, "src") + _names(rule, "dst"))
    return {s for s in (short_of(t) for t in tags) if s}


def grants_for(short: str, ports: Iterable[int] = (PORT,)) -> list[dict[str, Any]]:
    """The two grants of one friend's box: to this NAS on its ports, and from this NAS on 8095."""
    allowed = sorted({int(p) for p in ports if 0 < int(p) < 65536})
    return [
        {"src": [tag(short)], "dst": [HOST_TAG], "ip": [f"tcp:{p}" for p in allowed]},
        {"src": [HOST_TAG], "dst": [tag(short)], "ip": [f"tcp:{PORT}"]},
    ]


def with_friends(
    doc: dict[str, Any], friends: dict[str, Iterable[int]] | Iterable[str], check: bool = True
) -> dict[str, Any]:
    """The policy with exactly these friends' boxes (their 8 hex signs, or each with its ports) and every
    other rule unchanged. PolicyRefused when it may not take them (refused); `check` False only takes
    friends away, which is always allowed."""
    why = refused(doc) if check else ""
    if why:
        raise PolicyRefused(why)
    ports = dict(friends) if isinstance(friends, dict) else {s: (PORT,) for s in friends}
    out = json.loads(json.dumps(doc))  # a copy
    owners = out.get("tagOwners") if isinstance(out.get("tagOwners"), dict) else {}
    owners = {k: v for k, v in owners.items() if not short_of(k)}
    if ports:
        owners.setdefault(HOST_TAG, [])
    owners.update({tag(s): [] for s in sorted(ports)})
    if owners:
        out["tagOwners"] = owners
    else:
        out.pop("tagOwners", None)
    kept = [r for r in out.get("grants") or [] if not ours(r)]
    added = [g for s in sorted(ports) for g in grants_for(s, ports[s] or (PORT,))]
    if kept or added or "grants" in out:
        out["grants"] = kept + added
    return out


def render(doc: dict[str, Any]) -> str:
    """The policy file's text."""
    return HEAD + json.dumps(doc, indent=2) + "\n"
