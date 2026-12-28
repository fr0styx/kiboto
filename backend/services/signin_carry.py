"""Going back a version keeps today's sign-ins: who may sign in, and with what.

Going back to an earlier version, and the return after an update that did not hold, put that day's
data folder in place (data_snapshot.restore_snapshot), and with it that day's accounts database. A
password changed since, perhaps because it leaked, opened the page again, a person removed since
was back, and the root service's own copies (admin_verifiers, admin_second_steps, the file server's
passwords), which no snapshot holds, kept today's: the two disagreed, and changing the password
was refused. A copy of the system made permanent carries today's passwords forward in the same
spirit (boot_carry); there the accounts of that day come back, listed before anyone agrees to it.
Here nobody is shown such a list, so the accounts are today's as a whole:

- people: those removed since stay removed and those added since stay; everyone's name, password,
  second step, role, sign-in hours and whether the account is switched off are today's;
- passkeys, API tokens, sessions, helpers' end dates, invites and console links are today's: one
  that was removed, revoked, ended or used up since does not come back;
- a few files stay as they are (KEEP): the SFTP accounts, the people's numbers on the file server
  (a number given since must not be given to someone else) and Samba's own list of passwords.
Everything else in the snapshot goes back, the people's own preferences and the activity log too.

An older version's tables may lack a column. A person's missing column is left out. A passkey, token,
session, invite or link that uses one (a passkey for the family portal only) is left out as a whole,
because the older version would not know its limit and would let it do more. A person whose role the
older version lacks is switched off if that day knew them, and left out if not.

The new database is made beside the live one and takes its place in one step, before anything else is
put back, so a power cut leaves today's accounts or the finished ones, and doing it again gives the
same. When it can't be made (today's database is damaged, has no administrator left, or has another
layout: WHY), going back still works, with that day's accounts, and the result says so.

Runs as the data folder's owner, while Kiboto is stopped."""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
from typing import Any

from backend.config import logger

USERS_DB = "users.db"
SECRET_KEY = "secret.key"  # gitleaks:allow (a file name)
# left as they are today, relative to the data folder
KEEP = ("smb_accounts.json", "sftp/users.json", "samba/private/passdb.tdb")
WHY = (
    "today's sign-ins could not be kept ({why}): passwords, people and passkeys are as they were that day, "
    "so change again any password you changed since"
)
# of a person's row; everything else in it (name shown, picture, preferences) goes back with the settings
_PERSON = (
    "username",
    "password_hash",
    "must_change_password",
    "password_changed_at",
    "role_id",
    "status",
    "home_directory",
    "signin_hours_json",
    "idp_type",
    "idp_sub",
    "mfa_enabled",
    "mfa_secret",
    "mfa_recovery_codes_json",
)
_NEEDED = {"id", "username", "password_hash", "role_id", "status"}
_OF_PEOPLE = ("passkeys", "api_tokens", "sessions", "helpers")  # each with a user_id
_OPEN_DOORS = ("invites", "console_shares")
_ADMIN_THERE = "SELECT 1 FROM {db}.users WHERE role_id = 'superadmin' AND status = 'active'"


class NotCarried(ValueError):
    """Today's sign-ins can't be put into that day's database (the message says why)."""


def _columns(conn: sqlite3.Connection, db: str, table: str) -> dict[str, Any]:
    """The table's columns, each with its default as SQL ({} when there is no such table)."""
    return {str(r[1]): r[4] for r in conn.execute(f"PRAGMA {db}.table_info({table})").fetchall()}


def _layout(conn: sqlite3.Connection, db: str) -> int:
    """The database's layout number (db_schema); 0 is one not stamped yet, which is the first."""
    return max(1, int(conn.execute(f"PRAGMA {db}.user_version").fetchone()[0]))


def _check(conn: sqlite3.Connection) -> None:
    """Only a sound database of the same layout, with an administrator who can sign in, is trusted: an
    update that failed may have damaged it, and going back is the way out of that."""
    if str(conn.execute("PRAGMA now.quick_check(1)").fetchone()[0]) != "ok":
        raise NotCarried("today's accounts are damaged")
    if _layout(conn, "now") != _layout(conn, "main"):
        raise NotCarried("the accounts are kept in another way by that version")
    for db in ("now", "main"):
        if not _columns(conn, db, "users").keys() >= _NEEDED:
            raise NotCarried("the accounts are kept in another way by that version")
    if not conn.execute(_ADMIN_THERE.format(db="now")).fetchone():
        raise NotCarried("no administrator can sign in with today's accounts")


def _people(conn: sqlite3.Connection) -> None:
    then, now = _columns(conn, "main", "users"), _columns(conn, "now", "users")
    known = "role_id IN (SELECT id FROM main.roles)"
    conn.execute("DELETE FROM main.users WHERE id NOT IN (SELECT id FROM now.users)")
    # two people may have swapped names: every name is free before today's are set
    conn.execute("UPDATE main.users SET username = 'moving ' || id")
    for col in [c for c in _PERSON if c in then and c in now]:
        today = f"(SELECT n.{col} FROM now.users n WHERE n.id = main.users.id)"
        only = f" WHERE EXISTS (SELECT 1 FROM now.users n WHERE n.id = main.users.id AND n.{known})"
        conn.execute(f"UPDATE main.users SET {col} = {today}{only if col == 'role_id' else ''}")  # noqa: S608 (own names)
    conn.execute(
        f"UPDATE main.users SET status = 'disabled' WHERE id IN (SELECT id FROM now.users WHERE NOT {known})"  # noqa: S608 (own names)
    )
    cols = ", ".join(c for c in now if c in then)
    conn.execute(
        f"INSERT INTO main.users ({cols}) SELECT {cols} FROM now.users "  # noqa: S608 (own names)
        f"WHERE id NOT IN (SELECT id FROM main.users) AND {known}"
    )


