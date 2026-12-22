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
rclone settings file (data/rclone/people/<user id>.conf, 0600) and are granted to that person alone:
admins' File Explorer does not list them (path_access refuses others' folders). Kids may connect an
account only when an admin allowed it for that kid; guests never.

The settings file (and rclone's cache for it) is named by the account's id, never its name: a name
is free again once its account is deleted, and a new account with that name must not find the old
one's cloud accounts. Files of an earlier version, named by the username, are moved to the id once
(`_by_id_once`); one whose name no account has any more is deleted. Deleting an account removes its
file, its cache and its name from the records (`forget_person`).

Touches no disk but Kiboto's data folder: grants_for() asks this module on every access check."""

from __future__ import annotations

import configparser
import os
import re
from typing import Any

import backend.config as config
from backend.fsutil import atomic_write_text, locked_json, read_json
from backend.services import rclone_conf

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


def _in_door() -> bool:
    from backend import door

    return door.inside()


def person_conf(owner: str, user_id: str = "") -> str:
    """The person's own rclone settings file, named by their account's id (ValueError when no
    account has this name: nobody's file is ever handed to a name alone). The host door is handed
    the id by the web process and never reads the accounts or moves files (R5-SECSTORE-5)."""
    if not _in_door():
        _by_id_once()
    return os.path.join(people_dir(), f"{person_key(owner, user_id)}.conf")


def person_cache(owner: str, user_id: str = "") -> str:
    """rclone's cache of the person's own accounts, named by their account's id too."""
    return os.path.join(config.RCLONE_CACHE_DIR, PEOPLE, person_key(owner, user_id))


def account_id(owner: str) -> str:
    """The id of the account with this name ('' when there is none)."""
    from backend.users_db import get_user_by_username

    user = get_user_by_username(check_user(owner))
    return str((user or {}).get("id") or "")


def person_key(owner: str, user_id: str = "") -> str:
    """The file name part of a person's own settings: their account's id. In the host door only
    the id the web process sent counts: the door never opens the accounts database (ADR 0006)."""
    if not user_id and _in_door():
        raise ValueError("the account's id is needed here")
    key = str(user_id or account_id(owner)).lower()
    if not USER_NAME.fullmatch(key) or key in (".", ".."):
        raise ValueError("no account of that name")
    return key


def _accounts() -> dict[str, str]:
    """{username: id} of every account, lower case."""
    from backend.users_db import list_users

    return {str(u["username"]).lower(): str(u["id"]).lower() for u in list_users() if u.get("id")}


_MOVED: set[str] = set()


def _by_id_once() -> None:
    """Moves the settings files and caches an earlier version named by username to the account's
    id, once per process; a file no account's name matches was left by a deleted account and goes.
    Nothing is deleted while no account can be read."""
    folder = people_dir()
    if folder in _MOVED:
        return
    _MOVED.add(folder)
    try:
        stems = [n[: -len(".conf")] for n in os.listdir(folder) if n.endswith(".conf")]
    except OSError:
        return
    if not stems:
        return
    import sqlite3

    try:
        names = _accounts()
    except (sqlite3.Error, OSError):
        _MOVED.discard(folder)  # tried again at the next look
        return
    if not names:
        _MOVED.discard(folder)
        return
    ids = set(names.values())
    for stem in stems:
        if stem not in ids:
            _move_or_drop(folder, stem, names.get(stem.lower(), ""))


def _move_or_drop(folder: str, stem: str, uid: str) -> None:
    import contextlib
    import shutil

    from backend.config import logger

    src = os.path.join(folder, f"{stem}.conf")
    cache = os.path.join(config.RCLONE_CACHE_DIR, PEOPLE, stem)
    if uid and not os.path.exists(os.path.join(folder, f"{uid}.conf")):
        for ending in ("", rclone_conf.SEALED):  # the sealed copy follows its file
            with contextlib.suppress(FileNotFoundError):
                os.replace(src + ending, os.path.join(folder, f"{uid}.conf{ending}"))
        with contextlib.suppress(FileNotFoundError):
            os.remove(f"{src}.lock")  # the new name gets a lock of its own
        with contextlib.suppress(OSError):
            if os.path.isdir(cache) and not os.path.exists(os.path.join(os.path.dirname(cache), uid)):
                os.replace(cache, os.path.join(os.path.dirname(cache), uid))
        logger.info("[Cloud] %s's own cloud accounts are now kept by account id", stem)
        return
    for gone in (src, f"{src}.lock", src + rclone_conf.SEALED):
        with contextlib.suppress(FileNotFoundError):
            os.remove(gone)
    shutil.rmtree(cache, ignore_errors=True)
    logger.info("[Cloud] removed own cloud accounts left by a deleted account (%s)", stem)


def forget_person(owner: str, user_id: str) -> None:
    """A deleted account: its own settings file and cache go, and its name leaves the kids' list
    and every shared remote's and server's list (unmounting is the caller's, before the delete)."""
    import contextlib
    import shutil

    name = check_user(owner)
    key = person_key(owner, user_id)
    for path in (os.path.join(people_dir(), f"{key}.conf"), os.path.join(people_dir(), f"{name}.conf")):
        # the lock beside it (rclone_conf.locked) and its sealed copy go too: the sealed one would
        # make the plain file again at the next start
        for gone in (path, f"{path}.lock", path + rclone_conf.SEALED):
            with contextlib.suppress(FileNotFoundError):
                os.remove(gone)
        _CACHE.pop(path, None)
    for stem in {key, name}:
        shutil.rmtree(os.path.join(config.RCLONE_CACHE_DIR, PEOPLE, stem), ignore_errors=True)

    def apply(data: dict[str, Any]) -> None:
        data["kids_allowed"] = [k for k in data["kids_allowed"] if k != name]
        for group in ("remotes", "servers"):
            for entry in data[group].values():
                users = (entry.get("access") or {}).get("users") if isinstance(entry, dict) else None
                if isinstance(users, dict):
                    for k in [k for k in users if str(k).lower() == name]:
                        users.pop(k)

    change(apply)


def _drop_remote(data: dict[str, Any], name: str) -> None:
    data["remotes"].pop(name, None)
    data["mounted"] = [n for n in data["mounted"] if n != name]
    data["kept"] = [n for n in data["kept"] if n != name]


def forget_remote(name: str) -> None:
    """A deleted shared remote: its sharing goes with it, and it is no longer mounted again at start.
    A new remote given the same name later is nobody's until an admin shares it."""
    change(lambda data: _drop_remote(data, name))


def forget_deleted_remotes() -> list[str]:
    """The records of shared remotes that rclone's settings no longer have (deleted before their
    sharing went with them), dropped. Nothing when the settings file is not there or cannot be
    read: a record is never dropped on a guess. Returns the names dropped."""
    from backend.services import rclone_conf

    path = config.RCLONE_CONFIG_FILE
    if not os.path.isfile(path):
        return []
    try:
        present = set(rclone_conf.read(path).sections())
    except rclone_conf.ConfError:
        return []
    gone = sorted(n for n in load()["remotes"] if n not in present)

    def drop(data: dict[str, Any]) -> None:
        for n in gone:
            _drop_remote(data, n)

    if gone:
        change(drop)
    return gone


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


def friend_of(entry: dict[str, Any]) -> dict[str, Any] | None:
    """A friend's shared folder (Friends' Kiboto F6, services/fed_folders_in.py): the box it comes from
    and the level that box gives; None for any other remote."""
    found = entry.get("friend") if isinstance(entry, dict) else None
    return found if isinstance(found, dict) and found.get("peer") else None


def friend_level(entry: dict[str, Any], level: str, username: str, role_id: str) -> str:
    """The lower of both boxes' levels for one person (decision 6): the friend's box's (read, or read and
    change) and this box's; kids read at most; guests only when an admin named them, to read."""
    friend = friend_of(entry)
    if friend is None or level == "none":
        return level
    if level == "write" and (friend.get("level") != "write" or role_id in ("kid", "guest")):
        level = "read"
    if role_id == "guest" and (username or "").lower() not in clean_access(entry.get("access"))["users"]:
        return "none"
    return level


def person_remotes(owner: str) -> dict[str, str]:
    """{name: type} of a person's own accounts, read from their settings file (no rclone run)."""
    import sqlite3

    try:
        path = person_conf(owner)
    except (ValueError, sqlite3.Error):  # no such account, or the accounts cannot be read now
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
            level = friend_level(entry, level_in(entry, user, groups), user, role_id)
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
