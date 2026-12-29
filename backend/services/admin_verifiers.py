"""Kiboto OS: the root service's own copy of each administrator's password hash (ADR 0006).

Allowing an app full control of the machine (services/elevation_grants) and setting an
administrator's SSH keys (services/ssh_admin) ask for an administrator's password, which the root
service checks itself. It used to check it against the accounts database, a file the web process
owns and can write: a web process that had been taken over could put a hash of its own there and
so allow itself root. The root service now checks against its own copy, PATH (root's, 0600): each
administrator's password hash, of the same kind the accounts database keeps, never the password.

Only the door operation accounts.admin_verifier changes the copy, and it checks each change itself:
a new password with the old one (or with the password of the administrator who resets it), a new
administrator with the password of the one who makes them, an administrator taken out with the
password of the one who does it (else the copy could be emptied, and nobody could confirm root work
any more). Only the very first administrator, while the copy is empty, is taken without one, once.
While the copy was never filled (its fill at the door's start failed), it is filled when a change
comes, and an empty accounts database then takes nobody without a password.

A machine set up before the copy existed gets it filled from the accounts database once, when the
door starts, if the copy never existed (SEEDED says it was done): until that start the accounts
database is trusted as it always was (trust on first use). `kiboto reset-admin` at the console
sets the one password it made (console_sync_here, run as root from console_reset): root makes the
one-time password itself and keeps its own hash of it, never a hash the web user's account wrote
(OS10-DOOR-16).

On the Companion (no root service, not Kiboto OS) nothing here applies."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any

from backend import door, runtime
from backend.config import logger

PATH = "/etc/kiboto/admin-verifiers.json"
SEEDED = "/etc/kiboto/admin-verifiers.seeded"  # the copy was filled from the accounts database once
TRIES = 5  # wrong passwords before the account waits
WAIT_SECONDS = 900
CHANGES = ("password", "add", "remove")
# the kinds of hash the accounts database keeps (backend/passwords.py); never a password
_KINDS = ("$argon2id$", "$argon2i$", "scrypt$", "$kb-sha256-argon2id$")
_ADMIN_SCOPE = "system:config"

_lock = threading.Lock()
_write = threading.Lock()  # one change of the file at a time
_failures: dict[str, list[float]] = {}  # account -> times of wrong passwords


# --- the root service's side ---------------------------------------------------------------------
def _load() -> dict[str, Any]:
    try:
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return {"admins": {}, "first_done": False}
    except (OSError, ValueError) as e:  # never read as "no administrators": that would take the first one
        raise RuntimeError(f"The administrators' password copy could not be read: {type(e).__name__}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("admins"), dict):
        raise RuntimeError("The administrators' password copy is not in the right form.")
    return doc


def _save(doc: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_json

    os.makedirs(os.path.dirname(PATH), mode=0o755, exist_ok=True)
    atomic_write_json(PATH, doc)  # 0600, the root service's own
    os.chmod(PATH, 0o600)


def is_verifier(value: str) -> bool:
    return isinstance(value, str) and 20 <= len(value) <= 512 and value.startswith(_KINDS)


def _wait_left(user_id: str, now: float) -> bool:
    kept = [t for t in _failures.get(user_id, []) if now - t < WAIT_SECONDS]
    if kept:
        _failures[user_id] = kept
    else:
        _failures.pop(user_id, None)
    return len(kept) >= TRIES


def verify_here(user_id: str, password: str) -> bool:
    """Root: the password is this administrator's, by the root service's own copy (never the
    accounts database). Wrong passwords are counted per account; PermissionError while it waits."""
    with _lock:
        if _wait_left(user_id, time.time()):
            raise PermissionError("Too many wrong passwords: wait a few minutes, then try again.")
    entry = _load()["admins"].get(user_id) if user_id else None
    from backend.passwords import verify_password

    ok = bool(entry and password) and verify_password(password, str((entry or {}).get("hash") or ""))
    with _lock:
        if ok:
            _failures.pop(user_id, None)
        else:
            _failures.setdefault(user_id, []).append(time.time())
    return ok


def listed_here() -> set[str]:
    """Root: the accounts that are administrators in the root service's copy (filled first when it
    never was, as for any check)."""
    with _write:
        _fill_if_pending()
        return set(_load()["admins"])


def _first(doc: dict[str, Any]) -> bool:
    """The copy is empty and has never held an administrator: the first one is taken without a password."""
    return not doc["admins"] and not doc.get("first_done")


def record_here(
    change: str, user_id: str, username: str, verifier: str, actor_id: str, password: str
) -> dict[str, Any]:
    """Root: one change to the copy, checked here. `password` is the old password for a change of
    one's own, else the password of `actor_id` (an administrator in the copy)."""
    if change not in CHANGES or not user_id:
        raise ValueError("Say what changes, and for which account.")
    with _write:
        return _record(change, user_id, username, verifier, actor_id, password)


