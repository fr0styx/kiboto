"""Who did what to which file (FEAT-12).

The File Explorer and the file API record deletes, renames, moves, copies, restores, uploads,
new folders and archives here, in history.db. Changes made over SMB and WebDAV come here too,
for the shared folders an administrator turned that on for (services/share_activity.py), in
batches. Each entry says which way it came (`protocol`) and from which device. Administrators
(audit:read) can search it in Settings → Security; entries older than 90 days are removed, and
past a size cap the oldest go early, after an alert (table_cap).
Recording never fails a file operation: a database error is logged and the operation goes on.

What happens inside the private home folders is never written here. A move between a shared
folder and a private one keeps the shared folder's side; the private side is only whose folder
it is. A person's own changes in their home stay in memory for their Recent list only.
"""

from __future__ import annotations

import collections
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from backend.config import logger
from backend.ignored_errors import ignored

RETENTION_DAYS = 90  # until the household chooses another in Activity's Settings (keep_days)
MAX_LIMIT = 500
MAX_ROWS = 2_000_000  # about 600 MB of history.db at the most; an alert goes out first (table_cap)
ACTIONS = (
    "delete",  # moved to the Recycle Bin
    "delete_permanent",
    "rename",
    "move",
    "copy",
    "restore",
    "empty_bin",
    "upload",
    "mkdir",
    "new_file",  # an empty file made in the File Explorer (FM-1)
    "archive",
    "extract",
    # from the file-sharing protocols (services/share_activity.py)
    "create",  # a new file
    "write",  # a file saved: new or changed
    "permissions",
    "read",  # only for shared folders whose administrator ticked reads too
)
# which way a change came; older entries have none and read as explorer or api
PROTOCOLS = ("explorer", "api", "smb", "webdav", "sftp", "nfs")
COLUMNS = ("id", "ts", "username", "ip", "action", "path", "target", "detail", "via", "protocol", "device", "items")
PRIVATE_PER_PERSON = 200
PRIVATE_PEOPLE = 500
# a person's own changes inside private folders, in memory only (their Recent list, FM-1)
_PRIVATE: collections.OrderedDict[str, collections.deque[dict[str, Any]]] = collections.OrderedDict()
_PRIVATE_LOCK = threading.Lock()
_PRUNE_EVERY = 3600.0
_last_prune = [0.0]
_cap_state: dict[str, Any] = {"warned": 0.0, "rows": 0, "dropped_early": 0}
# home folders outside the current homes root (an old root after a move, a home set elsewhere)
_OTHER_HOMES_FOR = 60.0
_other_homes: dict[str, Any] = {}


def _who(principal: Any) -> tuple[str, str]:
    username = str(getattr(principal, "username", "") or "")
    via = "api token" if getattr(principal, "is_api_token", False) else ""
    return username, via


def _outside_encryption(path: str, target: str, detail: str) -> tuple[str, str, str]:
    """Names inside an encrypted folder stay inside it: the log keeps only the folder (NSEC-3)."""
    from backend.encrypted_places import place_of

    def folder(p: str) -> tuple[str, bool]:
        top = place_of(p, resolve=False) if p else None
        return (top, True) if top else (p, False)

    path, hid = folder(path or "")
    target, hid_t = folder(target or "")
    if hid or hid_t:
        detail = "inside an encrypted folder"
    return path, target, detail


def _homes() -> str:
    from backend import places

    return os.path.normpath(places.homes_root())


def other_homes(homes: str | None = None) -> tuple[tuple[str, bool], ...]:
    """Home folders outside the current homes root, as (folder, whether it holds homes): each
    person's own folder set elsewhere, and the pool's homes folder that WebDAV and SFTP fall back
    to or that held the homes before they moved. Read from users.db at most once a minute."""
    from backend.config import POOL_PATH

    homes = os.path.normpath(homes if homes is not None else _homes())
    hit = _other_homes.get(homes)
    if hit and time.time() - hit[0] < _OTHER_HOMES_FOR:
        return hit[1]
    found: dict[str, bool] = {os.path.normpath(os.path.join(POOL_PATH, "homes")): True}
    try:
        from backend.users_db import users_db_session

        with users_db_session(readonly=True) as conn:
            for (home,) in conn.execute("SELECT home_directory FROM users WHERE home_directory != ''"):
                found.setdefault(os.path.normpath(str(home)), False)
    except sqlite3.Error:
        ignored("backend.services.file_activity.other_homes")
    # never a folder that holds the pool or the homes root: that would leave nothing to record
    keep = [d for d in sorted(found) if d.count("/") >= 2 and not _under(d, homes) and not _under(POOL_PATH, d)]
    kept: list[tuple[str, bool]] = []
    for d in keep:
        if _under(homes, d) or any(_under(d, prev) for prev, _ in kept):
            continue
        kept.append((d, found[d]))
    dirs = tuple(kept)
    _other_homes[homes] = (time.time(), dirs)
    return dirs


