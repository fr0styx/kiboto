"""Guards on every path into a cloud folder or another server (ADR 0021).

A mount under /mnt/remotes reads through the network: a cloud that stops answering, or an NFS
server that went away, must never hang a request, a background pass or the server. One helper says
whether a path is in one (from the path's words alone, never a disk read), and the callers that
read files there go through it:

- preview, download and streaming read the first byte in a separate process with a time limit
  (`reachable`), so a hung mount answers "Can't reach it" instead of a hung page;
- thumbnails are made for rows on screen only, at most two at a time per remote (`slot`); the
  background pass skips remotes (thumb_prefetch);
- folder sizes are never counted, "search everywhere" leaves remotes out, the content index
  refuses them (each caller asks `is_remote`);
- every use is noted (`touch`), so a remote nobody used for 15 minutes is let go (remote_mounts).
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

from backend.services import remote_meta

FIRST_BYTE_SECS = 10.0  # how long a preview waits for the first byte from a remote
THUMBS_AT_ONCE = 2  # thumbnails made at the same time per remote
SLOT_WAIT_SECS = 30.0

# where a delete in a cloud folder goes: the provider's own bin (F14). Others delete for good.
PROVIDER_BINS = {"drive": "Google Drive", "onedrive": "OneDrive", "dropbox": "Dropbox", "box": "Box"}
NO_BIN_WHEN = {"drive": ("use_trash", "false"), "onedrive": ("hard_delete", "true")}

_used: dict[tuple[str, str], float] = {}
_slots: dict[tuple[str, str], threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()


class RemoteBusy(RuntimeError):
    """Too many thumbnails are being made from this remote already."""


def is_remote(path: str) -> bool:
    """Whether `path` is inside a cloud folder or server mount (from its words; no disk read)."""
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    return norm.startswith(remote_meta.remotes_root() + "/")


def split(path: str) -> tuple[str, str, str] | None:
    """(owner, name, path inside) of a path in a remote; owner is "" for a shared remote."""
    if not is_remote(path):
        return None
    norm = os.path.normpath(str(path)).replace("\\", "/")
    parts = norm[len(remote_meta.remotes_root()) + 1 :].split("/")
    if parts[0] == remote_meta.PEOPLE:
        if len(parts) < 3 or not parts[1] or not parts[2]:
            return None
        return parts[1].lower(), parts[2], "/".join(parts[3:])
    return "", parts[0], "/".join(parts[1:])


def mount_root(owner: str, name: str) -> str:
    return remote_meta.personal_path(owner, name) if owner else os.path.join(remote_meta.remotes_root(), name)


def conf_sections(conf: str) -> dict[str, dict[str, str]]:
    from backend.services import rclone_conf

    try:
        cfg = rclone_conf.read(conf)
    except rclone_conf.ConfError:
        return {}
    return {s: dict(cfg.items(s)) for s in cfg.sections()}


def conf_of(owner: str) -> str:
    """The settings file of the shared remotes or of a person's own ('' when no account has the name)."""
    import backend.config as config

    if not owner:
        return config.RCLONE_CONFIG_FILE
    try:
        return remote_meta.person_conf(owner)
    except ValueError:
        return ""


def settings_of(owner: str, name: str) -> dict[str, str]:
    """A remote's rclone settings (type and options; read from the file, no rclone run)."""
    conf = conf_of(owner)
    return conf_sections(conf).get(name, {}) if conf else {}


def _bin(owner: str, settings: dict[str, str], depth: int = 0) -> tuple[str, str]:
    """("provider", its name) when a delete goes to the provider's own bin, else ("none", "")."""
    kind = settings.get("type", "")
    if kind == "crypt" and depth < 3:
        under = str(settings.get("remote") or "").split(":", 1)[0]
        return _bin(owner, settings_of(owner, under), depth + 1) if under else ("none", "")
    off = NO_BIN_WHEN.get(kind)
    if kind in PROVIDER_BINS and not (off and str(settings.get(off[0], "")).lower() == off[1]):
        return "provider", PROVIDER_BINS[kind]
    return "none", ""


