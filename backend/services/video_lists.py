"""Lists of videos (Videos app, P1-5): each person's own "My list", and family lists the household
shares ("Movie night"). Kept by path beside the watch progress (data/media_progress.db); no file is
opened to add one.

Who sees what: a person sees their own My list and every family list, and in each list only the
videos they may open (their share rules, checked when the list is shown: a kid sees only films in
folders a kid may open). Family lists are made, renamed, filled and deleted by adults (every role
but kid and guest); kids and guests can only look.
"""

from __future__ import annotations

import os
import time
from typing import Any

MINE = "mine"
NOT_ADULT = ("kid", "guest")
MAX_FAMILY_LISTS = 50
MAX_ITEMS = 2000
NAME_MAX = 60


class ListError(ValueError):
    """A list change that is refused: `key` says why (no_list, not_allowed, too_many, bad_name, full)."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def _conn():
    from backend.services import watch_progress

    return watch_progress.connect()


def adult(role_id: str | None) -> bool:
    return str(role_id or "") not in NOT_ADULT


def _mine_id(conn, user: str, make: bool) -> int | None:
    r = conn.execute("SELECT id FROM video_lists WHERE owner=? AND family=0 ORDER BY id LIMIT 1", (user,)).fetchone()
    if r:
        return int(r["id"])
    if not make:
        return None
    now = time.time()
    cur = conn.execute(
        "INSERT INTO video_lists (owner, name, family, created, updated) VALUES (?, '', 0, ?, ?)", (user, now, now)
    )
    return int(cur.lastrowid or 0)


def _resolve(conn, user: str, list_id: str | int, make: bool = False) -> tuple[int | None, dict[str, Any] | None]:
    """(row id, list row) for "mine" or a family list's number; (None, None) when there is none."""
    if str(list_id) == MINE:
        rid = _mine_id(conn, user, make)
        return rid, {"id": MINE, "name": "", "family": False, "owner": user}
    try:
        rid = int(list_id)
    except (TypeError, ValueError):
        return None, None
    r = conn.execute("SELECT * FROM video_lists WHERE id=? AND family=1", (rid,)).fetchone()
    if not r:
        return None, None
    return rid, {"id": rid, "name": r["name"], "family": True, "owner": r["owner"]}


def _paths(conn, rid: int | None) -> list[dict[str, Any]]:
    if rid is None:
        return []
    rows = conn.execute(
        "SELECT path, added, added_by FROM video_list_items WHERE list_id=? ORDER BY added DESC", (rid,)
    ).fetchall()
    return [{"path": r["path"], "added": r["added"], "added_by": r["added_by"]} for r in rows]


def lists(user: str) -> list[dict[str, Any]]:
    """My list first, then the family lists by name, each with its paths ({id, name, family, owner,
    items: [{path, added, added_by}]}); the caller leaves out what the person may not open."""
    user = user.lower()
    conn = _conn()
    try:
        out = [
            {"id": MINE, "name": "", "family": False, "owner": user, "items": _paths(conn, _mine_id(conn, user, False))}
        ]
        for r in conn.execute("SELECT * FROM video_lists WHERE family=1 ORDER BY name COLLATE NOCASE, id").fetchall():
            out.append(
                {
                    "id": int(r["id"]),
                    "name": r["name"],
                    "family": True,
                    "owner": r["owner"],
                    "items": _paths(conn, r["id"]),
                }
            )
        return out
    finally:
        conn.close()


def get(user: str, list_id: str | int) -> dict[str, Any] | None:
    conn = _conn()
    try:
        rid, row = _resolve(conn, user.lower(), list_id)
        if row is None:
            return None
        return {**row, "items": _paths(conn, rid)}
    finally:
        conn.close()


def _clean_name(name: str) -> str:
    clean = " ".join(str(name or "").split())
    if not clean or len(clean) > NAME_MAX:
        raise ListError("bad_name", f"A list needs a name of 1 to {NAME_MAX} characters.")
    return clean


def _need_adult(role_id: str | None) -> None:
    if not adult(role_id):
        raise ListError("not_allowed", "Only grown-ups in the household change family lists.")


