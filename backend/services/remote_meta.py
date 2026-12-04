"""Who may open which cloud folder or other server, and the people's own cloud accounts (ADR 0021).

Beside rclone's own settings file, each shared remote (and each NFS server, Kiboto OS only) has a
small record in data/remotes_meta.json, written whole and readable only by Kiboto:

    {"remotes": {"family-drive": {"access": {"users": {"alex": "write"}, "groups": {"family": "read"},
                                             "default": "none"},
                                  "auto_mount": true, "remote_path": "", "read_only": false}},
     "servers": {"nas2": {"kind": "nfs", "server": "192.168.1.5", "export": "/srv/photos", ...}},
     "kids_allowed": ["sam"]}

A shared remote is opened by the people and groups on its list (read or write) and by admins; a
remote with no record is for admins only, as before. A person's own accounts live in their own
rclone settings file (data/rclone/people/<user>.conf, 0600) and are granted to that person alone:
admins' File Explorer does not list them (path_access refuses others' folders). Kids may connect an
account only when an admin allowed it for that kid; guests never.

Touches no disk but Kiboto's data folder: grants_for() asks this module on every access check."""

from __future__ import annotations

import configparser
import os
import re
from typing import Any

import backend.config as config
from backend.fsutil import atomic_write_text, locked_json, read_json

LEVELS = ("none", "read", "write")
PEOPLE = "people"  # /mnt/remotes/people/<user>/<name>: the people's own accounts; never a shared name
USER_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
NO_OWN_ACCOUNTS = ("guest",)  # never their own cloud account
ASK_FIRST = ("kid",)  # only when an admin allowed it for this kid (F11)

_CACHE: dict[str, tuple[float, Any]] = {}


def meta_file() -> str:
    return os.path.join(config.DATA_DIR, "remotes_meta.json")


def remotes_root() -> str:
    return str(getattr(config, "REMOTES_PATH", "/mnt/remotes")).rstrip("/") or "/mnt/remotes"


def people_dir() -> str:
    return os.path.join(os.path.dirname(config.RCLONE_CONFIG_FILE), PEOPLE)


def person_conf(owner: str) -> str:
    return os.path.join(people_dir(), f"{check_user(owner)}.conf")


def check_user(owner: str) -> str:
    name = str(owner or "").lower()
    if not USER_NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError("not a person's name")
    return name


def _mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return -1.0


def _clean(data: Any) -> dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    out = {
        "remotes": data.get("remotes") if isinstance(data.get("remotes"), dict) else {},
        "servers": data.get("servers") if isinstance(data.get("servers"), dict) else {},
        "kids_allowed": sorted({str(k).lower() for k in data.get("kids_allowed") or [] if USER_NAME.fullmatch(str(k))}),
        "kept": sorted({str(k) for k in data.get("kept") or []}),
        "mounted": sorted({str(k) for k in data.get("mounted") or []}),
    }
    return out


def load() -> dict[str, Any]:
    """The records (empty ones when there is no file yet), re-read only when the file changed."""
    path = meta_file()
    stamp = _mtime(path)
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp and stamp >= 0:
        return _copy(hit[1])
    data = _clean(read_json(path, {}))
    _CACHE[path] = (stamp, data)
    return _copy(data)


def _copy(data: dict[str, Any]) -> dict[str, Any]:
    import copy

    return copy.deepcopy(data)


def save(data: dict[str, Any]) -> dict[str, Any]:
    import json

    clean = _clean(data)
    path = meta_file()
    with locked_json(path):
        atomic_write_text(path, json.dumps(clean, indent=1, sort_keys=True), 0o600)
        _CACHE.pop(path, None)
    return clean


def change(fn: Any) -> dict[str, Any]:
    """Reads, lets fn change the records in place, and writes them back, one change at a time."""
    with locked_json(meta_file()):  # re-entrant: save() takes it again
        data = load()
        fn(data)
        return save(data)


