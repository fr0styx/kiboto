"""What "Make permanent" of an older copy of the system keeps from today, and what goes back (OSIMAGE-2).

A copy holds the whole system as it was the day it was made: Kiboto's data folder with its accounts,
and the key folder (/etc/kiboto/keys: the data key, the pools' keys). Made the main system as it was,
it put back that day's passwords, so a password changed since (perhaps because it leaked) worked
again, and it lost the keys made since (a pool encrypted since would no longer open by itself).

So root, while it stages the copy (boot_environments.promote_copy), carries forward:
- every key file there is today that the copy lacks (add only: nothing in the copy is removed or
  replaced);
- the password of every account that is in both and whose password changed since, and it signs
  everyone out of the copy (its sessions are that day's);
- what was taken away since stays away (OS10-OS-2): a passkey removed or an API token revoked since
  is taken out of the copy, and each account in both keeps today's second sign-in step;
- root's own copies of what the accounts say (OS10-OS-1): the administrators' password checks and
  second steps (admin_verifiers, admin_second_steps) and the file server's passwords, as they are
  today, so a password changed since works neither for root work nor on the file shares.
Everything else goes back to that day: accounts made since are gone, accounts deleted since are back,
and roles and access are as they were. preview() lists these for the confirmation before anything
is done. Root runs this; nothing here wakes a drive (the system disk only)."""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import sqlite3
import stat
import tempfile
from typing import Any

from backend.services import dir_fds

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


class NotPlain(ValueError):
    """A file root was to read or replace in a data folder is not a plain file (a link, a pipe, a
    device): the web process may have put it there, so nothing is done through it."""


_READ = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
_ACCOUNT_KEYS = ("id", "username", "password_hash", "role_id", "status", "must_change_password")
_MFA = ("mfa_enabled", "mfa_secret", "mfa_recovery_codes_json")  # gitleaks:allow (column names)


def _copy_out(dir_fd: int, name: str, dest: str) -> bool:
    """`name` in the folder held by `dir_fd` copied to `dest`: opened without following a link and
    never blocking, and only a plain file (NotPlain otherwise). False when there is none."""
    try:
        fd = os.open(name, _READ, dir_fd=dir_fd)
    except FileNotFoundError:
        return False
    except OSError as e:  # a link in its place (ELOOP)
        raise NotPlain(f"{name} is not a plain file") from e
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotPlain(f"{name} is not a plain file")
        with os.fdopen(os.dup(fd), "rb") as src, open(dest, "wb") as out:
            shutil.copyfileobj(src, out)
    finally:
        os.close(fd)
    return True


def _db_out(dir_fd: int, name: str, tmp: str) -> str:
    """A users database and its -wal and -shm copied into `tmp` (root's own folder) from the folder
    held by `dir_fd`; its path there, or "" when there is none."""
    if not _copy_out(dir_fd, name, os.path.join(tmp, USERS_DB)):
        return ""
    for suffix in ("-wal", "-shm"):
        _copy_out(dir_fd, name + suffix, os.path.join(tmp, USERS_DB + suffix))
    return os.path.join(tmp, USERS_DB)


def _read_accounts(db: str) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(f"SELECT {', '.join(_ACCOUNT_KEYS)} FROM users").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {str(r[0]): dict(zip(_ACCOUNT_KEYS, r, strict=True)) for r in rows}


def _read_rest(db: str) -> dict[str, Any]:
    """What else today's database says that a copy must not undo: the passkeys and API tokens there
    are now (one removed or revoked since stays gone), and each account's second sign-in step."""
    out: dict[str, Any] = {"passkeys": None, "tokens": None, "mfa": {}}
    conn = sqlite3.connect(db)
    try:
        for key, query in (("passkeys", "SELECT id FROM passkeys"), ("tokens", "SELECT token_id FROM api_tokens")):
            with contextlib.suppress(sqlite3.Error):  # a database from before passkeys or tokens
                out[key] = {str(r[0]) for r in conn.execute(query).fetchall()}
        with contextlib.suppress(sqlite3.Error):
            out["mfa"] = {str(r[0]): tuple(r[1:]) for r in conn.execute(f"SELECT id, {', '.join(_MFA)} FROM users")}
    finally:
        conn.close()
    return out


def _open_parent(db: str) -> int | None:
    try:
        return os.open(os.path.dirname(db) or ".", os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError):
        return None


