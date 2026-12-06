"""Kiboto OS: the web process tells the root service about a change to someone's second sign-in
step (admin_second_steps keeps root's own copy). Kept apart from that module, which reads the
accounts database for the root service, so the accounts database can tell a used recovery code
here without importing it back."""

from __future__ import annotations

from typing import Any

from backend import door, runtime
from backend.config import logger

_ARGS = ("secret", "codes", "code", "current_code", "password", "actor_id")


def call(change: str, user_id: str, **kw: Any) -> bool:
    """accounts.second_step in the root service; False off Kiboto OS. Its refusal comes back as the
    same kind of error (PermissionError for a wrong password or code)."""
    if not runtime.managed_host():
        return False
    if not door.available():
        raise RuntimeError(door.DOWN)
    args: dict[str, Any] = {k: ([] if k == "codes" else "") for k in _ARGS}
    args.update({k: v for k, v in kw.items() if k in args and v is not None})
    try:
        door.call("accounts.second_step", change=change, user_id=user_id, **args)
    except door.DoorError as e:
        raise e.as_error() from None
    return True


def note_used(user_id: str, code: str) -> None:
    """A recovery code used to sign in is taken out of the root service's copy too. Best effort: the
    sign-in does not wait on it; a root service that did not take it is said in the log."""
    if not code or not runtime.managed_host():
        return
    try:
        call("used", user_id, code=code)
    except (OSError, PermissionError, RuntimeError, ValueError) as e:
        logger.warning("[Auth] The root service did not take a used recovery code out of its copy: %s", e)


def note_gone(user_id: str) -> None:
    """A deleted account's entry, secret and all, is taken out of the root service's copy. Best
    effort: the deletion is done already; what the root service did not take out goes at its next
    start (admin_second_steps.tidy_here)."""
    if not user_id or not runtime.managed_host():
        return
    try:
        call("gone", user_id)
    except (OSError, PermissionError, RuntimeError, ValueError) as e:
        logger.warning("[Users] The root service did not take a deleted account out of its copy: %s", e)
