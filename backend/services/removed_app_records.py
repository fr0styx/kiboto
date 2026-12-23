"""What Kiboto keeps by an app's name and lets go when the app is removed (whole_app.remove_app, a
single container's removal): its Sign in with Kiboto client, with every sign-in it gave, and its own
web name. Called by the routes after the removal, so whole_app itself imports neither (it would
close an import cycle through the sign-in provider)."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

logger = logging.getLogger(__name__)

_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError, sqlite3.Error)


def forget(names: list[str]) -> None:
    """Lets go of what was kept by each name. A failure is logged: the app is removed all the same."""
    from backend.services import app_names, sso_apps

    for name in dict.fromkeys(n for n in names if n):
        for what, drop in (("its sign-in client", sso_apps.app_removed), ("its web name", app_names.app_removed)):
            try:
                drop(name)
            except _FAILS as e:
                logger.warning("[Apps] %s of the removed app %s stays: %s", what, name, e)


def after_app(result: dict[str, Any]) -> dict[str, Any]:
    """After whole_app.remove_app: the parts that went, and the app's own name once every part went."""
    removed = [str(n) for n in result.get("removed") or []]
    forget(removed + ([str(result.get("app") or "")] if result.get("success") else []))
    return result
