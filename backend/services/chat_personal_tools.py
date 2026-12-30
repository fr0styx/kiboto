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
import re
import sqlite3
from typing import Any

from backend.ignored_errors import ignored

# Optional @Scope chip set per chat turn ("files" | "notes" | "papers" | "calendar" | "contacts" | None)
CHAT_SCOPE: contextvars.ContextVar[str | None] = contextvars.ContextVar("kib_chat_scope", default=None)

VALID_CHAT_SCOPES = frozenset({"files", "notes", "papers", "calendar", "contacts"})

_MENTION_PREFIX_RE = re.compile(
    r"^\s*@(files|notes|papers|calendar|contacts)\b[:,\s-]*",
    re.IGNORECASE,
)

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


def _who_or_refuse(principal: Any, tool_name: str) -> tuple[Any | None, dict[str, Any] | None]:
    if principal is None:
        return None, {
            "tool": tool_name,
            "status": "forbidden",
            "error": "Sign in is required to search personal app data.",
        }
    from backend.services.calendar_store import who_of

    who = who_of(principal)
    if not who.uid:
        return None, {
            "tool": tool_name,
            "status": "forbidden",
            "error": "Sign in is required to search personal app data.",
        }
    if str(who.kind or "").lower() in ("guest", "auditor"):
        return None, {
            "tool": tool_name,
            "status": "forbidden",
            "error": "Personal app search is not available for guest or auditor accounts.",
        }
    return who, None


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
    who, denied = _who_or_refuse(principal, "search_calendar")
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
    cal_names = {str(c.get("id") or ""): str(c.get("name") or "") for c in readable_cals}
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
                    "id": str(ev.get("id") or ""),
                    "title": str(occ.get("title") or ev.get("title") or ""),
                    "date": str(occ.get("date") or ""),
                    "end_date": str(occ.get("end_date") or occ.get("date") or ""),
                    "time": str(occ.get("time") or ""),
                    "end_time": str(occ.get("end_time") or ""),
                    "all_day": not bool(occ.get("time")),
                    "location": str(occ.get("location") or ev.get("location") or ""),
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
    who, denied = _who_or_refuse(principal, "search_notes")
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
            role=who.kind,
        )
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        ignored("backend.services.chat_personal_tools.notes_search")
        rows = []

    notes_out = [
        {
            "id": r.get("id", ""),
            "title": r.get("title", ""),
            "notebook": r.get("notebook", ""),
            "scope": r.get("scope", "personal"),
            "excerpt": r.get("excerpt", ""),
            "tags": r.get("tags") or [],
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
    who, denied = _who_or_refuse(principal, "search_contacts")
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
        phones = [str(p.get("value") or "") for p in (c.get("phones") or []) if p.get("value")]
        emails = [str(em.get("value") or "") for em in (c.get("emails") or []) if em.get("value")]
        out.append(
            {
                "name": str(c.get("fn") or ""),
                "nickname": str(c.get("nickname") or ""),
                "org": str(c.get("org") or ""),
                "phones": phones,
                "emails": emails,
                "birthday": str(c.get("birthday") or ""),
                "book": str(c.get("book") or ""),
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
    import os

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
    import json
    import os

    who, denied = _who_or_refuse(principal, "search_papers")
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
            like = f"%{term}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(sender) LIKE ? OR LOWER(category) LIKE ? "
                "OR LOWER(tags) LIKE ? OR LOWER(ocr_text) LIKE ? OR LOWER(notes) LIKE ?)"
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
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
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
                    "id": str(r["id"] or ""),
                    "title": str(r["title"] or r["original_filename"] or ""),
                    "sender": str(r["sender"] or ""),
                    "category": str(r["category"] or ""),
                    "doc_date": str(r["doc_date"] or ""),
                    "expiry_date": str(r["expiry_date"] or ""),
                    "amount": r["amount"],
                    "currency": str(r["currency"] or ""),
                    "tags": [str(t) for t in tags] if isinstance(tags, list) else [],
                    "scope": str(r["scope"] or "personal"),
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