def accounts(db: str) -> dict[str, dict[str, Any]]:
    """The accounts in a users database, by id ({} when there is none). Read from a copy of its files,
    so neither the running database nor the copy's is touched; NotPlain when one of them is not a
    plain file."""
    return _today(db)[0]


def _today(db: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    dfd = _open_parent(db)
    if dfd is None:
        return {}, {}
    try:
        with tempfile.TemporaryDirectory(prefix="kb-carry-") as tmp:
            got = _db_out(dfd, os.path.basename(db), tmp)
            return (_read_accounts(got), _read_rest(got)) if got else ({}, {})
    finally:
        os.close(dfd)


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


def _copy_folder(copy_root: str, folder: str) -> int | None:
    """A folder of the copy held open, reached from the copy's top without following a link (an
    absolute link inside the copy points into the running system); None when it is not there."""
    try:
        return dir_fds.open_dir_nofollow(copy_root, folder.lstrip("/"))
    except FileNotFoundError:
        return None


def _put_back(dir_fd: int, name: str, src: str, like: os.stat_result | None, mode: int = 0o600) -> None:
    """`src` becomes `name` in the folder held by `dir_fd`: written to a new file there (never through
    one that is there) with `like`'s owner and mode (root's and `mode` without one), then renamed over."""
    tmp = f".{name}.carry-{secrets.token_hex(6)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=dir_fd)
    try:
        with open(src, "rb") as f, os.fdopen(os.dup(fd), "wb") as out:
            shutil.copyfileobj(f, out)
            out.flush()
            os.fsync(out.fileno())
        if like is not None:
            os.fchown(fd, like.st_uid, like.st_gid)
        os.fchmod(fd, stat.S_IMODE(like.st_mode) if like is not None else mode)
    except OSError:
        os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dir_fd)
        raise
    os.close(fd)
    os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)


def _undo_since(conn: sqlite3.Connection, both: set[str], rest: dict[str, Any]) -> None:
    """In the copy's database: passkeys and API tokens there are no longer today removed (a lost phone's
    passkey, a token revoked), and today's second sign-in step for the accounts in both."""
    for table, col, keep in (("passkeys", "id", rest.get("passkeys")), ("api_tokens", "token_id", rest.get("tokens"))):
        if keep is None:
            continue  # today's database has no such table: nothing to compare
        with contextlib.suppress(sqlite3.OperationalError):  # the copy's has none
            ids = [str(r[0]) for r in conn.execute(f"SELECT {col} FROM {table}").fetchall()]  # noqa: S608 (fixed names)
            for gone in [i for i in ids if i not in keep]:
                conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (gone,))  # noqa: S608 (fixed names)
    mfa = rest.get("mfa") or {}
    with contextlib.suppress(sqlite3.OperationalError):  # a copy from before the second step
        for i in both & mfa.keys():
            conn.execute(f"UPDATE users SET {' = ?, '.join(_MFA)} = ? WHERE id = ?", (*mfa[i], i))  # noqa: S608


def carry_passwords(
    copy_root: str, data_dir: str, now: dict[str, dict[str, Any]], rest: dict[str, Any] | None = None
) -> list[str]:
    """Writes today's password of every account in both whose password changed since into the copy's
    database, takes out what was removed since (_undo_since), and signs everyone out of the copy.
    The database is changed in root's own folder and put back as a new file: the copy's data folder
    is the web process's, so nothing there is opened by name or written through. Returns the names
    carried; NotPlain when the copy's database or its -wal or -shm is not a plain file."""
    dfd = _copy_folder(copy_root, data_dir)
    if dfd is None:
        return []
    try:
        with tempfile.TemporaryDirectory(prefix="kb-carry-") as tmp:
            db = _db_out(dfd, USERS_DB, tmp)
            if not db:
                return []
            owner = os.stat(USERS_DB, dir_fd=dfd, follow_symlinks=False)
            then = _read_accounts(db)
            moved = [i for i in then.keys() & now.keys() if then[i]["password_hash"] != now[i]["password_hash"]]
            conn = sqlite3.connect(db, timeout=15)
            try:
                for i in moved:
                    conn.execute(
                        "UPDATE users SET password_hash = ?, must_change_password = ? WHERE id = ?",
                        (now[i]["password_hash"], now[i]["must_change_password"] or 0, i),
                    )
                _undo_since(conn, set(then.keys() & now.keys()), rest or {})
                with contextlib.suppress(sqlite3.OperationalError):  # a database from before sessions were kept
                    conn.execute("DELETE FROM sessions")
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # all of it in the database file
            finally:
                conn.close()
            for suffix in ("-wal", "-shm"):  # that day's, now in the file: gone first, never applied to it
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(USERS_DB + suffix, dir_fd=dfd)
            _put_back(dfd, USERS_DB, db, owner)
    finally:
        os.close(dfd)
    return sorted(str(now[i]["username"]) for i in moved)


