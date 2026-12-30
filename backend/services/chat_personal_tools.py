"""Read-only, strictly user-scoped, zero-wake personal-app tools for Ask Kib (Wave 2).

Allows Ask Kib to answer personal questions from SQLite/local stores without ever waking
sleeping disks or leaking another user's data:
  - search_calendar: user's readable/shared upcoming events in date range
  - search_notes:    user's own & household non-locked notes (NEVER touches locked_notes!)
  - search_contacts: user's accessible personal/household contacts
  - search_papers:   user's accessible papers metadata, expiries, tags, and OCR text
"""

from __future__ import annotations

import contextvars
import datetime as dt
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from backend.ignored_errors import ignored

# Optional @Scope chip set per chat turn ("files" | "notes" | "papers" | "calendar" | "contacts" | None)
CHAT_SCOPE: contextvars.ContextVar[str | None] = contextvars.ContextVar("kib_chat_scope", default=None)

VALID_CHAT_SCOPES = frozenset({"files", "notes", "papers", "calendar", "contacts"})

_MENTION_PREFIX_RE = re.compile(
    r"^\s*@(files|notes|papers|calendar|contacts)\b[:,\s-]*",
    re.IGNORECASE,
)

_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_FORBIDDEN_ROLES = frozenset({"guest", "auditor", "helper"})

_QUERY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "what",
        "whats",
        "when",
        "where",
        "which",
        "who",
        "my",
        "me",
        "our",
        "on",
        "in",
        "of",
        "for",
        "to",
        "about",
        "find",
        "show",
        "search",
        "list",
        "get",
        "check",
        "tell",
        "do",
        "i",
        "have",
        "any",
        "all",
        "calendar",
        "events",
        "event",
        "schedule",
        "upcoming",
        "coming",
        "up",
        "happening",
        "planned",
        "scheduled",
        "anything",
        "something",
        "got",
        "agenda",
        "plans",
        "today",
        "tomorrow",
        "week",
        "month",
        "this",
        "next",
        "note",
        "notes",
        "notebook",
        "contact",
        "contacts",
        "phone",
        "number",
        "email",
        "address",
        "paper",
        "papers",
        "document",
        "documents",
        "expire",
        "expires",
        "expiring",
        "expiry",
        "soon",
        "due",
    }
)


def _clean_field(val: Any, max_len: int = 160) -> str:
    """Strips control characters and caps untrusted user-authored field lengths."""
    s = _CTRL_CHARS_RE.sub("", str(val or "")).strip()
    return s[:max_len]


