"""Once, at the upgrade to the Cameras app (mkt-n): camera alerts move to the administrators' own
Notification Center settings.

Before, Frigate's camera alerts went to the household's shared channels (its phones, e-mail, ntfy),
which administrators read. Now a camera's alert goes only to people who may see that camera, through
their own choices (notifications.py), so on an install where camera alerts were on and the shared
channels could carry them, each active administrator (who sees every camera) gets the Cameras row
of their Notification Center turned on (bell and phone). An administrator who never saved choices
already gets them by default; nobody else is changed. One line in the security log (Activity) says
so. A marker keeps it to one run; where camera alerts were off nothing changes.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json


def _marker() -> str:
    return os.path.join(config.DATA_DIR, "notif_cameras_moved.json")


def were_on() -> bool:
    """Camera alerts were on and the household's shared channels could carry them."""
    frigate = read_json(os.path.join(config.DATA_DIR, "frigate_events.json"), {})
    shared = read_json(os.path.join(config.DATA_DIR, "notifications.json"), {})
    frigate = frigate if isinstance(frigate, dict) else {}
    shared = shared if isinstance(shared, dict) else {}
    return bool(frigate.get("enabled")) and bool(shared.get("enabled") or shared.get("push_enabled", True))


def cameras_row_on(prefs: dict[str, Any]) -> bool:
    """The Cameras row's bell and phone ticked in saved choices; True when it changed. Choices nobody
    saved (or only seeded) stay as they are: an administrator gets camera alerts by default."""
    notif = prefs.get("notif")
    if not isinstance(notif, dict) or notif.get("seeded"):
        return False
    apps = notif.get("apps")
    if not isinstance(apps, dict):
        apps = notif["apps"] = {}
    row = apps.get("cameras")
    old: dict[str, Any] = dict(row) if isinstance(row, dict) else {}
    new = {**old, "bell": True, "phone": True}
    if new == old:
        return False
    apps["cameras"] = new
    return True


def move(db_path: str | None = None) -> list[str]:
    """Turns the Cameras row on for each active administrator; the administrators' names."""
    from backend.services.camera_access import is_admin
    from backend.users_db import list_roles, update_user_profile, users_db_session

    scopes = {r["id"]: r["scopes"] for r in list_roles(db_path)}
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute("SELECT id, username, role_id, status, preferences_json FROM users").fetchall()
    admins = []
    for row in rows:
        if row["status"] != "active" or not is_admin(scopes.get(str(row["role_id"] or ""))):
            continue
        admins.append(str(row["username"]))
        try:
            prefs = json.loads(row["preferences_json"] or "{}")
        except ValueError:
            continue
        if isinstance(prefs, dict) and cameras_row_on(prefs):
            update_user_profile(row["id"], preferences=prefs, db_path=db_path)
    return sorted(admins)


def move_once(db_path: str | None = None) -> list[str]:
    """At start: the move above where camera alerts were on, unless this install did it already."""
    if os.path.exists(_marker()):
        return []
    admins = move(db_path) if were_on() else []
    atomic_write_json(_marker(), {"at": time.time(), "admins": admins})
    if admins:
        from backend.users_db import log_security_event

        try:
            log_security_event("cameras.alerts_moved", "success", details={"admins": admins}, db_path=db_path)
        except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the move itself
            logger.debug("[Cameras] could not write the security log", exc_info=True)
        logger.info("[Cameras] camera alerts moved to the own notifications of %s administrators", len(admins))
    return admins
