"""Who may use Kib, and a log of who did (B8: AI access per role; B11, AI-26).

Each role has two switches: "ask" (chat, grounded answers and their file tools) and "search"
(AI search over files and photos). Kids and guests start with both off on a new install;
every other role is on. An install upgraded from before AI-26 keeps AI search on for kids and
guests (install_defaults) and the Security Advisor offers to turn it off. The superadmin is
always on, so nobody can lock the household out of its own assistant.

Every request is logged with its kind (chat, ask, search): when, who, their role, the model,
whether web search was allowed and how it ended. The question and the answer are not: what
someone asked stays in their own chat history, which only they can read. Rows older than
LOG_DAYS are pruned.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from fastapi import Depends

from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.config import logger
from backend.errors import ShownServerError

OFF_BY_DEFAULT = ("kid", "guest")
ALWAYS_ON = ("superadmin",)
LOG_DAYS = 90
OUTCOMES = ("answered", "streamed", "failed", "refused")
# feature -> the rag_config key holding its switches
FEATURES = {"ask": "ai_role_access", "search": "ai_search_role_access"}
PEOPLE = "ai_person_access"  # account id -> may use Kib (both switches), over the role's (kibcv-a)


def role_access(cfg: dict[str, Any] | None = None, feature: str = "ask") -> dict[str, bool]:
    """The saved switches (role id -> on), over the defaults for the roles that start off."""
    if cfg is None:
        from backend.services.rag_engine import get_rag_engine

        cfg = get_rag_engine().get_config()
    raw = cfg.get(FEATURES[feature])
    saved: dict[str, Any] = raw if isinstance(raw, dict) else {}
    out = {r: False for r in OFF_BY_DEFAULT}
    out.update({str(k): bool(v) for k, v in saved.items()})
    for r in ALWAYS_ON:
        out[r] = True
    return out


def clean_switches(value: Any) -> dict[str, bool]:
    """What may be saved: role ids to on/off; the superadmin cannot be switched off."""
    if not isinstance(value, dict):
        raise ValueError("ai_role_access must map role ids to true or false")
    out = {}
    for k, v in value.items():
        key = str(k).strip()
        if not key or len(key) > 64 or not isinstance(v, bool):
            raise ValueError("ai_role_access must map role ids to true or false")
        if key not in ALWAYS_ON:
            out[key] = v
    return out


def allowed(principal: Any, cfg: dict[str, Any] | None = None, feature: str = "ask") -> bool:
    role = str(getattr(principal, "role_id", "") or "")
    if role in ALWAYS_ON:
        return True
    if cfg is None:
        from backend.services.rag_engine import get_rag_engine

        cfg = get_rag_engine().get_config()
    mine = person_switch(cfg, str(getattr(principal, "user_id", "") or ""))
    if mine is not None:
        return mine  # the person's own switch (kibcv-a) decides both asking and search
    return role_access(cfg, feature).get(role, True)


def person_switch(cfg: dict[str, Any], user_id: str) -> bool | None:
    """The person's own "may use Kib" switch, None when only their role's switches count."""
    own = cfg.get(PEOPLE)
    if not user_id or not isinstance(own, dict) or user_id not in own:
        return None
    return bool(own[user_id])


def for_role(role_id: str, user_id: str = "") -> dict[str, bool]:
    """Both switches for a person of this role, from one read of the settings: {"chat": asking Kib,
    "search": AI search}. On /api/auth/me so the page can leave Kib out for someone it is off for;
    the AI routes still check it themselves. Settings that can't be read count as off. With the
    person's account id, their own switch counts first (kibcv-a)."""
    role = str(role_id or "")
    if role in ALWAYS_ON:
        return {"chat": True, "search": True}
    who = _Role(role, user_id)
    try:
        from backend.services.rag_engine import get_rag_engine

        cfg = get_rag_engine().get_config()
        return {"chat": allowed(who, cfg), "search": allowed(who, cfg, "search")}
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.warning("[AI] Could not read who may use Kib", exc_info=True)
        return {"chat": False, "search": False}


class _Role:
    def __init__(self, role_id: str, user_id: str = "") -> None:
        self.role_id = role_id
        self.user_id = user_id