def _escape_like(term: str) -> str:
    """Escapes SQLite LIKE metacharacters (`\\`, `%`, `_`) for use with `ESCAPE '\'`."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_scope_from_message(message: str, explicit_scope: str | None = None) -> tuple[str | None, str]:
    """Resolves active `@Scope` from explicit request parameter or leading `@Scope` mention.

    Returns `(normalized_scope_or_None, cleaned_message)`.
    """
    raw_msg = str(message or "").strip()
    scope_val = str(explicit_scope or "").strip().lower()
    if scope_val.startswith("@"):
        scope_val = scope_val[1:]
    if scope_val not in VALID_CHAT_SCOPES:
        scope_val = ""

    m = _MENTION_PREFIX_RE.match(raw_msg)
    if m:
        mention = m.group(1).lower()
        if not scope_val:
            scope_val = mention
        stripped = raw_msg[m.end() :].strip()
        if stripped:
            raw_msg = stripped

    return (scope_val or None), raw_msg


def _is_real_person_session(principal: Any) -> bool:
    """Mirrors `chat_nas_tools._notes_citations_for_query`: requires a real signed-in person session."""
    from backend import helper_access
    from backend.auth import NON_SESSION_FLAGS, AuthenticatedPrincipal, is_person_session

    auth_type = str(getattr(principal, "auth_type", "") or "").strip().lower()
    if auth_type and auth_type != "session":
        return False
    if getattr(principal, "is_system", False):
        return False
    if isinstance(principal, (AuthenticatedPrincipal, dict)):
        if not is_person_session(principal):
            return False
    else:
        raw = getattr(principal, "raw_data", None)
        if isinstance(raw, dict):
            if not is_person_session(raw):
                return False
        elif any(getattr(principal, f, False) for f in NON_SESSION_FLAGS):
            return False
    return not helper_access.is_helper(principal)


def _who_or_refuse(principal: Any, tool_name: str) -> tuple[Any | None, str, dict[str, Any] | None]:
    """Enforces strict signed-in person-session RBAC across all personal-app tools.

    Rejects None principals, API keys/non-person tokens, helpers, guests, and auditors.
    """
    if principal is None or not _is_real_person_session(principal):
        return (
            None,
            "",
            {
                "tool": tool_name,
                "status": "forbidden",
                "error": "A signed-in household person session is required to search personal app data.",
            },
        )
    raw_role = str(getattr(principal, "role_id", "") or "").strip().lower()
    if raw_role in _FORBIDDEN_ROLES:
        return (
            None,
            raw_role,
            {
                "tool": tool_name,
                "status": "forbidden",
                "error": "Personal app search is not available for guest, auditor, or helper accounts.",
            },
        )
    from backend.services.calendar_store import who_of

    who = who_of(principal)
    if not who.uid:
        return (
            None,
            raw_role,
            {
                "tool": tool_name,
                "status": "forbidden",
                "error": "Sign in is required to search personal app data.",
            },
        )
    return who, raw_role, None


def _meaningful_terms(query: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9\u00c0-\u024f\u4e00-\u9fff_-]+", str(query or "").casefold())
    return [t for t in tokens if len(t) >= 2 and t not in _QUERY_STOPWORDS][:8]


def _cal_sees(store: dict[str, Any], ev: dict[str, Any], who: Any, readable_ids: set[str]) -> bool:
    if str(ev.get("calendar") or "") in readable_ids:
        return True
    return any(isinstance(inv, dict) and str(inv.get("uid") or "") == who.uid for inv in ev.get("invitees") or [])


def tool_search_calendar(
    query: str = "",
    *,
    days_ahead: int = 14,
    days_back: int = 0,
    limit: int = 20,
    principal: Any = None,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Read-only, user-scoped search of the signed-in person's readable/shared calendar events."""
    who, _raw_role, denied = _who_or_refuse(principal, "search_calendar")
    if denied is not None or who is None:
        return denied or {"tool": "search_calendar", "status": "forbidden"}

    from backend.services import calendar_store as cs

    safe_ahead = max(0, min(365, int(days_ahead if days_ahead is not None else 14)))
    safe_back = max(0, min(90, int(days_back if days_back is not None else 0)))
    safe_limit = max(1, min(50, int(limit or 20)))
    ref_day = today or dt.date.today()
    lo = ref_day - dt.timedelta(days=safe_back)
    hi = ref_day + dt.timedelta(days=safe_ahead)

    try:
        store = cs.load()
    except (OSError, ValueError, KeyError, RuntimeError):
        ignored("backend.services.chat_personal_tools.calendar_load")
        return {
            "tool": "search_calendar",
            "status": "ok",
            "events": [],
            "count": 0,
            "summary": "No calendar events found.",
        }

    readable_cals = cs.readable(store, who)
    readable_ids = {str(c.get("id") or "") for c in readable_cals}
    cal_names = {str(c.get("id") or ""): _clean_field(c.get("name"), 80) for c in readable_cals}
    terms = _meaningful_terms(query)

    items: list[dict[str, Any]] = []
    for ev in store.get("events") or []:
        if not isinstance(ev, dict) or not _cal_sees(store, ev, who, readable_ids):
            continue
        haystack = " ".join(str(ev.get(k) or "") for k in ("title", "location", "notes")).casefold()
        if terms and not all(term in haystack for term in terms):
            continue
        occs = cs.occurrences(ev, lo, hi)
        for occ in occs:
            items.append(
                {
                    "id": _clean_field(ev.get("id"), 64),
                    "title": _clean_field(occ.get("title") or ev.get("title"), 160),
                    "date": _clean_field(occ.get("date"), 16),
                    "end_date": _clean_field(occ.get("end_date") or occ.get("date"), 16),
                    "time": _clean_field(occ.get("time"), 16),
                    "end_time": _clean_field(occ.get("end_time"), 16),
                    "all_day": not bool(occ.get("time")),
                    "location": _clean_field(occ.get("location") or ev.get("location"), 120),
                    "calendar": cal_names.get(str(ev.get("calendar") or ""), ""),
                }
            )

    items.sort(key=lambda e: (e["date"], e["time"] or "00:00", e["title"].lower()))
    items = items[:safe_limit]

    if not items:
        summary = f"No matching calendar events between {lo.isoformat()} and {hi.isoformat()}."
    else:
        lines = []
        for e in items[:8]:
            when = f"{e['date']} {e['time']}" if e["time"] else f"{e['date']} (all day)"
            loc = f" @ {e['location']}" if e["location"] else ""
            lines.append(f"- {when}: {e['title']}{loc}")
        summary = f"Found {len(items)} calendar event(s) ({lo.isoformat()} to {hi.isoformat()}):\n" + "\n".join(lines)

    return {
        "tool": "search_calendar",
        "status": "ok",
        "from_date": lo.isoformat(),
        "to_date": hi.isoformat(),
        "count": len(items),
        "events": items,
        "summary": summary,
    }


