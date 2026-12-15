"""My account: the signed-in person changes their own display name and e-mail address.

Adults change both; a new e-mail address takes their current password (wrong guesses count like
every other password check). Kids change their display name only, guests change nothing. The
sign-in name stays an administrator's (Users & roles), and so does anyone else's account.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from backend.auth import is_person_session
from backend.errors import error_response
from backend.users_db import EMAIL_TAKEN, email_taken, log_security_event, update_user_profile

router = APIRouter(tags=["Authentication & Security"])

NAME_MAX = 64
# roles whose own e-mail address is not theirs to change; roles that change nothing of their own
NO_EMAIL = ("kid",)
NO_CHANGES = ("guest",)
_EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@.][^\s@]{0,252}\.[^\s@.]{2,63}$")
# writing-direction controls can make a name show as something else (U+202E turns it around)
_DIRECTION = {"؜", "‎", "‏", *(chr(c) for c in range(0x202A, 0x202F)), *map(chr, range(0x2066, 0x206A))}


class MyProfile(BaseModel):
    display_name: str = Field(max_length=256)
    email: str | None = Field(default=None, max_length=320)
    current_password: str | None = Field(default=None, max_length=1024)  # gitleaks:allow (a field name)


def name_problem(name: str) -> str:
    """Why a display name is refused ("" when it is fine): 1 to NAME_MAX characters once trimmed,
    no control or writing-direction characters."""
    if not name:
        return "Enter a name."
    if len(name) > NAME_MAX:
        return f"A name is at most {NAME_MAX} characters."
    if any(unicodedata.category(ch) == "Cc" or ch in _DIRECTION for ch in name):
        return "A name can't hold control characters."
    return ""


def email_ok(email: str) -> bool:
    """An address of the usual shape (or "" for none)."""
    return email == "" or (len(email) <= 254 and bool(_EMAIL.match(email)))


def _refused_email(user: dict[str, Any], email: str) -> Any:
    if user.get("role_id") in NO_EMAIL:
        return error_response(403, "Ask an adult in the household to change your e-mail address.", error="kid_email")
    if not email_ok(email):
        return error_response(400, "This doesn't look like an e-mail address.", error="bad_email")
    if email_taken(email, str(user.get("id") or "")):  # one address names one person (A11-SEC-9)
        return error_response(409, EMAIL_TAKEN, error="email_taken")
    return None


async def _password_refused(request: Request, user: dict[str, Any], password: str) -> Any:
    """None when the current password is right; else the refusal (a wrong one counts toward the lock)."""
    from backend.api.auth import clear_failures, lockout_remaining, rate_limited, recheck_signin, register_failure

    key = f"profile:{user['id']}"
    wait = lockout_remaining(key)
    if wait > 0:
        return rate_limited(wait)
    if not await recheck_signin(user, password):
        register_failure(key, is_ip=False)
        return error_response(
            403, "Enter your current password to change your e-mail address.", error="invalid_credentials"
        )
    clear_failures(key)
    return None


@router.put("/auth/me/profile")
async def update_my_profile(data: MyProfile, request: Request) -> Any:
    """The signed-in person's own display name and e-mail address (the e-mail with their current password)."""
    from backend.api.auth import authenticated_user, client_ip

    user = authenticated_user(request)
    if not user:
        return error_response(401, "Sign in first.", error="unauthorized")
    if not is_person_session(user):
        return error_response(403, "Change your profile while signed in to Kiboto.", error="session_required")
    if user.get("role_id") in NO_CHANGES:
        return error_response(403, "A guest account can't change its profile.", error="guest")
    name = data.display_name.strip()
    problem = name_problem(name)
    if problem:
        return error_response(400, problem, error="bad_name")
    email = None if data.email is None else data.email.strip()
    if email == (user.get("email") or ""):
        email = None  # unchanged: no password needed
    if email is not None:
        refused = _refused_email(user, email) or await _password_refused(request, user, data.current_password or "")
        if refused is not None:
            return refused
    changed = [
        k
        for k, v in (("display_name", name if name != user.get("display_name") else None), ("email", email))
        if v is not None
    ]
    if changed:
        update_user_profile(user["id"], display_name=name if "display_name" in changed else None, email=email)
        log_security_event(
            "user.profile.changed",
            "success",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=client_ip(request),
            details={"fields": changed},
        )
    return {
        "status": "ok",
        "changed": changed,
        "display_name": name,
        "email": email if email is not None else (user.get("email") or ""),
    }