def require_ai_access(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> AuthenticatedPrincipal:
    """FastAPI dependency for asking Kib (chat and grounded answers)."""
    _mark_skips(principal)
    if not allowed(principal):
        log_request(principal, "chat", "", False, "refused")
        raise ShownServerError(
            "Kib is turned off for your account. An administrator can turn it on in AI settings.",
            status_code=403,
            error="ai_off_for_role",
        )
    return principal


def require_ai_search(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> AuthenticatedPrincipal:
    """FastAPI dependency for AI search over files and photos (B11, AI-26)."""
    _mark_skips(principal)
    if not allowed(principal, feature="search"):
        log_request(principal, "search", "", False, "refused")
        raise ShownServerError(
            "AI search is turned off for your account. An administrator can turn it on in AI settings.",
            status_code=403,
            error="ai_search_off_for_role",
        )
    return principal


def _mark_skips(principal: Any) -> None:
    """Kib's routes leave out the own folders the person told Kib not to read (kibcv-a)."""
    from backend.services import kib_person

    kib_person.mark_skips(principal)


# --- the request log (history.db) -------------------------------------------------------------
def _ensure_table(conn: sqlite3.Connection) -> None:
    from backend.db import AI_REQUESTS_SCHEMA

    for sql in AI_REQUESTS_SCHEMA:
        conn.execute(sql)


_PRUNED = {"at": 0}


def log_request(
    principal: Any, kind: str, model: str, web: bool, outcome: str, ms: int = 0, now: float | None = None
) -> None:
    """One row per request; never the text of the question or the answer."""
    from backend.db import history_session

    ts = int(now or time.time())
    try:
        with history_session() as conn:
            _ensure_table(conn)
            conn.execute(
                "INSERT INTO ai_requests (ts, username, role, kind, model, web, outcome, ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    str(getattr(principal, "username", "") or "")[:64],
                    str(getattr(principal, "role_id", "") or "")[:64],
                    kind[:16],
                    str(model or "")[:128],
                    1 if web else 0,
                    outcome if outcome in OUTCOMES else "failed",
                    max(0, int(ms)),
                ),
            )
            if ts - _PRUNED["at"] >= 3600:
                conn.execute("DELETE FROM ai_requests WHERE ts < ?", (ts - LOG_DAYS * 86400,))
                _PRUNED["at"] = ts
    except sqlite3.Error:
        logger.warning("[AI] Could not log an assistant request", exc_info=True)


def tool_outcome(res: Any) -> str:
    """A tool call's result as a log outcome. Every MCP call was written as "Failed": its status
    ("ok", "confirmation_required") is not one of the log's words (SET-15, AI 2)."""
    status = str((res or {}).get("status") or "ok").lower() if isinstance(res, dict) else "ok"
    if status in ("error", "failed", "blocked", "timeout"):
        return "failed"
    if status in ("refused", "forbidden", "denied", "not_allowed"):
        return "refused"
    return "answered"


def prune(now: float | None = None) -> None:
    """Drops entries older than the log keeps. Also run when the log is read: it ran only when
    someone used Kib, so the old entries stayed while nobody did (SET-15, AI 2)."""
    from backend.db import history_session

    ts = int(now or time.time())
    try:
        with history_session() as conn:
            _ensure_table(conn)
            conn.execute("DELETE FROM ai_requests WHERE ts < ?", (ts - LOG_DAYS * 86400,))
            _PRUNED["at"] = ts
    except sqlite3.Error:
        logger.warning("[AI] Could not prune the request log", exc_info=True)


def recent(limit: int = 100, username: str | None = None) -> list[dict[str, Any]]:
    from backend.db import history_session

    limit = max(1, min(500, int(limit)))
    if time.time() - _PRUNED["at"] >= 3600:
        prune()
    try:
        with history_session() as conn:
            _ensure_table(conn)
            cols = "ts, username, role, kind, model, web, outcome, ms"
            if username:
                cur = conn.execute(
                    f"SELECT {cols} FROM ai_requests WHERE username = ? COLLATE NOCASE ORDER BY ts DESC, id DESC LIMIT ?",
                    (username, limit),
                )
            else:
                cur = conn.execute(f"SELECT {cols} FROM ai_requests ORDER BY ts DESC, id DESC LIMIT ?", (limit,))
            names = [d[0] for d in cur.description]
            rows = [dict(zip(names, tuple(r), strict=True)) for r in cur.fetchall()]
            return [r | {"web": bool(r["web"])} for r in rows]
    except sqlite3.Error:
        logger.warning("[AI] Could not read the assistant request log", exc_info=True)
        return []


def roles_with_access() -> list[dict[str, Any]]:
    """Every role with its switches, for AI settings: {id, name, description, on, search, locked}."""
    from backend.users_db import users_db_session

    with users_db_session(readonly=True) as conn:
        rows = conn.execute("SELECT id, name, description FROM roles ORDER BY is_system DESC, name").fetchall()
    access = role_access()
    search = role_access(feature="search")
    return [
        {
            "id": r[0],
            "name": r[1],
            "description": r[2] or "",
            "on": access.get(r[0], True),
            "search": search.get(r[0], True),
            "locked": r[0] in ALWAYS_ON,
        }
        for r in rows
    ]


# --- who may use Kib, person by person ---------------------------------------------------------
def people_with_access(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Everyone with an account: whether they may use Kib (their own switch, else their role's)
    and whether they may ever use the web."""
    from backend import users_db

    raw = cfg.get(PEOPLE)
    own: dict[str, Any] = raw if isinstance(raw, dict) else {}
    roles = role_access(cfg)
    out = []
    for u in users_db.list_users():
        role = str(u.get("role_id") or "")
        fixed = role in ALWAYS_ON
        on = True if fixed else bool(own.get(u["id"], roles.get(role, True)))
        out.append(
            {
                "id": u["id"],
                "name": u.get("display_name") or u.get("username") or "",
                "role": role,
                "role_name": u.get("role_name") or role,
                "on": on,
                "fixed": fixed,
                "web": role not in ("kid", "guest"),
                "color": u.get("avatar_color") or "",
            }
        )
    return out


def clean_people(value: Any, known: set[str]) -> dict[str, bool]:
    """What may be saved: account ids this NAS has, to on or off."""
    if not isinstance(value, dict):
        raise ValueError("people must map account ids to true or false")
    out = {}
    for k, v in value.items():
        if not isinstance(v, bool) or str(k) not in known:
            raise ValueError("people must map account ids to true or false")
        out[str(k)] = v
    return out


def forget_user(username: str) -> int:
    """Deletes someone's rows from the request log (user_data.erase_user_data); returns how many."""
    from backend.db import history_session

    if not username:
        return 0
    with history_session() as conn:
        _ensure_table(conn)
        cur = conn.execute("DELETE FROM ai_requests WHERE username = ? COLLATE NOCASE", (username,))
        return max(0, cur.rowcount or 0)