def tool_search_notes(
    query: str = "",
    *,
    limit: int = 10,
    principal: Any = None,
) -> dict[str, Any]:
    """Read-only, user-scoped search of non-locked personal & household notes.

    Uses `notes_store.notes_for_rag`, which NEVER reads `locked_notes` (AES-GCM encrypted notebooks).
    """
    who, raw_role, denied = _who_or_refuse(principal, "search_notes")
    if denied is not None or who is None:
        return denied or {"tool": "search_notes", "status": "forbidden"}

    from backend.services import notes_store

    safe_limit = max(1, min(25, int(limit or 10)))
    terms = _meaningful_terms(query)
    clean_q = " ".join(terms) if terms else ""

    try:
        rows = notes_store.notes_for_rag(
            who.uid,
            query=clean_q,
            limit=safe_limit,
            include_household=True,
            role=raw_role,
        )
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        ignored("backend.services.chat_personal_tools.notes_search")
        rows = []

    notes_out = [
        {
            "id": _clean_field(r.get("id"), 64),
            "title": _clean_field(r.get("title"), 160),
            "notebook": _clean_field(r.get("notebook"), 80),
            "scope": _clean_field(r.get("scope") or "personal", 24),
            "excerpt": _clean_field(r.get("excerpt"), 240),
            "tags": [_clean_field(tg, 40) for tg in (r.get("tags") or [])[:10]],
            "updated_at": r.get("updated_at"),
        }
        for r in rows
    ]

    if not notes_out:
        summary = "No matching unlocked notes found."
    else:
        lines = [
            f"- **{n['title'] or 'Untitled'}** ({n['notebook'] or n['scope']}): {n['excerpt']}" for n in notes_out[:6]
        ]
        summary = f"Found {len(notes_out)} unlocked note(s):\n" + "\n".join(lines)

    return {
        "tool": "search_notes",
        "status": "ok",
        "count": len(notes_out),
        "notes": notes_out,
        "summary": summary,
    }


