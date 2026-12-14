"""Who may make virtual machines: the Virtual Machines Settings switch "Make new machines"
(Administrators, or Adults too). It is a switch of the VM app, not a role: nobody's role changes.

With "Adults" chosen, a person signed in with any role but a kid's, a guest's or an auditor's gets
the rights the create route asks for (GRANT) for as long as the switch stays on; turning it back to
"Administrators" takes them away at the next request. API tokens and tickets keep exactly the scopes
they were made with. The setting lives in vm_household.json (backend/services/vm_household.py
writes it and checks every value); it is read here, below the services, at most once a second.
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import read_json

NOT_ADULTS = ("kid", "guest", "auditor")
GRANT = ("vms:read", "vms:manage")
_CACHE: dict[str, Any] = {"at": float("-inf"), "adults": False}
RECHECK = 1.0
PATH = os.path.join(DATA_DIR, "vm_household.json")  # vm_household.PATH


def adults_make(now: float | None = None) -> bool:
    """True when adults may make machines (the household's "makers" is "adults")."""
    at = time.monotonic() if now is None else now
    if at - _CACHE["at"] < RECHECK:
        return bool(_CACHE["adults"])
    raw = read_json(PATH, {})
    _CACHE.update(at=at, adults=isinstance(raw, dict) and raw.get("makers") == "adults")
    return bool(_CACHE["adults"])


def forget() -> None:
    """The next request reads the switch again (after the Settings page changed it)."""
    _CACHE["at"] = float("-inf")


def widen(sess: dict[str, Any] | None) -> dict[str, Any] | None:
    """A person's sign-in session with the machine makers' rights added while the switch says adults
    make machines too; any other session as it is."""
    if not sess or sess.get("is_api_token") or sess.get("is_system"):
        return sess
    if str(sess.get("role_id") or "") in NOT_ADULTS or not adults_make():
        return sess
    scopes = list(sess.get("scopes") or [])
    missing = [s for s in GRANT if s not in scopes and "*" not in scopes]
    if not missing:
        return sess
    return {**sess, "scopes": scopes + missing}
