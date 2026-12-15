"""Kib for one person (kibcv-a): their own Kib settings, how long their chats are kept, who may use
Kib person by person, and what Kib can see for them.

A person's own choices live in their preferences under "kib" (PUT /api/auth/me/preferences, model
KibPrefs in backend/api/auth.py): Web on in new chats, sources under answers, how long chats are kept,
Kib's helper on the desktop, asking Kib from Start search, and whether Kib reads their own files (and
which of their own folders it skips).

Chats are kept at most a year for the household (rag config conversation_retention_days, owner's
answer 13 Dec: a household cap of one year; each person may choose shorter, 90 days unless they choose).
What Kib can see is read from the index alone, so no drive wakes for it.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.config import logger

KEEP_DEFAULT = 90
KEEP_CAP = 365
KEEP_CHOICES = (7, 30, 90, 180, 365)
CAP_CHOICES = (30, 90, 180, 365)
NO_WEB = ("kid", "guest")  # family roles stay on the NAS (Batch 6)
SKIP_MAX = 40


def prefs_of(user: dict[str, Any] | None) -> dict[str, Any]:
    """The person's Kib settings, as saved (an empty dict when they chose nothing)."""
    raw = ((user or {}).get("preferences") or {}).get("kib")
    return raw if isinstance(raw, dict) else {}


def searches_immich(username: str) -> bool:
    """Whether the person's photo searches also ask their own Immich: on unless they turned it off
    in Kib's Find (kibcv-d). Nobody signed in: no."""
    if not username:
        return False
    return prefs_of(_person(username)).get("immich_search", True) is not False


def household_cap(cfg: dict[str, Any]) -> int:
    """The longest any chat is kept: the household's choice, never more than a year ("keep
    forever" from before the cap counts as a year)."""
    try:
        days = int(cfg.get("conversation_retention_days") or 0)
    except (TypeError, ValueError):
        days = 0
    return KEEP_CAP if days <= 0 else min(days, KEEP_CAP)


def keep_days(prefs: dict[str, Any], cap: int) -> int:
    """How long this person's unused chats are kept: their choice (90 days unless they chose),
    never past the household's cap."""
    try:
        mine = int(prefs.get("keep_days") or KEEP_DEFAULT)
    except (TypeError, ValueError):
        mine = KEEP_DEFAULT
    return max(1, min(mine, cap))


def _person(uid: str) -> dict[str, Any] | None:
    """The account a chat's owner id names (an id, or a user name for older chats)."""
    from backend import users_db

    try:
        return users_db.get_user_by_id(uid) or users_db.get_user_by_username(uid)
    except (sqlite3.Error, OSError, ValueError):
        logger.debug("kib: no account for chat owner %s", uid, exc_info=True)
        return None


def purge_old_chats(cfg: dict[str, Any] | None = None, db_path: str | None = None) -> int:
    """Deletes each person's unpinned chats not used for their number of days; the chats of an
    account that is gone are kept for the household's cap. Returns how many were deleted."""
    from backend.services import ai_conversations_db as convs

    if cfg is None:
        from backend.services.rag_engine import get_rag_engine

        cfg = get_rag_engine().get_config()
    cap = household_cap(cfg)
    gone = 0
    for uid in convs.chat_owners(db_path):
        days = keep_days(prefs_of(_person(uid)), cap)
        gone += convs.purge_conversations_older_than(days, db_path=db_path, user_id=uid)
    return gone


def web_allowed(principal: Any) -> bool:
    """Whether this person may ever turn Web on: kids and guests never."""
    return str(getattr(principal, "role_id", "") or "") not in NO_WEB


def skipped_for(user: dict[str, Any] | None) -> tuple[str, ...]:
    """Index path prefixes Kib leaves out of this person's answers: their whole own folder when
    "Kib reads my own files" is off, else the folders of it they skipped."""
    if not user:
        return ()
    home = _home_of(user)
    if not home:
        return ()
    prefs = prefs_of(user)
    if prefs.get("own_files") is False:
        return (home + "/",)
    out = []
    for name in (prefs.get("skip") or [])[:SKIP_MAX]:
        clean = str(name or "").strip().strip("/")
        if clean and ".." not in clean.split("/"):
            out.append(f"{home}/{clean}/")
    return tuple(out)


