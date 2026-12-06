"""Kiboto OS: deleting a person needs Kiboto's root service (ADR 0006). Their machine account and
Samba entry are root's to remove, and their chats and search entries sit in encrypted databases
whose key the root service opens. The web process has no root there and can't stand in, so while
the root service does not answer the deletion is refused before anything changes, and the person
is asked to try again in a moment. What a deletion still could not finish (the root service
stopped half-way) is said in the answer and the security log; the root service takes a left-over
machine account out at its next start when it is one Kiboto made (host_door.people_accounts_at_start,
machine_accounts)."""

from __future__ import annotations

from typing import Any

from backend import door, runtime

DOWN = "Kiboto's root service is not answering just now, so nobody was deleted. Try again in a moment."


def refused() -> Any:
    """The answer to send instead of deleting, or None when the deletion may go ahead: off Kiboto
    OS, where the web process has root itself, and while the root service answers."""
    if not runtime.without_root() or door.answers():
        return None
    from backend.errors import error_response, said

    return error_response(503, DOWN, error="root_service_down", text=said("person_delete_door_down"))


def unfinished(username: str, erased: dict[str, Any] | None) -> list[str]:
    """What of a deleted person is still there: each part of their data that could not be erased,
    and on Kiboto OS their machine account when it was not removed."""
    parts = sorted(k for k, v in (erased or {}).items() if isinstance(v, dict) and v.get("error"))
    if runtime.managed_host():
        from backend.services import samba_host

        if samba_host.account_left(username):
            parts.append("machine_account")
    return parts
