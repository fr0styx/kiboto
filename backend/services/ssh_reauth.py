"""The password and code check behind an SSH-key ticket (E5), run by the host door as the data
folder's own user, never as root: reading the accounts database as root could leave its journal
files owned by root, which the web process then can't write.

Run as `python -m backend.services.ssh_reauth`, the request ({"user_id", "password", "code"}) on
stdin; it prints "yes" when the password is the person's, their account may change the machine's
settings, and the code is right when their account has one, else "no". Anything else (no answer,
another exit code) means the check did not run, never a wrong password. Nothing is written: a recovery code is
only checked here, and the web process uses it up after."""

from __future__ import annotations

import json
import sys
from typing import Any


def check(user_id: str, password: str, code: str = "") -> bool:
    from backend.auth import has_scope
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_id, get_user_mfa

    user = get_user_by_id(user_id) if user_id else None
    if not user or str(user.get("status") or "active") != "active":
        return False
    if not has_scope(list(user.get("scopes") or []), "system:config"):
        return False
    if not password or not verify_password(password, user.get("password_hash", "")):
        return False
    mfa = get_user_mfa(user_id) or {}
    if not mfa.get("mfa_secret"):
        return True
    return _code_ok(mfa, code.strip(), user_id)


def _code_ok(mfa: dict[str, Any], code: str, user_id: str) -> bool:
    from backend.totp import verify_and_consume_recovery_code, verify_totp_code

    if not code:
        return False
    if verify_totp_code(mfa["mfa_secret"], code, user_id=user_id):
        return True
    ok, _ = verify_and_consume_recovery_code(recovery_hashes(user_id), code)
    return ok


def recovery_hashes(user_id: str) -> list[str]:
    from backend.users_db import users_db_session

    with users_db_session(readonly=True) as conn:
        row = conn.execute("SELECT mfa_recovery_codes_json FROM users WHERE id = ?", (user_id,)).fetchone()
    try:
        hashes = json.loads((row and row["mfa_recovery_codes_json"]) or "[]")
    except ValueError:
        return []
    return [h for h in hashes if isinstance(h, str)] if isinstance(hashes, list) else []


def main() -> int:
    import sqlite3

    from backend import db_crypto

    try:
        req = json.loads(sys.stdin.read(4096) or "{}")
    except ValueError:
        return 2
    if not isinstance(req, dict):
        return 2
    expected = (OSError, ValueError, RuntimeError, LookupError, TypeError, sqlite3.Error, db_crypto.sqlite3.Error)
    try:
        ok = check(str(req.get("user_id") or ""), str(req.get("password") or ""), str(req.get("code") or ""))
    except expected:  # the reason is not printed: it could come from the database, never the password
        return 3
    print("yes" if ok else "no")
    return 0


if __name__ == "__main__":
    sys.exit(main())
