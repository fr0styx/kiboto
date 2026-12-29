"""Help and repair, "I forgot the password": what the accounts say, asked for by its checking half (help_guard.py).

The menu's unit sees neither the accounts database nor root's copy of the second sign-in steps, and it stays so: each
question is one short run of this module as root, started through systemd, with the question on its input. It answers
two: which administrators are turned on and what second step they have, and whether a code is right for the one who
typed the password. The web process can write the accounts, so what they say only ever takes away: nobody is offered
who is not in root's own copy, and a second step in root's copy counts whatever the accounts say. A recovery code
is used up, in root's copy and in Kiboto's accounts, as at a sign-in. The accounts database is only ever opened as its
owner (as_data_owner.py). The reset itself is `kiboto reset-admin`, as somebody types it.

    python -m backend.services.help_reset        {"do": ...} on its input"""

from __future__ import annotations

import json
import sqlite3
import sys
from typing import Any

ME = "backend.services.help_reset"
CODE, KEY = "code", "key"  # an authenticator with its recovery codes; a passkey or security key


# --- as root -------------------------------------------------------------------------------------
def _ask_owner(request: dict[str, Any]) -> Any:
    from backend.services import as_data_owner

    code, out = as_data_owner.run(ME, request)
    if code != 0:
        raise RuntimeError(f"The accounts database could not be read (code {code}).")
    return json.loads(out)


def steps() -> dict[str, list[str]]:
    """The administrators who are turned on, by id, each with the second sign-in steps they have. An authenticator
    counts where either copy knows it."""
    from backend.services import admin_second_steps

    found = {str(k): {str(s) for s in v} for k, v in dict(_ask_owner({"do": "in_database"})).items()}
    for one in admin_second_steps.listed_here() & found.keys():
        found[one].add(CODE)
    return {k: sorted(v) for k, v in found.items()}


def code_right(who: str, code: str) -> bool:
    """Whether it is this administrator's, by root's own copy. False when that has none for them."""
    from backend.services import admin_second_steps as second

    if who not in second.listed_here():
        return False
    before = second.codes_left_here(who)
    if not second.check_here(who, code):
        return False
    if second.codes_left_here(who) != before:
        _ask_owner({"do": "used", "who": who, "code": code})
    return True


# --- as the owner of the accounts database -------------------------------------------------------
def _in_database() -> dict[str, list[str]]:
    from backend.reset_admin import ADMIN_ROLES
    from backend.users_db import users_db_session

    out: dict[str, list[str]] = {}
    with users_db_session(None, readonly=True) as conn:
        keys = {str(row[0]) for row in conn.execute("SELECT user_id FROM passkeys WHERE portal_only = 0").fetchall()}
        people = conn.execute("SELECT id, role_id, status, mfa_enabled FROM users").fetchall()
    for one, role, status, code in people:
        if role in ADMIN_ROLES and (status or "active") == "active":  # whom `kiboto reset-admin` takes
            out[str(one)] = [*([CODE] if code else []), *([KEY] if str(one) in keys else [])]
    return out


def _used(who: str, code: str) -> bool:
    from backend.users_db import consume_user_recovery_code

    return consume_user_recovery_code(who, code)


def answer(asked: dict[str, Any]) -> Any:
    who, code = str(asked.get("who") or ""), str(asked.get("code") or "")
    does = {
        "steps": steps,
        "code": lambda: code_right(who, code),
        "in_database": _in_database,
        "used": lambda: _used(who, code),
    }.get(str(asked.get("do")))
    if does is None:
        raise ValueError("not a question")
    return does()


def main() -> int:
    try:
        asked = json.loads(sys.stdin.read(4096))
        said = answer(asked if isinstance(asked, dict) else {})
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:  # its text may hold what was asked
        sys.stderr.write(f"help_reset: {type(e).__name__}\n")
        return 1
    print(json.dumps(said))
    return 0


if __name__ == "__main__":
    sys.exit(main())
