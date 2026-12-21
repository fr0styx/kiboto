"""What Kiboto's sign-in for apps keeps in the users database: only hashes of codes and tokens.

    sso_requests  a sign-in an app asked for, waiting on the "Continue as" page (10 minutes)
    sso_codes     authorization codes (60 s, single use; a replay revokes what the code gave)
    sso_tokens    access tokens (15 minutes)
    sso_grants    refresh tokens, one row per token of a chain; a token used twice ends its chain
    sso_seen      when each person first and last signed in to each app (My account, Apps)
    sso_emails    the e-mail address an administrator entered or the person confirmed with a code

The tables are made the first time they are needed, inside the users database (so a restart keeps
what is in flight). Rows follow their person: removing an account removes them.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from contextlib import contextmanager
from typing import Any

from backend import config

CODE_SECS = 60
REQUEST_SECS = 600
ACCESS_SECS = 900
REFRESH_SLIDE_SECS = 30 * 86400
REFRESH_MAX_SECS = 90 * 86400
MAX_CODES_PER_PERSON = 50
MAX_CHAINS_PER_APP = 20
_made: set[str] = set()
_made_lock = threading.Lock()

_TABLES = """
CREATE TABLE IF NOT EXISTS sso_requests (
    id_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, params_json TEXT NOT NULL,
    csrf_hash TEXT NOT NULL, user_id TEXT DEFAULT '', created_at REAL NOT NULL,
    expires_at REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sso_codes (
    code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redirect_uri TEXT NOT NULL, scope TEXT NOT NULL, nonce TEXT DEFAULT '', challenge TEXT DEFAULT '',
    auth_time REAL NOT NULL, amr TEXT DEFAULT '', created_at REAL NOT NULL, expires_at REAL NOT NULL,
    used_at REAL, chain_id TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sso_codes_user ON sso_codes(user_id);
CREATE TABLE IF NOT EXISTS sso_tokens (
    token_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope TEXT NOT NULL, chain_id TEXT DEFAULT '', code_hash TEXT DEFAULT '',
    created_at REAL NOT NULL, expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sso_tokens_user ON sso_tokens(user_id, client_id);
CREATE TABLE IF NOT EXISTS sso_grants (
    token_hash TEXT PRIMARY KEY, chain_id TEXT NOT NULL, client_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope TEXT NOT NULL, auth_time REAL NOT NULL, amr TEXT DEFAULT '', chain_started REAL NOT NULL,
    created_at REAL NOT NULL, expires_at REAL NOT NULL, used_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sso_grants_chain ON sso_grants(chain_id);
CREATE INDEX IF NOT EXISTS idx_sso_grants_user ON sso_grants(user_id, client_id);
CREATE TABLE IF NOT EXISTS sso_seen (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, client_id TEXT NOT NULL,
    first_at REAL NOT NULL, last_at REAL NOT NULL, PRIMARY KEY (user_id, client_id)
);
CREATE TABLE IF NOT EXISTS sso_emails (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email TEXT DEFAULT '', how TEXT DEFAULT '', at REAL DEFAULT 0,
    pending_email TEXT DEFAULT '', code_hash TEXT DEFAULT '', code_expires REAL DEFAULT 0, tries INTEGER DEFAULT 0
);
"""


def digest(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def new_secret() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


@contextmanager
def _db(readonly: bool = False):
    from backend.users_db import users_db_session

    path = str(getattr(config, "USERS_DB_PATH", ""))
    with _made_lock:
        fresh = path not in _made
    with users_db_session(None, readonly=readonly and not fresh) as conn:
        if fresh:
            conn.executescript(_TABLES)
            with _made_lock:
                _made.add(path)
        yield conn


# --- sign-ins waiting on the "Continue as" page -------------------------------------------------


def put_request(client_id: str, params: dict[str, Any], now: float | None = None) -> tuple[str, str]:
    """Keeps a sign-in an app asked for; returns (its ticket, its CSRF token)."""
    now = time.time() if now is None else now
    ticket, csrf = new_secret(), new_secret()
    with _db() as conn:
        conn.execute("DELETE FROM sso_requests WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO sso_requests (id_hash, client_id, params_json, csrf_hash, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (digest(ticket), client_id, json.dumps(params), digest(csrf), now, now + REQUEST_SECS),
        )
    return ticket, csrf


def get_request(ticket: str, now: float | None = None) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    with _db(readonly=True) as conn:
        row = conn.execute("SELECT * FROM sso_requests WHERE id_hash = ?", (digest(ticket),)).fetchone()
    if not row or row["used"] or row["expires_at"] < now:
        return None
    return {**dict(row), "params": json.loads(row["params_json"])}


def new_csrf(ticket: str, user_id: str) -> str:
    """A fresh CSRF token for the page shown now, bound to the ticket and the person it shows."""
    csrf = new_secret()
    with _db() as conn:
        conn.execute(
            "UPDATE sso_requests SET csrf_hash = ?, user_id = ? WHERE id_hash = ? AND used = 0",
            (digest(csrf), user_id, digest(ticket)),
        )
    return csrf


def take_request(ticket: str, csrf: str, user_id: str, now: float | None = None) -> dict[str, Any] | None:
    """Uses the ticket once: only with its CSRF token and for the person the page was shown to."""
    now = time.time() if now is None else now
    with _db() as conn:
        row = conn.execute("SELECT * FROM sso_requests WHERE id_hash = ?", (digest(ticket),)).fetchone()
        if (
            not row
            or row["used"]
            or row["expires_at"] < now
            or not csrf
            or not secrets.compare_digest(row["csrf_hash"], digest(csrf))
            or row["user_id"] != user_id
        ):
            return None
        done = conn.execute("UPDATE sso_requests SET used = 1 WHERE id_hash = ? AND used = 0", (row["id_hash"],))
        if done.rowcount != 1:
            return None
    return {**dict(row), "params": json.loads(row["params_json"])}


# --- authorization codes ------------------------------------------------------------------------


def put_code(grant: dict[str, Any], now: float | None = None) -> str:
    """A new code for this sign-in (client, person, redirect, scope, nonce, PKCE challenge)."""
    now = time.time() if now is None else now
    code = new_secret()
    with _db() as conn:
        conn.execute("DELETE FROM sso_codes WHERE expires_at < ?", (now - 3600,))
        n = conn.execute(
            "SELECT COUNT(*) FROM sso_codes WHERE user_id = ? AND used_at IS NULL AND expires_at >= ?",
            (grant["user_id"], now),
        ).fetchone()[0]
        if n >= MAX_CODES_PER_PERSON:
            raise RuntimeError("too many sign-ins at once")
        conn.execute(
            "INSERT INTO sso_codes (code_hash, client_id, user_id, redirect_uri, scope, nonce, challenge, auth_time,"
            " amr, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                digest(code),
                grant["client_id"],
                grant["user_id"],
                grant["redirect_uri"],
                grant["scope"],
                grant.get("nonce", ""),
                grant.get("challenge", ""),
                float(grant["auth_time"]),
                grant.get("amr", ""),
                now,
                now + CODE_SECS,
            ),
        )
    return code


def take_code(code: str, now: float | None = None) -> tuple[str, dict[str, Any] | None]:
    """("ok", row) the first time; ("replay", row) when it was used before (the caller revokes what
    it gave); ("expired", None) or ("unknown", None)."""
    now = time.time() if now is None else now
    h = digest(code)
    with _db() as conn:
        row = conn.execute("SELECT * FROM sso_codes WHERE code_hash = ?", (h,)).fetchone()
        if not row:
            return "unknown", None
        if row["used_at"] is not None:
            return "replay", dict(row)
        if row["expires_at"] < now:
            return "expired", None
        done = conn.execute("UPDATE sso_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL", (now, h))
        if done.rowcount != 1:
            return "replay", dict(row)
    return "ok", dict(row)


def code_gave(code_hash: str, chain_id: str) -> None:
    with _db() as conn:
        conn.execute("UPDATE sso_codes SET chain_id = ? WHERE code_hash = ?", (chain_id, code_hash))


def revoke_code_results(row: dict[str, Any]) -> None:
    """A code used a second time: the tokens it gave stop working (RFC 6749 §4.1.2)."""
    with _db() as conn:
        conn.execute("DELETE FROM sso_tokens WHERE code_hash = ?", (row["code_hash"],))
        if row.get("chain_id"):
            conn.execute("DELETE FROM sso_tokens WHERE chain_id = ?", (row["chain_id"],))
            conn.execute("DELETE FROM sso_grants WHERE chain_id = ?", (row["chain_id"],))


# --- access and refresh tokens ------------------------------------------------------------------


def put_access(
    client_id: str, user_id: str, scope: str, chain_id: str = "", code_hash: str = "", now: float | None = None
) -> str:
    now = time.time() if now is None else now
    token = new_secret()
    with _db() as conn:
        conn.execute("DELETE FROM sso_tokens WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO sso_tokens (token_hash, client_id, user_id, scope, chain_id, code_hash, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (digest(token), client_id, user_id, scope, chain_id, code_hash, now, now + ACCESS_SECS),
        )
    return token


def get_access(token: str, now: float | None = None) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    with _db(readonly=True) as conn:
        row = conn.execute("SELECT * FROM sso_tokens WHERE token_hash = ?", (digest(token),)).fetchone()
    return dict(row) if row and row["expires_at"] >= now else None


def put_refresh(
    client_id: str,
    user_id: str,
    scope: str,
    auth_time: float,
    amr: str,
    chain_id: str = "",
    chain_started: float | None = None,
    now: float | None = None,
) -> tuple[str, str]:
    """A refresh token, new or the next of a chain; returns (token, chain id)."""
    now = time.time() if now is None else now
    started = now if chain_started is None else chain_started
    chain = chain_id or new_secret()
    token = new_secret()
    expires = min(now + REFRESH_SLIDE_SECS, started + REFRESH_MAX_SECS)
    with _db() as conn:
        if not chain_id:  # a new chain: keep at most MAX_CHAINS_PER_APP per person and app
            rows = conn.execute(
                "SELECT chain_id, MAX(created_at) AS at FROM sso_grants WHERE user_id = ? AND client_id = ?"
                " GROUP BY chain_id ORDER BY at DESC",
                (user_id, client_id),
            ).fetchall()
            for r in rows[MAX_CHAINS_PER_APP - 1 :]:
                _end_chain(conn, r["chain_id"])
        conn.execute(
            "INSERT INTO sso_grants (token_hash, chain_id, client_id, user_id, scope, auth_time, amr, chain_started,"
            " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (digest(token), chain, client_id, user_id, scope, auth_time, amr, started, now, expires),
        )
    return token, chain


def _end_chain(conn: Any, chain_id: str) -> None:
    conn.execute("DELETE FROM sso_grants WHERE chain_id = ?", (chain_id,))
    conn.execute("DELETE FROM sso_tokens WHERE chain_id = ?", (chain_id,))


def take_refresh(token: str, now: float | None = None) -> tuple[str, dict[str, Any] | None]:
    """("ok", row) and the token is used up; ("reuse", row) when it was used before (its whole chain
    is ended here); ("expired"|"unknown", None)."""
    now = time.time() if now is None else now
    h = digest(token)
    with _db() as conn:
        row = conn.execute("SELECT * FROM sso_grants WHERE token_hash = ?", (h,)).fetchone()
        if not row:
            return "unknown", None
        if row["used_at"] is not None:
            _end_chain(conn, row["chain_id"])
            return "reuse", dict(row)
        if row["expires_at"] < now:
            _end_chain(conn, row["chain_id"])
            return "expired", None
        done = conn.execute("UPDATE sso_grants SET used_at = ? WHERE token_hash = ? AND used_at IS NULL", (now, h))
        if done.rowcount != 1:
            _end_chain(conn, row["chain_id"])
            return "reuse", dict(row)
    return "ok", dict(row)


def find_refresh(token: str) -> dict[str, Any] | None:
    with _db(readonly=True) as conn:
        row = conn.execute("SELECT * FROM sso_grants WHERE token_hash = ?", (digest(token),)).fetchone()
    return dict(row) if row else None


def end_chain(chain_id: str) -> None:
    with _db() as conn:
        _end_chain(conn, chain_id)


def drop_access(token: str) -> int:
    with _db() as conn:
        return conn.execute("DELETE FROM sso_tokens WHERE token_hash = ?", (digest(token),)).rowcount


def revoke_person(user_id: str, client_id: str = "") -> int:
    """Ends a person's refresh and access tokens (for one app, or all). Returns the refresh tokens ended."""
    with _db() as conn:
        if client_id:
            n = conn.execute(
                "DELETE FROM sso_grants WHERE user_id = ? AND client_id = ?", (user_id, client_id)
            ).rowcount
            conn.execute("DELETE FROM sso_tokens WHERE user_id = ? AND client_id = ?", (user_id, client_id))
            conn.execute("DELETE FROM sso_codes WHERE user_id = ? AND client_id = ?", (user_id, client_id))
        else:
            n = conn.execute("DELETE FROM sso_grants WHERE user_id = ?", (user_id,)).rowcount
            conn.execute("DELETE FROM sso_tokens WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM sso_codes WHERE user_id = ?", (user_id,))
    return n


def revoke_client(client_id: str) -> None:
    """A client removed: everything it was given goes, and who used it."""
    with _db() as conn:
        for table in ("sso_grants", "sso_tokens", "sso_codes", "sso_seen", "sso_requests"):
            conn.execute(f"DELETE FROM {table} WHERE client_id = ?", (client_id,))  # noqa: S608 (fixed table names)


# --- who signed in to what ----------------------------------------------------------------------


def seen(user_id: str, client_id: str, now: float | None = None) -> bool:
    """Notes a sign-in; True when it is the person's first to this app."""
    now = time.time() if now is None else now
    with _db() as conn:
        done = conn.execute(
            "UPDATE sso_seen SET last_at = ? WHERE user_id = ? AND client_id = ?", (now, user_id, client_id)
        )
        if done.rowcount:
            return False
        conn.execute(
            "INSERT INTO sso_seen (user_id, client_id, first_at, last_at) VALUES (?, ?, ?, ?)",
            (user_id, client_id, now, now),
        )
    return True


def apps_of(user_id: str, now: float | None = None) -> list[dict[str, Any]]:
    """The apps a person signed in to: when first and last, and whether an app may still renew."""
    now = time.time() if now is None else now
    with _db(readonly=True) as conn:
        rows = conn.execute("SELECT * FROM sso_seen WHERE user_id = ? ORDER BY last_at DESC", (user_id,)).fetchall()
        kept = {
            r["client_id"]
            for r in conn.execute(
                "SELECT DISTINCT client_id FROM sso_grants WHERE user_id = ? AND used_at IS NULL AND expires_at >= ?",
                (user_id, now),
            ).fetchall()
        }
    return [
        {
            "client_id": r["client_id"],
            "first_at": r["first_at"],
            "last_at": r["last_at"],
            "kept": r["client_id"] in kept,
        }
        for r in rows
    ]


# --- e-mail addresses apps may be told ----------------------------------------------------------


def email_record(user_id: str) -> dict[str, Any]:
    with _db(readonly=True) as conn:
        row = conn.execute("SELECT * FROM sso_emails WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else {}


def note_email(user_id: str, email: str, how: str, now: float | None = None) -> None:
    """An address an administrator entered ("admin") or the person confirmed ("confirmed")."""
    now = time.time() if now is None else now
    with _db() as conn:
        conn.execute(
            "INSERT INTO sso_emails (user_id, email, how, at) VALUES (?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET"
            " email = excluded.email, how = excluded.how, at = excluded.at, pending_email = '', code_hash = '',"
            " code_expires = 0, tries = 0",
            (user_id, str(email).strip().lower(), how, now),
        )


def put_email_code(user_id: str, email: str, code: str, secs: float, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with _db() as conn:
        conn.execute(
            "INSERT INTO sso_emails (user_id, pending_email, code_hash, code_expires, tries) VALUES (?, ?, ?, ?, 0)"
            " ON CONFLICT(user_id) DO UPDATE SET pending_email = excluded.pending_email,"
            " code_hash = excluded.code_hash, code_expires = excluded.code_expires, tries = 0",
            (user_id, str(email).strip().lower(), digest(code), now + secs),
        )


def try_email_code(user_id: str, email: str, code: str, max_tries: int, now: float | None = None) -> str:
    """ "ok" (the address is confirmed now), "wrong", "expired" (or none sent) or "tries" (too many)."""
    now = time.time() if now is None else now
    with _db() as conn:
        row = conn.execute("SELECT * FROM sso_emails WHERE user_id = ?", (user_id,)).fetchone()
        if not row or not row["code_hash"] or row["code_expires"] < now:
            return "expired"
        if row["pending_email"] != str(email).strip().lower():
            return "expired"  # the address changed after the code was sent
        if row["tries"] >= max_tries:
            return "tries"
        if not secrets.compare_digest(row["code_hash"], digest(code)):
            conn.execute("UPDATE sso_emails SET tries = tries + 1 WHERE user_id = ?", (user_id,))
            return "wrong"
    note_email(user_id, email, "confirmed", now)
    return "ok"


def forget_made() -> None:
    """Tests that start a new users database."""
    with _made_lock:
        _made.clear()
