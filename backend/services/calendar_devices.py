"""Phone passwords: calendar-only passwords a phone signs in to /dav/ with (ADR 0026).

A phone password is a row of the API-token table (users_db.api_tokens) with the one scope
"calendar:dav", so it is listed with the person's other ways in and goes with the account. Its form
is not an API token's ("zat_…"): sixteen lower-case letters in four groups, typed on a phone once,
so it never opens the API, and the account password never opens /dav/. Only a hash is kept. A new
account password removes them all (users_db.update_user_password), and so does "Lost phone" with its
sign-out (lost_device.carry_out): the person's phones ask again.

Music players get phone passwords of their own, made the same way with the one scope "music:subsonic"
(MUSIC_SCOPE, services/music_phones.py): each function takes the scope it works on, calendars by
default, and never touches the other kind. Since music-6 a music player that speaks OpenSubsonic's
apiKeyAuthentication gets a music key instead (MUSIC_KEY_SCOPE "music:apikey"): a long random key
("kbm_" and 43 characters, pasted or scanned, never typed), signed in with alone (no user name), kept
only as a hash like the others, listed, removable and gone with them (make_key, check_key).

    make(user_id, name)          -> (password shown once, its row)
    listing(user_id)             -> the person's phone passwords, newest first (no secret)
    remove(user_id, token_id)    -> whether one of theirs went
    remove_all(user_id)          -> the names of the ones that went
    check(username, password)    -> who signs in, or None
    make_key(user_id, name)      -> (music key shown once, its row)
    check_key(key)               -> who signs in with a music key, or None
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
import uuid
from typing import Any

from backend.users_db import MUSIC_KEY_SCOPE, MUSIC_PHONE_SCOPE, PHONE_SCOPE, TOKEN_MAX_DAYS, users_db_session

SCOPE = PHONE_SCOPE
MUSIC_SCOPE = MUSIC_PHONE_SCOPE
KEY_SCOPE = MUSIC_KEY_SCOPE
KEY_START = "kbm_"  # a music key's first letters: never an API token's "zat_", so it opens nothing else
KEY_LEN = 4 + 43  # KEY_START and 32 random bytes in URL-safe base64
LETTERS = "abcdefghijkmnpqrstuvwxyz"  # no l or o: they read as 1 and 0 on a phone's keyboard
GROUPS, GROUP_LEN = 4, 4
MAX_PER_PERSON = 20
_DAY = 86400.0


def _canonical(password: str) -> str:
    """The letters of a typed phone password: dashes and spaces left out, any case."""
    return "".join(ch for ch in str(password or "").lower() if ch not in "- ")


canonical = _canonical  # the music server keeps these letters (music_phones.py)


def _hash(canonical: str) -> str:
    return hashlib.sha256(("kiboto-calendar-device:" + canonical).encode("utf-8")).hexdigest()


def _well_formed(canonical: str) -> bool:
    return len(canonical) == GROUPS * GROUP_LEN and all(ch in LETTERS for ch in canonical)


def new_password() -> str:
    letters = "".join(secrets.choice(LETTERS) for _ in range(GROUPS * GROUP_LEN))
    return "-".join(letters[i : i + GROUP_LEN] for i in range(0, len(letters), GROUP_LEN))


def _is_device(scopes_json: Any, scope: str = SCOPE) -> bool:
    try:
        return json.loads(scopes_json or "[]") == [scope]
    except (TypeError, ValueError):
        return False


def _key_hash(key: str) -> str:
    return hashlib.sha256(("kiboto-music-key:" + key).encode("utf-8")).hexdigest()


def make(user_id: str, name: str, db_path: str | None = None, scope: str = SCOPE) -> tuple[str, dict[str, Any]]:
    """A new phone password for the person, shown this once. At most MAX_PER_PERSON each."""
    password = new_password()
    row = _add(user_id, name, _hash(_canonical(password)), password[:4] + "-…-" + password[-4:], db_path, scope)
    return password, row


def make_key(user_id: str, name: str, db_path: str | None = None) -> tuple[str, dict[str, Any]]:
    """A new music key for one player (OpenSubsonic apiKeyAuthentication), shown this once; only its
    hash is kept. At most MAX_PER_PERSON each."""
    key = KEY_START + secrets.token_urlsafe(32)
    row = _add(user_id, name, _key_hash(key), key[:8] + "…" + key[-4:], db_path, KEY_SCOPE)
    return key, row


def _add(user_id: str, name: str, digest: str, masked: str, db_path: str | None, scope: str) -> dict[str, Any]:
    name = " ".join(str(name or "").split())[:64]
    if not name:
        raise ValueError("Give the phone a name.")
    if len(listing(user_id, db_path, scope)) >= MAX_PER_PERSON:
        raise ValueError(f"At most {MAX_PER_PERSON} phone passwords each. Remove one you no longer use first.")
    now = time.time()
    row = {
        "token_id": str(uuid.uuid4()),
        "name": name,
        "masked_token": masked,
        "created_at": now,
        "expires_at": now + TOKEN_MAX_DAYS * _DAY,
    }
    with users_db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO api_tokens (
                token_id, user_id, name, token_hash, masked_token, scopes_json,
                created_at, expires_at, folders_json, lifetime_days
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', ?)
            """,
            (
                row["token_id"],
                user_id,
                name,
                digest,
                row["masked_token"],
                json.dumps([scope]),
                now,
                row["expires_at"],
                TOKEN_MAX_DAYS,
            ),
        )
    return row


