"""Who sees which camera of the Cameras window (mkt-n), apart from cameras.py so the alerts
(notifications.py) can ask without importing the apps' code.

Owner, 15 Dec 2026: administrators (system:config) see every camera; anyone else only the cameras an
administrator picked them for, one by one (nobody by default; a kid or a guest only when picked);
helpers never. Kept in data/cameras.json: {"picks": {camera: [usernames]}}.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

NOT_VIEWERS = ("helper",)  # never sees a camera, whatever is picked
CAMERA_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


# --- what Kiboto keeps -----------------------------------------------------------------------------


def _file() -> str:
    return os.path.join(config.DATA_DIR, "cameras.json")


def picks() -> dict[str, list[str]]:
    """{camera: the people an administrator picked for it}; administrators are never listed."""
    data = read_json(_file(), {})
    raw = data.get("picks") if isinstance(data, dict) else None
    out: dict[str, list[str]] = {}
    for cam, names in (raw or {}).items() if isinstance(raw, dict) else ():
        chosen = sorted({str(n).lower() for n in names or [] if isinstance(n, str) and n})
        if CAMERA_NAME.match(str(cam)) and chosen:
            out[str(cam)] = chosen
    return out


def _users() -> dict[str, dict[str, Any]]:
    from backend.users_db import list_users

    return {str(u["username"]).lower(): u for u in list_users() if u.get("username")}


def may_be_viewer(user: dict[str, Any] | None) -> bool:
    """An active account an administrator may pick for a camera (a kid or a guest too; never a helper)."""
    return bool(user) and user.get("status", "active") == "active" and user.get("role_id") not in NOT_VIEWERS


def is_admin(scopes: list[str] | None) -> bool:
    from backend.auth import has_scope

    return has_scope(list(scopes or []), "system:config")


def allowed(username: str, role_id: str, scopes: list[str] | None, status: str = "active") -> set[str] | None:
    """The cameras this person sees: None for every camera (administrators), else the ones an
    administrator picked them for (none by default). Helpers and inactive accounts see none."""
    if status != "active" or role_id in NOT_VIEWERS:
        return set()
    if is_admin(scopes):
        return None
    name = (username or "").lower()
    return {cam for cam, names in picks().items() if name in names}


def may_see_camera(username: str, role_id: str, scopes: list[str] | None, camera: str, status: str = "active") -> bool:
    cams = allowed(username, role_id, scopes, status)
    return cams is None or camera in cams


def may_see(username: str, role_id: str, scopes: list[str] | None, status: str = "active") -> bool:
    """Whether this person sees any camera: administrators, and whoever was picked for one."""
    cams = allowed(username, role_id, scopes, status)
    return cams is None or bool(cams)


def may_get_alert(username: str, camera: str) -> bool:
    """A camera's alert goes only to people who may see that camera (read at every send)."""
    from backend.users_db import get_role, get_user_by_username

    user = get_user_by_username(username) or {}
    role = get_role(str(user.get("role_id") or "")) or {}
    try:
        scopes = json.loads(role.get("scopes_json") or "[]")
    except ValueError:
        scopes = []
    status = str(user.get("status") or "")
    return bool(user) and may_see_camera(username, str(user.get("role_id") or ""), scopes, camera, status)


@json_locked(lambda *a, **k: _file())
def set_picks(chosen: dict[str, list[str]], actor: str = "") -> dict[str, list[str]]:
    """Who sees each camera besides the administrators (an administrator's choice, camera by camera)."""
    users = _users()
    clean: dict[str, list[str]] = {}
    for cam, names in chosen.items():
        if not CAMERA_NAME.match(str(cam)):
            raise ValueError("That is not a camera's name.")
        who = sorted({str(n).lower() for n in names})
        for name in who:
            if not may_be_viewer(users.get(name)):
                raise ValueError(f"{name} can't be picked: only active accounts of the household, never a helper.")
        if who:
            clean[str(cam)] = who
    before = picks()
    atomic_write_json(_file(), {"picks": clean})
    if clean != before:
        _audit(actor, {"before": before, "after": clean})
    return clean


def people_rows() -> list[dict[str, Any]]:
    """The household's accounts an administrator may pick, with the cameras each sees (administrators: all)."""
    from backend.users_db import list_roles

    chosen = picks()
    role_scopes = {r["id"]: r["scopes"] for r in list_roles()}
    rows = []
    for name, u in sorted(_users().items()):
        if not may_be_viewer(u):
            continue
        role_id = str(u.get("role_id") or "")
        rows.append(
            {
                "username": name,
                "display_name": str(u.get("display_name") or ""),
                "admin": is_admin(role_scopes.get(role_id)),
                "kid_or_guest": role_id in ("kid", "guest"),
                "cameras": sorted(cam for cam, names in chosen.items() if name in names),
            }
        )
    return rows


def _audit(actor: str, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event("cameras.picks", "success", actor_username=actor or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the change itself
        logger.debug("[Cameras] could not write the security log", exc_info=True)
