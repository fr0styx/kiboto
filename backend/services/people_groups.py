"""Groups of people (E6): "family", "kids", "office", given a level on a shared folder at once.

A group is a name and its members, kept in data/groups.json:
    {"groups": {"family": {"members": ["anna", "ben"]}}}
Share access gives a group a level on a share ("groups" beside "users" in share_access.json); a
person's own level there wins, else the highest level of their groups (share_access.share_level).
The lists Kiboto writes into smb.conf come from those levels, so a group reaches the network
shares too. Removing a group also takes it out of every share (share_access.remove_group).
This module imports neither share access nor the people database, so both can use it.
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import rights_watch

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_GROUPS = 64


def _file() -> str:
    return os.path.join(config.DATA_DIR, "groups.json")


def list_groups() -> dict[str, list[str]]:
    """{group: [members]}, sorted by name."""
    data = read_json(_file(), {}) or {}
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, dict):
        return {}
    out = {}
    for name, entry in sorted(groups.items()):
        members = entry.get("members") if isinstance(entry, dict) else None
        if NAME.match(str(name)) and isinstance(members, list):
            out[str(name)] = sorted({str(m).lower() for m in members if m})
    return out


def groups_of(username: str, groups: dict[str, list[str]] | None = None) -> list[str]:
    """The groups this person is in."""
    name = (username or "").lower()
    return [g for g, members in (list_groups() if groups is None else groups).items() if name in members]


@json_locked(lambda *a, **k: _file())
def save_group(name: str, members: list[str], known: set[str]) -> dict[str, list[str]]:
    """Makes or changes a group. Its name is small letters, digits, - and _; its members are people
    who have an account here ("known", the sign-in names)."""
    name = (name or "").strip().lower()
    if not NAME.match(name):
        raise ValueError("A group name is small letters, digits, - and _, up to 32, starting with a letter or digit.")
    groups = list_groups()
    if name not in groups and len(groups) >= MAX_GROUPS:
        raise ValueError(f"There can be up to {MAX_GROUPS} groups.")
    wanted = sorted({str(m).strip().lower() for m in members if str(m).strip()})
    # only someone added now must have an account; a member kept from before stays as is
    known = {str(k).lower() for k in known}
    unknown = [m for m in wanted if m not in known and m not in groups.get(name, [])]
    if unknown:
        raise ValueError(f"No such person: {', '.join(unknown)}.")
    groups[name] = wanted
    _write(groups)
    return groups


@json_locked(lambda *a, **k: _file())
def delete_group(name: str) -> bool:
    """Removes a group from the list (share_access.remove_group also takes it out of the shares)."""
    groups = list_groups()
    if name not in groups:
        return False
    groups.pop(name)
    _write(groups)
    return True


@json_locked(lambda *a, **k: _file())
def without_person(username: str) -> None:
    """A person who leaves leaves their groups too (called when an account is removed)."""
    name = (username or "").lower()
    groups = list_groups()
    if any(name in members for members in groups.values()):
        _write({g: [m for m in members if m != name] for g, members in groups.items()})


def _write(groups: dict[str, list[str]]) -> None:
    atomic_write_json(_file(), {"groups": {g: {"members": m} for g, m in groups.items()}})
    rights_watch.changed()  # a group's members are its shares' people (desktop sync follows, mkt-r)


def summary() -> list[dict[str, Any]]:
    return [{"name": g, "members": m} for g, m in list_groups().items()]
