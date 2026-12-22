"""File changes made over the file-sharing protocols, per shared folder (Activity, part B).

Off for every shared folder until an administrator turns it on for that folder. Then the changes
made to it over SMB (Samba's full_audit module, services/smb_audit.py) and WebDAV (Kiboto's own
front, services/webdav_activity.py) go to the file activity log: new files, saves, renames, moves,
deletes, new folders and permission changes. Reads are a tick of their own, at most one entry per
file, person and minute. Chosen people can be left out.

What happens inside the private home folders is never recorded, whatever is on. Entries wait in
memory and are written to history.db (on the app-data disk, never a storage drive) in batches by
the ShareActivity loop (services/share_activity_loop.py); a full queue drops the oldest and says so in the server log
and on the Activity settings card. Nothing here
touches a storage drive or makes a file operation wait.

SFTP and NFS are not covered (share_activity_loop.coverage says why): Kiboto's SFTP server is rclone behind a
pipe that only sees encrypted bytes, and NFS names no person.
"""

from __future__ import annotations

import collections
import os
import re
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.ignored_errors import ignored

THROTTLE_S = 60.0  # reads, saves and permission changes: one entry per file, person and minute
MAX_QUEUE = 20000
MAX_IGNORED = 50
# names systems make by themselves; never a change a person made
_NOISE_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini", ".localized", "icon\r"})
_NOISE_STARTS = ("._", "~$", ".~lock.")
_NOISE_PARTS = frozenset({".recyclebin", ".apdisk", ".temporaryitems", ".spotlight-v100", ".fseventsd", ".trashes"})
# temporary names apps save through (matched in lower case): Excel's old copy as <8 hex>.tmp,
# LibreOffice's lu<letters and digits>.tmp, a Mac app's safe save (Draft.txt.sb-1a2b3c4d-AbC123)
_SAVE_TEMP = re.compile(r"^(?:[0-9a-f]{8}\.tmp|lu[0-9a-z]+\.tmp|.+\.sb-[0-9a-f]{8}-[0-9a-z]{6})$")
# Excel's new copy: 8 hex digits in upper case and no extension (3A1F5C20). Matched as written and
# only with a letter in it, so a person's own 20261204 or 12345678 is never hidden; an Excel save
# whose name happens to be digits only shows as a write and a rename instead of one save.
_EXCEL_TEMP = re.compile(r"^(?=[0-9A-F]*[A-F])[0-9A-F]{8}$")

_queue: collections.deque[dict[str, Any]] = collections.deque(maxlen=MAX_QUEUE)
_lock = threading.Lock()
_dropped = [0, 0]  # since the last write, since Kiboto started (the settings card shows it)
_seen: dict[tuple[str, str, str], float] = {}
_cache: dict[str, Any] = {"mtime": None, "data": {}}


def _file() -> str:
    return os.path.join(config.DATA_DIR, "share_activity.json")


# --- settings -----------------------------------------------------------------------------------


def _all() -> dict[str, dict[str, Any]]:
    """Every shared folder's settings, by name; read again only when the file changed."""
    path = _file()
    try:
        mtime: float | None = os.stat(path).st_mtime_ns
    except OSError:
        mtime = None
    if mtime != _cache["mtime"]:
        data = read_json(path, {}) if mtime is not None else {}
        shares = data.get("shares") if isinstance(data, dict) else None
        _cache.update(mtime=mtime, data=shares if isinstance(shares, dict) else {})
    return _cache["data"]


def get(name: str) -> dict[str, Any]:
    """A shared folder's settings: on (bool), reads (bool), ignore (names), path."""
    raw = _all().get(name) or {}
    return {
        "on": bool(raw.get("on")),
        "reads": bool(raw.get("reads")),
        "ignore": [str(n) for n in raw.get("ignore") or [] if isinstance(n, str)],
        "path": str(raw.get("path") or ""),
    }


@json_locked(lambda *a, **k: _file())
def put(name: str, path: str, on: bool, reads: bool, ignore: list[str]) -> dict[str, Any]:
    """Saves a shared folder's settings; the folder's path is kept with them, so a change can be
    matched to its folder without asking the storage which folders there are."""
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    data = data if isinstance(data, dict) else {}
    found = data.get("shares")
    shares: dict[str, Any] = found if isinstance(found, dict) else {}
    names = sorted({str(n).strip().lower() for n in ignore if str(n).strip()})[:MAX_IGNORED]
    shares[name] = {"on": bool(on), "reads": bool(on and reads), "ignore": names, "path": os.path.normpath(path)}
    data["shares"] = shares
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    atomic_write_json(_file(), data)
    _cache["mtime"] = None
    return get(name)


@json_locked(lambda *a, **k: _file())
def forget(name: str) -> bool:
    """A shared folder that was deleted (or now points at another folder) loses its settings: a
    new one under the same name starts unrecorded. Returns whether there was anything to forget."""
    if not os.path.exists(_file()):
        return False
    data = read_json(_file(), {})
    shares = data.get("shares") if isinstance(data, dict) else None
    if not isinstance(shares, dict) or name not in shares:
        return False
    del shares[name]
    atomic_write_json(_file(), data)
    _cache["mtime"] = None
    return True


def forget_unless_at(name: str, path: str) -> bool:
    """Forgets a shared folder's settings when they were saved for another folder than `path`."""
    saved = get(name)["path"]
    return bool(saved) and saved != os.path.normpath(path) and forget(name)


def _inside(path: str, root: str) -> bool:
    norm = os.path.normpath(path or "/")
    return norm == root or norm.startswith(root.rstrip("/") + "/")


def any_on() -> bool:
    return bool(on_names())


def on_names() -> list[str]:
    """The shared folders whose changes are recorded."""
    return [n for n, s in _all().items() if isinstance(s, dict) and s.get("on")]