def _root_files(copy_root: str, data_dir: str) -> list[tuple[str, str]]:
    """Root's own copies of what the accounts say (the administrators' password checks, the second
    sign-in steps, and the file server's passwords), as (today's file, its place in the copy): a copy
    keeps today's, as the accounts do. A copy from before the file server's accounts left the data
    folder moves them from there at its start: they go there."""
    from backend.services import admin_second_steps, admin_verifiers, samba_host

    passdb = os.path.join(samba_host.PRIVATE_DIR, "passdb.tdb")
    into = passdb
    if not os.path.isdir(inside(copy_root, samba_host.PRIVATE_DIR)) and data_dir:
        into = os.path.join(data_dir, "samba", "private", "passdb.tdb")
    same = (admin_verifiers.PATH, admin_verifiers.SEEDED, admin_second_steps.PATH, admin_second_steps.SEEDED)
    return [*((p, p) for p in same), (passdb, into)]


def _read_today(path: str, dest: str) -> bool:
    """Root's own file at `path` copied to `dest` (only a plain file); False when there is none."""
    try:
        src = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError):
        return False
    try:
        return _copy_out(src, os.path.basename(path), dest)
    finally:
        os.close(src)


def carry_root_files(copy_root: str, pairs: list[tuple[str, str]]) -> list[str]:
    """Each of root's files as it is today (each pair: today's file, its place in the copy), in the
    copy: copied in (root's, 0600) where it is there today, taken out of the copy where it is not
    (filled again from the carried accounts at the copy's first start). Only into a folder the copy
    has already. Returns the places in the copy that changed."""
    done = []
    for today, path in pairs:
        folder, name = os.path.split(path)
        dfd = _copy_folder(copy_root, folder)
        if dfd is None:
            continue  # the copy keeps these elsewhere, or not at all: it makes its own at its start
        try:
            with tempfile.TemporaryDirectory(prefix="kb-carry-") as tmp:
                here = os.path.join(tmp, name)
                if _read_today(today, here):
                    _put_back(dfd, name, here, None)
                    done.append(path)
                elif dir_fds.lstat_at(dfd, name) is not None:
                    os.unlink(name, dir_fd=dfd)
                    done.append(path)
        finally:
            os.close(dfd)
    return done


def carry_forward(copy_root: str, data_dir: str, keys_dir: str | None = None) -> dict[str, list[str]]:
    """Root, on the staged copy: today's keys it lacks, today's changed passwords, and root's own
    password checks and second steps go into it; passkeys and tokens removed since stay removed."""
    keys_dir = KEYS_DIR if keys_dir is None else keys_dir
    keys = carry_keys(keys_dir, inside(copy_root, keys_dir)) if os.path.isdir(keys_dir) else []
    passwords: list[str] = []
    if data_dir:
        now, rest = _today(os.path.join(data_dir, USERS_DB))
        passwords = carry_passwords(copy_root, data_dir, now, rest) if now else []
        if now:
            carry_root_files(copy_root, _root_files(copy_root, data_dir))
    return {"keys": keys, "passwords": passwords}


def preview(copy_root: str, data_dir: str, keys_dir: str | None = None) -> dict[str, Any]:
    """What making the copy at `copy_root` the main system would put back and keep (read only)."""
    keys_dir = KEYS_DIR if keys_dir is None else keys_dir
    keys = missing_keys(keys_dir, inside(copy_root, keys_dir)) if os.path.isdir(keys_dir) else []
    try:
        then = accounts(inside(copy_root, os.path.join(data_dir, USERS_DB))) if data_dir else {}
        now = accounts(os.path.join(data_dir, USERS_DB)) if data_dir else {}
    except NotPlain:
        then = now = {}  # making it permanent refuses such a copy (carry_passwords)
    return {"accounts": changes(then, now) if then and now else None, "keys": keys}