def _under(norm: str, root: str) -> bool:
    return norm == root or norm.startswith(root.rstrip("/") + "/")


def in_private(path: str, homes: str | None = None) -> bool:
    """Whether a path is inside the private home folders (the folder that holds them counts too:
    each name in it is someone's home), or inside a home folder kept elsewhere (other_homes). By its
    words only: nothing on a disk is looked at."""
    if not path:
        return False
    homes = homes if homes is not None else _homes()
    norm = os.path.normpath(path)
    return _under(norm, homes) or any(_under(norm, d) for d, _holds in other_homes(homes))


def private_check() -> Callable[[str], bool]:
    """in_private with the homes folder looked up once, for a check of many paths (no drive read)."""
    homes = _homes()
    return lambda path: in_private(path, homes)


def mask_private(path: str, homes: str) -> str:
    """A private path as it may be written down: whose folder it is, not what is in it."""
    if _under(path, homes):
        return mask_home(path, homes)
    for d, holds in other_homes(homes):
        if _under(path, d):
            return mask_home(path, d) if holds else (d + "/…" if path != d else d)
    return path


def private_parts(path: str, target: str = "", homes: str | None = None) -> tuple[str, str] | None:
    """(path, target) as they may be written down, or None when the change is inside the private
    folders only. A move between a shared folder and a private one keeps the shared side; the
    private side becomes whose folder it is (mask_home)."""
    homes = homes if homes is not None else _homes()
    in_path, in_target = in_private(path, homes), in_private(target, homes)
    if in_path and (in_target or not target):
        return None
    path = mask_private(os.path.normpath(path), homes) if in_path else path
    return path, (mask_private(os.path.normpath(target), homes) if in_target else target)


def _keep_private(username: str, row: dict[str, Any]) -> None:
    if not username:
        return
    with _PRIVATE_LOCK:
        mine = _PRIVATE.pop(username, None) or collections.deque(maxlen=PRIVATE_PER_PERSON)
        mine.append(row)
        _PRIVATE[username] = mine
        while len(_PRIVATE) > PRIVATE_PEOPLE:
            _PRIVATE.popitem(last=False)


def _device() -> str:
    from backend.auth import CLIENT_UA_CTX
    from backend.services.known_devices import describe

    return describe(CLIENT_UA_CTX.get())[:80]


def record(action: str, path: str, principal: Any = None, target: str = "", detail: str = "") -> bool:
    """Adds one entry from the File Explorer or the file API; returns whether it was written."""
    if action not in ACTIONS:
        raise ValueError(f"unknown file action {action!r}")
    from backend.auth import CLIENT_IP_CTX

    username, via = _who(principal)
    row = {
        "ts": time.time(),
        "username": username,
        "ip": CLIENT_IP_CTX.get()[:64],
        "action": action,
        "path": path,
        "target": target,
        "detail": detail,
        "via": via,
        "protocol": "api" if via else "explorer",
        "device": _device(),
    }
    if private_parts(path, target) is None:
        _keep_private(username.lower(), row)  # their Recent list only, never the log
        return False
    written = add_rows([row]) == 1
    if written:  # the entry names the file: the change record's "Changed files" hides behind it
        from backend.services import change_record

        change_record.file_seen(action, str(getattr(principal, "user_id", "") or ""))
    return written


