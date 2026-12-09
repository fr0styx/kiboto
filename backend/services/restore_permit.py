"""Kiboto OS: the root service's copies of the administrators after a settings restore (ADR 0006).

The root service keeps its own copy of each administrator's password hash (admin_verifiers) and of
each person's second sign-in step (admin_second_steps), filled once from the accounts database at
its first start. A whole-box restore on a fresh install brings another accounts database back
after that first start: the copies kept naming the fresh install's administrator, and the restored
administrators' password and code were refused for root work.

The copies are filled again from the restored accounts database, with the first fill's own reading
and checks (read as the database's owner, active local administrators only, password hashes only),
replacing what they held: an administrator the restore took away is gone from them, and nobody who
is not an administrator is added. But only when an administrator the root service knows allowed
that restore with their own password, checked here against root's own copy (allow_here, or the
data key taken from a found settings copy, keys.adopt): the root service writes PATH (root's, 0600),
and it is used up when the copies are filled. The web process's word that a restore was applied
(restore.applied) is never enough: a web process that had been taken over could otherwise write an
accounts database of its own and have it trusted for root work. The door fills the copies when it
hears restore.applied, or at its next start when the restore was applied while it was not running.
A permit not used within LASTS goes; discarding a waiting restore takes it away too.

On the Companion (no root service, not Kiboto OS) nothing here applies."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from backend import door
from backend.config import logger

PATH = "/etc/kiboto/restore-permit.json"
LASTS = 7 * 86400  # an uploaded settings backup waits for a restart the household chooses


# --- the root service's side ---------------------------------------------------------------------
def grant_here(user_id: str) -> None:
    """Root: an administrator the root service checked (by its own copy) allowed a settings restore."""
    from backend.fsutil import atomic_write_json

    os.makedirs(os.path.dirname(PATH), mode=0o755, exist_ok=True)
    atomic_write_json(PATH, {"by": str(user_id)[:128], "at": int(time.time())})  # 0600, root's own
    os.chmod(PATH, 0o600)
    logger.warning("[Door] %s allowed a settings restore to replace the administrators", user_id)


def allow_here(user_id: str, password: str) -> dict[str, Any]:
    """Root (door operation restore.permit): `user_id` is an administrator in root's own copy and
    `password` is theirs (PermissionError otherwise, counted like any wrong password)."""
    from backend.services import admin_verifiers

    admin_verifiers.check_admin_here(user_id, password)
    grant_here(user_id)
    return {"allowed": True}


def pending_here() -> dict[str, Any] | None:
    """Root: the permit, when there is one younger than LASTS (never one dated ahead)."""
    try:
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    now = time.time()
    if not isinstance(doc, dict) or not isinstance(doc.get("at"), int) or not doc.get("by"):
        return None
    if not now - LASTS <= doc["at"] <= now + 300:
        return None
    return doc


def drop_here() -> dict[str, Any]:
    """Root (door operation restore.permit_drop): no permit any more. Anyone may take one away."""
    try:
        os.remove(PATH)
    except FileNotFoundError:
        return {"dropped": False}
    return {"dropped": True}


def use_here() -> dict[str, Any]:
    """Root, after a settings restore was applied: with a permit, the administrators' copies are
    filled again from the accounts database (each as at its first fill) and the permit is used up.
    Without one nothing changes. A database that can't be read, or names no administrator, keeps
    the copies and the permit (tried again at the door's next start)."""
    from backend.services import admin_second_steps, admin_verifiers

    permit = pending_here()
    if not permit or not admin_verifiers.applies():
        if os.path.exists(PATH) and not permit:
            drop_here()  # too old, or not in the right form
        return {"admins": 0}
    try:  # both read first: either copy is filled only when both could be
        admins = admin_verifiers.from_database_here()
        people = admin_second_steps.from_database_here()
        if not admins:
            raise ValueError("the restored accounts database names no administrator")
        admin_verifiers.refill_here(admins)
        admin_second_steps.refill_here(people)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Door] The administrators' copies were not filled from the restored accounts: %s", e)
        return {"admins": 0}
    drop_here()
    return {"admins": len(admins)}


def at_start_here(data_dir: str) -> dict[str, Any]:
    """Root, at the door's start: a permit left because the door was not running when the restore was
    applied (no restore waits any more, and the accounts database changed after the permit)."""
    from backend.services.backup_engine import STAGED_RESTORE_DIR

    permit = pending_here()
    if not permit or os.path.isdir(os.path.join(data_dir, STAGED_RESTORE_DIR)):
        return {"admins": 0}
    try:
        changed = os.stat(os.path.join(data_dir, "users.db")).st_mtime
    except OSError:
        return {"admins": 0}
    return use_here() if changed >= permit["at"] else {"admins": 0}


# --- the web process's side ----------------------------------------------------------------------
def applies() -> bool:
    from backend.services import admin_verifiers

    return admin_verifiers.applies()


def ask(user_id: str, password: str) -> bool:
    """Before a settings restore is staged on Kiboto OS: the root service checks the administrator's
    own password and allows the restore to replace its copies of the administrators. False off
    Kiboto OS; PermissionError (a wrong password, not an administrator it knows) or RuntimeError
    (the root service is down) mean nothing may be staged."""
    if not applies():
        return False
    if not door.available():
        raise RuntimeError(door.DOWN)
    try:
        door.call("restore.permit", user_id=user_id, password=password)
    except door.DoorError as e:
        raise e.as_error() from None
    return True


def drop() -> None:
    """A waiting restore was discarded (or never staged): the root service forgets the permit."""
    if not applies() or not door.available():
        return
    try:
        door.call("restore.permit_drop")
    except (OSError, door.DoorError) as e:
        logger.warning("[Backup] The root service still holds the restore's permit: %s", e)


def asked(user_id: str, password: str) -> Any:
    """For a route that stages a settings restore: None when it may go on (off Kiboto OS, or the root
    service allowed it), else the answer to send instead: 409 admin_password_needed until the
    administrator's own password is typed, 403 for one the root service refused."""
    from backend.services import admin_copy

    if not applies():
        return None
    if not password:
        return admin_copy.needed()
    try:
        ask(user_id, password)
    except (PermissionError, ValueError, RuntimeError, OSError) as e:
        logger.warning("[Backup] The root service did not allow the settings restore: %s", e)
        return admin_copy._refused(e)
    return None