def _fill_if_pending() -> None:
    """The copy never existed and was never filled from the accounts database (the fill at the
    door's start failed): filled now, and only with administrators. While it cannot be, no change
    is taken: an empty copy would take the next administrator without a password."""
    if os.path.exists(PATH) or os.path.exists(SEEDED):
        return
    try:
        admins = _from_database()
    except (OSError, RuntimeError, ValueError):
        admins = {}
    if not admins:
        raise PermissionError(
            "The root service's copy of the administrators' passwords is not ready: restart the machine."
        )
    _seed(admins)


def _checked_actor(doc: dict[str, Any], who: str, password: str) -> None:
    if who not in doc["admins"]:
        raise PermissionError("Only an administrator known to the root service can do that.")
    if not verify_here(who, password):
        raise PermissionError("The password is not right.")


def check_admin_here(user_id: str, password: str) -> None:
    """Root: `user_id` is an administrator in the copy and `password` is theirs (counted like any
    wrong password); PermissionError otherwise. For root work that takes an administrator's word."""
    with _write:
        _fill_if_pending()
        _checked_actor(_load(), user_id, password)


def _record(change: str, user_id: str, username: str, verifier: str, actor_id: str, password: str) -> dict[str, Any]:
    _fill_if_pending()
    doc = _load()
    if change == "remove":
        if user_id not in doc["admins"]:
            return {"recorded": False}
        _checked_actor(doc, actor_id or user_id, password)
        doc["admins"].pop(user_id)
        _save(doc)
        logger.warning("[Door] %s is no longer an administrator for the root service", user_id)
        return {"recorded": True}
    if not is_verifier(verifier):
        raise ValueError("That is not a password hash.")
    if not _first(doc):
        _checked_actor(doc, actor_id or user_id, password)
        if change == "password" and user_id not in doc["admins"]:
            raise ValueError("That account is not an administrator.")
    doc["admins"][user_id] = {"username": str(username or "")[:64], "hash": verifier, "at": int(time.time())}
    doc["first_done"] = True
    _save(doc)
    logger.warning("[Door] The root service's copy of %s's password changed (%s)", user_id, change)
    return {"recorded": True}


def _from_database() -> dict[str, dict[str, str]]:
    """The administrators in the accounts database, read as its owner (never as root)."""
    from backend.services import as_data_owner

    code, out = as_data_owner.run("backend.services.admin_verifiers", {"list": "admins"})
    if code != 0:
        raise RuntimeError(f"The accounts database could not be read (code {code}).")
    found = json.loads(out or "{}")
    if not isinstance(found, dict):
        raise RuntimeError("The accounts database's answer is not in the right form.")
    return {str(k): v for k, v in found.items() if isinstance(v, dict) and is_verifier(str(v.get("hash") or ""))}


def seed_once_here() -> bool:
    """Root, at the door's start: a copy that never existed is filled from the accounts database,
    once (SEEDED). True when it was filled now."""
    with _write:
        if os.path.exists(PATH) or os.path.exists(SEEDED):
            return False
        return _seed(_from_database())


def _seed(admins: dict[str, dict[str, str]]) -> bool:
    now = int(time.time())
    doc = {
        "admins": {
            k: {"username": str(v.get("username") or "")[:64], "hash": v["hash"], "at": now} for k, v in admins.items()
        },
        "first_done": bool(admins),
    }
    _save(doc)
    with open(SEEDED, "w", encoding="utf-8") as f:
        f.write(f"{now}\n")
    os.chmod(SEEDED, 0o600)
    logger.warning("[Door] The administrators' password copy was filled from the accounts database (%d)", len(admins))
    return True


def from_database_here() -> dict[str, dict[str, str]]:
    """Root: the administrators in the accounts database, read and checked as at the first fill."""
    return _from_database()