def create(user: str, role_id: str | None, name: str) -> dict[str, Any]:
    """A new family list (adults only)."""
    _need_adult(role_id)
    clean = _clean_name(name)
    conn = _conn()
    try:
        n = conn.execute("SELECT COUNT(*) FROM video_lists WHERE family=1").fetchone()[0]
        if n >= MAX_FAMILY_LISTS:
            raise ListError("too_many", f"There are already {MAX_FAMILY_LISTS} family lists.")
        now = time.time()
        cur = conn.execute(
            "INSERT INTO video_lists (owner, name, family, created, updated) VALUES (?, ?, 1, ?, ?)",
            (user.lower(), clean, now, now),
        )
        conn.commit()
        return {"id": int(cur.lastrowid or 0), "name": clean, "family": True, "owner": user.lower(), "items": []}
    finally:
        conn.close()


def rename(user: str, role_id: str | None, list_id: str | int, name: str) -> dict[str, Any]:
    _need_adult(role_id)
    clean = _clean_name(name)
    conn = _conn()
    try:
        rid, row = _resolve(conn, user.lower(), list_id)
        if row is None or not row["family"]:
            raise ListError("no_list", "No such family list.")
        conn.execute("UPDATE video_lists SET name=?, updated=? WHERE id=?", (clean, time.time(), rid))
        conn.commit()
        return {**row, "name": clean}
    finally:
        conn.close()


def delete(user: str, role_id: str | None, list_id: str | int) -> None:
    """Deletes a family list (its videos stay where they are)."""
    _need_adult(role_id)
    conn = _conn()
    try:
        rid, row = _resolve(conn, user.lower(), list_id)
        if row is None or not row["family"]:
            raise ListError("no_list", "No such family list.")
        conn.execute("DELETE FROM video_list_items WHERE list_id=?", (rid,))
        conn.execute("DELETE FROM video_lists WHERE id=?", (rid,))
        conn.commit()
    finally:
        conn.close()


def change(user: str, role_id: str | None, list_id: str | int, paths: list[str], action: str) -> int:
    """Adds or removes videos (by path) in My list or a family list; returns how many changed. The
    caller has checked that the person may open each path."""
    if action not in ("add", "remove"):
        raise ValueError(f"Unknown list change: {action}")
    user = user.lower()
    conn = _conn()
    try:
        rid, row = _resolve(conn, user, list_id, make=action == "add")
        if row is None or rid is None:
            if action == "remove" and str(list_id) == MINE:
                return 0
            raise ListError("no_list", "No such list.")
        if row["family"]:
            _need_adult(role_id)
        wanted = [os.path.normpath(p) for p in dict.fromkeys(paths)]
        if action == "remove":
            n = conn.executemany(
                "DELETE FROM video_list_items WHERE list_id=? AND path=?", [(rid, p) for p in wanted]
            ).rowcount
        else:
            have = conn.execute("SELECT COUNT(*) FROM video_list_items WHERE list_id=?", (rid,)).fetchone()[0]
            if have + len(wanted) > MAX_ITEMS:
                raise ListError("full", f"A list holds {MAX_ITEMS} videos at most.")
            now = time.time()
            n = conn.executemany(
                "INSERT OR IGNORE INTO video_list_items (list_id, path, added, added_by) VALUES (?, ?, ?, ?)",
                [(rid, p, now, user) for p in wanted],
            ).rowcount
        conn.execute("UPDATE video_lists SET updated=? WHERE id=?", (time.time(), rid))
        conn.commit()
        return int(n or 0)
    finally:
        conn.close()


def containing(user: str, path: str) -> list[str | int]:
    """The lists (MINE or family list numbers) that hold this video."""
    user = user.lower()
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT l.id, l.family, l.owner FROM video_list_items i JOIN video_lists l ON l.id = i.list_id"
            " WHERE i.path=? AND (l.family=1 OR l.owner=?)",
            (path, user),
        ).fetchall()
    finally:
        conn.close()
    return [int(r["id"]) if r["family"] else MINE for r in rows]


def forget_user(user: str) -> None:
    """A person's own list goes with them; family lists they made stay with the household."""
    conn = _conn()
    try:
        for (rid,) in conn.execute("SELECT id FROM video_lists WHERE owner=? AND family=0", (user.lower(),)).fetchall():
            conn.execute("DELETE FROM video_list_items WHERE list_id=?", (rid,))
        conn.execute("DELETE FROM video_lists WHERE owner=? AND family=0", (user.lower(),))
        conn.commit()
    finally:
        conn.close()
