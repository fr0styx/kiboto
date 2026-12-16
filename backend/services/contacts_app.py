"""Structured Contacts service layered over `contacts_store.py` & `vcard.py` (Wave 1: Contacts).

- Parses vCard 3.0/4.0 into clean JSON cards for the Contacts UI while preserving unknown/custom
  properties (Apple item1.X-ABLabel, PHOTO, X-*) losslessly on edits and merges.
- Never wakes storage pools or HDDs: all data lives in `DATA_DIR/contacts.db` on the system disk.
- Enforces strict privacy via `contacts_store.key_of` & `can_change` (My Contacts private per
  person even from admins; Household shared with kids read-only; guests blocked).
- Provides duplicate detection + atomic merge (soft-deleting secondary to 30-day Recently Deleted),
  multi-vCard .vcf import/export, and upcoming birthday discovery.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import re
import uuid
from collections import defaultdict
from typing import Any

from backend.services import contacts_store as ct
from backend.services import ical, vcard
from backend.services.calendar_store import Who

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_CARDS = 500
MAX_PHOTO_PREVIEW_B64 = 350_000

_MANAGED_PROPS = frozenset(
    {"FN", "N", "NICKNAME", "ORG", "TITLE", "EMAIL", "TEL", "ADR", "BDAY", "URL", "NOTE", "CATEGORIES"}
)
_SAFE_PHOTO_MIMES = {
    "JPEG": "image/jpeg",
    "JPG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}
_B64_CHARS_RE = re.compile(r"^[A-Za-z0-9+/=]+$")
_DIGITS_RE = re.compile(r"\D+")


def safe_card_name(raw: str) -> str:
    """Validates a CardDAV card name (allows standard CardDAV chars like @, :, + while blocking traversal/slashes/control chars)."""
    s = (raw or "").strip()
    if (
        not s
        or s in (".", "..")
        or len(s) > 255
        or "/" in s
        or "\\" in s
        or any(ord(c) < 32 or ord(c) == 127 for c in s)
    ):
        raise ct.Refused(400, "invalid-card-name")
    return s


def _clean_text(value: Any, max_len: int = 1024) -> str:
    s = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    s = "".join(ch for ch in s if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127))
    return s[:max_len]


def _single_line(value: Any, max_len: int = 256) -> str:
    return _clean_text(value, max_len).replace("\n", " ").strip()


def _pick_type(prop: vcard.Prop, allowed: tuple[str, ...], default: str) -> str:
    types = [v.lower() for v in prop.param_values("TYPE")]
    for cand in allowed:
        if cand in types:
            return cand
    if "mobile" in types or "iphone" in types:
        return "cell"
    return default


def _valid_month_day(year: int, month: int, day: int) -> bool:
    try:
        dt.date(year, month, day)
        return True
    except ValueError:
        return False


def _normalize_bday(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    y_str, m_str, d_str = "", "", ""
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        y_str, m_str, d_str = s[0:4], s[5:7], s[8:10]
    elif re.match(r"^\d{8}$", s):
        y_str, m_str, d_str = s[0:4], s[4:6], s[6:8]
    elif re.match(r"^--\d{2}-\d{2}$", s):
        m_str, d_str = s[2:4], s[5:7]
        return s if _valid_month_day(2000, int(m_str), int(d_str)) else ""
    elif re.match(r"^--\d{4}$", s):
        m_str, d_str = s[2:4], s[4:6]
        return f"--{m_str}-{d_str}" if _valid_month_day(2000, int(m_str), int(d_str)) else ""
    else:
        return ""
    year, month, day = int(y_str), int(m_str), int(d_str)
    if 1 <= year <= 9999 and _valid_month_day(year, month, day):
        return f"{year:04d}-{month:02d}-{day:02d}"
    return ""


def _extract_photo_data_url(card: vcard.Card) -> str:
    for prop in card.props_named("PHOTO"):
        val = (prop.value or "").strip()
        if not val or len(val) > MAX_PHOTO_PREVIEW_B64:
            continue
        if val.lower().startswith("data:image/"):
            head, _, b64 = val.partition(",")
            mime = head[5:].split(";", 1)[0].strip().lower()
            clean_b64 = re.sub(r"\s+", "", b64)
            if (
                mime in _SAFE_PHOTO_MIMES.values()
                and ";base64" in head.lower()
                and clean_b64
                and _B64_CHARS_RE.match(clean_b64)
            ):
                return f"data:{mime};base64,{clean_b64}"
            continue
        val_types = [v.upper() for v in prop.param_values("VALUE")]
        if "URI" in val_types or "URL" in val_types:
            continue
        if val.lower().startswith(("http://", "https://", "cid:", "file:", "ftp:")):
            continue
        raw_b64 = re.sub(r"\s+", "", val)
        if not raw_b64 or not _B64_CHARS_RE.match(raw_b64):
            continue
        mime = ""
        for tval in prop.param_values("TYPE"):
            t_up = tval.upper().removeprefix("IMAGE/")
            if t_up in _SAFE_PHOTO_MIMES:
                mime = _SAFE_PHOTO_MIMES[t_up]
                break
        if not mime:
            try:
                head_bytes = base64.b64decode(raw_b64[:32], validate=False)
            except ValueError:
                head_bytes = b""
            if head_bytes.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            elif head_bytes.startswith(b"\x89PNG"):
                mime = "image/png"
            elif head_bytes.startswith(b"GIF8"):
                mime = "image/gif"
            elif head_bytes.startswith(b"RIFF") and b"WEBP" in head_bytes[:16]:
                mime = "image/webp"
        if mime:
            return f"data:{mime};base64,{raw_b64}"
    return ""


def _split_structured(val: str) -> list[str]:
    """Splits a vCard structured value (N / ADR) on unescaped semicolons."""
    parts: list[str] = []
    cur: list[str] = []
    esc = False
    for ch in val:
        if esc:
            cur.append("\\" + ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ";":
            parts.append(ical.unescape("".join(cur)))
            cur = []
        else:
            cur.append(ch)
    if esc:
        cur.append("\\")
    parts.append(ical.unescape("".join(cur)))
    return parts


def _split_comma_list(val: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    esc = False
    for ch in val:
        if esc:
            cur.append("\\" + ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ",":
            item = ical.unescape("".join(cur)).strip()
            if item:
                parts.append(item)
            cur = []
        else:
            cur.append(ch)
    item = ical.unescape("".join(cur)).strip()
    if item:
        parts.append(item)
    return parts


def parse_contact_card(row: dict[str, Any], book: str) -> dict[str, Any]:
    """Converts a stored SQLite card row (`name`, `etag`, `text`) into a structured Contact dict."""
    text = str(row.get("text") or "")
    card = vcard.parse(text)
    first_name = ""
    last_name = ""
    n_props = card.props_named("N")
    if n_props:
        n_parts = _split_structured(n_props[0].value)
        last_name = n_parts[0].strip() if len(n_parts) > 0 else ""
        first_name = n_parts[1].strip() if len(n_parts) > 1 else ""

    fn = card.name.strip() or f"{first_name} {last_name}".strip()
    nick_vals = card.values("NICKNAME")
    nickname = nick_vals[0].strip() if nick_vals else ""

    org = ""
    org_props = card.props_named("ORG")
    if org_props:
        org_parts = [p.strip() for p in _split_structured(org_props[0].value) if p.strip()]
        org = org_parts[0] if org_parts else ""

    title_vals = card.values("TITLE")
    title = title_vals[0].strip() if title_vals else ""

    emails = [
        {"value": ical.unescape(p.value).strip(), "type": _pick_type(p, ("home", "work", "other"), "home")}
        for p in card.props_named("EMAIL")
        if ical.unescape(p.value).strip()
    ]
    phones = [
        {"value": ical.unescape(p.value).strip(), "type": _pick_type(p, ("cell", "home", "work", "other"), "cell")}
        for p in card.props_named("TEL")
        if ical.unescape(p.value).strip()
    ]
    urls = [
        {"value": p.value.strip(), "type": _pick_type(p, ("home", "work", "other"), "other")}
        for p in card.props_named("URL")
        if p.value.strip()
    ]
    addresses: list[dict[str, str]] = []
    for p in card.props_named("ADR"):
        parts = _split_structured(p.value)
        padded = parts + [""] * max(0, 7 - len(parts))
        addr = {
            "street": padded[2].strip(),
            "city": padded[3].strip(),
            "region": padded[4].strip(),
            "postal": padded[5].strip(),
            "country": padded[6].strip(),
            "type": _pick_type(p, ("home", "work", "other"), "home"),
        }
        if any(addr[k] for k in ("street", "city", "region", "postal", "country")):
            addresses.append(addr)

    bday_props = card.props_named("BDAY")
    birthday = _normalize_bday(bday_props[0].value) if bday_props else ""

    notes = "\n".join(card.values("NOTE")).strip()

    groups: list[str] = []
    seen_g: set[str] = set()
    for p in card.props_named("CATEGORIES"):
        for g in _split_comma_list(p.value):
            gl = g.lower()
            if gl not in seen_g:
                seen_g.add(gl)
                groups.append(g)

    photo_url = _extract_photo_data_url(card)

    return {
        "name": str(row.get("name") or ""),
        "book": book,
        "uid": card.uid,
        "etag": str(row.get("etag") or ""),
        "version": card.version,
        "fn": fn,
        "first_name": first_name,
        "last_name": last_name,
        "nickname": nickname,
        "org": org,
        "title": title,
        "emails": emails,
        "phones": phones,
        "addresses": addresses,
        "urls": urls,
        "birthday": birthday,
        "notes": notes,
        "groups": groups,
        "has_photo": bool(photo_url),
        "photo_data_url": photo_url,
    }


def _prop_line(name: str, value: str, params: str = "") -> str:
    return f"{name}{params}:{value}"


def _preserved_lines(existing_text: str) -> tuple[str, str, list[str]]:
    """Extracts (version, uid, preserved_raw_lines) from an existing vCard so unknown props survive edits."""
    if not existing_text:
        return "3.0", uuid.uuid4().hex, []
    card = vcard.parse(existing_text)
    raw_lines = ical.unfold(card.text)[1:-1]
    keep: list[str] = []
    for line in raw_lines:
        try:
            prop = vcard.parse_line(line)
        except vcard.VCardError:
            continue
        if prop.name in ("VERSION", "UID") or prop.name in _MANAGED_PROPS:
            continue
        keep.append(line)
    return card.version, card.uid, keep


def _merge_extra_lines(primary_lines: list[str], secondary_lines: list[str]) -> list[str]:
    """Carries over secondary's PHOTO (if primary lacks one) and non-duplicate unknown properties."""
    merged = list(primary_lines)
    seen = {ln.upper() for ln in merged}
    has_photo = any(ln.upper().startswith("PHOTO") or ".PHOTO" in ln.upper().split(":", 1)[0] for ln in merged)
    for line in secondary_lines:
        head = line.upper().split(":", 1)[0]
        is_photo = head.startswith("PHOTO") or ".PHOTO" in head
        if is_photo:
            if not has_photo:
                merged.append(line)
                has_photo = True
            continue
        if line.upper() not in seen:
            seen.add(line.upper())
            merged.append(line)
    return merged


