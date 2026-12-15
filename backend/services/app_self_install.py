"""An adult installs an app themself (App Center → Settings → Who may install: "Adults", appcv-c).

Off until an administrator picks "Adults" (app_center_prefs.install_by); administrators and App
managers install in App Center as before, and every other way to install (a Compose file, an
Unraid template or a link, a "docker run" line, a starter pack) stays theirs alone. An adult (an
account that may see the system, which kids and guests may not) installs from My apps:

- only apps of Kiboto's own catalog (source "builtin"), each checked by Kiboto;
- never one that asks for more than a plain app: the host's network, extra powers, kernel modules
  or settings, a token to type, or an administrator's password (elevation_password);
- with the install's defaults only: the apps' own folder, the first free port, no shared folders,
  never in place of an app already there.

The install runs as a job of the person's (Jobs shows it) and the new app starts with the
household's defaults for new apps (app_access_new.adopt); while those keep a new app for
administrators, the person who installed it may open it too.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.config import logger
from backend.logging_config import in_this_request
from backend.services import app_center_prefs

MANAGE = ("*", "containers:*", "containers:manage", "containers:admin")
# what makes an app more than a plain app (catalog_templates' keys): an administrator installs it
POWERS = ("host_network", "cap_add", "kernel_modules", "sysctls", "privileged", "ask_env")


class InstallRefused(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def manages(principal: Any) -> bool:
    """Administrators and App managers: they install in App Center."""
    return bool(principal) and principal.has_any_scope(*MANAGE)


def may_install(principal: Any) -> bool:
    """Whether this person installs apps from My apps: an adult who does not manage apps, while
    the household lets adults install."""
    if manages(principal) or not getattr(principal, "username", ""):
        return False
    return principal.has_scope("system:view") and app_center_prefs.install_by() == "adults"


def plain(app: dict[str, Any]) -> bool:
    """A Kiboto catalog app that asks for nothing an administrator must allow."""
    if app.get("source_id") not in (None, "builtin") or any(app.get(k) for k in POWERS):
        return False
    from backend.services.app_catalog import password_reasons

    return not password_reasons(app)


def installable_ids() -> set[str]:
    """The catalog apps an adult may install themself."""
    from backend.services.app_catalog import get_all_catalog_apps

    return {
        str(a["id"]) for a in get_all_catalog_apps() if a.get("id") and a.get("source_id") == "builtin" and plain(a)
    }


def _checked(principal: Any, app_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The app and where it goes, or InstallRefused."""
    from backend.services.app_catalog import get_catalog_app, resolve_app_port_conflict

    if not may_install(principal):
        raise InstallRefused(403, "app_install_not_yours", "Administrators install apps here. Ask for it instead.")
    app = get_catalog_app(app_id)
    if not app:
        raise InstallRefused(404, "app_request_no_app", "There is no app of that name in the catalog.")
    if app.get("source_id") != "builtin" or not plain(app):
        raise InstallRefused(403, "app_install_needs_admin", "An administrator installs this app. Ask for it instead.")
    where = resolve_app_port_conflict(app_id)
    if "error" in where:
        raise InstallRefused(404, "app_request_no_app", "There is no app of that name in the catalog.")
    if where.get("existing_container"):
        raise InstallRefused(409, "app_install_there", "This app is installed already.")
    return app, where


def start(principal: Any, app_id: str) -> dict[str, Any]:
    """Starts the install in the background (a job of the person's); returns the app's id and name."""
    app, where = _checked(principal, app_id)
    name = str(app.get("name") or app_id)
    owner = str(getattr(principal, "user_id", "") or "")
    # when the install started: the once-a-minute look may adopt the app first, and only an app
    # adopted after this moment is the installer's own (A11-QA-21)
    installer = {"id": owner, "username": str(principal.username), "since": time.time()}

    def run() -> None:
        from backend.services import app_access_new
        from backend.services.app_catalog import stream_deploy_catalog_app
        from backend.services.apps_new_place import for_new_apps
        from backend.services.jobs import follow

        steps = stream_deploy_catalog_app(app_id, host_port=where.get("suggested_port"), storage_root=for_new_apps())
        try:
            for ev in follow(
                steps, "app_install", f"Installing {name}", "jobs.t.app_install", {"name": name}, owner=owner or None
            ):
                if ev.get("step") == "success" and ev.get("container_name"):
                    app_access_new.adopt(str(ev["container_name"]), installer=installer)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Apps] %s's install of %s stopped: %s", installer["username"], app_id, e)

    threading.Thread(target=in_this_request(run), daemon=True, name=f"SelfInstall-{app_id}").start()
    logger.info("[Apps] %s installs %s from My apps", installer["username"], app_id)
    return {"app_id": app_id, "app_name": name, "started": True}
