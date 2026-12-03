"""Apps and their new versions, by themselves (E2) and with a way back (E3).

Once a day the scheduler looks for new versions of every app (daily). What happens then is each
app's choice, kept per container (docker_updates' policies): "notify" (the default) tells about a
new version once, "auto" installs it by itself, "off" leaves the app alone. An app of several
containers follows its parts: any part "off" leaves it alone, all parts "auto" updates it, else it
is told about.

An update keeps a way back (app_way_back), and a copy of the app's own folders is made before a
whole-app update (whole_app); the copy is under Backup -> App backups.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services.app_way_back import remember_way_back

logger = logging.getLogger(__name__)

ANNOUNCED_FILE = os.path.join(DATA_DIR, "app_updates_announced.json")
PROJECT = "com.docker.compose.project"
_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError)


def _apps_of(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The update check's entries grouped by app: the Compose project, or the container on its own."""
    from backend.services.container_mutator import docker_request

    st, listed = docker_request("GET", "/containers/json?all=1")
    project = {}
    if st == 200 and isinstance(listed, list):
        for c in listed:
            for n in c.get("Names") or []:
                project[str(n).lstrip("/")] = ((c.get("Labels") or {}).get(PROJECT)) or ""
    apps: dict[str, dict[str, Any]] = {}
    for e in entries:
        name = str(e.get("name") or "")
        if not name:
            continue
        stack = project.get(name, "")
        app = apps.setdefault(stack or name, {"stack": stack, "parts": []})
        app["parts"].append(e)
    return apps


def _choice(parts: list[dict[str, Any]]) -> str:
    policies = [str(p.get("update_policy") or "notify") for p in parts]
    if "off" in policies:
        return "off"
    return "auto" if policies and all(p == "auto" for p in policies) else "notify"


def _install(app: str, stack: str, parts: list[dict[str, Any]]) -> None:
    """An "auto" app: a whole app through whole_app (one job, back on failure, a copy first); a
    container on its own here, keeping its old container for the way back."""
    if stack:
        from backend.services.whole_app import start_app_update

        start_app_update(stack, owner=None)
        return
    from backend.services.docker_updates import update_single_container

    res = update_single_container(app, keep_backup=True) or {}
    remember_way_back(app, [res])


def _hold(parts: list[dict[str, Any]]) -> str:
    """Why an "auto" app waits for the person (update_holds): "password" when a part needs an
    admin's password to change (Kiboto OS), "database" when a part's database would move to
    another major version, "" when it may update by itself."""
    from backend.services.update_holds import held

    holds = {held(p) for p in parts}
    return "password" if "password" in holds else "database" if "database" in holds else ""


# what each kind of waiting app is told: (alert, English title, English message)
_SAID = {
    "": (
        "app_updates",
        "New versions of your apps",
        "New versions are ready for: {names}. Update them under Apps, or let an app update by itself.",
    ),
    "password": (
        "app_updates_password",
        "App updates wait for your password",
        "An update is waiting for: {names}. These apps have full control of the machine, so they never "
        "update by themselves: update them under Apps with your password.",
    ),
    "database": (
        "app_updates_database",
        "Database upgrade waiting",
        "A new major version of the database is waiting for: {names}. It can convert the data files, so it "
        "is not installed by itself: under Apps, back the app up and update it.",
    ),
}


def _tell(waiting: dict[str, list[str]]) -> None:
    from backend.services.notifications import alert_text, send_notification

    for hold, apps in waiting.items():
        if not apps:
            continue
        alert, title, message = _SAID[hold]
        names = ", ".join(apps)
        send_notification(
            title=title,
            message=message.format(names=names),
            level="info",
            event_type="container",
            dedup_key=f"{alert.replace('_', '-')}:{names}",
            text=alert_text(alert, names=names),
        )


@json_locked(lambda *a, **k: ANNOUNCED_FILE)
def daily() -> dict[str, list[str]]:
    """The daily look (E2): new versions are installed for "auto" apps and told once for the rest.
    An "auto" app that waits for the person (an admin's password, a database major jump) is not
    even tried: it is told once per new version, with what to do."""
    from backend.services.container_mutator import admin_needed_errors
    from backend.services.docker_updates import check_all_container_updates

    found = check_all_container_updates(force=True) or {}
    entries = [e for e in (found.get("containers") or {}).values() if e.get("has_update")]
    # an entry can be keyed by name and by id: one per container
    entries = list({str(e.get("name")): e for e in entries}.values())
    announced = read_json(ANNOUNCED_FILE, {}) or {}
    installed: list[str] = []
    waiting: dict[str, list[str]] = {"": [], "password": [], "database": []}
    for app, info in sorted(_apps_of(entries).items()):
        parts = info["parts"]
        choice = _choice(parts)
        if choice == "off":
            continue
        hold = _hold(parts) if choice == "auto" else ""
        if choice == "auto" and not hold:
            try:
                _install(app, info["stack"], parts)
                installed.append(app)
                continue
            except admin_needed_errors() as e:  # the container changed since the check
                logger.info("[Apps] %s needs an administrator to update it (%s); told instead", app, e)
                hold = "password"
            except _FAILS as e:
                logger.warning("[Apps] %s was not updated by itself: %s", app, e)
                continue
        key = ",".join(sorted(str(p.get("remote_digest") or p.get("image") or "") for p in parts))
        if announced.get(app) != key:  # once per new version
            announced[app] = key
            waiting[hold].append(app)
    atomic_write_json(ANNOUNCED_FILE, announced)
    _tell(waiting)
    told = sorted(a for apps in waiting.values() for a in apps)
    out: dict[str, list[str]] = {"installed": installed, "told": told}
    for hold in ("password", "database"):
        if waiting[hold]:
            out[f"waiting_{hold}"] = waiting[hold]
    return out
