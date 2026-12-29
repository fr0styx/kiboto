"""What a new password must be (SEC-36): long enough, not the default, and not one of the
10,000 most common passwords (backend/resources/common-passwords.txt, from SecLists)."""

from __future__ import annotations

import functools
import os

from backend import config
from backend.errors import SaidText

COMMON_FILE = os.path.join(os.path.dirname(__file__), "resources", "common-passwords.txt")


@functools.lru_cache(maxsize=1)
def _common() -> frozenset[str]:
    try:
        with open(COMMON_FILE, encoding="utf-8") as f:
            return frozenset(line.strip() for line in f if line.strip() and not line.startswith("#"))
    except OSError:
        return frozenset()


def is_common(password: str) -> bool:
    return password.lower() in _common()


def password_problem(password: str) -> str | None:
    """Why this password can't be used, in a sentence; None when it can. The sentence also says
    how it was made (SaidText), so the page shows the reason in the reader's language (OS9-UI-18)."""
    pw = password or ""
    if len(pw) < config.MIN_PASSWORD_LENGTH:
        n = config.MIN_PASSWORD_LENGTH
        return SaidText(f"Password must be at least {n} characters.", "pw_too_short", n=n)
    if pw.lower() == "admin":
        return SaidText("Please choose a password other than the default.", "pw_default")
    if is_common(pw):
        return SaidText(
            "That password is one of the 10,000 most used ones, so it is guessed first. Please choose another.",
            "pw_common",
        )
    # known data leaks, only when an administrator turned that check on (it asks an outside service)
    from backend import leaked_passwords

    return leaked_passwords.problem(pw)


def said_of(problem: str) -> dict:
    """The `text` of a password problem for an error body ({} for a plain sentence)."""
    text = getattr(problem, "text", None)
    return {"text": text} if text else {}