def _home_of(user: dict[str, Any]) -> str:
    from backend import users_db

    home = str(user.get("home_directory") or "") or users_db.default_home(str(user.get("username") or ""))
    return home.rstrip("/")


def mark_skips(principal: Any) -> None:
    """Puts the person's own skipped folders on this request's principal, for Kib's searches only
    (rag search's per-file check reads it); nothing for API tokens or Kiboto's own work."""
    if getattr(principal, "is_api_token", False) or not getattr(principal, "user_id", ""):
        return
    try:
        from backend import users_db

        user = users_db.get_user_by_id(principal.user_id)
    except (sqlite3.Error, OSError, ValueError):
        logger.debug("kib: the person's skipped folders could not be read", exc_info=True)
        return
    principal.kib_skip = skipped_for(user)


# --- what Kib can see --------------------------------------------------------------------------
def sees(principal: Any, user: dict[str, Any] | None, rag: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    """What Kib reads for this person, from the index alone: their own files, how many shared
    folders, their photos, whose own files it never shows them, and how many of the folders Kib
    reads wait for a sleeping drive."""
    me = str(getattr(principal, "username", "") or "").lower()
    out: dict[str, Any] = {"own": False, "shared": 0, "photos": False, "others": [], "asleep": 0, "own_folders": []}
    try:
        out.update(_from_index(rag, principal, me, _home_of(user) if user else ""))
    except (sqlite3.Error, OSError, RuntimeError):
        logger.debug("kib: what Kib can see could not be read from the index", exc_info=True)
    out["asleep"] = _asleep_folders(cfg)
    out["web"] = web_allowed(principal)
    out["skipped"] = list(prefs_of(user).get("skip") or [])[:SKIP_MAX]
    out["reads_own"] = prefs_of(user).get("own_files") is not False
    out["cap"] = household_cap(cfg)
    out["keep"] = keep_days(prefs_of(user), out["cap"])
    return out


def _from_index(rag: Any, principal: Any, me: str, home: str) -> dict[str, Any]:
    where, params = rag._build_rbac_clause(principal, "f")
    conn = rag._get_conn(readonly=True)
    try:
        rows = conn.execute(
            "SELECT f.visibility_tier, LOWER(COALESCE(f.share_name, '')), f.owner_username = ?,"
            f" SUM(f.modality = 'image') FROM indexed_files f WHERE {where} GROUP BY 1, 2, 3",
            [me, *params],
        ).fetchall()
        others = conn.execute(
            "SELECT DISTINCT LOWER(owner_username) FROM indexed_files WHERE visibility_tier = 'user_home'"
            " AND LOWER(COALESCE(owner_username, '')) != ? LIMIT 50",
            (me,),
        ).fetchall()
        folders = _own_folders(conn, home) if home else []
    finally:
        conn.close()
    own = any(r[0] == "user_home" and r[2] for r in rows)
    shared = {r[1] for r in rows if r[0] in ("public_share", "restricted_share") and r[1]}
    return {
        "own": own,
        "shared": len(shared),
        "photos": any((r[3] or 0) > 0 for r in rows),
        "others": _names([r[0] for r in others if r[0]]),
        "own_folders": folders,
    }


def _own_folders(conn: sqlite3.Connection, home: str) -> list[str]:
    """The top folders of the person's own folder that Kib has read (from the index)."""
    pfx = home + "/"
    rows = conn.execute(
        "SELECT DISTINCT substr(parent_dir, ?) FROM indexed_files WHERE parent_dir >= ? AND parent_dir < ? LIMIT 400",
        (len(pfx) + 1, pfx, home + "0"),
    ).fetchall()
    tops = sorted({str(r[0]).split("/")[0] for r in rows if r[0]})
    return tops[:SKIP_MAX]


def _names(usernames: list[str]) -> list[str]:
    """Display names for user names, in the household's own order."""
    from backend import users_db

    wanted = set(usernames)
    try:
        return [
            u.get("display_name") or u["username"] for u in users_db.list_users() if u["username"].lower() in wanted
        ]
    except (sqlite3.Error, OSError):
        return []


def _asleep_folders(cfg: dict[str, Any]) -> int:
    """How many of the folders Kib reads are on a drive asleep now (asked without waking it)."""
    from backend.services import sleep_wait

    return sum(1 for p in cfg.get("watched_paths") or [] if sleep_wait.path_asleep(str(p)))