def tool_search_contacts(
    query: str = "",
    *,
    limit: int = 10,
    principal: Any = None,
) -> dict[str, Any]:
    """Read-only, user-scoped search of the signed-in person's personal and household contacts."""
    who, _raw_role, denied = _who_or_refuse(principal, "search_contacts")
    if denied is not None or who is None:
        return denied or {"tool": "search_contacts", "status": "forbidden"}

    from backend.services import contacts_app

    safe_limit = max(1, min(25, int(limit or 10)))
    terms = _meaningful_terms(query)
    clean_q = " ".join(terms) if terms else str(query or "").strip()

    try:
        cards = contacts_app.list_contacts(who, query=clean_q, include_photos=False)
        if not cards and terms and len(terms) > 1:
            all_cards = contacts_app.list_contacts(who, query="", include_photos=False)
            matched: list[dict[str, Any]] = []
            for card in all_cards:
                blob = " ".join(
                    [
                        str(card.get("fn") or ""),
                        str(card.get("nickname") or ""),
                        str(card.get("org") or ""),
                        str(card.get("note") or ""),
                        " ".join(str(p.get("value") or "") for p in (card.get("phones") or [])),
                        " ".join(str(em.get("value") or "") for em in (card.get("emails") or [])),
                    ]
                ).casefold()
                if any(t in blob for t in terms):
                    matched.append(card)
            cards = matched
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        ignored("backend.services.chat_personal_tools.contacts_search")
        cards = []

    out = []
    for c in cards[:safe_limit]:
        phones = [_clean_field(p.get("value"), 48) for p in (c.get("phones") or []) if p.get("value")][:4]
        emails = [_clean_field(em.get("value"), 120) for em in (c.get("emails") or []) if em.get("value")][:4]
        out.append(
            {
                "name": _clean_field(c.get("fn"), 120),
                "nickname": _clean_field(c.get("nickname"), 64),
                "org": _clean_field(c.get("org"), 100),
                "phones": phones,
                "emails": emails,
                "birthday": _clean_field(c.get("birthday"), 24),
                "book": _clean_field(c.get("book"), 32),
            }
        )

    if not out:
        summary = "No matching contacts found."
    else:
        lines = []
        for c in out[:8]:
            bits = []
            if c["phones"]:
                bits.append("Phone: " + ", ".join(c["phones"][:2]))
            if c["emails"]:
                bits.append("Email: " + ", ".join(c["emails"][:2]))
            if c["birthday"]:
                bits.append(f"Birthday: {c['birthday']}")
            lines.append(f"- **{c['name']}**" + (f" ({'; '.join(bits)})" if bits else ""))
        summary = f"Found {len(out)} contact(s):\n" + "\n".join(lines)

    return {
        "tool": "search_contacts",
        "status": "ok",
        "count": len(out),
        "contacts": out,
        "summary": summary,
    }


def _papers_db_path() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "papers.db")