def on_for_share(name: str, path: str = "") -> dict[str, Any] | None:
    """The settings of a shared folder that is recorded, by its name; None when it is not, or when
    `path` (the changed file) is outside the folder they were saved for: a share of that name made
    later on another folder is not the one an administrator turned on."""
    rule = get(name) if name in _all() else None
    if not rule or not rule["on"]:
        return None
    return rule if not path or not rule["path"] or _inside(path, rule["path"]) else None


def on_for_path(path: str) -> tuple[str, dict[str, Any]] | None:
    """(name, settings) of the recorded shared folder a path is in (the innermost), by the words of
    the path only."""
    best: tuple[str, dict[str, Any]] | None = None
    for name in _all():
        rule = get(name)
        root = rule["path"]
        if not rule["on"] or not root or root == "/":
            continue
        if _inside(path, root) and (best is None or len(root) > len(best[1]["path"])):
            best = (name, rule)
    return best


def private(path: str) -> bool:
    """Whether a shared folder is the private home folders or inside them: never recorded. (One
    that holds them is recorded, but never what happens inside them.)"""
    from backend.services.file_activity import in_private

    return in_private(path)


# --- what gets recorded ---------------------------------------------------------------------------


def noise(path: str) -> bool:
    """Files a system makes by itself (.DS_Store, ._ resource forks, Office lock files, the Recycle
    Bin's own folder) and the temporary names apps save through: not a person's change."""
    parts = [p.lower() for p in (path or "").split("/") if p]
    if not parts:
        return True
    base = parts[-1]
    office_temp = base.startswith("~wr") and base.endswith(".tmp")  # Word's own copies while it saves
    office_temp = office_temp or bool(_SAVE_TEMP.match(base) or _EXCEL_TEMP.match(path.rstrip("/").rsplit("/", 1)[-1]))
    return base in _NOISE_NAMES or base.startswith(_NOISE_STARTS) or office_temp or bool(_NOISE_PARTS & set(parts))


def _throttled(user: str, path: str, action: str, now: float) -> bool:
    """Reads, saves and permission changes: at most one entry per file, person and minute. A save
    or a permission change just after the file was made or saved is part of that save."""
    keys = {"read": ("read",), "write": ("create", "write"), "permissions": ("create", "write", "permissions")}
    with _lock:
        if len(_seen) > 50000:
            for k in [k for k, ts in _seen.items() if now - ts > THROTTLE_S]:
                _seen.pop(k, None)
        recent = any(now - _seen.get((user, path, k), -1e18) < THROTTLE_S for k in keys.get(action, ()))
        if action in ("create", "write", "read", "permissions") and not recent:
            _seen[(user, path, action)] = now
        return recent


def note(
    protocol: str,
    action: str,
    path: str,
    user: str,
    ip: str = "",
    *,
    share: str = "",
    target: str = "",
    device: str = "",
    detail: str = "",
    items: int | None = None,
    ts: float | None = None,
    who: str = "",
    friend: bool = False,
) -> bool:
    """One change over a file-sharing protocol; queued when its shared folder is recorded and the
    change may be (not private, not a person left out, not a read unless reads are ticked, not
    within the minute of the same one). Returns whether it was queued. Never raises. `who`: the name
    as it is shown when it is not an account of this box ("Jo at Sam's Kiboto", ADR 0028 F6); `friend`:
    a change from a friend's box, never left out by the folder's list of this box's people."""
    try:
        from backend.services.file_activity import ACTIONS, in_private

        if action not in ACTIONS or (in_private(path) and (not target or in_private(target))):
            return False
        if action in ("rename", "move") and target:
            new = target  # a move's target is the folder: the file keeps its name or takes the detail's
            if action == "move":
                name = detail[len("new name: ") :] if detail.startswith("new name: ") else os.path.basename(path)
                new = os.path.join(target, name)
            if noise(path) and not noise(new):
                action, path, target, detail = "write", new, "", ""  # a save through a temporary file
        found = (share, on_for_share(share, path)) if share else on_for_path(path)
        if (not found or not found[1]) and target:
            found = on_for_path(target)
        rule = found[1] if found else None
        name = (user or "").strip().lower()
        if friend:
            name = "friend:" + name  # its own throttle key: never the same as an account of this box
        if not rule or (not friend and name in rule["ignore"]) or (action == "read" and not rule["reads"]):
            return False
        if noise(path) or (target and noise(target)):
            return False
        now = ts if ts is not None else time.time()
        if action in ("read", "write", "permissions", "create") and _throttled(name, path, action, now):
            return False
        shown = " ".join(str(who).split())[:160] if who else name
        row = {"ts": now, "username": shown, "ip": ip, "action": action, "path": path, "target": target}
        row.update(detail=detail, protocol=protocol, device=device, items=items)
        with _lock:
            if len(_queue) == _queue.maxlen:
                _dropped[0] += 1
                _dropped[1] += 1
            _queue.append(row)
        return True
    except (OSError, ValueError, TypeError, KeyError):
        ignored("backend.services.share_activity.note")
        return False


def flush() -> int:
    """Writes what waits, in one go; returns how many were written."""
    from backend.services import file_activity

    with _lock:
        rows = list(_queue)
        _queue.clear()
        dropped, _dropped[0] = _dropped[0], 0
    if dropped:
        logger.warning("[Activity] %s file changes were not recorded: more came than could be written", dropped)
    return file_activity.add_rows(rows) if rows else 0


def dropped() -> int:
    """How many file changes were left out since Kiboto started: more came than could be written."""
    return _dropped[1]


def _reset_for_tests() -> None:
    with _lock:
        _queue.clear()
        _seen.clear()
        _dropped[:] = [0, 0]
    _cache.update(mtime=None, data={})
