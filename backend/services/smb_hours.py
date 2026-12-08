"""Sign-in hours and "must change password" on the network shares (OS9-FILESMEDIA-7).

Samba checks a password and nothing else, so a kid's sign-in hours and an account still on a
temporary password did not reach SMB. Once a minute (the scheduler) each active person's network
account is turned off while signin_hours.network_open() says no, and on again when it says yes,
through the same switch an account's status uses (samba_engine.set_account_enabled). Only the
accounts this turned off are turned on again: a person an administrator turned off stays off. The
names it turned off are kept in the data folder, so a restart does not forget them. What such a
person still has open (SMB sessions, the sign-in rclone keeps) is ended with it (OS10-SEC-8).
"""

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.settings import test_mode


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "smb_hours_off.json")


def _turned_off() -> set[str]:
    data = read_json(_state_file(), {}) or {}
    names = data.get("off") if isinstance(data, dict) else None
    return {str(n) for n in names} if isinstance(names, list) else set()


def apply(engine: Any = None) -> dict[str, list[str]]:
    """Turns network accounts off and on as their hours and passwords say; returns what changed."""
    from backend import users_db
    from backend.signin_hours import network_open

    eng = engine if engine is not None else users_db._samba_engine()
    if eng is None:
        return {"off": [], "on": []}
    people = {str(u.get("username") or ""): u for u in users_db.list_users() if u.get("username")}
    shut = {name for name, u in people.items() if u.get("status") == "active" and not network_open(u)}
    off, on = [], []
    with locked_json(_state_file()):
        was = _turned_off()
        for name in sorted(shut - was):
            if eng.set_account_enabled(name, False):
                off.append(name)
                shut_out(name)
        for name in sorted(was - shut):
            if (people.get(name) or {}).get("status") != "active":
                continue  # gone, or turned off by an administrator: it stays as it is
            if eng.set_account_enabled(name, True):
                on.append(name)
        retry = {n for n in was - shut if (people.get(n) or {}).get("status") == "active" and n not in on}
        now_off = (shut & was) | set(off) | retry
        if now_off != was:
            atomic_write_json(_state_file(), {"off": sorted(now_off)})
    if off or on:
        logger.info("[Samba] Network accounts off for their hours or password: %s; back on: %s", off, on)
    return {"off": off, "on": on}


def shut_out(name: str) -> None:
    """What a person whose network account was just turned off still has open ends too: their open
    SMB sessions, and the sign-in rclone keeps for SFTP and WebDAV. Turning the account off only
    refused new sessions, so a kid's mapped drive kept working after their hours (OS10-SEC-8)."""
    if test_mode():  # as users_db's hooks: the sessions and servers of the machine running the tests stay
        return
    from backend.services import file_sign_ins, smb_sessions

    smb_sessions.close_person(name)
    file_sign_ins.forget(name)


def follow_status(user: dict[str, Any], active: bool) -> None:
    """users_db's status hook: a person turned off loses their open SMB sessions at once."""
    name = str((user or {}).get("username") or "")
    if name and not active:
        shut_out(name)