def tool_search_papers(
    query: str = "",
    *,
    expiring_only: bool = False,
    expiring_days: int = 90,
    limit: int = 10,
    principal: Any = None,
) -> dict[str, Any]:
    """Read-only, user-scoped SQLite search of accessible Papers (metadata/expiries/OCR, zero-wake)."""
    who, _raw_role, denied = _who_or_refuse(principal, "search_papers")
    if denied is not None or who is None:
        return denied or {"tool": "search_papers", "status": "forbidden"}

    safe_limit = max(1, min(25, int(limit or 10)))
    safe_days = max(1, min(365, int(expiring_days or 90)))
    terms = _meaningful_terms(query)
    db_path = _papers_db_path()
    out: list[dict[str, Any]] = []

    if os.path.isfile(db_path):
        clauses = ["((scope = 'personal' AND owner_id = ?) OR scope = 'household')"]
        params: list[Any] = [who.uid]
        if expiring_only:
            cutoff = (dt.date.today() + dt.timedelta(days=safe_days)).isoformat()
            clauses.append("expiry_date != '' AND expiry_date <= ?")
            params.append(cutoff)
        for term in terms:
            like = f"%{_escape_like(term)}%"
            clauses.append(
                "(LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(sender) LIKE ? ESCAPE '\\' "
                "OR LOWER(category) LIKE ? ESCAPE '\\' OR LOWER(tags) LIKE ? ESCAPE '\\' "
                "OR LOWER(ocr_text) LIKE ? ESCAPE '\\' OR LOWER(notes) LIKE ? ESCAPE '\\')"
            )
            params.extend([like] * 6)
        order_sql = "expiry_date ASC, updated_at DESC" if expiring_only else "updated_at DESC"
        sql = (
            "SELECT id, title, original_filename, sender, category, doc_date, expiry_date, "
            "amount, currency, tags, scope FROM papers "
            f"WHERE {' AND '.join(clauses)} ORDER BY {order_sql} LIMIT ?"
        )
        params.append(safe_limit)
        try:
            ro_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(ro_uri, uri=True, timeout=2.0)
            conn.row_factory = sqlite3.Row
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        except (OSError, sqlite3.Error, ValueError):
            ignored("backend.services.chat_personal_tools.papers_search")
            rows = []

        for r in rows:
            try:
                tags = json.loads(str(r["tags"] or "[]"))
            except (ValueError, TypeError):
                tags = []
            out.append(
                {
                    "id": _clean_field(r["id"], 64),
                    "title": _clean_field(r["title"] or r["original_filename"], 160),
                    "sender": _clean_field(r["sender"], 100),
                    "category": _clean_field(r["category"], 64),
                    "doc_date": _clean_field(r["doc_date"], 16),
                    "expiry_date": _clean_field(r["expiry_date"], 16),
                    "amount": r["amount"],
                    "currency": _clean_field(r["currency"], 16),
                    "tags": [_clean_field(tg, 40) for tg in tags[:10]] if isinstance(tags, list) else [],
                    "scope": _clean_field(r["scope"] or "personal", 24),
                }
            )

    if not out:
        summary = "No matching papers found."
    else:
        lines = []
        for p in out[:8]:
            meta = []
            if p["sender"]:
                meta.append(p["sender"])
            if p["expiry_date"]:
                meta.append(f"expires {p['expiry_date']}")
            elif p["doc_date"]:
                meta.append(p["doc_date"])
            if p["amount"] is not None:
                meta.append(f"{p['amount']} {p['currency']}".strip())
            lines.append(f"- **{p['title']}**" + (f" ({', '.join(meta)})" if meta else ""))
        summary = f"Found {len(out)} paper(s):\n" + "\n".join(lines)

    return {
        "tool": "search_papers",
        "status": "ok",
        "count": len(out),
        "papers": out,
        "summary": summary,
    }


def detect_personal_intent(msg_lower: str) -> tuple[str | None, dict[str, Any]]:
    """Detects unambiguous personal-app questions for automatic zero-wake tool routing."""
    text = str(msg_lower or "")
    if re.search(
        r"\b(?:my\s+calendar|on\s+my\s+calendar|calendar\s+this\s+week|calendar\s+today|calendar\s+tomorrow|"
        r"upcoming\s+events|what(?:'s|s|\s+is)\s+on\s+(?:my\s+)?(?:calendar|schedule))\b",
        text,
    ):
        days = 7 if "week" in text else (2 if "tomorrow" in text else (1 if "today" in text else 14))
        return "search_calendar", {"days_ahead": days}

    if re.search(
        r"\b(?:my\s+notes?|find\s+(?:my\s+)?note|search\s+(?:my\s+)?notes?|note\s+about|in\s+my\s+notes?)\b",
        text,
    ):
        return "search_notes", {}

    if re.search(
        r"\b(?:phone\s+number|email\s+address|my\s+contacts?|in\s+my\s+contacts?|contact\s+for|"
        r"what(?:'s|s|\s+is)\s+[a-z0-9']+\s+(?:phone|number|email|birthday))\b",
        text,
    ):
        return "search_contacts", {}

    if re.search(
        r"\b(?:papers?\s+expir|expiring\s+papers?|which\s+papers?|my\s+papers?|in\s+my\s+papers?)\b",
        text,
    ):
        expiring = bool(re.search(r"\b(?:expir|soon|renew|due)\b", text))
        return "search_papers", {"expiring_only": expiring}

    return None, {}
