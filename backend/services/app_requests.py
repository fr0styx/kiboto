"""Ask to install: an adult who may not install apps asks for one; whoever installs apps decides.

Administrators and App managers install apps themselves. Any other adult (an account that may see
the system, which kids and guests may not) asks instead: the request names the app, who asked, when
and an optional note, and the household is told through the usual alerts (an entry that leads to
App Center, a push to phones, the channels set up). Whoever approves installs the app with their
own rights, through the normal install; a decline is told to the person who asked. One open request
per app and person; an open request no one answered goes after REQUEST_DAYS.
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json

REQUESTS_FILE = os.path.join(DATA_DIR, "app_requests.json")
REQUEST_DAYS = 30
KEEP_DECIDED_DAYS = 30
MAX_NOTE = 300
MAX_REQUESTS = 500
STATES = ("open", "approved", "declined")


class RequestError(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def _path() -> str:
    return REQUESTS_FILE  # read at call time: tests point it elsewhere


def _alive(r: dict[str, Any], now: float) -> bool:
    """An open request lives REQUEST_DAYS; a decided one is kept a while so the asker sees it."""
    at = float(r.get("decided_at") or r.get("at") or 0)
    days = REQUEST_DAYS if r.get("status") == "open" else KEEP_DECIDED_DAYS
    return now - at < days * 86400


def _read(now: float | None = None) -> list[dict[str, Any]]:
    now = time.time() if now is None else now
    data = read_json(_path(), {})
    items = data.get("requests") if isinstance(data, dict) else None
    items = items if isinstance(items, list) else []
    return [r for r in items if isinstance(r, dict) and r.get("status") in STATES and _alive(r, now)]


def _write(items: list[dict[str, Any]]) -> None:
    atomic_write_json(_path(), {"requests": items[-MAX_REQUESTS:]})


def _public(r: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "app_id", "app_name", "who", "at", "note", "status", "decided_by", "decided_at")
    return {k: r.get(k) for k in keys}


def askable() -> list[dict[str, Any]]:
    """The catalog's apps as an adult who asks sees them: name, a line about it and its category;
    nothing about images, ports or folders."""
    from backend.services.app_catalog import get_all_catalog_apps, normalize_category

    out = []
    for a in get_all_catalog_apps():
        if not a.get("id") or a.get("source_id") == "sideload":
            continue
        out.append(
            {
                "id": str(a["id"]),
                "name": str(a.get("name") or a["id"]),
                "description": str(a.get("description") or "")[:300],
                "category": normalize_category(a.get("category")),
            }
        )
    return sorted(out, key=lambda a: a["name"].lower())


def _app_name(app_id: str) -> str:
    from backend.services.app_catalog import get_catalog_app

    app = get_catalog_app(app_id)
    if not app:
        raise RequestError(404, "app_request_no_app", "There is no app of that name in the catalog.")
    return str(app.get("name") or app_id)


def mine(username: str) -> list[dict[str, Any]]:
    """The person's own requests, newest first (open, and decided ones of the last days)."""
    return [_public(r) for r in reversed(_read()) if r.get("who") == username]


def open_requests() -> list[dict[str, Any]]:
    """Requests waiting for an answer, oldest first."""
    return [_public(r) for r in _read() if r.get("status") == "open"]


def _tell_household(r: dict[str, Any]) -> None:
    from backend.services.notifications import alert_text, send_notification

    who, app = str(r["who"]), str(r["app_name"])
    try:
        send_notification(
            f"{who} asks for {app}",
            f"{who} would like {app} on this NAS. Approve or decline it in App Center.",
            level="info",
            event_type="general",
            dedup_key=f"app_ask:{r['id']}",
            text=alert_text("app_ask", who=who, app=app),
        )
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Apps] the household could not be told about a request", exc_info=True)


def _tell_asker(r: dict[str, Any]) -> None:
    from backend.services.notifications import alert_text, notify_person

    app, by = str(r["app_name"]), str(r.get("decided_by") or "")
    if r["status"] == "approved":
        title, msg, key = f"{app} is being installed", f"{by} said yes and is installing {app}.", "app_ask_yes"
    else:
        title, msg, key = f"{app} will not be installed", f"{by} said no to {app} for now.", "app_ask_no"
    try:
        notify_person(str(r["who"]), title, msg, level="info", text=alert_text(key, app=app, by=by))
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Apps] the person who asked could not be told", exc_info=True)


@json_locked(lambda *a, **k: _path())
def ask(username: str, app_id: str, note: str = "") -> dict[str, Any]:
    """Records a request and tells the household. 409 when this person has one open for the app."""
    if not username:
        raise RequestError(403, "app_request_people_only", "Only a person signed in to Kiboto can ask for an app.")
    from backend.services.app_center_prefs import others_may_ask

    if not others_may_ask():
        raise RequestError(403, "app_request_off", "Asking for apps is turned off in App Center's Settings.")
    name = _app_name(app_id)
    now = time.time()
    items = _read(now)
    if any(r["status"] == "open" and r.get("who") == username and r.get("app_id") == app_id for r in items):
        raise RequestError(409, "app_request_open", "You asked for this app already.")
    r = {
        "id": secrets.token_hex(8),
        "app_id": app_id,
        "app_name": name,
        "who": username,
        "at": int(now),
        "note": " ".join(str(note or "").split())[:MAX_NOTE],
        "status": "open",
        "decided_by": "",
        "decided_at": 0,
    }
    items.append(r)
    _write(items)
    _tell_household(r)
    return _public(r)


@json_locked(lambda *a, **k: _path())
def decide(request_id: str, approve: bool, by: str) -> dict[str, Any]:
    """Approves or declines an open request and tells the person who asked. Approving does not
    install by itself: the approver's own install follows, with the approver's rights."""
    now = time.time()
    items = _read(now)
    r = next((x for x in items if x.get("id") == request_id), None)
    if r is None:
        raise RequestError(404, "app_request_not_found", "There is no such request (it may have expired).")
    if r["status"] != "open":
        raise RequestError(409, "app_request_decided", "This request was answered already.")
    r.update(status="approved" if approve else "declined", decided_by=by, decided_at=int(now))
    _write(items)
    _tell_asker(r)
    return _public(r)
