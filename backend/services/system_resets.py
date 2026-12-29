"""Reset, "Settings to new", the web process's side (Kiboto OS): what the page shows before the password,
and a fresh copy of the settings on a pool that was read back. Root does the rest (system_reset)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
import zipfile
import zlib
from typing import Any

from backend import door, machine_key
from backend.config import logger
from backend.errors import SaidError
from backend.services import backup_engine, boot_environments, pool_copy, system_reset

COPY_COUNTS_FOR = 1800.0  # a copy made for this reset is fresh for half an hour
MARK = 64  # letters of the web process's half of a list's mark; root's half follows
# everything on the closed list, by the words the page has for it
KINDS = (
    ("notes", ("notes.db",)),
    ("calendars", ("calendar_data.json", "contacts.db")),
    ("papers", ("papers.db", "papers_filed", "papers_inbox")),
    ("chats", ("ai_conversations.db", "kib_favorites.json")),
    ("appnotes", ("app_notes.json",)),
    (
        "albums",
        ("photo_albums.json", "photo_smart_albums.json", "photo_faces.json", "photo_not_alike.json", "rag_index.db"),
    ),
    (
        "marks",
        ("photo_my_marks.json", "photo_rules.json", "photo_prefs.json", "photo_household.json", "photo_undo"),
    ),
    ("lists", ("music_library.db", "media_progress.db")),
    ("videos", ("videos_ratings.json", "videos_intros.json", "subtitles", "watch_together.json")),
    (
        "written",
        ("stacks", "git", "git_stacks.json", "sideloaded_apps.json", "user_scripts.json", "terminal_snippets"),
    ),
    ("models", ("models",)),
    ("labels", ("fm_labels.json", "fm_favorites.json")),
    ("recent", ("docs_recent.json",)),
    ("looks", ("avatars",)),
    ("backgrounds", ("wallpapers",)),
    ("splash", ("lcd_splash",)),
    ("keys", ("offsite_keys", "offsite_repos.json")),
    ("remotes", ("rclone", "remotes_meta.json", "backup_jobs.json")),
    ("box", ("secret.key", "secret.key.previous", "secret_box_v2")),
    ("friends", ("federation", "federation.json")),
    ("logs", ("logs", "door-audit.log", "docker-proxy-audit.log")),
)
# of these kinds a copy of the settings leaves something out; the backup's own rule says so each time
LEFT_OUT = {
    "papers": "papers_filed/scan.jpg",
    "written": "stacks/app/tool.py",
    "backgrounds": "wallpapers/beach.jpg",
    "friends": "federation/key",
    "logs": "logs/kiboto.log",
}
_made: dict[str, tuple[float, Any]] = {}  # pool -> when a copy was written there and read back, and which file
_one = threading.Lock()


def page() -> dict[str, Any]:
    """What goes, what stays, what is closed, and what earlier resets keep. `mark` stands for this list:
    ask() wants to see it again."""
    seen = door.via("sysreset.look", system_reset.look_here)
    names = set(seen.pop("names", []))
    kinds = [kind for kind, files in KINDS if names & set(files)]
    shown = _shown()
    return {
        **seen,
        "mark": _mark(shown) + seen["mark"] if seen["mark"] else "",
        "kinds": kinds,
        "left_out": [k for k in kinds if k in LEFT_OUT and not backup_engine._wanted(LEFT_OUT[k], 1)],
        **{key: len(shown[key]) for key in ("people", "apps", "copies", "old_copies", "machines", "light")},
        "pools": shown["pools"],
        "on_disk": {"apps": shown["on_disk"], "bytes": _bytes(shown["on_disk"])},
        "stands_in": _stands_in(),
    }


def _shown() -> dict[str, list[str]]:
    """Everything on the list that the web process counts, by name."""
    return {
        "people": _people(),
        "apps": _apps(),
        "copies": [str(c.get("name")) for c in boot_environments._read_status("").get("copies") or []],
        "old_copies": _old_copies(),
        "pools": [str(r["name"]) for r in pool_copy.pools()],
        "on_disk": _on_disk(),
        "machines": _machines(),
        "light": _light(),
    }


def _mark(shown: dict[str, list[str]]) -> str:
    return hashlib.sha256(json.dumps({k: sorted(v) for k, v in shown.items()}, sort_keys=True).encode()).hexdigest()


def _old_copies() -> list[str]:
    """The copies of the settings Kiboto keeps on the system disk, made daily and before updates: they go."""
    from backend.config import DATA_DIR
    from backend.services import data_health

    return [str(d) for d in data_health._snapshot_dirs(DATA_DIR)]


def _people() -> list[str]:
    from backend.users_db import list_users

    return [str(u["id"]) for u in list_users()]


def _apps() -> list[str]:
    from backend.hardware.docker_stats import is_kiboto_own, read_docker_containers

    rows = [(str(c.get("id")), str(c.get("name"))) for c in read_docker_containers()]
    return [name for id_, name in rows if not is_kiboto_own(id_, name)]


def _machines() -> list[str]:
    from backend.services import vm_qemu

    return [str(m.get("id") or m.get("name")) for m in vm_qemu._load_vms()]  # not how each one is now


def _light() -> list[str]:
    """Light machines: they stay, start by themselves and keep the shared folders they were given."""
    from backend.services import lxc_machines

    return [str(m.get("name")) for m in lxc_machines.containers()]


def _apps_folder() -> str:
    from backend import config

    return os.path.join(config.POOL_PATH, "appdata")


def _on_disk() -> list[str]:
    """The apps that keep something in folders on the system disk; it stays."""
    from backend.hardware.pal import system_disk

    return sorted(system_disk._folders(_apps_folder())) if system_disk.on_it(_apps_folder()) else []


def _bytes(names: list[str]) -> int:
    from backend.hardware.pal import system_disk

    return sum(system_disk.allocated(os.path.join(_apps_folder(), n)) for n in names)


def _stands_in() -> bool:
    from backend.services import ha_link

    return bool(ha_link.role())


def copy_now() -> dict[str, Any]:
    """Writes the settings to every pool that is awake, reads each copy back and opens it. A copy that
    can't be opened counts as none."""
    with _one:
        _made.clear()
        said = pool_copy.copy_if_due(force=True)
        good, bad = [], []
        for row in pool_copy.pools():
            name = str(row["name"])
            try:
                if said.get(name) != "copied":
                    raise ValueError(said.get(name) or "not written")
                which = _read_back(row)
            except (OSError, RuntimeError, ValueError, KeyError, EOFError, zipfile.BadZipFile, zlib.error) as e:
                logger.warning("[Reset] no good copy of the settings on %s: %s", name, e)
                bad.append(name)
                continue
            _made[name] = (time.time(), which)
            good.append(name)
        return {"copied": good, "failed": bad, "at": int(time.time())}


