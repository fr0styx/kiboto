"""Kib's Paperwork view (later-paperwork): the bills, receipts, contracts and statements Kib's index
recognised, with the date and total it found in each, a folder to file it in, and totals per month.

Off until the person turns it on in Kib's settings (their preference kib.paperwork). Everything comes
from the index on the fast drive: the kind from the document's auto-tags (rag_tags), the date, total and
subject from the text the index already holds (papers_processor.extract_metadata, the same reading the
Papers inbox does), so no drive wakes for it. Only files the person may read are listed: the index's
own rule for who sees what (the one search uses), less the own folders they keep from Kib. Nothing is
ever moved here: the page offers the folder and the person moves the file through Files' own routes,
with their own rights.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from backend.config import logger
from backend.services import papers_processor

# the index's tag -> the kind the view shows (bills and receipts share the "bill" tag)
KINDS: dict[str, str] = {"bill": "bill", "bank": "statement", "contract": "contract"}
ORDER = ("bill", "bank", "contract")  # a document with several of these tags shows as the first
NEWEST = 300  # documents read per look, newest first: the view is about this year's paper
CHUNKS = 12  # how much of each document's text is read for its date and total
TEXT_CHARS = 8000
CATEGORY_KEYS = tuple(c.lower() for c in papers_processor.CATEGORIES)
HEAD_CHARS = 400  # where a statement says what it is: its name and first lines

# A bank statement often carries words of a bill too (an amount, "balance"), so the "bill" tag alone
# doesn't make it one: a document tagged "bank" that calls itself a statement at its top, or gives
# both an opening and a closing balance, is a statement. A bill naming an IBAN stays a bill.
_STATEMENT_HEAD = re.compile(
    r"(?i)\b(?:bank|account)\s+statement\b|\bstatement\s+of\s+account\b|\bkontoauszug|\brelevé\s+(?:de\s+compte|bancaire)\b"
    r"|\bextracto\s+(?:de\s+cuenta|bancario)\b|对账单"
)
_OPENING = re.compile(
    r"(?i)\bopening\s+balance\b|\banfangssaldo\b|\balter\s+kontostand\b|\bsolde\s+(?:initial|précédent)\b"
    r"|\bsaldo\s+(?:inicial|anterior)\b|期初余额"
)
_CLOSING_WORDS = (
    r"\bclosing\s+balance\b|\bending\s+balance\b|\b(?:endsaldo|schlusssaldo)\b|\bneuer\s+kontostand\b"
    r"|\bsolde\s+final\b|\bnouveau\s+solde\b|\bsaldo\s+final\b|期末余额"
)
_CLOSING = re.compile(rf"(?i){_CLOSING_WORDS}")
_CUR = r"USD|EUR|GBP|CHF|CAD|AUD|JPY|CNY"
# the closing balance on the same line as its words: "Closing balance EUR 1,350.55", "Neuer Kontostand: 1.350,55 €"
_CLOSING_AMOUNT = re.compile(
    rf"(?i)(?:{_CLOSING_WORDS})[^\S\n]*:?[^\S\n]*(?P<minus1>[-−])?[^\S\n]*(?:(?P<code>{_CUR})[^\S\n]*)?"
    r"(?P<sym>[$€£¥])?[^\S\n]*(?P<minus2>[-−])?[^\S\n]*"
    r"(?P<num>\d{1,3}(?:[. \u00a0]\d{3})+,\d{2}|\d{1,3}(?:[, \u00a0]\d{3})+(?:\.\d{2})?|\d+[.,]\d{2}|\d+)(?!\d)"
    rf"(?:[^\S\n]*(?P<after>{_CUR}|[$€£¥]))?"
)
_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
# the breadcrumb the index puts before a chunk's text ("[Folder: Bank | Doc: Statement > Heading]"):
# not the document's words, so never its sender or title
_BREADCRUMB = re.compile(r"^\[(?:Folder: [^\n]*?\| )?Doc: [^\n]*\]$", re.MULTILINE)


def is_on(user: dict[str, Any] | None) -> bool:
    """Whether the person turned the Paperwork view on (off unless they did)."""
    from backend.services import kib_person

    return kib_person.prefs_of(user).get("paperwork") is True


def root_of(path: str, tier: str, share: str, owner: str) -> str:
    """The top folder a document lives under: its shared folder, or its owner's own folder. The
    folder offered for it is inside this one, so filing never changes who may read it."""
    parts = path.split("/")
    want = (owner if tier == "user_home" and owner else share).lower()
    if want:
        for i, part in enumerate(parts[:-1]):
            if i and part.lower() == want:
                return "/".join(parts[: i + 1])
    return "/".join(parts[:-1]) or "/"


def _text(conn: sqlite3.Connection, file_id: int) -> str:
    """The document's own words from the index: each chunk's text without the index's breadcrumb."""
    rows = conn.execute(
        "SELECT chunk_text, raw_chunk_text FROM document_chunks WHERE file_id = ? AND chunk_level != 'parent' "
        "ORDER BY chunk_index LIMIT ?",
        (file_id, CHUNKS),
    ).fetchall()
    parts = [str(raw or "") or _BREADCRUMB.sub("", str(full or "")).strip() for full, raw in rows]
    return "\n".join(p for p in parts if p)[:TEXT_CHARS]


