"""Kiboto OS: a person's own app that asks for full control of the machine (privileged, the Docker
socket, the host's processes, system folders…) gets its Docker elevation ticket only after an
admin's password, checked by the root service itself (ADR 0006).

The web process asks for a grant with the person's password (and code) and the digests of the
exact create requests it is about to send. The root service checks the password the way it does
for SSH keys (ssh_admin._reauth: against its own copy of the administrators' passwords,
admin_verifiers, never the accounts database), then remembers each digest
for a short while. A ticket for a request that needs a password is signed only for a digest
granted, once. Wrong passwords are counted per account here too, so a web process that has been
taken over cannot try passwords through the root service faster than the sign-in page allows."""

from __future__ import annotations

import re
import threading
import time
from typing import Any

from backend.config import logger

GRANT_SECONDS = 900  # long enough for a stack's image downloads before its containers are made
MAX_DIGESTS = 20
TRIES = 5  # wrong passwords before the account waits
WAIT_SECONDS = 900
_DIGEST = re.compile(r"[0-9a-f]{64}")

_lock = threading.Lock()
_grants: dict[str, tuple[str, float]] = {}  # digest -> (user id, until)
_failures: dict[str, list[float]] = {}  # user id -> times of wrong passwords


def _forget_old(now: float) -> None:
    for digest, (_user, until) in list(_grants.items()):
        if until < now:
            _grants.pop(digest, None)
    for user, times in list(_failures.items()):
        kept = [t for t in times if now - t < WAIT_SECONDS]
        if kept:
            _failures[user] = kept
        else:
            _failures.pop(user, None)


def grant_here(user_id: str, password: str, code: str = "", digests: list[Any] | None = None) -> dict[str, Any]:
    """Root: the digests may be signed once each within GRANT_SECONDS, when the password (and the
    code, where the account has one) is an admin's. PermissionError otherwise."""
    from backend.services import ssh_admin

    wanted = [str(d) for d in digests or []]
    if not wanted or len(wanted) > MAX_DIGESTS or not all(_DIGEST.fullmatch(d) for d in wanted):
        raise ValueError("Name the requests to allow by their digests (at most 20).")
    if not user_id:
        raise ValueError("Say whose password it is.")
    now = time.time()
    with _lock:
        _forget_old(now)
        if len(_failures.get(user_id, [])) >= TRIES:
            raise PermissionError("Too many wrong passwords: wait a few minutes, then try again.")
    if not ssh_admin._reauth(user_id, password, code):
        with _lock:
            _failures.setdefault(user_id, []).append(time.time())
        logger.warning("[Door] A wrong password was given to allow an app full control (account %s)", user_id)
        raise PermissionError("The password or the code is not right.")
    with _lock:
        _failures.pop(user_id, None)
        for d in wanted:
            _grants[d] = (user_id, now + GRANT_SECONDS)
    logger.warning("[Door] %s allowed full control of the machine for %d request(s)", user_id, len(wanted))
    return {"granted": len(wanted), "seconds": GRANT_SECONDS}


def use(digest: str) -> str:
    """The account that allowed this exact request, used up here; '' when none did (or it ran out)."""
    now = time.time()
    with _lock:
        _forget_old(now)
        user, until = _grants.pop(str(digest), ("", 0.0))
    return user if until >= now else ""


def clear() -> None:
    """Tests: nothing granted, nothing counted."""
    with _lock:
        _grants.clear()
        _failures.clear()