def clean_access(access: Any) -> dict[str, Any]:
    """A share-like access list: people and groups at read or write, a default level."""
    access = access if isinstance(access, dict) else {}

    def levels(raw: Any) -> dict[str, str]:
        raw = raw if isinstance(raw, dict) else {}
        return {
            str(k).lower(): str(v)
            for k, v in raw.items()
            if str(v) in ("read", "write") and USER_NAME.fullmatch(str(k))
        }

    groups = access.get("groups") if isinstance(access.get("groups"), dict) else {}
    default = str(access.get("default") or "none")
    return {
        "users": levels(access.get("users")),
        "groups": {str(g): str(v) for g, v in groups.items() if str(v) in ("read", "write") and str(g)},
        "default": default if default in LEVELS else "none",
    }


def record(name: str) -> dict[str, Any]:
    """A shared remote's or server's record ({} when it has none: admins only)."""
    data = load()
    return dict(data["remotes"].get(name) or data["servers"].get(name) or {})


def server(name: str) -> dict[str, Any] | None:
    """An NFS server's record, or None when `name` is not one."""
    entry = load()["servers"].get(name)
    return dict(entry) if isinstance(entry, dict) else None


def level_in(entry: dict[str, Any], username: str, groups: dict[str, list[str]] | None) -> str:
    """This person's level on a remote from its access list (people first, then groups, then the
    default)."""
    access = clean_access(entry.get("access"))
    user = (username or "").lower()
    if access["users"].get(user):
        return access["users"][user]
    given = access["groups"]
    if given:
        from backend.services.people_groups import groups_of

        mine = [given[g] for g in groups_of(user, groups) if g in given]
        if mine:
            return max(mine, key=LEVELS.index)
    return access["default"]


def person_remotes(owner: str) -> dict[str, str]:
    """{name: type} of a person's own accounts, read from their settings file (no rclone run)."""
    try:
        path = person_conf(owner)
    except ValueError:
        return {}
    stamp = _mtime(path)
    if stamp < 0:
        return {}
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp:
        return dict(hit[1])
    cfg = configparser.RawConfigParser()
    try:
        with open(path, encoding="utf-8") as f:
            cfg.read_file(f)
    except (OSError, UnicodeDecodeError, configparser.Error):
        return {}
    found = {s: cfg.get(s, "type", fallback="") for s in cfg.sections()}
    _CACHE[path] = (stamp, found)
    return dict(found)


def may_connect_own(username: str, role_id: str) -> bool:
    """F10/F11: everyone but guests may connect their own cloud account; a kid only once an admin
    allowed it for them."""
    role = str(role_id or "")
    if role in NO_OWN_ACCOUNTS or not username:
        return False
    if role in ASK_FIRST:
        return (username or "").lower() in load()["kids_allowed"]
    return True


def personal_path(owner: str, name: str = "") -> str:
    base = os.path.join(remotes_root(), PEOPLE, check_user(owner))
    return os.path.join(base, name) if name else base


def grants(username: str, role_id: str, groups: dict[str, list[str]] | None = None) -> list[tuple[str, str]]:
    """[(folder, level)] of the cloud folders and servers this person may open, for
    share_access.grants_for. Guests read at most; their own accounts are theirs alone."""
    user = (username or "").lower()
    if not user:
        return []
    data = load()
    root = remotes_root()
    out: list[tuple[str, str]] = []
    for group in ("remotes", "servers"):
        for name, entry in data[group].items():
            if name == PEOPLE or not isinstance(entry, dict):
                continue
            level = level_in(entry, user, groups)
            if role_id == "guest" and level == "write":
                level = "read"
            out.append((os.path.join(root, name), level))
    if may_connect_own(user, role_id):
        for name in person_remotes(user):
            out.append((personal_path(user, name), "write"))
    return out


def others_personal(path: str, username: str) -> bool:
    """Whether `path` is inside another person's own cloud accounts (refused even to admins)."""
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    base = os.path.join(remotes_root(), PEOPLE) + "/"
    if not norm.startswith(base):
        return False
    owner = norm[len(base) :].split("/", 1)[0].lower()
    return bool(owner) and owner != (username or "").lower()