def build_vcard_text(
    payload: dict[str, Any],
    *,
    existing_text: str = "",
    secondary_text: str = "",
) -> tuple[str, str]:
    """Serializes a structured Contact payload into RFC-valid folded vCard text, returning (uid, vcard_text)."""
    version, uid, extra_lines = _preserved_lines(existing_text)
    if secondary_text:
        _sv, _suid, sec_extra = _preserved_lines(secondary_text)
        extra_lines = _merge_extra_lines(extra_lines, sec_extra)

    first = _single_line(payload.get("first_name"), 128)
    last = _single_line(payload.get("last_name"), 128)
    fn = _single_line(payload.get("fn"), 256) or f"{first} {last}".strip()
    org = _single_line(payload.get("org"), 256)
    if not fn:
        fn = org or "Unnamed"
    title = _single_line(payload.get("title"), 256)
    nickname = _single_line(payload.get("nickname"), 128)
    birthday = _normalize_bday(str(payload.get("birthday") or ""))
    notes = _clean_text(payload.get("notes"), 8192)

    lines = [
        "BEGIN:VCARD",
        f"VERSION:{version}",
        f"UID:{uid}",
        _prop_line("FN", ical.escape(fn)),
        _prop_line("N", f"{ical.escape(last)};{ical.escape(first)};;;"),
    ]
    if nickname:
        lines.append(_prop_line("NICKNAME", ical.escape(nickname)))
    if org:
        lines.append(_prop_line("ORG", ical.escape(org)))
    if title:
        lines.append(_prop_line("TITLE", ical.escape(title)))

    for item in (payload.get("emails") or [])[:20]:
        val = _single_line(item.get("value") if isinstance(item, dict) else "", 256)
        if not val:
            continue
        t_val = str(item.get("type") or "home").upper()
        if t_val not in ("HOME", "WORK", "OTHER"):
            t_val = "HOME"
        lines.append(_prop_line("EMAIL", ical.escape(val), f";TYPE={t_val}"))

    for item in (payload.get("phones") or [])[:20]:
        val = _single_line(item.get("value") if isinstance(item, dict) else "", 128)
        if not val:
            continue
        t_val = str(item.get("type") or "cell").upper()
        if t_val not in ("CELL", "HOME", "WORK", "OTHER"):
            t_val = "CELL"
        lines.append(_prop_line("TEL", ical.escape(val), f";TYPE={t_val}"))

    for item in (payload.get("addresses") or [])[:10]:
        if not isinstance(item, dict):
            continue
        street = _single_line(item.get("street"), 256)
        city = _single_line(item.get("city"), 128)
        region = _single_line(item.get("region"), 128)
        postal = _single_line(item.get("postal"), 64)
        country = _single_line(item.get("country"), 128)
        if not any((street, city, region, postal, country)):
            continue
        t_val = str(item.get("type") or "home").upper()
        if t_val not in ("HOME", "WORK", "OTHER"):
            t_val = "HOME"
        adr_val = f";;{ical.escape(street)};{ical.escape(city)};{ical.escape(region)};{ical.escape(postal)};{ical.escape(country)}"
        lines.append(_prop_line("ADR", adr_val, f";TYPE={t_val}"))

    for item in (payload.get("urls") or [])[:10]:
        val = _single_line(item.get("value") if isinstance(item, dict) else "", 512)
        if not val:
            continue
        t_val = str(item.get("type") or "other").upper()
        if t_val not in ("HOME", "WORK", "OTHER"):
            t_val = "OTHER"
        # URLs are URI values (not TEXT), so do not escape commas/semicolons
        lines.append(_prop_line("URL", val, f";TYPE={t_val}"))

    if birthday:
        lines.append(_prop_line("BDAY", birthday))

    groups_raw = payload.get("groups") or []
    groups_clean: list[str] = []
    seen_g: set[str] = set()
    for g in groups_raw[:30]:
        gs = _single_line(g, 64)
        if gs and gs.lower() not in seen_g:
            seen_g.add(gs.lower())
            groups_clean.append(gs)
    if groups_clean:
        lines.append(_prop_line("CATEGORIES", ",".join(ical.escape(g) for g in groups_clean)))

    if notes:
        lines.append(_prop_line("NOTE", ical.escape(notes)))

    lines.extend(extra_lines)
    lines.append("END:VCARD")
    folded = [ical.fold(ln) for ln in lines]
    text = "\r\n".join(folded) + "\r\n"
    vcard.parse(text)
    return uid, text


