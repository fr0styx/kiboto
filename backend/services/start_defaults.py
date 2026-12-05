"""The household's default Start pins per role (Start menu, stage 6b).

An administrator may choose, for each role, which apps Start pins for the people of that role who
have not changed their own pins yet. A role without a choice here gets Kiboto's built-in pins (the
table in frontend/src/components/start/start-model.js). A person's own pins always win once they
change them: those are kept with their account (desktop_prefs: kiboto_start_pinned_v1), not here.

Pins are entry ids of the Start menu: one of Kiboto's own apps ("fm", "drive-health"), a household
app ("docker:<container name>") or a virtual machine ("vm:<id>"). The server does not know the
front end's list of apps, so an id is checked against a safe pattern only; an id the Start menu
does not know, or one the person may not open, is simply not shown (start-model.js pinsFor).
Hiding and pinning are presentation: every app and page checks the person's rights itself.

The choices live in start_defaults.json in Kiboto's data folder: {"roles": {role id: [ids]}}.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

import backend.config as config
from backend.fsutil import atomic_write_json, locked_json, read_json

MAX_PINS = 24  # three rows of Start's tiles; the first row is eight
ROLE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PIN = re.compile(
    r"^(?:[a-z][a-z0-9-]{0,39}|docker:[A-Za-z0-9][A-Za-z0-9_.-]{0,127}|vm:[A-Za-z0-9][A-Za-z0-9_.-]{0,127})$"
)


def _path() -> str:
    return os.path.join(config.DATA_DIR, "start_defaults.json")  # read at call time: tests point it elsewhere


def _read() -> dict[str, Any]:
    data = read_json(_path(), {})
    data = data if isinstance(data, dict) else {}
    roles = data.get("roles")
    return {**data, "roles": roles if isinstance(roles, dict) else {}}


def clean_pins(value: Any) -> list[str]:
    """The pins as they are kept: Start entry ids, each once, in the order given. Raises ValueError
    for anything that is not a list of entry ids, or for more than MAX_PINS."""
    if not isinstance(value, list):
        raise ValueError("Send the pins as a list of app ids.")
    out: list[str] = []
    for pin in value:
        if not isinstance(pin, str) or not _PIN.match(pin):
            raise ValueError("That is not an app of the Start menu.")
        if pin not in out:
            out.append(pin)
    if len(out) > MAX_PINS:
        raise ValueError(f"A role can have at most {MAX_PINS} pins.")
    return out


def _kept(raw: Any) -> list[str] | None:
    """A kept list as it reads back; a list spoiled by hand counts as no choice."""
    try:
        return clean_pins(raw)
    except ValueError:
        return None


def pins_for(role_id: str) -> list[str] | None:
    """The role's default pins, or None when the household kept Kiboto's."""
    return _kept(_read()["roles"].get(str(role_id or "")))


def all_pins() -> dict[str, list[str]]:
    """Every role with a choice of its own, by role id."""
    out: dict[str, list[str]] = {}
    for role, raw in _read()["roles"].items():
        pins = _kept(raw)
        if ROLE.match(str(role)) and pins is not None:
            out[str(role)] = pins
    return out


def set_pins(role_id: str, pins: Any, actor: str = "") -> list[str]:
    """Keeps the role's default pins (written whole, under the file's lock)."""
    if not ROLE.match(role_id or ""):
        raise ValueError("That is not a role.")
    clean = clean_pins(pins)
    with locked_json(_path()):
        data = _read()
        data["roles"] = {**data["roles"], role_id: clean}
        data["by"] = actor
        data["at"] = time.time()
        atomic_write_json(_path(), data)
    return clean


def reset(role_id: str, actor: str = "") -> None:
    """The role gets Kiboto's built-in pins again."""
    with locked_json(_path()):
        data = _read()
        if role_id not in data["roles"]:
            return
        data["roles"] = {k: v for k, v in data["roles"].items() if k != role_id}
        data["by"] = actor
        data["at"] = time.time()
        atomic_write_json(_path(), data)


def roles() -> list[dict[str, Any]]:
    """The household's roles for the editor: id, name and scopes (the page uses the scopes for its
    preview of what each role sees), Kiboto's own roles first."""
    import json

    from backend.users_db import users_db_session

    with users_db_session(readonly=True) as conn:
        rows = conn.execute("SELECT id, name, scopes_json FROM roles ORDER BY is_system DESC, name").fetchall()
    out = []
    for rid, name, scopes_json in rows:
        try:
            scopes = json.loads(scopes_json or "[]")
        except ValueError:
            scopes = []
        out.append(
            {
                "id": str(rid),
                "name": str(name or rid),
                "scopes": [s for s in scopes if isinstance(s, str)] if isinstance(scopes, list) else [],
            }
        )
    return out
