"""What "Make permanent" of an older copy of the system keeps from today, and what goes back (OSIMAGE-2).

A copy holds the whole system as it was the day it was made: Kiboto's data folder with its accounts,
and the key folder (/etc/kiboto/keys: the data key, the pools' keys). Made the main system as it was,
it put back that day's passwords, so a password changed since (perhaps because it leaked) worked
again, and it lost the keys made since (a pool encrypted since would no longer open by itself).

So root, while it stages the copy (boot_environments.promote_copy), carries forward:
- every key file there is today that the copy lacks (add only: nothing in the copy is removed or
  replaced);
- the password of every account that is in both and whose password changed since, and it signs
  everyone out of the copy (its sessions are that day's).
Everything else goes back to that day: accounts made since are gone, accounts deleted since are back,
and roles and access are as they were. preview() lists these for the confirmation before anything
is done. Root runs this; nothing here wakes a drive (the system disk only)."""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import tempfile
from typing import Any

KEYS_DIR = "/etc/kiboto/keys"
USERS_DB = "users.db"
_HALF_WRITTEN = (".next", ".part", ".tmp")  # a key being written: never carried


def inside(root: str, path: str) -> str:
    """`path` of the running system, inside the copy at `root`."""
    return os.path.join(root, path.lstrip("/"))


def missing_keys(now_dir: str, copy_dir: str) -> list[str]:
    """The key files there are today (relative paths) that the copy lacks; links are never followed."""
    out: list[str] = []
    for folder, _dirs, files in os.walk(now_dir):
        rel = os.path.relpath(folder, now_dir)
        for name in files:
            src = os.path.join(folder, name)
            if name.endswith(_HALF_WRITTEN) or os.path.islink(src) or not os.path.isfile(src):
                continue
            path = os.path.normpath(os.path.join(rel, name))
            if not os.path.lexists(os.path.join(copy_dir, path)):
                out.append(path)
    return sorted(out)


def carry_keys(now_dir: str, copy_dir: str) -> list[str]:
    """Copies the key files the copy lacks into it, with their mode and owner; returns them."""
    added = missing_keys(now_dir, copy_dir)
    for path in added:
        src, dst = os.path.join(now_dir, path), os.path.join(copy_dir, path)
        os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
        shutil.copy2(src, dst, follow_symlinks=False)
        st = os.stat(src)
        with contextlib.suppress(OSError):
            os.chown(dst, st.st_uid, st.st_gid)
    return added


def accounts(db: str) -> dict[str, dict[str, Any]]:
    """The accounts in a users database, by id ({} when there is none). Read from a copy of its files,
    so neither the running database nor the copy's is touched."""
    if not os.path.isfile(db):
        return {}
    with tempfile.TemporaryDirectory(prefix="kb-carry-") as tmp:
        for suffix in ("", "-wal", "-shm"):
            if os.path.isfile(db + suffix):
                shutil.copyfile(db + suffix, os.path.join(tmp, USERS_DB + suffix))
        conn = sqlite3.connect(os.path.join(tmp, USERS_DB))
        try:
            rows = conn.execute(
                "SELECT id, username, password_hash, role_id, status, must_change_password FROM users"
            ).fetchall()
        except sqlite3.Error:
            return {}
        finally:
            conn.close()
    keys = ("id", "username", "password_hash", "role_id", "status", "must_change_password")
    return {str(r[0]): dict(zip(keys, r, strict=True)) for r in rows}


def changes(then: dict[str, dict[str, Any]], now: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """The accounts that differ between the copy (`then`) and today, by name: made since (gone after),
    deleted since (back after), deleted and made again under the same name since (the copy's own
    account is back after; each such name once, here only), password changed since (today's is
    kept), role or access changed."""

    def names(ids: Any, side: dict[str, dict[str, Any]]) -> list[str]:
        return sorted(str(side[i]["username"]) for i in ids)

    both = then.keys() & now.keys()
    added = names(now.keys() - then.keys(), now)
    removed = names(then.keys() - now.keys(), then)
    remade = sorted(set(added) & set(removed))
    return {
        "added": [n for n in added if n not in remade],
        "removed": [n for n in removed if n not in remade],
        "remade": remade,
        "password": names([i for i in both if then[i]["password_hash"] != now[i]["password_hash"]], now),
        "role": names(
            [i for i in both if (then[i]["role_id"], then[i]["status"]) != (now[i]["role_id"], now[i]["status"])],
            now,
        ),
    }


def carry_passwords(copy_db: str, now: dict[str, dict[str, Any]]) -> list[str]:
    """Writes today's password of every account in both whose password changed since into the copy's
    database, and signs everyone out of the copy. Returns the names carried."""
    if not os.path.isfile(copy_db):
        return []
    then = accounts(copy_db)
    moved = [i for i in then.keys() & now.keys() if then[i]["password_hash"] != now[i]["password_hash"]]
    owner = os.stat(copy_db)
    conn = sqlite3.connect(copy_db, timeout=15)
    try:
        for i in moved:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = ? WHERE id = ?",
                (now[i]["password_hash"], now[i]["must_change_password"] or 0, i),
            )
        with contextlib.suppress(sqlite3.OperationalError):  # a database from before sessions were kept
            conn.execute("DELETE FROM sessions")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):  # root made them: the web process must still write them
        with contextlib.suppress(OSError):
            os.chown(copy_db + suffix, owner.st_uid, owner.st_gid)
    return sorted(str(now[i]["username"]) for i in moved)


def carry_forward(copy_root: str, data_dir: str, keys_dir: str | None = None) -> dict[str, list[str]]:
    """Root, on the staged copy: today's keys it lacks and today's changed passwords go into it."""
    keys_dir = KEYS_DIR if keys_dir is None else keys_dir
    keys = carry_keys(keys_dir, inside(copy_root, keys_dir)) if os.path.isdir(keys_dir) else []
    passwords: list[str] = []
    if data_dir:
        now = accounts(os.path.join(data_dir, USERS_DB))
        passwords = carry_passwords(inside(copy_root, os.path.join(data_dir, USERS_DB)), now) if now else []
    return {"keys": keys, "passwords": passwords}


def preview(copy_root: str, data_dir: str, keys_dir: str | None = None) -> dict[str, Any]:
    """What making the copy at `copy_root` the main system would put back and keep (read only)."""
    keys_dir = KEYS_DIR if keys_dir is None else keys_dir
    keys = missing_keys(keys_dir, inside(copy_root, keys_dir)) if os.path.isdir(keys_dir) else []
    then = accounts(inside(copy_root, os.path.join(data_dir, USERS_DB))) if data_dir else {}
    now = accounts(os.path.join(data_dir, USERS_DB)) if data_dir else {}
    return {"accounts": changes(then, now) if then and now else None, "keys": keys}