def _devices(conn: sqlite3.Connection) -> None:
    """The devices known of someone who is not there any more go with them."""
    if _columns(conn, "main", "known_devices"):
        conn.execute("DELETE FROM main.known_devices WHERE user_id NOT IN (SELECT id FROM main.users)")


def _limits_known(then: dict[str, Any], now: dict[str, Any]) -> str:
    """SQL: the row uses no column that day's table lacks (each is empty or at its default)."""
    lacks = [(c, d) for c, d in now.items() if c not in then]
    return "".join(f" AND ({c} IS NULL" + (f" OR {c} = {d}" if d is not None else "") + ")" for c, d in lacks)


def _rows(conn: sqlite3.Connection, table: str, of_people: bool) -> None:
    """The table's rows become today's. A table only one of the two has: nothing to compare, but
    nobody's rows stay who is no longer there."""
    then, now = _columns(conn, "main", table), _columns(conn, "now", table)
    theirs = "user_id IN (SELECT id FROM main.users)" if of_people else "1 = 1"
    if not then:
        return
    if not now:
        conn.execute(f"DELETE FROM main.{table} WHERE NOT ({theirs})")  # noqa: S608 (own names)
        return
    # a helper without the end date would stay for good: their rows are never left out
    limits = "" if table == "helpers" else _limits_known(then, now)
    cols = ", ".join(c for c in now if c in then)
    conn.execute(f"DELETE FROM main.{table}")  # noqa: S608 (own names)
    conn.execute(f"INSERT INTO main.{table} ({cols}) SELECT {cols} FROM now.{table} WHERE {theirs}{limits}")  # noqa: S608


def _key(folder: str) -> str:
    try:
        with open(os.path.join(folder, SECRET_KEY), encoding="utf-8") as f:
            return f.read(4096).strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _seal_for_that_day(conn: sqlite3.Connection, today: str, that_day: str) -> None:
    """The key that seals the authenticators' secrets goes back too: one replaced since would leave
    today's unreadable. One that today's key does not open is that day's already (a second run)."""
    from backend import secret_box

    for user_id, value in conn.execute("SELECT id, mfa_secret FROM main.users WHERE mfa_secret != ''").fetchall():
        if not secret_box.is_sealed(value):
            continue
        with contextlib.suppress(secret_box.SecretBoxError):
            again = secret_box.seal_with(secret_box.unseal_with(value, today), that_day)
            conn.execute("UPDATE main.users SET mfa_secret = ? WHERE id = ?", (again, user_id))


def _drop(path: str) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(path + suffix)


def _settle(db: str) -> None:
    """Today's database takes in its own WAL: the restore removes that file just before it replaces the
    database, and a power cut between the two would lose what was only there."""
    conn = sqlite3.connect(db, timeout=15)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        conn.close()


def _merge(made: str, today_db: str, keys: tuple[str, str]) -> None:
    conn = sqlite3.connect(made, timeout=15, isolation_level=None)
    try:
        conn.execute("ATTACH DATABASE ? AS now", (today_db,))
        _check(conn)
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        _people(conn)
        _devices(conn)
        for table in _OF_PEOPLE:
            _rows(conn, table, of_people=True)
        for table in _OPEN_DOORS:
            _rows(conn, table, of_people=False)
        if all(keys) and keys[0] != keys[1] and "mfa_secret" in _columns(conn, "main", "users"):
            _seal_for_that_day(conn, *keys)
        if not conn.execute(_ADMIN_THERE.format(db="main")).fetchone():
            raise NotCarried("no administrator could sign in")
        conn.execute("COMMIT")
        conn.execute("PRAGMA main.wal_checkpoint(TRUNCATE)")  # all of it in the file that takes the place
    finally:
        conn.close()


def make(snapshot_dir: str, data_dir: str) -> tuple[str, str]:
    """That day's accounts database with today's sign-ins in it, made beside the live one: (its path,
    ""), or ("", why not). Never raises for a database it can't read: going back must still work."""
    today_db, made = os.path.join(data_dir, USERS_DB), os.path.join(data_dir, f".{USERS_DB}.carried.tmp")
    try:
        _drop(made)
        if not os.path.isfile(today_db):
            raise NotCarried("today's accounts are gone")
        _settle(today_db)
        shutil.copy2(os.path.join(snapshot_dir, USERS_DB), made)
        _merge(made, today_db, (_key(data_dir), _key(snapshot_dir)))
    except (OSError, sqlite3.Error, ValueError, ImportError) as e:
        with contextlib.suppress(OSError):
            _drop(made)
        logger.error("[Snapshot] Today's sign-ins could not be kept: %s", e)
        return "", WHY.format(why=e if isinstance(e, NotCarried) else type(e).__name__)
    logger.warning("[Snapshot] Today's sign-ins are kept: people, passwords, second steps, passkeys and tokens")
    return made, ""


def kept_files(data_dir: str) -> set[str]:
    """The files of KEEP there are today (whole paths): the restore leaves them alone."""
    return {p for p in (os.path.join(data_dir, *k.split("/")) for k in KEEP) if os.path.isfile(p)}
