"""Helper accounts (mkt-g): an administrator adds one under Settings › People, for 1 hour, 24 hours,
3 days or 7 days, and can give more time (at most 7 days from now) or end it at once.

What a helper may do is decided for every request by backend/helper_access.py; this module makes,
times and ends the accounts. A helper gets a sign-in name and a password Kiboto makes (shown once to
the administrator), no private folder, no network folder account (SMB, SFTP, WebDAV) and no
place in the family sign-in for other apps. Each sign-in sends the administrators one notice.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from typing import Any

from backend import helper_access, users_db
from backend.config import logger
from backend.errors import SaidError

NAME_MAX = 60
NOTE_MAX = 200
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def _password() -> str:
    """Five groups of five letters and digits: easy to read out or type once, hard to guess."""
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(5)) for _ in range(5))


def _free_username(name: str) -> str:
    """helper-<name in plain letters>, with a number after it when that is taken."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:16].strip("-") or "kiboto"
    stem = f"helper-{base}"
    for n in range(1, 100):
        candidate = stem if n == 1 else f"{stem}-{n}"
        if users_db.get_user_by_username(candidate) is None:
            return candidate
    return f"{stem}-{secrets.token_hex(3)}"


def _row(user: dict[str, Any], now: float) -> dict[str, Any]:
    ends = user.get("helper_ends")
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user.get("display_name") or user["username"],
        "ends_at": float(ends or 0),
        "ended": helper_access.time_over(ends, now),
        "note": str(user.get("helper_note") or ""),
        "signed_in": int(user.get("signed_in") or 0),
    }


def listed(now: float | None = None) -> list[dict[str, Any]]:
    """Every helper account, the ones still running first, then by end time."""
    at = time.time() if now is None else now
    rows = [_row(u, at) for u in users_db.list_users() if u.get("role_id") == helper_access.ROLE]
    return sorted(rows, key=lambda r: (r["ended"], r["ends_at"]))


def add(name: str, length: str, note: str = "", made_by: str = "") -> dict[str, Any]:
    """A new helper account: {"helper": its row, "password": the password, shown this once}."""
    display = " ".join(str(name or "").split())[:NAME_MAX]
    if not display:
        raise SaidError("Give the helper a name.", "helper_name_needed")
    secs = helper_access.length_secs(length)
    password = _password()
    user = users_db.create_user(
        username=_free_username(display),
        display_name=display,
        password=password,
        role_id=helper_access.ROLE,
    )
    kept = str(note or "").strip()[:NOTE_MAX]
    users_db.set_helper(user["id"], time.time() + secs, note=kept, made_by=made_by)
    row = _row({**user, **_ends_of(user["id"]), "helper_note": kept}, time.time())
    return {"helper": row, "password": password}


def _ends_of(user_id: str) -> dict[str, Any]:
    return {"helper_ends": users_db.helper_ends(user_id)}


def _helper(user_id: str) -> dict[str, Any]:
    user = users_db.get_user_by_id(user_id)
    if not user or user.get("role_id") != helper_access.ROLE:
        raise LookupError("There is no helper account with that id.")
    return user


def extend(user_id: str, length: str, now: float | None = None) -> dict[str, Any]:
    """More time: the new end is `length` from now, never more than a week from now. A helper whose
    time was over can sign in again."""
    user = _helper(user_id)
    at = time.time() if now is None else now
    ends = at + min(helper_access.length_secs(length), helper_access.LONGEST)
    users_db.set_helper(user_id, ends)
    return _row({**user, "helper_ends": ends}, at)


def end(user_id: str, now: float | None = None) -> dict[str, Any]:
    """Ends the account now: every session it has ends with it."""
    user = _helper(user_id)
    at = time.time() if now is None else now
    users_db.set_helper(user_id, at)
    users_db.revoke_all_sessions_for_user(user_id)
    return _row({**user, "helper_ends": at}, at)


def _in_background(work: Any) -> None:
    threading.Thread(target=work, name="HelperNotice", daemon=True).start()


RUN = _in_background  # tests run it at once (conftest)


def tell_admins_signed_in(user: dict[str, Any], ip: str) -> None:
    """One notice to the administrators that a helper signed in, on a thread of its own: never on
    the sign-in's way (the channels may be slow)."""
    name = str(user.get("display_name") or user.get("username") or "")
    where = ip or "?"

    def send() -> None:
        from backend.services.notifications import alert_text, send_notification

        try:
            send_notification(
                "A helper signed in",
                f"{name} signed in as a helper from {where}. You can end their access early in Settings › People.",
                level="warning",
                event_type="security",
                text=alert_text("helper_signin", name=name, ip=where),
            )
        except (OSError, RuntimeError, ValueError):
            logger.warning("[Helpers] the notice of %s's sign-in was not sent", name, exc_info=True)

    RUN(send)