def describe(path: str) -> dict[str, Any] | None:
    """What the File Explorer says about the remote a path is in: its name and kind, where deletes
    go, whether it is an rclone crypt remote (stored encrypted)."""
    where = split(path)
    if where is None:
        return None
    owner, name, _inside = where
    server = None if owner else remote_meta.server(name)
    if server is not None:
        return {
            "name": name,
            "owner": "",
            "kind": "nfs",
            "type": "nfs",
            "path": mount_root("", name),
            "bin": "none",
            "provider": "",
            "crypt": False,
        }
    settings = settings_of(owner, name)
    bin_kind, provider = _bin(owner, settings)
    friend = None if owner else remote_meta.friend_of(remote_meta.record(name))
    if friend is not None:  # a friend's shared folder (ADR 0028 F6): deletes go to that box's Recycle Bin
        bin_kind, provider = "provider", str(friend.get("box") or "")
    return {
        "name": name,
        "owner": owner,
        "kind": "cloud",
        "type": settings.get("type", ""),
        "path": mount_root(owner, name),
        "bin": bin_kind,
        "provider": provider,
        "crypt": settings.get("type") == "crypt",
    }


# a person whose own cloud accounts may point at this machine (as when one is connected): a files admin
_REACH_HERE_SCOPES = ("superadmin", "storage:admin", "shares:manage")


def may_reach_here(owner: str) -> bool:
    """Whether `owner`'s own cloud accounts may name this machine: an admin's may, nobody else's
    (an account that cannot be read counts as not an admin's)."""
    import sqlite3

    from backend.auth import has_scope
    from backend.users_db import get_user_by_username

    try:
        user = get_user_by_username(owner) or {}
    except (sqlite3.Error, OSError, ValueError):
        return False
    scopes = [str(s) for s in user.get("scopes") or []]
    return any(has_scope(scopes, s) for s in _REACH_HERE_SCOPES)


def away_from_here(owner: str, name: str) -> None:
    """ValueError when a person's own remote (or the remote an encrypted one wraps) names this
    machine, an app or VM on it, a link-local address or a cloud's metadata service now: rclone looks
    a server's name up again at each run, and a name the person controls may point here by now
    (R5-SECSTORE-7). Checked before every mount, copy, move and search, not only when connected."""
    from backend.services import ssrf_guard

    seen: set[str] = set()
    while name and name not in seen and len(seen) < 4:
        seen.add(name)
        settings = settings_of(owner, name)
        ssrf_guard.away_from_here(settings)
        name = str(settings.get("remote") or "").split(":", 1)[0] if settings.get("type") == "crypt" else ""


def rclone_spec(path: str) -> tuple[str, str] | None:
    """("name:path", settings file) for rclone to reach a path in a cloud remote without the mount;
    None for an NFS server, a path outside remotes or an owner no account has. Every rclone run on a
    remote by its spec (copies, moves, search) comes through here, so a person's own remote (not an
    admin's) is checked again first (away_from_here): ValueError when it points at this machine."""
    where = split(path)
    if where is None:
        return None
    owner, name, inside = where
    if not owner and remote_meta.server(name) is not None:
        return None
    if owner and not may_reach_here(owner):
        away_from_here(owner, name)
    root = str(remote_meta.record(name).get("remote_path") or "") if not owner else ""
    sub = "/".join(p for p in (root.strip("/"), inside) if p)
    conf = conf_of(owner)
    return (f"{name}:{sub}", conf) if conf else None


def touch(path: str) -> None:
    """Notes a use of the remote a path is in (a listing, preview, copy or open file)."""
    where = split(path)
    if where is not None:
        _used[(where[0], where[1])] = time.monotonic()


def last_used(owner: str, name: str) -> float | None:
    return _used.get((owner, name))


def forget(owner: str, name: str) -> None:
    _used.pop((owner, name), None)


_PROBE = (
    "import os, stat, sys\n"
    "p = sys.argv[1]\n"
    "st = os.stat(p)\n"
    "if stat.S_ISREG(st.st_mode):\n"
    "    with open(p, 'rb') as f:\n"
    "        f.read(1)\n"
)