def refill_here(admins: dict[str, dict[str, str]]) -> None:
    """Root, after a settings restore an administrator allowed (restore_permit): the copy becomes
    `admins` (from_database_here), written as the first fill writes it. An administrator the
    restore took away is gone from it; never emptied (the next one would be taken without a password)."""
    if not admins:
        raise ValueError("The accounts database names no administrator: the copy is kept.")
    with _write:
        _seed(admins)


def console_sync_here(user_id: str, password: str, known: bool = False) -> bool:
    """Root, after `kiboto reset-admin` at the console: the one administrator it reset gets the new
    one-time password in the copy (someone at the machine as root asked for it). Root made that
    password and hashes it itself; the accounts database (the web user's file) only has to hold it
    for that administrator, so neither a hash written there nor the note's account id lets anyone
    else's password into the copy. `known`: only an administrator the copy has already."""
    from backend.passwords import hash_password, verify_password  # gitleaks:allow (function names)

    admins = _from_database()
    found = admins.get(user_id)
    if not password or not found or not verify_password(password, str(found.get("hash") or "")):
        logger.warning(
            "[Console] The root service's copy of the password was not set: the accounts database does not hold it"
        )
        return False
    entry = {"username": found.get("username", ""), "hash": hash_password(password), "at": int(time.time())}
    with _write:
        doc = _load()
        if known and user_id not in doc["admins"]:
            logger.warning("[Console] %s is not in the root service's copy, and was not added", user_id)
            return False
        if known:
            entry["username"] = doc["admins"][user_id].get("username", "")
        doc["admins"][user_id] = entry
        doc["first_done"] = True
        _save(doc)
    logger.warning("[Console] The root service's copy of %s's password was set at the console", user_id)
    return True


def clear() -> None:
    """Tests: nothing counted."""
    with _lock:
        _failures.clear()


# --- the web process's side ----------------------------------------------------------------------
def applies() -> bool:
    """The root service keeps the copy: Kiboto OS only."""
    return runtime.managed_host()


def is_admin(user: dict[str, Any] | None) -> bool:
    """An account whose password allows root work: a local administrator (a directory or single
    sign-on account has no password of Kiboto's)."""
    from backend.auth import has_scope

    if not user or str(user.get("idp_type") or "local") != "local":
        return False
    return has_scope(list(user.get("scopes") or []), _ADMIN_SCOPE)


def admin_role(role_id: str) -> bool:
    from backend.auth import has_scope
    from backend.users_db import get_role

    role = get_role(role_id) or {}
    try:
        scopes = json.loads(role.get("scopes_json") or "[]")
    except ValueError:
        return False
    return has_scope(scopes if isinstance(scopes, list) else [], _ADMIN_SCOPE)


def record(
    change: str, user_id: str, username: str = "", verifier: str = "", actor_id: str = "", password: str = ""
) -> bool:
    """The change in the root service's copy, before it is made in the accounts database. False off
    Kiboto OS (nothing kept there); PermissionError (a wrong password), ValueError or RuntimeError
    (the root service could not record it) mean the change must not be made. Only the root service
    writes the copy: never this process, whatever it runs as."""
    if not applies():
        return False
    if not door.available():
        raise RuntimeError(door.DOWN)
    try:
        door.call(
            "accounts.admin_verifier",
            change=change,
            user_id=user_id,
            username=username,
            verifier=verifier,
            actor_id=actor_id,
            password=password,
        )
    except door.DoorError as e:
        raise e.as_error() from None
    return True


# --- run as the accounts database's owner (the root service asks; never as root) ----------------
def _admins_in_database() -> dict[str, dict[str, str]]:
    from backend.passwords import is_unsalted_sha256, wrap_unsalted_sha256
    from backend.users_db import get_user_by_id, list_users

    out: dict[str, dict[str, str]] = {}
    for listed in list_users():
        u = get_user_by_id(listed["id"]) or {}
        if not is_admin(u) or str(u.get("status") or "active") != "active":
            continue
        stored = str(u.get("password_hash") or "")
        if is_unsalted_sha256(stored):
            stored = wrap_unsalted_sha256(stored)
        if is_verifier(stored):
            out[u["id"]] = {"username": u.get("username") or "", "hash": stored}
    return out


def main(argv: list[str]) -> int:
    try:
        req = json.loads(sys.stdin.read(4096) or "{}")
    except ValueError:
        return 2
    if not isinstance(req, dict) or req.get("list") != "admins":
        return 2
    print(json.dumps(_admins_in_database()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
