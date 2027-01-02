"""Shared sign-in records and the transaction used by catalog installs and replacements.

Keep this layer independent of app discovery and the provider, which both use the catalog.
"""

from __future__ import annotations

import os
import threading
import weakref
from collections.abc import Callable
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import app_sso, sso_clients, sso_store

SECRET_NAME = "sso_client_secret"


class AppSsoError(Exception):
    """A switch that can't be done: the English sentence, a code the page words, the HTTP status."""

    def __init__(self, code: str, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.code, self.status = code, status


# --- what Kiboto remembers per app (DATA_DIR/sso/apps.json) -------------------------------------


def records_path() -> str:
    return os.path.join(config.DATA_DIR, "sso", "apps.json")


def records() -> dict[str, dict[str, Any]]:
    data = read_json(records_path(), {})
    apps = data.get("apps") if isinstance(data, dict) else None
    return {str(k): v for k, v in (apps or {}).items() if isinstance(v, dict)}


def record(name: str) -> dict[str, Any] | None:
    return records().get(name)


def put(name: str, rec: dict[str, Any] | None) -> None:
    with locked_json(records_path()):
        apps = records()
        if rec is None:
            apps.pop(name, None)
        else:
            apps[name] = rec
        atomic_write_json(records_path(), {"apps": apps})


def forget_client(client_id: str) -> None:
    if client_id and sso_clients.remove(client_id) is not None:
        sso_store.revoke_client(client_id)


_INSTALL_LOCKS: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_INSTALL_GUARD = threading.Lock()


def install_lock(name: str) -> threading.Lock:
    """Serialize a catalog swap with setup of the same app. A streamed install can resume on
    another worker, so the lock must allow release by a different thread."""
    with _INSTALL_GUARD:
        return _INSTALL_LOCKS.setdefault(name, threading.Lock())


class Plan:
    """The install's hook (app_catalog._deploy_steps calls it just before the container is made):
    makes the app's client and returns the variables, ExtraHosts and binds to add, and the sign-in
    to show after the install ({} when the provider is off or there is no issuer). `name` is the
    container's name once it was called."""

    def __init__(
        self, fn: Callable[..., dict[str, Any]], connected: Callable[[str, dict[str, Any]], None] | None = None
    ) -> None:
        self.fn, self.name = fn, ""
        self.connected = connected
        self.client_id = ""
        self.previous: dict[str, Any] | None = None
        self.candidate: dict[str, Any] | None = None
        self.previous_secret: str | None = None
        self.committed = False

    @property
    def staged(self) -> bool:
        return self.candidate is not None or self.previous is not None

    def stage_replacement(self, name: str, secrets_map: dict[str, str]) -> bool:
        """An install without a new client also supersedes any pending setup or retry.
        Stage the removal with Compose, leaving the previous secret live until commit."""
        if old := self.previous or record(name):
            from backend.services.sso_app_api import BEFORE

            # A container swap cannot roll back settings in a reused database. Only
            # supersede pending API setup if it hasn't saved or written settings yet.
            block = app_sso.catalog_block(str(old.get("app_id") or "")) or {}
            configured = block.get("configure") == "api" and (old.get("on") or BEFORE in secrets_map)
            if block.get("disconnect_before_replace") or (not self.client_id and (block.get("undo") or configured)):
                raise AppSsoError(
                    "disconnect_first", "Turn off Sign in with Kiboto for this app before replacing it.", 409
                )
            if not self.client_id:
                self.name = name
                self.previous = old
                self.previous_secret = secrets_map.pop(SECRET_NAME, None)
        return self.staged

    def live_secrets(self, secrets_map: dict[str, str]) -> dict[str, str]:
        """Persist new database passwords without changing the working app's client secret."""
        keep = dict(secrets_map)
        if self.previous_secret is None:
            keep.pop(SECRET_NAME, None)
        else:
            keep[SECRET_NAME] = self.previous_secret
        return keep

    def finish(self) -> None:
        """On any exit revoke only the discarded client, outside the file rollback window."""
        if self.candidate:
            forget_client(self.candidate["client_id"])
        elif self.committed and self.previous:
            forget_client(str(self.previous.get("client_id") or ""))
        self.candidate = self.previous = None

    def commit(self) -> None:
        """Publish under the same lock used to remove an unpublished catalog client."""
        if self.committed or not self.staged:
            return
        with locked_json(records_path()):
            current = record(self.name) or {}
            if current.get("client_id") != (self.previous or {}).get("client_id"):
                raise AppSsoError("bad_client", "The app's sign-in changed during installation.", 409)
            if self.candidate:
                client = sso_clients.get(self.client_id) or {}
                if (
                    client.get("source") != "catalog"
                    or client.get("app") != self.name
                    or client.get("catalog_id") != self.candidate["app_id"]
                ):
                    raise AppSsoError("bad_client", "The app's sign-in client is no longer available.", 409)
            put(self.name, self.candidate)
            published, self.candidate = self.candidate, None
            self.committed = True
        if published and self.connected:
            self.connected(self.name, published)

    def __call__(self, app: dict[str, Any], app_dir: str, name: str, port: int, secrets_map: dict[str, str]) -> dict[str, Any]:  # fmt: skip
        out = self.fn(app, app_dir, name, port, secrets_map)
        self.name = name if out else ""
        return out