def reachable(path: str, timeout: float | None = None, run: Any = None) -> bool:
    """Whether the first byte of a file (or a folder's details) in a remote comes within the time
    limit. Read in a process of its own, which is stopped when it takes too long: a thread stuck in
    a hung mount could never be stopped."""
    limit = FIRST_BYTE_SECS if timeout is None else timeout
    runner = run or subprocess.run
    try:
        res = runner(
            [sys.executable, "-I", "-c", _PROBE, str(path)],
            capture_output=True,
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        return False
    return getattr(res, "returncode", 1) == 0


@contextlib.contextmanager
def slot(path: str, wait: float | None = None) -> Iterator[None]:
    """At most THUMBS_AT_ONCE thumbnails at a time from one remote; a local path is not limited."""
    where = split(path)
    if where is None:
        yield
        return
    key = (where[0], where[1])
    with _slots_lock:
        sem = _slots.setdefault(key, threading.BoundedSemaphore(THUMBS_AT_ONCE))
    if not sem.acquire(timeout=SLOT_WAIT_SECS if wait is None else wait):
        raise RemoteBusy(where[1])
    try:
        yield
    finally:
        sem.release()


DELETE_SECS = 300.0
_DELETE = (
    "import os, shutil, sys\n"
    "p = sys.argv[1]\n"
    "if os.path.isdir(p) and not os.path.islink(p):\n"
    "    shutil.rmtree(p)\n"
    "else:\n"
    "    os.remove(p)\n"
)


def delete(path: str, timeout: float | None = None, run: Any = None) -> None:
    """Deletes an item in a cloud folder or server (F14): through the mount, so the provider's own
    rules apply (Google Drive, OneDrive, Dropbox and Box keep it in their bin; a server deletes it
    for good); in a process of its own, stopped when the remote stops answering."""
    runner = run or subprocess.run
    try:
        res = runner(
            [sys.executable, "-I", "-c", _DELETE, str(path)],
            capture_output=True,
            text=True,
            timeout=DELETE_SECS if timeout is None else timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("The cloud folder stopped answering while deleting.") from None
    if getattr(res, "returncode", 1) != 0:
        err = (getattr(res, "stderr", "") or "").strip().splitlines()
        raise RuntimeError(err[-1] if err else "Could not delete it there.")
    touch(path)


def leaves_encryption(sources: list[str], destination_dir: str) -> bool:
    """Whether files would go from an open encrypted folder into a cloud folder or server that does
    not encrypt them (anything but an rclone crypt remote): the person is asked first."""
    from backend.encrypted_places import inside_encrypted

    if not is_remote(destination_dir):
        return False
    info = describe(destination_dir) or {}
    if info.get("crypt"):
        return False
    return any(inside_encrypted(str(src), resolve=False) for src in sources)


UNREACHABLE_SECS = 600.0  # how long "Can't reach it" is shown after a failed open or read
_errors: dict[tuple[str, str], tuple[float, str]] = {}


def note_error(owner: str, name: str, error: str) -> None:
    """The last failure to open or read a remote, shown as "Can't reach it" for a while."""
    _errors[(owner, name)] = (time.monotonic(), str(error or "")[:300])


def last_error(owner: str, name: str) -> str:
    hit = _errors.get((owner, name))
    if hit and time.monotonic() - hit[0] < UNREACHABLE_SECS:
        return hit[1]
    return ""


def clear_error(owner: str, name: str) -> None:
    _errors.pop((owner, name), None)


def require_reachable(path: str, timeout: float | None = None) -> None:
    """For a path in a remote: its use noted, and an ApiError (504 cloud_unreachable) when its first
    byte does not come in time; a local path passes untouched."""
    where = split(path)
    if where is None:
        return
    touch(path)
    if reachable(path, timeout):
        return
    from backend.errors import ApiError, said

    note_error(where[0], where[1], "no answer in time")
    raise ApiError(
        504,
        f"Can't reach {where[1]} right now. Try again in a moment.",
        "cloud_unreachable",
        said("cloudf_unreachable", name=where[1]),
    )


def under_remotes(path: str) -> bool:
    """The remotes folder itself or anything in it: never walked by a search or a count."""
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    return norm == remote_meta.remotes_root() or is_remote(norm)
