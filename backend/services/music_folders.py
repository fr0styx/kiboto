"""Kiboto's own music server (music-6): the folders its one library is made of.

- Every shared folder named Music (any case), as before: nothing changes on an upgrade.
- Folders an administrator adds (Settings › Apps › Music): any shared folder, or a folder inside one.
  Each person hears what their folder rights open there, as in the Music folders.
- Each person's own Music folder (a folder named Music in their private folder), once they turn it on
  in My account › Music; off for everyone until then. Only that person ever hears its songs: they are
  never in anyone else's lists, search, playlists or covers (heard_by, asked by music_phones.readable).

Folders never overlap: one inside another is left out (an added one is refused when it is added), so a
song belongs to one folder. Removing a folder, or turning one's own off, takes its songs out of the
library (music_library.sync_roots). Nothing here reads a drive except add and set_home, which a person
asks for.

File: data/music_folders.json {"added": [paths], "homes": {account id: the folder's name in their home}}.
This module imports nothing of the music server (music_library imports it).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, json_locked, read_json

MAX_ADDED = 50
MY_MUSIC = "My Music"  # the name a player shows for a person's own Music folder (only they see it)
NOT_USERS = ("guest", "helper")
PICK = "Choose a shared folder, or a folder inside one."


class Refused(ValueError):
    """Why a folder can't be added: `code` (the API's error, the page words it in the reader's language)
    and the values it names."""

    def __init__(self, code: str, message: str, **params: Any):
        super().__init__(message)
        self.code, self.params = code, params


def _file() -> str:
    return os.path.join(config.DATA_DIR, "music_folders.json")


def settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    data = data if isinstance(data, dict) else {}
    added = data.get("added")
    homes = data.get("homes")
    data["added"] = (
        [str(p) for p in added if isinstance(p, str) and p.startswith("/")] if isinstance(added, list) else []
    )
    data["homes"] = {str(k): str(v) for k, v in homes.items() if v} if isinstance(homes, dict) else {}
    return data


@json_locked(lambda *a, **k: _file())
def _update(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    data = settings()
    change(data)
    atomic_write_json(_file(), data)
    return data


def _inside(path: str, top: str) -> bool:
    return path == top or path.startswith(top.rstrip("/") + "/")


# --- the folders ----------------------------------------------------------------------------------


def named() -> list[tuple[str, str]]:
    """[(name, path)] of every shared folder named Music (any case), by name."""
    from backend.services.share_access import known_shares

    found = {}
    for share in known_shares():
        name, path = str(share.get("name") or ""), str(share.get("path") or "")
        if name.casefold() == "music" and path.startswith("/"):
            found[name] = os.path.normpath(path)
    return sorted(found.items())


def added() -> list[str]:
    """The folders administrators added, as they were added (real paths)."""
    return list(settings()["added"])


def homes() -> list[tuple[str, str, str]]:
    """[(name, path, account id)] of the own Music folders turned on, of active people who may use the
    music server (a person who became a guest or helper, or whose account went, has none)."""
    from backend.services.user_spaces import home_of
    from backend.users_db import get_user_by_id

    out = []
    for user_id, folder in sorted(settings()["homes"].items()):
        user = get_user_by_id(user_id)
        if not user or user.get("status") != "active" or str(user.get("role_id") or "") in NOT_USERS:
            continue
        try:
            home = home_of(str(user.get("username") or ""))
        except ValueError:
            continue
        if home.startswith("/") and folder and "/" not in folder and folder not in (".", ".."):
            out.append((MY_MUSIC, os.path.normpath(os.path.join(home, folder)), user_id))
    return out


def homes_of(user_id: str) -> list[tuple[str, str]]:
    """[(name, path)] of the person's own Music folder while it is on (none or one)."""
    return [(name, path) for name, path, uid in homes() if uid == str(user_id)]


def roots() -> list[tuple[str, str]]:
    """[(name, path)] of every folder of the library: the Music folders, the added ones, then people's own.
    A folder inside another one (or holding one) is left out, the earlier kept."""
    out: list[tuple[str, str]] = []

    def take(name: str, path: str) -> None:
        if not any(_inside(path, p) or _inside(p, path) for _n, p in out):
            out.append((name, path))

    for name, path in named():
        take(name, path)
    for path in added():
        take(os.path.basename(path) or path, path)
    for name, path, _uid in homes():
        take(name, path)
    return out


def private() -> dict[str, str]:
    """{path: account id} of the own Music folders in the library: heard only by their owner."""
    kept = {p for _n, p in roots()}
    return {path: uid for _n, path, uid in homes() if path in kept}


