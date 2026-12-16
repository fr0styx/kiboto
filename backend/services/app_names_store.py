"""The apps' own names as kept (DATA_DIR/app_names.json): {"apps": {container: {"name", "on"}}}.

A layer below the name service, the certificates and app_names.py, which all read it."""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "app_names.json")
LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")


def path() -> str:
    return STATE_FILE  # read at call time: tests point it elsewhere


def read() -> dict[str, dict[str, Any]]:
    """{app: {"name", "on"}}; entries that are not sound are left out."""
    data = read_json(path(), {})
    apps = data.get("apps") if isinstance(data, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for app, rec in (apps or {}).items() if isinstance(apps, dict) else ():
        if isinstance(rec, dict) and isinstance(rec.get("name"), str) and LABEL.match(rec["name"]):
            out[str(app)] = {"name": rec["name"], "on": bool(rec.get("on"))}
    return out


def write(names: dict[str, dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    atomic_write_json(path(), {"apps": names})


def local_labels(nas: str) -> list[str]:
    """The one-label names the name service announces for the apps turned on (<name>-<nas>)."""
    return sorted(f"{r['name']}-{nas}" for r in read().values() if r["on"])


def wanted() -> bool:
    """Whether any app has its name turned on (then the Let's Encrypt certificate covers *.name)."""
    return any(r["on"] for r in read().values())