def add_rows(rows: Iterable[dict[str, Any]]) -> int:
    """Writes entries in one go (keys as COLUMNS; ts, action and path needed); returns how many.
    Entries inside the private folders are left out; names inside an encrypted folder are not
    kept (NSEC-3). Never raises for the database: the change it records has happened already."""
    values = []
    homes = _homes()
    for r in rows:
        raw_path, raw_target = str(r.get("path") or ""), str(r.get("target") or "")
        kept = private_parts(raw_path, raw_target, homes)
        if kept is None:
            continue
        # a move into someone's home folder under a new name puts that name in the detail ("new name:
        # …"): with either side masked, the detail goes too (OS9-UI-13)
        masked = kept != (raw_path, raw_target)
        path, target, detail = _outside_encryption(kept[0], kept[1], "" if masked else str(r.get("detail") or ""))
        items = r.get("items")
        values.append(
            (
                float(r.get("ts") or time.time()),
                str(r.get("username") or "")[:64],
                str(r.get("ip") or "")[:64],
                str(r["action"]),
                path[:4096],
                target[:4096],
                detail[:300],
                str(r.get("via") or "")[:40],
                str(r.get("protocol") or "")[:10],
                str(r.get("device") or "")[:80],
                int(items) if isinstance(items, int) and not isinstance(items, bool) else None,
            )
        )
    if not values:
        return 0
    from backend.db import db_session

    now = time.time()
    try:
        with db_session() as conn:
            conn.executemany(
                "INSERT INTO file_activity (ts, username, ip, action, path, target, detail, via, protocol, device, items)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                values,
            )
            _prune(conn, now)
    except sqlite3.Error:
        ignored("backend.services.file_activity.record")
        return 0
    return len(values)


def _prune(conn: Any, now: float) -> None:
    """Rows past RETENTION_DAYS go, and the table stays under MAX_ROWS (once per _PRUNE_EVERY)."""
    if now - _last_prune[0] <= _PRUNE_EVERY:
        return
    _last_prune[0] = now
    conn.execute("DELETE FROM file_activity WHERE ts < ?", (now - keep_days() * 86400,))
    from backend.services import table_cap

    table_cap.trim(conn, "file_activity", MAX_ROWS, _cap_state, now, _alert_nearly_full)


def keep_days() -> int:
    """Days an entry is kept: the household's choice in Activity's Settings, else RETENTION_DAYS."""
    from backend import activity_options

    return activity_options.files_days()


def prune_if_due() -> None:
    """The pruning add_rows does, for a household that writes few rows to the log (changes in
    private folders are never written): Activity calls it when it reads the log (FM-21)."""
    now = time.time()
    if now - _last_prune[0] <= _PRUNE_EVERY:
        return
    from backend.db import db_session

    try:
        with db_session() as conn:
            _prune(conn, now)
    except sqlite3.Error:
        logger.debug("[Activity] the file log could not be pruned now", exc_info=True)  # the next read tries again


def _alert_nearly_full(rows: int, dropping: bool) -> None:
    from backend.services import table_cap

    table_cap.send_alert(
        "Kiboto: File activity is nearly full",
        f"{rows} of {MAX_ROWS} entries. The oldest are dropped early once it is full; "
        "a syslog server keeps a copy of everything.",
        "file_activity_full",
        {"rows": rows, "cap": MAX_ROWS},
    )


def status() -> dict[str, Any]:
    """The size cap, for the settings card: rows when last counted, the cap, how many went early."""
    return {"rows": _cap_state.get("rows", 0), "cap": MAX_ROWS, "dropped_early": _cap_state.get("dropped_early", 0)}


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(
    q: str = "",
    user: str = "",
    action: str = "",
    days: int = RETENTION_DAYS,
    limit: int = 100,
    before_id: int | None = None,
    hide_under: str = "",
    protocol: str = "",
) -> list[dict[str, Any]]:
    """Newest first. `q` matches the path or the new path; `before_id` pages back; `protocol`
    keeps one way in (PROTOCOLS). With `hide_under` (the homes folder), what is inside it shows
    only whose home it is, and `q` doesn't look inside it (NSEC-13). Each entry has the keys of
    COLUMNS; `items` is how many things a deleted folder held where that is known, else None."""
    from backend.db import db_read_session

    where: list[str] = ["ts >= ?"]
    args: list[Any] = [time.time() - max(1, min(int(days), keep_days())) * 86400]
    if q.strip() and hide_under:
        inside = hide_under.rstrip("/") + "/%"
        where.append(
            "((path LIKE ? ESCAPE '\\' AND path NOT LIKE ?) OR (target LIKE ? ESCAPE '\\' AND target NOT LIKE ?))"
        )
        args += [_like(q.strip()), inside, _like(q.strip()), inside]
    elif q.strip():
        where.append("(path LIKE ? ESCAPE '\\' OR target LIKE ? ESCAPE '\\')")
        args += [_like(q.strip()), _like(q.strip())]
    if user.strip():
        where.append("username = ?")
        args.append(user.strip().lower())
    if action:
        if action not in ACTIONS:
            raise ValueError(f"unknown file action {action!r}")
        where.append("action = ?")
        args.append(action)
    if protocol:
        if protocol not in PROTOCOLS:
            raise ValueError(f"unknown protocol {protocol!r}")
        where.append(_PROTOCOL_SQL)
        args.append(protocol)
    if before_id is not None:
        where.append("id < ?")
        args.append(int(before_id))
    sql = f"SELECT {', '.join(COLUMNS)} FROM file_activity WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(int(limit), MAX_LIMIT)))
    with db_read_session() as conn:
        rows = [_row(dict(zip(COLUMNS, row, strict=True))) for row in conn.execute(sql, args).fetchall()]
    if hide_under:
        for r in rows:
            r["path"], r["target"] = mask_home(r["path"], hide_under), mask_home(r["target"] or "", hide_under)
    return rows