def listing(user_id: str, db_path: str | None = None, scope: str = SCOPE) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT token_id, name, masked_token, scopes_json, created_at, expires_at, last_used_at, last_used_ip
            FROM api_tokens WHERE user_id = ? ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    out = []
    for r in rows:
        if _is_device(r["scopes_json"], scope):
            item = {k: r[k] for k in ("token_id", "name", "masked_token", "created_at", "expires_at", "last_used_at")}
            item["last_used_ip"] = r["last_used_ip"] or ""
            out.append(item)
    return out


def remove(user_id: str, token_id: str, db_path: str | None = None, scope: str = SCOPE) -> bool:
    """Removes one of the person's phone passwords (never another kind of token)."""
    with users_db_session(db_path) as conn:
        res = conn.execute(
            "DELETE FROM api_tokens WHERE token_id = ? AND user_id = ? AND scopes_json = ?",
            (str(token_id), user_id, json.dumps([scope])),
        )
        return (res.rowcount or 0) > 0


def remove_all(user_id: str, db_path: str | None = None, scope: str = SCOPE) -> list[str]:
    """Removes every one of the person's phone passwords (never another kind of token); their names."""
    args = (str(user_id), json.dumps([scope]))
    with users_db_session(db_path) as conn:
        rows = conn.execute("SELECT name FROM api_tokens WHERE user_id = ? AND scopes_json = ?", args).fetchall()
        conn.execute("DELETE FROM api_tokens WHERE user_id = ? AND scopes_json = ?", args)
    return [str(r["name"] or "") for r in rows]


def check(
    username: str, password: str, db_path: str | None = None, now: float | None = None, scope: str = SCOPE
) -> dict[str, Any] | None:
    """The person a phone signs in as: their user name (any case) and one of their phone passwords
    that has not ended. None for anything else: the account password, an API token, a removed or
    ended phone password, a disabled account or a guest. Sign-in hours are not asked (decision 7)."""
    canonical = _canonical(password)
    if not username or not _well_formed(canonical):
        return None
    person = _by_hash(_hash(canonical), scope, db_path, now)
    if person is None or str(person["username"]).casefold() != str(username).strip().casefold():
        return None
    return person


def check_key(key: str, db_path: str | None = None, now: float | None = None) -> dict[str, Any] | None:
    """The person a player signs in as with a music key alone: one of their music keys that has not
    ended, from an active account that is no guest. None for anything else (a phone password, an API
    token, a removed or ended key)."""
    key = str(key or "")
    if len(key) != KEY_LEN or not key.startswith(KEY_START):
        return None
    return _by_hash(_key_hash(key), KEY_SCOPE, db_path, now)


def _by_hash(digest: str, scope: str, db_path: str | None, now: float | None) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    try:
        with users_db_session(db_path, readonly=True) as conn:
            row = conn.execute(
                """
                SELECT t.token_id, t.user_id, t.scopes_json, t.expires_at, t.lifetime_days,
                       u.username, u.status, u.role_id, r.scopes_json AS role_scopes_json
                FROM api_tokens t
                JOIN users u ON t.user_id = u.id
                LEFT JOIN roles r ON u.role_id = r.id
                WHERE t.token_hash = ?
                """,
                (digest,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row or not _is_device(row["scopes_json"], scope) or row["status"] != "active" or row["role_id"] == "guest":
        return None
    if row["expires_at"] and float(row["expires_at"]) <= now:
        return None
    try:
        role_scopes = json.loads(row["role_scopes_json"] or "[]")
    except ValueError:
        role_scopes = []
    return {
        "token_id": row["token_id"],
        "user_id": row["user_id"],
        "username": row["username"],
        "role_id": row["role_id"],
        "role_scopes": role_scopes if isinstance(role_scopes, list) else [],
        "expires_at": row["expires_at"],
        "lifetime_days": row["lifetime_days"] or TOKEN_MAX_DAYS,
    }
