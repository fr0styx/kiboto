"""The machine accounts Kiboto made for its people (Kiboto OS), in a record of root's own.

Kiboto OS is a Debian the owner may also use: an account made there by hand can have a number in
the same range as Kiboto's people (Debian's own range ends at 60000 too). So the root service
removes only accounts this record names, and only while the machine's account still has that
name, that number and Kiboto's marker in its comment field (GECOS). samba_host adds an account
here when useradd made it and takes it out when userdel removed it.

PATH (root's, 0600): {"accounts": {name: uid}}. At the root service's first start with this, the
accounts of people in the accounts database that look made by Kiboto (in the range, group users,
no sign-in shell) are taken into the record once (adopt_once_here); nothing else ever is."""

from __future__ import annotations

import json
import os
import pwd
import threading
from collections.abc import Callable
from typing import Any

from backend.config import logger

PATH = "/etc/kiboto/machine-accounts.json"
ADOPTED = "/etc/kiboto/machine-accounts.adopted"  # the one-time adoption was done
MARK = "Kiboto person"  # the comment field of every account Kiboto makes (useradd -c)
SHELL = "/usr/sbin/nologin"
USERS_GID = 100  # smb_accounts.GROUP_ID
_write = threading.Lock()


def _in_range(uid: int) -> bool:
    from backend.services.smb_accounts import FIRST_UID, LAST_UID

    return FIRST_UID <= uid < LAST_UID


def listed() -> dict[str, int]:
    """name -> uid of every account in the record; RuntimeError when it can't be read (never "none")."""
    try:
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise RuntimeError(f"The record of Kiboto's machine accounts could not be read: {type(e).__name__}") from None
    accounts = doc.get("accounts") if isinstance(doc, dict) else None
    if not isinstance(accounts, dict):
        raise RuntimeError("The record of Kiboto's machine accounts is not in the right form.")
    return {str(k): v for k, v in accounts.items() if type(v) is int and _in_range(v)}


def _save(accounts: dict[str, int]) -> None:
    from backend.fsutil import atomic_write_json

    os.makedirs(os.path.dirname(PATH), mode=0o755, exist_ok=True)
    atomic_write_json(PATH, {"accounts": dict(sorted(accounts.items()))})
    os.chmod(PATH, 0o600)


def _change(change: Callable[[dict[str, int]], object]) -> bool:
    """Best effort: the account itself is made or removed already; a record that can't be written
    is logged, and such an account is then never removed by the sweep (the safe side)."""
    try:
        with _write:
            accounts = listed()
            change(accounts)
            _save(accounts)
    except (OSError, RuntimeError) as e:
        logger.warning("[Samba] The record of Kiboto's machine accounts was not changed: %s", e)
        return False
    return True


def made(name: str, uid: int) -> None:
    """useradd made this account for a person."""
    if _in_range(uid):
        _change(lambda a: a.__setitem__(name.lower(), int(uid)))


def removed(name: str) -> None:
    """userdel removed this account."""
    _change(lambda a: a.pop(name.lower(), None))


def ours(name: str, uid: int, lookup: Callable[[str], Any] | None = None) -> bool:
    """Whether the machine's account `name` is still the one Kiboto made: that number and the marker."""
    try:
        entry = (lookup or pwd.getpwnam)(name)
    except KeyError:
        return False
    return entry.pw_uid == uid and str(entry.pw_gecos or "").split(",", 1)[0] == MARK


def kibotos(name: str, uid: int, lookup: Callable[[str], Any] | None = None) -> bool:
    """Whether Kiboto may remove the machine's account `name` with number `uid`: in the record with
    that number, and still that account with the marker (ours). RuntimeError: the record can't be read."""
    return listed().get(name.lower()) == uid and ours(name, uid, lookup)


def adopt_once_here(people: set[str], do: Callable[..., Any], accounts: list[Any] | None = None) -> int:
    """Root, at the door's start, once: accounts from before the record that belong to a person who
    is in the accounts database now and look made by Kiboto (in the range, group users, no sign-in
    shell) get the marker and go into the record. Nothing else is adopted. How many."""
    if os.path.exists(ADOPTED):
        return 0
    if not people:
        raise ValueError("the list of people is empty")
    keep = {str(p).lower() for p in people}
    taken: dict[str, int] = {}
    for entry in pwd.getpwall() if accounts is None else accounts:
        name = str(entry.pw_name)
        if name.lower() != name or name not in keep or not _in_range(entry.pw_uid):
            continue
        if entry.pw_gid != USERS_GID or entry.pw_shell != SHELL:
            continue
        if do(["usermod", "-c", MARK, name])[0] != 0:
            continue
        taken[name] = int(entry.pw_uid)
    if taken and not _change(lambda a: a.update(taken)):
        return 0  # tried again at the next start
    os.makedirs(os.path.dirname(ADOPTED), mode=0o755, exist_ok=True)
    with open(ADOPTED, "w", encoding="utf-8") as f:
        f.write("1\n")
    if taken:
        logger.info("[Samba] %d existing people's machine accounts were taken into Kiboto's record", len(taken))
    return len(taken)