def _open_copy(row: dict[str, Any]) -> tuple[int, int]:
    """The copy on this pool and its wrapped key, opened without following a link."""
    top = os.open(row["mountpoint"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    folder = pool_copy._sub(top, pool_copy.FOLDER)
    os.close(top)
    if folder is None:
        raise ValueError("no folder")
    try:
        fd = pool_copy._plain(folder, pool_copy.ARCHIVE, pool_copy.MAX_ARCHIVE)
        key = pool_copy._plain(folder, pool_copy.WRAPPED, pool_copy.MAX_SMALL)
    finally:
        os.close(folder)
    if fd is None or key is None:
        for one in (fd, key):
            if one is not None:
                os.close(one)
        raise ValueError("no archive or no key")
    return fd, key


def _which(*fds: int) -> list[tuple[int, ...]]:
    """Which files these are, to know them again."""
    return [(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) for st in map(os.fstat, fds)]


def _read_back(row: dict[str, Any]) -> list[tuple[int, ...]]:
    """Opens the whole copy with the key beside it, and says which files those were."""
    fd, key = _open_copy(row)
    with os.fdopen(fd, "rb") as f, os.fdopen(key, "r", encoding="utf-8") as k:
        which = _which(f.fileno(), k.fileno())
        data_key = machine_key.key_text()
        machine_key.check_pair(data_key, k.read())
        plain = backup_engine.decrypt_backup(f.read(), pool_copy.passphrase(data_key))
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        if z.testzip() is not None or not {backup_engine.MANIFEST_NAME, "users.db"} <= set(z.namelist()):
            raise ValueError("not whole")
    return which


def still_there(names: list[str]) -> bool:
    """Whether every copy the person was shown is there as it was read back, half an hour ago at most."""
    rows = {str(r["name"]): r for r in pool_copy.pools()}
    for name in names:
        at, which = _made.get(name, (0.0, None))
        if name not in rows or not 0 <= time.time() - at < COPY_COUNTS_FOR:
            return False
        try:
            fds = _open_copy(rows[name])
        except (OSError, ValueError):
            return False
        try:
            if _which(*fds) != which:
                return False
        finally:
            for fd in fds:
                os.close(fd)
    return True


def ask(user_id: str, password: str, seen: str, copied: list[str], without_copy: bool) -> dict[str, Any]:
    """Root checks the password, then everything is ready for the restart: exactly what the list showed
    (`seen`, its mark), with the copies it named (`copied`). A verified copy is required."""
    if _stands_in():
        raise SaidError("Another Kiboto stands in for this one. End that first.", "sysreset_stands_in")
    if not copied or without_copy:
        raise SaidError("There is no fresh copy of the settings on a pool.", "sysreset_no_copy")
    with _one:
        shown = _shown()
        if (
            seen[:MARK] != _mark(shown)
            or len(copied) != len(set(copied))
            or sorted(copied) != sorted(shown["pools"])
            or not still_there(copied)
        ):
            raise SaidError("Something has changed since the list was made. Look at it again.", "sysreset_changed")
        args = {"user_id": user_id, "password": password, "seen": seen[MARK:]}
        return door.via("sysreset.ask", system_reset.ask_here, **args)


def cancel() -> dict[str, Any]:
    return door.via("sysreset.cancel", system_reset.cancel_here)
