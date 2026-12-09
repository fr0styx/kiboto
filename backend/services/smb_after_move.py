"""The shared folders from other computers after settings came back from another install on Kiboto
OS: a restore from the copy on the pools (a whole-box restore on a fresh install) or a settings backup.

Samba's accounts do not come back with the settings. On Kiboto OS they live in root's own folder
(/var/lib/kiboto-samba/private, ADR 0006), and what that folder holds for each person, an NT hash,
opens the shares as well as the password itself. Carrying it in the copy would have the host door
hand those to the web process and take a list of accounts back from it at the restore, which is what
ADR 0006 moved them away from. So each person's shares open again with the password they sign in
with, at their first sign-in on the web after the restore (services/moved_in.smb_at_sign_in); a
person with two-step sign-in or a passkey makes a new shared folders password in My account (SEC-28).
Until then the restore's answer, that sign-in and the Shared folders page say so.

The record is moved_in's (`.smb-at-sign-in.json` in the data folder, {"done": [names]}), written
when the restored settings are put in place at the next start: here is who still waits.
"""

from __future__ import annotations

import os
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json

RECORD = ".smb-at-sign-in.json"  # who has had their share password set since the settings came back
SIGN_IN_SAID = "Sign in on the web once to use shared folders from other computers again."


def _path(data_dir: str = "") -> str:
    return os.path.join(data_dir or DATA_DIR, RECORD)


def pending(data_dir: str = "") -> bool:
    """Settings came back from another install on Kiboto OS: Samba's accounts are being filled again."""
    return os.path.isfile(_path(data_dir))


def _done(data_dir: str = "") -> set[str]:
    data = read_json(_path(data_dir), {})
    names = data.get("done") if isinstance(data, dict) else None
    return {str(n) for n in names} if isinstance(names, list) else set()


def note_done(username: str, data_dir: str = "") -> None:
    """Samba took this person's password (a sign-in, a new password, a shared folders password)."""
    path = _path(data_dir)
    if not os.path.isfile(path):
        return
    try:
        with locked_json(path):
            done = _done(data_dir)
            if username not in done:
                atomic_write_json(path, {"done": sorted({*done, username})})
    except OSError as e:
        logger.warning("[Samba] could not note that %s has their shares back: %s", username, e)


def waiting(data_dir: str = "", users: list[dict[str, Any]] | None = None) -> list[str] | None:
    """The people whose shares don't open from other computers yet since the settings came back
    (active accounts of this NAS, not directory ones); None when no settings came back."""
    if not pending(data_dir):
        return None
    if users is None:
        from backend.users_db import list_users

        users = list_users()
    done = _done(data_dir)
    return sorted(
        str(u["username"])
        for u in users
        if u.get("status") == "active" and u.get("idp_type") != "ldap" and u.get("username") not in done
    )


def note_for(user: dict[str, Any], data_dir: str = "") -> str:
    """What this person is told about their shares: "own_password" while one with two-step sign-in or
    a passkey has made no new shared folders password since the settings came back, "sign_in" while
    another has not signed in on the web since, "" otherwise."""
    if not pending(data_dir) or user.get("idp_type") == "ldap" or user.get("username") in _done(data_dir):
        return ""
    from backend.users_db import smb_has_own_password

    return "own_password" if smb_has_own_password(user) else "sign_in"
