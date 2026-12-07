"""Which app shows each of Kib's folders: Photos, Videos or both.

There is one list of folders (the folders Kib reads, set under Settings → Kib, in Photos'
Household settings and in Videos); each folder carries a tick for the apps that show it. A folder
with no tick written down shows in both, so nothing changes for folders that were there before.
Search and Kib still read every folder on the list; the tick only decides what each app shows.

File: data/media_folder_apps.json ({folder: "photos" | "videos"}; "both" is not written).
"""

from __future__ import annotations

import os

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

APPS = ("both", "photos", "videos")
MAX_FOLDERS = 2000


def _file() -> str:
    return os.path.join(config.DATA_DIR, "media_folder_apps.json")


def _norm(path: str) -> str:
    return os.path.normpath(str(path or "").strip())


def table() -> dict[str, str]:
    """{folder: "photos" | "videos"} for every folder shown in one app only."""
    data = read_json(_file(), {}) or {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if v in ("photos", "videos")}


def apps_of(path: str, tab: dict[str, str] | None = None) -> str:
    return (table() if tab is None else tab).get(_norm(path), "both")


def set_apps(path: str, apps: str) -> str:
    """Sets the apps that show a folder; "both" takes the folder's entry away."""
    if apps not in APPS:
        raise ValueError("apps is both, photos or videos")
    norm = _norm(path)
    if not norm or norm == ".":
        raise ValueError("a folder is needed")
    with locked_json(_file()):
        data = table()
        data.pop(norm, None)
        if apps != "both":
            data[norm] = apps
        atomic_write_json(_file(), dict(list(data.items())[-MAX_FOLDERS:]))
    return apps


def shows_in(path: str, app: str, tab: dict[str, str] | None = None) -> bool:
    """Whether a folder of the list shows in `app` ("photos" or "videos")."""
    return apps_of(path, tab) in ("both", app)


def left_out(app: str) -> list[str]:
    """The folders ticked for the other app only: `app` leaves out what lies in them."""
    return sorted(p for p, a in table().items() if a != app)


def forget(path: str) -> None:
    """A folder taken off the list loses its tick, so adding it again starts at both."""
    norm = _norm(path)
    with locked_json(_file()):
        data = table()
        if data.pop(norm, None) is not None:
            atomic_write_json(_file(), data)