def filter_contacts(
    items: list[dict[str, Any]],
    *,
    book: str | None = None,
    query: str = "",
    group: str = "",
) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    g_filter = (group or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in items:
        if book and item["book"] != book:
            continue
        if g_filter and not any(g.lower() == g_filter for g in item["groups"]):
            continue
        if q:
            hay = " ".join(
                [
                    item["fn"],
                    item["first_name"],
                    item["last_name"],
                    item["nickname"],
                    item["org"],
                    item["title"],
                    item["notes"],
                    " ".join(e["value"] for e in item["emails"]),
                    " ".join(p["value"] for p in item["phones"]),
                    " ".join(item["groups"]),
                ]
            ).lower()
            if q not in hay:
                continue
        out.append(item)
    return out


def list_contacts(who: Who, book: str | None = None, query: str = "", group: str = "") -> list[dict[str, Any]]:
    books = [book] if book in ct.BOOKS else list(ct.BOOKS)
    out: list[dict[str, Any]] = []
    for b in books:
        key = ct.key_of(who, b)
        if key is None:
            continue
        for row in ct.cards(key):
            try:
                out.append(parse_contact_card(row, b))
            except vcard.VCardError:
                continue
    out.sort(key=lambda c: (c["fn"].lower(), c["last_name"].lower(), c["name"]))
    return filter_contacts(out, book=None, query=query, group=group) if (query or group) else out


def upcoming_birthdays(
    who: Who,
    *,
    days: int = 60,
    today: dt.date | None = None,
    contacts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Finds upcoming birthdays in the next `days` days across visible books (zero disk wakes)."""
    base = today or dt.date.today()
    items = contacts if contacts is not None else list_contacts(who)
    out: list[dict[str, Any]] = []
    for c in items:
        bday = c.get("birthday") or ""
        if not bday:
            continue
        birth_year: int | None = None
        try:
            if bday.startswith("--"):
                month, day = int(bday[2:4]), int(bday[5:7])
            else:
                parts = bday.split("-")
                birth_year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
        except (ValueError, IndexError):
            continue
        for year in (base.year, base.year + 1):
            try:
                cand = dt.date(year, month, day)
            except ValueError:
                if month == 2 and day == 29:
                    cand = dt.date(year, 2, 28)
                else:
                    continue
            delta = (cand - base).days
            if 0 <= delta <= days:
                turning = (year - birth_year) if birth_year and 1900 <= birth_year <= year else None
                out.append(
                    {
                        "name": c["name"],
                        "book": c["book"],
                        "fn": c["fn"],
                        "birthday": bday,
                        "next_date": cand.isoformat(),
                        "days_until": delta,
                        "turning_age": turning,
                    }
                )
                break
    out.sort(key=lambda x: (x["days_until"], x["fn"].lower()))
    return out


def find_duplicates(who: Who, book: str) -> list[dict[str, Any]]:
    """Groups likely duplicate contacts in `book` by normalized name, email, or phone digits."""
    contacts = list_contacts(who, book=book)
    by_name = {c["name"]: c for c in contacts}
    buckets: dict[str, set[str]] = defaultdict(set)
    reasons: dict[tuple[str, str], str] = {}

    def _link(key: str, card_name: str, reason: str) -> None:
        for other in buckets[key]:
            pair = (min(other, card_name), max(other, card_name))
            reasons.setdefault(pair, reason)
        buckets[key].add(card_name)

    for c in contacts:
        cname = c["name"]
        fn_norm = " ".join((c["fn"] or "").lower().split())
        if fn_norm and fn_norm != "unnamed":
            _link(f"fn:{fn_norm}", cname, "same_name")
        for em in c["emails"]:
            ev = em["value"].strip().lower()
            if ev:
                _link(f"em:{ev}", cname, "same_email")
        for ph in c["phones"]:
            digits = _DIGITS_RE.sub("", ph["value"])
            if len(digits) >= 7:
                _link(f"ph:{digits[-10:]}", cname, "same_phone")

    parent: dict[str, str] = {}

    def _find(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b in reasons:
        parent.setdefault(a, a)
        parent.setdefault(b, b)
        _union(a, b)

    clusters: dict[str, list[str]] = defaultdict(list)
    for cname in parent:
        clusters[_find(cname)].append(cname)

    result: list[dict[str, Any]] = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda n: (by_name[n]["fn"].lower(), n))
        cluster_reasons = sorted({r for (a, b), r in reasons.items() if a in members and b in members})
        result.append(
            {
                "book": book,
                "reason": cluster_reasons[0] if cluster_reasons else "same_name",
                "reasons": cluster_reasons,
                "contacts": [by_name[n] for n in ordered],
            }
        )
    result.sort(key=lambda cl: cl["contacts"][0]["fn"].lower())
    return result


def merge_contacts(who: Who, book: str, primary_name: str, secondary_name: str) -> dict[str, Any]:
    """Atomically merges `secondary_name` into `primary_name` in `book`, preserving secondary photo/props."""
    p_name = safe_card_name(primary_name)
    s_name = safe_card_name(secondary_name)
    if p_name == s_name:
        raise ct.Refused(400, "same-contact")
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    if not ct.can_change(who, book):
        raise ct.Refused(403, "need-privileges")
    p_row = ct.card(key, p_name)
    s_row = ct.card(key, s_name)
    if not p_row or not s_row:
        raise ct.Refused(404)

    p = parse_contact_card(p_row, book)
    s = parse_contact_card(s_row, book)

    def _merge_typed(a: list[dict[str, str]], b: list[dict[str, str]]) -> list[dict[str, str]]:
        seen: set[str] = set()
        merged: list[dict[str, str]] = []
        for item in a + b:
            k = item["value"].strip().lower()
            if k and k not in seen:
                seen.add(k)
                merged.append(item)
        return merged

    def _merge_addrs(a: list[dict[str, str]], b: list[dict[str, str]]) -> list[dict[str, str]]:
        seen: set[tuple[str, ...]] = set()
        merged: list[dict[str, str]] = []
        for item in a + b:
            k = tuple(item.get(f, "").strip().lower() for f in ("street", "city", "region", "postal", "country"))
            if any(k) and k not in seen:
                seen.add(k)
                merged.append(item)
        return merged

    notes = p["notes"]
    if s["notes"] and s["notes"] not in notes:
        notes = f"{notes}\n\n{s['notes']}".strip() if notes else s["notes"]

    merged_payload = {
        "fn": p["fn"] or s["fn"],
        "first_name": p["first_name"] or s["first_name"],
        "last_name": p["last_name"] or s["last_name"],
        "nickname": p["nickname"] or s["nickname"],
        "org": p["org"] or s["org"],
        "title": p["title"] or s["title"],
        "emails": _merge_typed(p["emails"], s["emails"]),
        "phones": _merge_typed(p["phones"], s["phones"]),
        "urls": _merge_typed(p["urls"], s["urls"]),
        "addresses": _merge_addrs(p["addresses"], s["addresses"]),
        "birthday": p["birthday"] or s["birthday"],
        "groups": list(dict.fromkeys(p["groups"] + s["groups"])),
        "notes": notes,
    }
    _uid, vcf_text = build_vcard_text(
        merged_payload,
        existing_text=str(p_row["text"]),
        secondary_text=str(s_row["text"]),
    )
    saved = ct.merge_cards(
        who,
        book,
        p_name,
        vcf_text.encode("utf-8"),
        str(p_row["etag"]),
        s_name,
        str(s_row["etag"]),
    )
    return parse_contact_card({"name": p_name, "etag": saved.etag, "text": vcf_text}, book)


def _split_vcards(raw_text: str) -> tuple[list[str], bool]:
    """Splits a multi-vCard .vcf document into BEGIN:VCARD ... END:VCARD blocks, returning (blocks, truncated)."""
    blocks: list[str] = []
    cur: list[str] = []
    inside = False
    truncated = False
    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        up = line.strip().upper()
        if up == "BEGIN:VCARD":
            if len(blocks) >= MAX_IMPORT_CARDS:
                truncated = True
                break
            cur = ["BEGIN:VCARD"]
            inside = True
        elif up == "END:VCARD" and inside:
            cur.append("END:VCARD")
            blocks.append("\r\n".join(cur) + "\r\n")
            cur = []
            inside = False
        elif inside:
            cur.append(line)
    return blocks, truncated


def _ensure_version_and_uid(block: str) -> str:
    """Normalizes legacy vCard 2.1 or UID-less exports (including parameterized vCard 4.0 UIDs) cleanly."""
    unfolded = ical.unfold(block)
    if len(unfolded) < 2:
        return block
    inner = unfolded[1:-1]
    has_uid = False
    has_version = False
    out = [unfolded[0]]
    for line in inner:
        try:
            prop = vcard.parse_line(line)
        except vcard.VCardError:
            out.append(line)
            continue
        if prop.name == "VERSION":
            has_version = True
            if prop.value.strip().startswith("2."):
                out.append("VERSION:3.0")
            else:
                out.append(line)
            continue
        if prop.name == "UID":
            has_uid = True
        out.append(line)
    if not has_version:
        out.insert(1, "VERSION:3.0")
    if not has_uid:
        out.append(f"UID:{uuid.uuid4().hex}")
    out.append(unfolded[-1])
    return "\r\n".join(ical.fold(ln) for ln in out) + "\r\n"


def _import_card_name(uid: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", uid).strip("._-")[:80] or "card"
    digest = hashlib.sha256(uid.encode("utf-8")).hexdigest()[:12]
    return f"{slug}-{digest}.vcf"


def import_vcf(who: Who, book: str, raw_text: str) -> dict[str, int]:
    """Imports one or more vCards from `.vcf` text into `book`."""
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    if not ct.can_change(who, book):
        raise ct.Refused(403, "need-privileges")
    raw_bytes = (raw_text or "").encode("utf-8")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ct.Refused(413, "import-too-large")

    blocks, _truncated = _split_vcards(raw_text or "")
    imported = 0
    skipped = 0
    errors = 0
    for block in blocks:
        norm = _ensure_version_and_uid(block)
        try:
            parsed = vcard.parse(norm)
        except vcard.VCardError:
            errors += 1
            continue
        card_name = _import_card_name(parsed.uid)
        try:
            ct.put(who, book, card_name, norm.encode("utf-8"), if_none_match="*")
            imported += 1
        except ct.Refused as exc:
            if exc.status in (403, 412) and exc.name in ("", "no-uid-conflict"):
                skipped += 1
            elif exc.status == 507:
                raise
            else:
                errors += 1
    return {"imported": imported, "skipped": skipped, "errors": errors}


def export_vcf(who: Who, book: str) -> str:
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    rows = ct.cards(key)
    chunks = [str(r["text"]).rstrip("\r\n") + "\r\n" for r in rows if r.get("text")]
    return "".join(chunks)
