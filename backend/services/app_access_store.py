"""Who can reach each app: the record behind per-app access (backend/services/app_access.py).

Kept apart and with no imports of other features, so remote access (which apps get an address in
the private network) and the firewall (which apps devices in the private network may reach) can
read it without an import cycle. An app is named by its container name, which stays the same when
Kiboto updates or recreates it, so its choice survives both.

    home     only devices at home reach it (the default for every app)
    private  also devices in your Tailscale or NetBird network
    public   also anyone on the internet, through Kiboto's sign-in (Tailscale Funnel)

On the first start of this version an install whose private network is already connected keeps
what works: every app that publishes a port is recorded as "private" then (migrate), because those
apps were reachable from the private network before. Later apps start as "home".
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, locked_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "app_access.json")
MODES = ("home", "private", "public")
WHO = ("admins", "everyone")  # who may open a public app after Kiboto's sign-in
DEFAULT_MODE = "home"
DEFAULT_WHO = "admins"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _path() -> str:
    return STATE_FILE  # read at call time: tests point it elsewhere


def _read() -> dict[str, Any]:
    data = read_json(_path(), {})
    if not isinstance(data, dict):
        return {"apps": {}}
    apps = data.get("apps")
    return {**data, "apps": apps if isinstance(apps, dict) else {}}


def _clean(entry: Any) -> dict[str, Any]:
    entry = entry if isinstance(entry, dict) else {}
    mode = entry.get("mode") if entry.get("mode") in MODES else DEFAULT_MODE
    who = entry.get("who") if entry.get("who") in WHO else DEFAULT_WHO
    return {**entry, "mode": mode, "who": who}


def records() -> dict[str, dict[str, Any]]:
    """Every app with a choice of its own, by name."""
    return {name: _clean(e) for name, e in _read()["apps"].items() if NAME.match(str(name))}


def record(name: str) -> dict[str, Any]:
    """The app's choice; an app never set is "home", for admins."""
    return _clean(_read()["apps"].get(name))


def mode_of(name: str) -> str:
    return record(name)["mode"]


def in_private_network(name: str) -> bool:
    """Whether devices in the private network may reach the app (a public app too). Before the
    first look of this version (migrate) an app without a choice stays where it was: reachable."""
    data = _read()
    if not data.get("migrated") and name not in data["apps"]:
        return True
    return _clean(data["apps"].get(name))["mode"] in ("private", "public")


def put(name: str, mode: str, who: str | None = None, actor: str = "", **extra: Any) -> dict[str, Any]:
    """Keeps an app's choice; extra fields (the Funnel port a public app uses) go with it."""
    if not NAME.match(name or ""):
        raise ValueError("That is not an app name.")
    if mode not in MODES:
        raise ValueError("Pick home, private or public.")
    with locked_json(_path()):
        data = _read()
        old = _clean(data["apps"].get(name))
        entry = {"mode": mode, "who": who if who in WHO else old["who"], "since": time.time(), "actor": actor}
        entry.update({k: v for k, v in extra.items() if v is not None})
        data["apps"][name] = entry
        atomic_write_json(_path(), data)
    return _clean(entry)


def note(name: str, **fields: Any) -> None:
    """Changes fields of an app's record without changing its choice (missing_since, for example);
    a field set to None is removed."""
    with locked_json(_path()):
        data = _read()
        if name not in data["apps"]:
            return
        entry = dict(data["apps"][name])
        for k, v in fields.items():
            if v is None:
                entry.pop(k, None)
            else:
                entry[k] = v
        data["apps"][name] = entry
        atomic_write_json(_path(), data)


def drop(name: str) -> None:
    with locked_json(_path()):
        data = _read()
        if data["apps"].pop(name, None) is not None:
            atomic_write_json(_path(), data)


def migrated() -> bool:
    return bool(_read().get("migrated"))


def migrate(private_names: list[str]) -> list[str]:
    """Once: the named apps keep being reachable from the private network. Returns those recorded."""
    with locked_json(_path()):
        data = _read()
        if data.get("migrated"):
            return []
        done = []
        for name in private_names:
            if NAME.match(name) and name not in data["apps"]:
                data["apps"][name] = {"mode": "private", "who": DEFAULT_WHO, "since": time.time(), "actor": ""}
                done.append(name)
        data["migrated"] = True
        atomic_write_json(_path(), data)
    return done