# entries from before protocols were kept read as the File Explorer, or the API for a token
_PROTOCOL_SQL = "(CASE WHEN protocol != '' THEN protocol WHEN via = 'api token' THEN 'api' ELSE 'explorer' END) = ?"


def _row(r: dict[str, Any]) -> dict[str, Any]:
    if not r.get("protocol"):
        r["protocol"] = "api" if r.get("via") == "api token" else "explorer"
    r["device"] = r.get("device") or ""
    return r


def mask_home(path: str, homes: str) -> str:
    """A path inside someone's home folder as "<homes>/<name>/…": whose it is, not what (NSEC-13)."""
    prefix = homes.rstrip("/") + "/"
    if not path.startswith(prefix):
        return path
    owner, _, rest = path[len(prefix) :].partition("/")
    return prefix + owner + ("/…" if rest else "")


_FOR_USER_COLS = ("ts", "ip", "action", "path", "target", "detail", "via", "protocol", "device")
# lower(username) is read from its own index (db.idx_file_activity_user_lower), not by walking the log
_FOR_USER_SQL = (
    f"SELECT {', '.join(_FOR_USER_COLS)} FROM file_activity WHERE lower(username) = lower(?) ORDER BY id DESC LIMIT ?"
)


def for_user(username: str, limit: int = 5000) -> list[dict[str, Any]]:
    """Their own entries, newest first (export, SEC-32; their Recent list, FM-1), with their own
    changes inside private folders that are kept in memory only."""
    from backend.db import db_read_session

    cols = _FOR_USER_COLS
    with db_read_session() as conn:
        rows = conn.execute(_FOR_USER_SQL, (username, limit)).fetchall()
    out = [_row(dict(zip(cols, r, strict=True))) for r in rows]
    with _PRIVATE_LOCK:
        mine = list(_PRIVATE.get((username or "").lower()) or [])
    out += [{k: r.get(k, "") for k in cols} for r in mine]
    out.sort(key=lambda r: float(r.get("ts") or 0), reverse=True)
    return out[:limit]


def forget_user(username: str, alias: str, home: str = "") -> int:
    """Erase: their entries stay, so the log still adds up, but under a pseudonym and without
    their address; paths in their home folder lose the file names (NSEC-13)."""
    from backend.db import db_session

    if not username:
        return 0
    with _PRIVATE_LOCK:
        _PRIVATE.pop(username.lower(), None)
    with db_session() as conn:
        cur = conn.execute(
            "UPDATE file_activity SET username = ?, ip = '', device = '' WHERE lower(username) = lower(?)",
            (alias, username),
        )
        changed = max(0, cur.rowcount or 0)
        prefix = home.rstrip("/") + "/" if home and home not in (".", "/") else ""
        if prefix:
            for sql in (
                "UPDATE file_activity SET path = ? WHERE substr(path, 1, ?) = ?",
                "UPDATE file_activity SET target = ? WHERE substr(target, 1, ?) = ?",
            ):
                conn.execute(sql, (prefix + "…", len(prefix), prefix))
    return changed
