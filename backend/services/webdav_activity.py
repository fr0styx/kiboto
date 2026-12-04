"""Changes made over WebDAV, for the activity log (Activity, part B).

Kiboto's WebDAV front (services/webdav_front.py) sees each request and rclone's answer. A change
that succeeded is handed here with the account that signed in, the address and the program
("Cyberduck", "Microsoft-WebDAV-MiniRedir"): new files and saves (PUT), new folders (MKCOL),
renames and moves (MOVE), copies (COPY), deletes (DELETE) and, where a shared folder's reads are
ticked, downloads (GET). share_activity.note decides whether it is recorded.

A request's path is inside the folder the account signs in to, which rclone's auth proxy chose
(services/rclone_auth_proxy.py): an administrator's is the whole storage, a person's their own
folder, an SFTP/WebDAV account's its shares. served() follows the same rules, by the words of the
paths only, so no drive is touched to find out. A deleted folder is counted first (at most
COUNT_MAX things, for at most COUNT_SECS), since WebDAV deletes a folder with everything in it in
one request and would otherwise say only the folder.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from backend import config
from backend.services import share_activity

COUNT_MAX = 5000
COUNT_SECS = 0.3
_ROOTS_FOR = 60.0
_roots: dict[str, tuple[float, str | dict[str, str]]] = {}


def _sftp_account(username: str) -> dict[str, Any] | None:
    path = os.path.join(config.DATA_DIR, "sftp", "users.json")
    try:
        with open(path, encoding="utf-8") as f:
            users = json.load(f)
    except (OSError, ValueError):
        return None
    for u in users if isinstance(users, list) else []:
        if isinstance(u, dict) and str(u.get("username") or "").strip().lower() == username and u.get("enabled", True):
            return u
    return None


def roots_for(username: str) -> str | dict[str, str]:
    """Where an account's WebDAV paths start: one folder, or several by name (rclone's combine),
    or "" when the account is not known."""
    from backend import places

    name = (username or "").strip().lower()
    pool = getattr(config, "POOL_PATH", "/mnt/user")
    account = _sftp_account(name) if name else None
    if account is not None:
        shares = [
            os.path.normpath(s if os.path.isabs(s) else os.path.join(pool, s)) for s in account.get("shares") or []
        ]
        if len(shares) == 1:
            return shares[0]
        if shares:
            return {os.path.basename(s.rstrip("/")): s for s in shares}
        return os.path.join(places.homes_root(), name)
    from backend.users_db import get_user_by_username

    user = get_user_by_username(name) if name else None
    if not user:
        return ""
    if user.get("role_id") in ("superadmin", "storage_admin"):
        return pool
    return str(user.get("home_directory") or os.path.join(pool, "homes", name))


def served(username: str, rel: str, now: float | None = None) -> str:
    """The folder or file a WebDAV path names for this account; "" when it cannot be told."""
    now = now if now is not None else time.time()
    key = (username or "").strip().lower()
    hit = _roots.get(key)
    if hit is None or now - hit[0] > _ROOTS_FOR:
        hit = (now, roots_for(key))
        _roots[key] = hit
    roots = hit[1]
    parts = [p for p in (rel or "").split("/") if p and p != "."]
    if ".." in parts:
        return ""
    if isinstance(roots, dict):
        if not parts or parts[0] not in roots:
            return ""
        return os.path.join(roots[parts[0]], *parts[1:])
    return os.path.join(roots, *parts) if roots else ""


def count_inside(path: str, limit: int = COUNT_MAX, budget: float = COUNT_SECS) -> tuple[int, bool]:
    """How many files and folders a folder holds, and whether that is all of them (the count stops
    at `limit` things or after `budget` seconds)."""
    start, seen, stack = time.monotonic(), 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    seen += 1
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    if seen >= limit or time.monotonic() - start > budget:
                        return seen, False
        except OSError:
            continue
    return seen, True


def before(method: str, username: str, rel: str) -> dict[str, Any] | None:
    """Before a DELETE in a recorded shared folder: whether it is a folder, and what it holds."""
    if method != "DELETE" or not share_activity.any_on():
        return None
    path = served(username, rel)
    if not path or not share_activity.on_for_path(path) or share_activity.private(path):
        return None
    if not os.path.isdir(path):
        return {"folder": False}
    items, complete = count_inside(path)
    return {"folder": True, "items": items, "complete": complete}


def _folder_detail(info: dict[str, Any] | None) -> tuple[str, int | None]:
    if not info or not info.get("folder"):
        return "", None
    n = int(info.get("items") or 0)
    if not n:
        return "an empty folder", 0
    return (
        f"the folder and the {n} things in it" if info.get("complete") else f"the folder and more than {n} things in it"
    ), n


def changed(
    method: str, user: str, ip: str, path: str, new_path: str = "", status: int = 200, agent: str = "", info: Any = None
) -> bool:
    """A WebDAV request that succeeded; returns whether a change was queued."""
    if not share_activity.any_on() or not user:
        return False
    src = served(user, path)
    if not src:
        return False
    from backend.services.known_devices import describe

    device = describe(agent)[:80]
    target, detail, items = "", "", None
    if method == "PUT":
        action = "create" if status == 201 else "write"
    elif method == "MKCOL":
        action = "mkdir"
    elif method == "DELETE":
        action = "delete_permanent"  # rclone deletes for good; WebDAV has no Recycle Bin
        detail, items = _folder_detail(info)
    elif method in ("MOVE", "COPY"):
        dest = served(user, new_path)
        if not dest:
            return False
        if method == "MOVE" and os.path.dirname(dest) == os.path.dirname(src):
            action, target = "rename", dest
        else:
            action, target = ("move" if method == "MOVE" else "copy"), os.path.dirname(dest)
            if os.path.basename(dest) != os.path.basename(src):
                detail = f"new name: {os.path.basename(dest)}"
    elif method == "GET":
        action = "read"
    else:
        return False
    return share_activity.note(
        "webdav", action, src, user, ip, target=target, device=device, detail=detail, items=items
    )


def _reset_for_tests() -> None:
    _roots.clear()