def heard_by(person: dict[str, Any]) -> Callable[[str], bool]:
    """Whether a path may be heard by this person, as far as own folders go: a song in someone else's
    own Music folder, or anywhere in someone else's private folder, never is (an administrator's player
    too). Everything else is left to their folder rights. Reads no disk."""
    from backend import places

    me, name = str(person.get("user_id") or ""), str(person.get("username") or "").lower()
    owners = private()
    homes_roots = [os.path.normpath(h) for h in places.homes_roots(resolve=False)]

    def ok(path: str) -> bool:
        norm = os.path.normpath(str(path or ""))
        for root, owner in owners.items():
            if _inside(norm, root):
                return owner == me
        for top in homes_roots:
            if norm.startswith(top.rstrip("/") + "/"):
                return norm[len(top) :].strip("/").split("/", 1)[0].lower() == name
        return True

    return ok


# --- what administrators add ----------------------------------------------------------------------


def _share_of(real: str) -> dict[str, Any] | None:
    from backend.services.share_access import known_shares

    found = [s for s in known_shares() if str(s.get("path") or "").startswith("/")]
    found.sort(key=lambda s: -len(str(s.get("path"))))
    return next((s for s in found if _inside(real, os.path.normpath(str(s["path"])))), None)


def place(path: str) -> list[str]:
    """Where a library folder is, as its share's name and the folders below it ("Media", "Concerts");
    a folder outside every share is named by its own name only."""
    share = _share_of(path)
    if share is None:
        return [os.path.basename(path) or path]
    rel = os.path.relpath(path, str(share["path"]))
    return [str(share["name"])] + ([] if rel == "." else rel.split(os.sep))


def checked(path: str) -> str:
    """The folder to add, as its real path; Refused with the reason when it can't be. A shared folder
    or a folder inside one, that is there, is no link and is not already in the library (nor holds a
    folder that is). Never a private folder, the system's folders, Kiboto's own data or an encrypted
    folder."""
    from backend import places
    from backend.encrypted_places import inside_encrypted
    from backend.fsutil import protected_dirs
    from backend.services.path_access import SYSTEM_FOLDERS

    raw = str(path or "").strip()
    if not raw.startswith("/") or "\x00" in raw:
        raise Refused("music_folder_pick", PICK)
    norm = os.path.normpath(raw)
    real = os.path.realpath(norm)
    if real != norm:
        raise Refused("music_folder_link", "A link can't be added. Choose the folder it leads to.")
    if any(_inside(real, os.path.normpath(h)) or _inside(os.path.normpath(h), real) for h in places.homes_roots()):
        raise Refused(
            "music_folder_private",
            "Private folders can't be added. Each person turns on their own Music folder in My account.",
        )
    share = _share_of(real)
    if share is None or str(share.get("name") or "").casefold() in SYSTEM_FOLDERS:
        raise Refused("music_folder_pick", PICK)
    if any(_inside(d, real) or _inside(real, d) for d in protected_dirs()) or inside_encrypted(real):
        raise Refused("music_folder_system", "Kiboto's own folders and encrypted folders can't be added.")
    if not os.path.isdir(real):
        raise Refused("music_folder_missing", "That folder is not there.")
    for name, root in roots():
        if _inside(real, root):
            raise Refused("music_folder_inside", f"This folder is in the library already, in {name}.", name=name)
        if _inside(root, real):
            raise Refused(
                "music_folder_holds",
                f"{name} is inside this folder and in the library already. Remove it first.",
                name=name,
            )
    return real


def add(path: str) -> str:
    """Adds a folder (checked first); its real path. Refused when it can't be added."""
    real = checked(path)

    def change(data: dict[str, Any]) -> None:
        if len(data["added"]) >= MAX_ADDED:
            raise Refused("music_folders_full", f"At most {MAX_ADDED} added folders. Remove one first.", n=MAX_ADDED)
        if real not in data["added"]:
            data["added"].append(real)

    _update(change)
    return real


def remove(path: str) -> bool:
    """Takes an added folder out of the list; whether it was there. (A shared folder named Music stays.)"""
    norm = os.path.normpath(str(path or ""))
    if norm not in added():
        return False
    _update(lambda d: d.update(added=[p for p in d["added"] if p != norm]))
    return True


# --- each person's own Music folder ---------------------------------------------------------------


def home_folder(user_id: str) -> str:
    """The name of the person's own Music folder when they turned it on, else ""."""
    return settings()["homes"].get(str(user_id), "")


def own_folder(username: str) -> str:
    """The person's own Music folder (a folder named Music, any case, right in their private folder,
    never a link): its name, or "". Reads their private folder."""
    from backend.services.user_spaces import home_of

    try:
        home = home_of(username)
        with os.scandir(home) as it:
            names = sorted(e.name for e in it if e.name.casefold() == "music" and e.is_dir(follow_symlinks=False))
    except (OSError, ValueError):
        return ""
    return "Music" if "Music" in names else (names[0] if names else "")


def set_home(user_id: str, folder: str) -> None:
    """Turns the person's own Music folder on (its name) or off ("")."""

    def change(data: dict[str, Any]) -> None:
        if folder:
            data["homes"][str(user_id)] = folder
        else:
            data["homes"].pop(str(user_id), None)

    _update(change)
