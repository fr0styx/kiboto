"""Kiboto OS: the root service's own copy of each person's second sign-in step (ADR 0006).

The root work that takes an administrator's word (SSH keys, an app's full control, the IOMMU flags
and cards kept for machines) asks for the password and, where the account has one, a code from an
authenticator app or a recovery code. The password is checked against the root service's own copy
(admin_verifiers). The code used to be checked against the accounts database, which the web process
owns: a web process that had been taken over could empty an administrator's second step there and
then needed the password alone. The root service now checks the code against its own copy too,
PATH (root's, 0600): per account, the authenticator's secret and the recovery codes' hashes.

Only the door operation accounts.second_step changes the copy, and it checks each change itself:
- "on" (turned on, or a new authenticator): a code from the new authenticator; for an administrator
  (admin_verifiers) also their own password and, while the copy holds one already, a code from it;
- "off": for an administrator a code from the copy (or a recovery code) and their own password, or
  the own password of another administrator who turns it off for them (a lost phone);
- "used": a recovery code that was used to sign in, taken out of the copy (it must match one);
- "gone": a deleted account's entry, secret and all, taken out once the accounts database no longer
  has the account, and only when it is no administrator for the root service (an administrator's
  account is taken out of admin_verifiers first, with another administrator's password).
At each start the door also takes out the entries of accounts that are gone that way (tidy_here):
a deletion the door did not hear about, or one from before this.
Only an administrator's step gates root work, so only theirs is guarded: an account the copy holds
nothing for has no second step for the root service, and planting one adds a step, never removes one.

A machine set up before the copy existed gets it filled from the accounts database once, when the
door starts and the copy never existed (SEEDED): until then the database is trusted as it always
was. `kiboto reset-admin --clear-2fa` at the console takes the one account it reset out of the copy
(console_clear_here, run as root): never what the database says then, which the web user's account
could have changed (OS10-DOOR-16).

A web process that has been taken over still sees the codes typed into it, as it sees passwords:
the door cannot change that (ADR 0006). On the Companion (no root service) nothing here applies."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from typing import Any

from backend import runtime
from backend.config import logger

PATH = "/etc/kiboto/second-steps.json"
SEEDED = "/etc/kiboto/second-steps.seeded"  # the copy was filled from the accounts database once
CHANGES = ("on", "off", "used", "gone")
MAX_CODES = 32
_SECRET = re.compile(r"[A-Z2-7]{16,128}")

_write = threading.Lock()  # one change of the file at a time


# --- the root service's side ---------------------------------------------------------------------
def _load() -> dict[str, Any]:
    try:
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return {"people": {}}
    except (OSError, ValueError) as e:  # never read as "nobody has a second step"
        raise RuntimeError(f"The second sign-in steps' copy could not be read: {type(e).__name__}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("people"), dict):
        raise RuntimeError("The second sign-in steps' copy is not in the right form.")
    return doc


def _save(doc: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_json

    os.makedirs(os.path.dirname(PATH), mode=0o755, exist_ok=True)
    atomic_write_json(PATH, doc)  # 0600, the root service's own
    os.chmod(PATH, 0o600)


def _entry(secret: object, codes: object) -> dict[str, Any]:
    """A well-formed entry, or ValueError."""
    secret = str(secret or "").replace(" ", "").strip().upper().rstrip("=")
    if not _SECRET.fullmatch(secret):
        raise ValueError("That is not an authenticator's secret.")
    if not isinstance(codes, list) or len(codes) > MAX_CODES:
        raise ValueError("Recovery codes: a list of at most 32 hashes.")
    if not all(isinstance(c, str) and 20 <= len(c) <= 512 for c in codes):
        raise ValueError("Recovery codes are kept as hashes only.")
    return {"secret": secret, "codes": list(codes), "at": int(time.time())}


def _code_ok(doc: dict[str, Any], user_id: str, code: str) -> bool:
    """A code from the copy's authenticator, or one of its recovery codes (then taken out of the
    copy: a recovery code works once for the root service too). The caller saves `doc`."""
    from backend.totp import verify_and_consume_recovery_code, verify_totp_code

    entry = doc["people"].get(user_id) or {}
    code = (code or "").strip()
    if not entry or not code:
        return False
    if verify_totp_code(str(entry.get("secret") or ""), code, user_id=user_id):
        return True
    ok, left = verify_and_consume_recovery_code(list(entry.get("codes") or []), code)
    if ok:
        entry["codes"] = left
    return ok


def check_here(user_id: str, code: str) -> bool:
    """Root: the account's second step, by the root service's own copy (never the accounts
    database). True when the copy holds none for it, or `code` is right."""
    with _write:
        _fill_if_pending()
        doc = _load()
        if user_id not in doc["people"]:
            return True
        before = list(doc["people"][user_id].get("codes") or [])
        ok = _code_ok(doc, user_id, code)
        if ok and doc["people"][user_id].get("codes") != before:
            _save(doc)
    if not ok:
        logger.warning("[Door] A wrong code was given for root work (account %s)", user_id)
    return ok


def listed_here() -> set[str]:
    """Root: the accounts with a second step in the copy (filled first when it never was, as for any check)."""
    with _write:
        _fill_if_pending()
        return set(_load()["people"])


def codes_left_here(user_id: str) -> int:
    """Root: how many recovery codes the copy still has for the account."""
    with _write:
        return len((_load()["people"].get(user_id) or {}).get("codes") or [])


def record_here(
    change: str,
    user_id: str,
    secret: str = "",
    codes: list[Any] | None = None,
    code: str = "",
    current_code: str = "",
    password: str = "",
    actor_id: str = "",
) -> dict[str, Any]:
    """Root: one change to the copy, checked here (see the module's words)."""
    if change not in CHANGES or not user_id:
        raise ValueError("Say what changes, and for which account.")
    with _write:
        _fill_if_pending()
        doc = _load()
        if change == "on":
            return _turn_on(doc, user_id, _entry(secret, codes or []), code, current_code, password)
        if change == "off":
            return _turn_off(doc, user_id, code, password, actor_id)
        if change == "gone":
            return _gone(doc, user_id)
        entry = doc["people"].get(user_id)
        if not entry or not code:
            return {"recorded": False}
        from backend.totp import verify_and_consume_recovery_code

        ok, left = verify_and_consume_recovery_code(list(entry.get("codes") or []), code)
        if ok:
            entry["codes"] = left
            _save(doc)
        return {"recorded": ok}


def _turn_on(
    doc: dict[str, Any], user_id: str, entry: dict[str, Any], code: str, current_code: str, password: str
) -> dict[str, Any]:
    from backend.services import admin_verifiers
    from backend.totp import verify_totp_code

    admin = user_id in admin_verifiers.listed_here()  # only an administrator's step gates root work
    if admin and not admin_verifiers.verify_here(user_id, password):
        raise PermissionError("The password is not right.")
    if admin and user_id in doc["people"] and not _code_ok(doc, user_id, current_code):
        raise PermissionError("Enter a code from the current authenticator to replace it.")
    if not verify_totp_code(entry["secret"], code):  # last: a code is used up once it was right
        raise PermissionError("The code from the new authenticator is not right.")
    doc["people"][user_id] = entry
    _save(doc)
    logger.warning("[Door] The root service's copy of %s's second sign-in step changed", user_id)
    return {"recorded": True}


def _turn_off(doc: dict[str, Any], user_id: str, code: str, password: str, actor_id: str) -> dict[str, Any]:
    from backend.services import admin_verifiers

    if user_id not in doc["people"]:
        return {"recorded": False}
    admins = admin_verifiers.listed_here()
    if user_id not in admins:
        pass  # not an administrator: their step gates no root work
    elif actor_id and actor_id != user_id:  # an administrator for another one (a lost phone)
        if actor_id not in admins or not admin_verifiers.verify_here(actor_id, password):
            raise PermissionError("Only another administrator's own password turns this off for them.")
    elif not _code_ok(doc, user_id, code) or not admin_verifiers.verify_here(user_id, password):
        raise PermissionError("Enter your password and a current code or a recovery code.")
    doc["people"].pop(user_id)
    _save(doc)
    logger.warning("[Door] %s's second sign-in step is off for the root service", user_id)
    return {"recorded": True}


def _gone(doc: dict[str, Any], user_id: str) -> dict[str, Any]:
    from backend.services import admin_verifiers

    if user_id not in doc["people"]:
        return {"recorded": False}
    if user_id in admin_verifiers.listed_here():
        raise PermissionError("An administrator's account is taken out of the root service's copy first.")
    if user_id in _ids_in_database():
        raise PermissionError("That account is still there.")
    doc["people"].pop(user_id)
    _save(doc)
    logger.warning("[Door] A deleted account's second sign-in step left the root service's copy (%s)", user_id)
    return {"recorded": True}


def _ids_in_database() -> set[str]:
    """Every account the accounts database has, read as its owner (never as root). RuntimeError when
    it can't be read, and for an empty answer: a machine has at least one account, and an empty
    list must never read as "everyone is gone"."""
    from backend.services import as_data_owner

    code, out = as_data_owner.run("backend.services.admin_second_steps", {"list": "ids"})
    if code != 0:
        raise RuntimeError(f"The accounts database could not be read (code {code}).")
    found = json.loads(out or "[]")
    if not isinstance(found, list) or not found:
        raise RuntimeError("The accounts database's answer is not in the right form.")
    return {str(i) for i in found}


def names_in_database() -> set[str]:
    """Every username the accounts database has (lower case), read as its owner (never as root), for
    the root service's tidy of deleted people's machine accounts (samba_host.tidy_accounts_here).
    RuntimeError when it can't be read or the answer is empty, as _ids_in_database."""
    from backend.services import as_data_owner

    code, out = as_data_owner.run("backend.services.admin_second_steps", {"list": "names"})
    if code != 0:
        raise RuntimeError(f"The accounts database could not be read (code {code}).")
    found = json.loads(out or "[]")
    if not isinstance(found, list) or not found:
        raise RuntimeError("The accounts database's answer is not in the right form.")
    return {str(n).lower() for n in found}


def tidy_here() -> int:
    """Root, at the door's start: entries of accounts the accounts database no longer has, and that
    are no administrators for the root service, are taken out. How many."""
    from backend.services import admin_verifiers

    with _write:
        if not os.path.exists(PATH):
            return 0
        doc = _load()
        if not doc["people"]:
            return 0
        there = _ids_in_database()
        admins = admin_verifiers.listed_here()
        gone = [k for k in doc["people"] if k not in there and k not in admins]
        if not gone:
            return 0
        for k in gone:
            doc["people"].pop(k)
        _save(doc)
    logger.warning("[Door] %d deleted account(s)' second sign-in steps left the root service's copy", len(gone))
    return len(gone)


def _from_database(one: str = "") -> dict[str, dict[str, Any]]:
    """The second steps in the accounts database, read as its owner (never as root)."""
    from backend.services import as_data_owner

    code, out = as_data_owner.run("backend.services.admin_second_steps", {"list": "second_steps", "one": one})
    if code != 0:
        raise RuntimeError(f"The accounts database could not be read (code {code}).")
    found = json.loads(out or "{}")
    if not isinstance(found, dict):
        raise RuntimeError("The accounts database's answer is not in the right form.")
    people: dict[str, dict[str, Any]] = {}
    for k, v in found.items():
        try:
            people[str(k)] = _entry((v or {}).get("secret"), (v or {}).get("codes") or [])
        except (ValueError, AttributeError):
            logger.warning("[Door] A second sign-in step in the accounts database was left out (%s)", k)
    return people


def _seed(people: dict[str, dict[str, Any]]) -> bool:
    _save({"people": people})
    with open(SEEDED, "w", encoding="utf-8") as f:
        f.write(f"{int(time.time())}\n")
    os.chmod(SEEDED, 0o600)
    logger.warning("[Door] The second sign-in steps' copy was filled from the accounts database (%d)", len(people))
    return True


def _fill_if_pending() -> None:
    """The copy never existed and was never filled (the fill at the door's start failed): filled
    now. While it cannot be, nothing is checked or changed (PermissionError)."""
    if os.path.exists(PATH) or os.path.exists(SEEDED):
        return
    try:
        people = _from_database()
    except (OSError, RuntimeError, ValueError):
        raise PermissionError(
            "The root service's copy of the second sign-in steps is not ready: restart the machine."
        ) from None
    _seed(people)


def seed_once_here() -> bool:
    """Root, at the door's start: a copy that never existed is filled from the accounts database,
    once (SEEDED). True when it was filled now."""
    with _write:
        if os.path.exists(PATH) or os.path.exists(SEEDED):
            return False
        return _seed(_from_database())


def from_database_here() -> dict[str, dict[str, Any]]:
    """Root: the second steps in the accounts database, read and checked as at the first fill."""
    return _from_database()


def refill_here(people: dict[str, dict[str, Any]]) -> None:
    """Root, after a settings restore an administrator allowed (restore_permit): the copy becomes
    `people` (from_database_here), written as the first fill writes it."""
    with _write:
        _seed(people)


def console_clear_here(user_id: str) -> bool:
    """Root, after `kiboto reset-admin --clear-2fa` at the console (admin_verifiers checked the account
    against the one-time password root made): that account has no second step in the copy."""
    with _write:
        doc = _load()
        if doc["people"].pop(user_id, None) is None:
            return False
        _save(doc)
    logger.warning(
        "[Console] The root service's copy of %s's second sign-in step was taken out at the console", user_id
    )
    return True


# --- the web process's side ----------------------------------------------------------------------
def applies() -> bool:
    """The root service keeps the copy: Kiboto OS only."""
    return runtime.managed_host()


def record(change: str, user_id: str, **kw: Any) -> bool:
    """The change in the root service's copy, before it is made in the accounts database. False off
    Kiboto OS (nothing kept there); PermissionError (a wrong password or code), ValueError,
    RuntimeError or OSError (the root service could not record it) mean the change must not be made.
    A used recovery code is told by second_step_used."""
    from backend import second_step_used

    return second_step_used.call(change, user_id, **kw)


# --- run as the accounts database's owner (the root service asks; never as root) ----------------
def _all_ids() -> list[str]:
    from backend.users_db import users_db_session

    with users_db_session(None, readonly=True) as conn:
        return [str(r[0]) for r in conn.execute("SELECT id FROM users").fetchall()]


def _all_names() -> list[str]:
    from backend.users_db import users_db_session

    with users_db_session(None, readonly=True) as conn:
        return [str(r[0]) for r in conn.execute("SELECT username FROM users").fetchall()]


def _in_database(one: str = "") -> dict[str, dict[str, Any]]:
    from backend.services.ssh_reauth import recovery_hashes
    from backend.users_db import get_user_mfa, list_users

    out: dict[str, dict[str, Any]] = {}
    for listed in list_users():
        if one and listed["id"] != one:
            continue
        mfa = get_user_mfa(listed["id"]) or {}
        if mfa.get("mfa_enabled") and mfa.get("mfa_secret"):
            out[listed["id"]] = {"secret": mfa["mfa_secret"], "codes": recovery_hashes(listed["id"])}
    return out


def main(argv: list[str]) -> int:
    try:
        req = json.loads(sys.stdin.read(4096) or "{}")
    except ValueError:
        return 2
    if isinstance(req, dict) and req.get("list") == "ids":
        print(json.dumps(_all_ids()))
        return 0
    if isinstance(req, dict) and req.get("list") == "names":
        print(json.dumps(_all_names()))
        return 0
    if not isinstance(req, dict) or req.get("list") != "second_steps":
        return 2
    print(json.dumps(_in_database(str(req.get("one") or ""))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