def kind_of(have: set[str], text: str, name: str = "") -> str:
    """The kind the view shows for a document with these tags and words (see _STATEMENT_HEAD)."""
    if "bank" in have:
        head = f"{name}\n{text[:HEAD_CHARS]}"
        if _STATEMENT_HEAD.search(head) or (_OPENING.search(text) and _CLOSING.search(text)):
            return "statement"
    return KINDS[next(t for t in ORDER if t in have)]


def closing_balance(text: str) -> tuple[float | None, str]:
    """A statement's total: its closing balance and currency, or (None, "") when it gives none. The
    opening balance or a line's amount is never taken for it."""
    m = _CLOSING_AMOUNT.search(text)
    if not m:
        return None, ""
    value = papers_processor.parse_money(m["num"])
    if value is None:
        return None, ""
    after = m["after"] or ""
    currency = (m["code"] or "").upper() or _SYMBOL.get(m["sym"] or "", "") or _SYMBOL.get(after, after.upper())
    return (-value if m["minus1"] or m["minus2"] else value), currency


def _item(conn: sqlite3.Connection, row: tuple[Any, ...]) -> dict[str, Any]:
    file_id, path, name, ext, share, tier, owner, mtime_ns, tags = row
    have = set(str(tags or "").split(","))
    text = _text(conn, int(file_id))
    kind = kind_of(have, text, str(name or ""))
    meta = papers_processor.extract_metadata(text, str(name or ""), str(ext or ""))
    category = str(meta.get("category") or "General").lower()
    date = str(meta.get("doc_date") or "")
    amount = meta.get("amount")
    if kind == "statement":
        amount, meta["currency"] = closing_balance(text)
        if _STATEMENT_HEAD.search(str(meta.get("sender") or "")):  # "Bank statement October" is no sender
            rest = "\n".join(ln for ln in text.splitlines() if not _STATEMENT_HEAD.search(ln))
            meta["sender"] = papers_processor.sender_of(rest)
    root = root_of(str(path), str(tier or ""), str(share or ""), str(owner or ""))
    folder = str(path).rsplit("/", 1)[0]
    return {
        "id": int(file_id),
        "path": str(path),
        "name": str(name or ""),
        "kind": kind,
        "date": date,
        "year": date[:4] if date else "",
        "amount": amount if isinstance(amount, (int, float)) else None,
        "currency": str(meta.get("currency") or "") if amount is not None else "",
        "sender": str(meta.get("sender") or ""),
        "category": category if category in CATEGORY_KEYS else "general",
        "root": root,
        "folder": folder[len(root) + 1 :] if folder.startswith(root + "/") else "",
        "changed": int(mtime_ns or 0) // 1_000_000_000,
    }


def _skipped(path: str, skip: tuple[str, ...]) -> bool:
    return any(path.startswith(p) for p in skip)


def months_of(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Totals per month, newest first: how many documents, and the sum of each currency found. A
    statement's balance is money held, not paid: it counts as a document but adds to no total."""
    out: dict[str, dict[str, Any]] = {}
    for it in items:
        month = it["date"][:7]
        if not month:
            continue
        m = out.setdefault(month, {"month": month, "count": 0, "totals": {}})
        m["count"] += 1
        if it["amount"] is not None and it["kind"] != "statement":
            cur = it["currency"] or "?"
            m["totals"][cur] = round(m["totals"].get(cur, 0.0) + float(it["amount"]), 2)
    return [
        {**m, "totals": [{"currency": c, "amount": a} for c, a in sorted(m["totals"].items())]}
        for _, m in sorted(out.items(), reverse=True)
    ]


def listing(rag: Any, principal: Any, kind: str = "", year: str = "", month: str = "") -> dict[str, Any]:
    """The Paperwork view for this person: the documents (filtered by kind, year and month), the
    totals per month of what the filters leave, and the counts and years the filters offer."""
    rbac_sql, rbac_params = rag._build_rbac_clause(principal, "f")
    skip = tuple(getattr(principal, "kib_skip", ()) or ())
    marks = ",".join("?" * len(ORDER))
    conn = rag._get_conn(readonly=True)
    try:
        rows = conn.execute(
            "SELECT f.file_id, f.canonical_path, f.file_name, f.file_ext, f.share_name, f.visibility_tier,"
            " f.owner_username, f.mtime_ns,"
            f" (SELECT group_concat(t.tag) FROM doc_tags t WHERE t.file_id = f.file_id AND t.tag IN ({marks}))"
            " FROM indexed_files f WHERE f.parse_status = 'ok'"
            f" AND f.file_id IN (SELECT file_id FROM doc_tags WHERE tag IN ({marks})) AND {rbac_sql}"
            " ORDER BY f.mtime_ns DESC LIMIT ?",
            [*ORDER, *ORDER, *rbac_params, NEWEST],
        ).fetchall()
        items = [_item(conn, r) for r in rows if not _skipped(str(r[1]), skip)]
    except sqlite3.OperationalError:
        logger.debug("kib paperwork: the index has no tags yet", exc_info=True)
        items = []
    finally:
        conn.close()
    counts = {k: 0 for k in KINDS.values()}
    for it in items:
        counts[it["kind"]] += 1
    years = sorted({it["year"] for it in items if it["year"]}, reverse=True)
    shown = [
        it
        for it in items
        if (not kind or it["kind"] == kind)
        and (not year or it["year"] == year)
        and (not month or it["date"][:7] == month)
    ]
    shown.sort(key=lambda it: (it["date"] or "", it["changed"]), reverse=True)
    return {"on": True, "items": shown, "months": months_of(shown), "counts": counts, "years": years}
