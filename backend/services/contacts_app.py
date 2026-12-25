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
import binascii
import csv
import datetime as dt
import hashlib
import io
import re
import urllib.parse
import uuid
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from backend.services import contacts_store as ct
from backend.services import ical, vcard
from backend.services.calendar_store import Who

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_CARDS = 500
MAX_PHOTO_PREVIEW_B64 = vcard.MAX_PHOTO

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
_PHOTO_DATA_URL_RE = re.compile(r"^data:image/(jpeg|png|webp|gif);base64,(.+)$", re.IGNORECASE | re.DOTALL)
_SAFE_PHONE_START_RE = re.compile(r"^\+\d[\d ().\-]*$")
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


def _normalize_bday(raw: str, *, day_first: bool = False) -> str:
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
    elif re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", s):
        y_str, m_str, d_str = s.split("/")
    elif re.match(r"^\d{1,2}[/.]\d{1,2}[/.]\d{4}$", s):
        sep = "/" if "/" in s else "."
        a_str, b_str, y_str = s.split(sep)
        a_num, b_num = int(a_str), int(b_str)
        if a_num > 12 and 1 <= b_num <= 12:
            d_str, m_str = a_str, b_str
        elif b_num > 12 and 1 <= a_num <= 12:
            m_str, d_str = a_str, b_str
        elif day_first or sep == ".":
            d_str, m_str = a_str, b_str
        else:
            m_str, d_str = a_str, b_str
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


def _photo_ver_from_data_url(data_url: str) -> str:
    """Stable short version token for a contact photo data URL (cache-busting & ETag seed)."""
    return hashlib.blake2b(data_url.encode("ascii", errors="ignore"), digest_size=8).hexdigest()


def contact_photo_url(book: str, name: str, data_url: str) -> str:
    """Builds a cacheable binary photo URL for a contact that has an embedded vCard PHOTO."""
    if not data_url:
        return ""
    ver = _photo_ver_from_data_url(data_url)
    return f"/api/contacts/{book}/{urllib.parse.quote(name, safe='')}/photo?v={ver}"


def get_contact_photo(who: Who, book: str, name: str) -> tuple[bytes, str, str] | None:
    """Returns `(raw_bytes, mime_type, ver_hash)` for a contact's embedded photo, or None."""
    if book not in ct.BOOKS:
        raise ct.Refused(400, "invalid-book", ("invalid_book", "Unknown address book."))
    safe_name = safe_card_name(name)
    key = ct.key_of(who, book)
    if key is None:
        return None
    row = ct.card(key, safe_name)
    if not row:
        return None
    try:
        card = vcard.parse(str(row.get("text") or ""))
    except vcard.VCardError:
        return None
    data_url = _extract_photo_data_url(card)
    if not data_url:
        return None
    match = _PHOTO_DATA_URL_RE.match(data_url)
    if not match:
        return None
    subtype = match.group(1).lower()
    b64_clean = re.sub(r"\s+", "", match.group(2))
    try:
        raw = base64.b64decode(b64_clean, validate=False)
    except (ValueError, binascii.Error):
        return None
    if not raw:
        return None
    return raw, f"image/{subtype}", _photo_ver_from_data_url(data_url)


def render_contact_photo(raw: bytes, mime_type: str, size: int) -> tuple[bytes, str]:
    """Transcodes a contact photo to square/fitted WebP (q=82) at bucket 96 or 256 px."""
    bucket = 96 if size <= 96 else 256
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
            work = img.convert("RGBA" if has_alpha else "RGB")
            if max(work.size) > bucket:
                work.thumbnail((bucket, bucket), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            work.save(out, format="WEBP", quality=82, method=4)
            webp = out.getvalue()
            if webp:
                return webp, "image/webp"
    except (OSError, ValueError, ImportError):
        return raw, mime_type
    return raw, mime_type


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


def parse_contact_card(
    row: dict[str, Any], book: str, *, favorite: bool = False, include_photos: bool = True
) -> dict[str, Any]:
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

    photo_data = _extract_photo_data_url(card)
    card_name = str(row.get("name") or "")
    photo_href = contact_photo_url(book, card_name, photo_data) if photo_data else ""
    link = (card.values(PHOTOS_PERSON) or [""])[0].strip()

    out_card: dict[str, Any] = {
        "name": card_name,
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
        "has_photo": bool(photo_data),
        "photo_url": photo_href,
        "photos_person": int(link) if link.isdigit() and 0 < int(link) < 2**31 else 0,
        "favorite": bool(favorite),
    }
    if include_photos:
        out_card["photo_data_url"] = photo_data
    return out_card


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


# The person in Photos' People a contact links to (Contacts: "Link to this person in Photos"): the id
# of that person on this Kiboto. Other devices keep it as an unknown property.
PHOTOS_PERSON = "X-KIBOTO-PHOTOS-PERSON"


def _with_photos_person(lines: list[str], link: Any) -> list[str]:
    """The kept lines with the contact's link to a person in Photos set (an id), taken out (0), or
    left as it is (None)."""
    if link is None:
        return lines
    out = [ln for ln in lines if ln.split(":", 1)[0].split(";", 1)[0].strip().upper() != PHOTOS_PERSON]
    if int(link) > 0:
        out.append(f"{PHOTOS_PERSON}:{int(link)}")
    return out


def _is_photo_line(line: str) -> bool:
    head = line.split(":", 1)[0].split(";", 1)[0].strip().upper()
    return head == "PHOTO" or head.endswith(".PHOTO")


def _photo_magic_matches(subtype: str, raw: bytes) -> bool:
    if subtype == "jpeg":
        return raw.startswith(b"\xff\xd8\xff")
    if subtype == "png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if subtype == "gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if subtype == "webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def _validate_photo_data_url(data_url: str) -> tuple[str, str]:
    """Validates a photo data URL: strict raster MIME, strict base64, magic bytes, and <= MAX_PHOTO."""
    match = _PHOTO_DATA_URL_RE.match((data_url or "").strip())
    if not match:
        raise vcard.VCardError("Unsupported photo format. Use JPEG, PNG, WebP, or GIF.")
    subtype = match.group(1).lower()
    b64_clean = re.sub(r"\s+", "", match.group(2))
    if not b64_clean:
        raise vcard.VCardError("Photo data is empty.")
    if len(b64_clean) > vcard.MAX_PHOTO:
        raise vcard.VCardError("A contact photo may be at most 512 KB.", size=True)
    try:
        raw = base64.b64decode(b64_clean, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise vcard.VCardError("Photo data is not valid base64.") from exc
    if not raw or len(raw) > vcard.MAX_PHOTO:
        raise vcard.VCardError("A contact photo may be at most 512 KB.", size=True)
    if not _photo_magic_matches(subtype, raw):
        raise vcard.VCardError("Photo content does not match declared image format.")
    return subtype, b64_clean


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

    photo_action = str(payload.get("photo_action") or "keep").strip().lower()
    if photo_action not in ("keep", "set", "remove"):
        raise vcard.VCardError("Invalid photo_action.")
    if photo_action == "remove":
        extra_lines = [ln for ln in extra_lines if not _is_photo_line(ln)]
    elif photo_action == "set":
        extra_lines = [ln for ln in extra_lines if not _is_photo_line(ln)]
        subtype, b64_clean = _validate_photo_data_url(str(payload.get("photo_data_url") or ""))
        if version == "4.0":
            val_4 = f"data:image/{subtype};base64,{b64_clean}"
            if len(val_4) > vcard.MAX_PHOTO:
                raise vcard.VCardError("A contact photo may be at most 512 KB.", size=True)
            extra_lines.append(f"PHOTO:{val_4}")
        else:
            extra_lines.append(f"PHOTO;ENCODING=b;TYPE={subtype.upper()}:{b64_clean}")

    extra_lines = _with_photos_person(extra_lines, payload.get("photos_person"))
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
    q_digits = _DIGITS_RE.sub("", q)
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
            phone_digit_hit = len(q_digits) >= 3 and any(
                q_digits in _DIGITS_RE.sub("", str(p.get("value") or "")) for p in item["phones"]
            )
            if q not in hay and not phone_digit_hit:
                continue
        out.append(item)
    return out


def list_contacts(
    who: Who,
    book: str | None = None,
    query: str = "",
    group: str = "",
    *,
    include_photos: bool = True,
) -> list[dict[str, Any]]:
    books = [book] if book in ct.BOOKS else list(ct.BOOKS)
    favs = ct.favorites_of(who)
    out: list[dict[str, Any]] = []
    for b in books:
        key = ct.key_of(who, b)
        if key is None:
            continue
        for row in ct.cards(key):
            try:
                out.append(
                    parse_contact_card(
                        row,
                        b,
                        favorite=(b, str(row.get("name") or "")) in favs,
                        include_photos=include_photos,
                    )
                )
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

    def _merge_phones(a: list[dict[str, str]], b: list[dict[str, str]]) -> list[dict[str, str]]:
        seen: set[str] = set()
        merged: list[dict[str, str]] = []
        for item in a + b:
            raw_v = item["value"].strip()
            if not raw_v:
                continue
            digits = _DIGITS_RE.sub("", raw_v)
            k = f"d:{digits[-10:]}" if len(digits) >= 7 else f"r:{raw_v.lower()}"
            if k not in seen:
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
        "phones": _merge_phones(p["phones"], s["phones"]),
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
    return parse_contact_card(
        {"name": p_name, "etag": saved.etag, "text": vcf_text}, book, favorite=ct.is_favorite(who, book, p_name)
    )


def _split_vcards(raw_text: str) -> tuple[list[str], bool, int]:
    """Splits a multi-vCard .vcf document into BEGIN:VCARD ... END:VCARD blocks, returning (blocks, truncated, total_found)."""
    blocks: list[str] = []
    cur: list[str] = []
    inside = False
    total_found = 0
    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        up = line.strip().upper()
        if up == "BEGIN:VCARD":
            total_found += 1
            if len(blocks) < MAX_IMPORT_CARDS:
                cur = ["BEGIN:VCARD"]
                inside = True
            else:
                inside = False
        elif up == "END:VCARD" and inside:
            cur.append("END:VCARD")
            blocks.append("\r\n".join(cur) + "\r\n")
            cur = []
            inside = False
        elif inside:
            cur.append(line)
    truncated = total_found > len(blocks)
    return blocks, truncated, total_found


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


def import_vcf(who: Who, book: str, raw_text: str) -> dict[str, Any]:
    """Imports one or more vCards from `.vcf` text into `book`."""
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    if not ct.can_change(who, book):
        raise ct.Refused(403, "need-privileges")
    raw_bytes = (raw_text or "").encode("utf-8")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ct.Refused(413, "import-too-large")

    blocks, truncated, total_found = _split_vcards(raw_text or "")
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
    return {
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
        "truncated": truncated,
        "total_found": total_found,
    }


def export_vcf(who: Who, book: str) -> str:
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    rows = ct.cards(key)
    chunks = [str(r["text"]).rstrip("\r\n") + "\r\n" for r in rows if r.get("text")]
    return "".join(chunks)


# --- Lossless vCard rewriters (groups, UID) -------------------------------------------------------


def _rewrite_vcard_uid(raw_text: str, new_uid: str) -> str:
    """Replaces only UID in a vCard, preserving VERSION, PHOTO, and unknown properties losslessly."""
    card = vcard.parse(raw_text)
    unfolded = ical.unfold(card.text)
    out = [unfolded[0]]
    replaced = False
    for line in unfolded[1:-1]:
        try:
            prop = vcard.parse_line(line)
        except vcard.VCardError:
            out.append(line)
            continue
        if prop.name == "UID":
            if not replaced:
                out.append(f"UID:{new_uid}")
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append(f"UID:{new_uid}")
    out.append(unfolded[-1])
    rebuilt = "\r\n".join(ical.fold(ln) for ln in out) + "\r\n"
    vcard.parse(rebuilt)
    return rebuilt


def _rewrite_vcard_categories(raw_text: str, transform: Callable[[list[str]], list[str]]) -> tuple[str, bool]:
    """Losslessly updates CATEGORIES on a raw vCard; returns `(new_text, changed)`."""
    card = vcard.parse(raw_text)
    unfolded = ical.unfold(card.text)
    existing: list[str] = []
    seen_e: set[str] = set()
    kept_inner: list[str] = []
    for line in unfolded[1:-1]:
        try:
            prop = vcard.parse_line(line)
        except vcard.VCardError:
            kept_inner.append(line)
            continue
        if prop.name == "CATEGORIES":
            for g in _split_comma_list(prop.value):
                gl = g.lower()
                if gl not in seen_e:
                    seen_e.add(gl)
                    existing.append(g)
            continue
        kept_inner.append(line)

    updated_raw = transform(list(existing))
    updated: list[str] = []
    seen_u: set[str] = set()
    for g in updated_raw[:30]:
        gs = _single_line(g, 64)
        if gs and gs.lower() not in seen_u:
            seen_u.add(gs.lower())
            updated.append(gs)

    if updated == existing:
        return raw_text, False

    out = [unfolded[0], *kept_inner]
    if updated:
        out.append(_prop_line("CATEGORIES", ",".join(ical.escape(g) for g in updated)))
    out.append(unfolded[-1])
    rebuilt = "\r\n".join(ical.fold(ln) for ln in out) + "\r\n"
    vcard.parse(rebuilt)
    return rebuilt, True


# --- Bulk actions & export selected ---------------------------------------------------------------


def bulk_action(
    who: Who,
    action: str,
    items: list[dict[str, str]],
    *,
    group: str = "",
    target_book: str | None = None,
) -> dict[str, Any]:
    """Executes a bulk action (delete, add_group, remove_group, copy_to_book, move_to_book) with strict upfront RBAC."""
    if not items or len(items) > 200:
        raise ct.Refused(400, "invalid-bulk-size")

    deduped: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for it in items:
        bk = str(it.get("book") or "")
        nm = safe_card_name(str(it.get("name") or ""))
        if ct.key_of(who, bk) is None:
            raise ct.Refused(404)
        pair = (bk, nm)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            deduped.append(pair)

    grp = _single_line(group, 64)
    if action in ("add_group", "remove_group"):
        if not grp:
            raise ct.Refused(400, "invalid-group")
        for bk, _nm in deduped:
            if not ct.can_change(who, bk):
                raise ct.Refused(403, "need-privileges")
    elif action == "delete":
        for bk, _nm in deduped:
            if not ct.can_change(who, bk):
                raise ct.Refused(403, "need-privileges")
    elif action == "copy_to_book":
        if target_book not in ct.BOOKS:
            raise ct.Refused(400, "invalid-target-book")
        if not ct.can_change(who, target_book):
            raise ct.Refused(403, "need-privileges")
    elif action == "move_to_book":
        if target_book not in ct.BOOKS:
            raise ct.Refused(400, "invalid-target-book")
        if not ct.can_change(who, target_book):
            raise ct.Refused(403, "need-privileges")
        for bk, _nm in deduped:
            if not ct.can_change(who, bk):
                raise ct.Refused(403, "need-privileges")
    else:
        raise ct.Refused(400, "invalid-action")

    succeeded = 0
    skipped = 0
    errors = 0
    created: list[dict[str, str]] = []

    for bk, nm in deduped:
        key = ct.key_of(who, bk)
        if key is None:
            errors += 1
            continue
        if action == "delete":
            try:
                ct.delete(who, bk, nm)
                succeeded += 1
            except ct.Refused as exc:
                if exc.status == 404:
                    skipped += 1
                else:
                    raise
        elif action in ("add_group", "remove_group"):
            row = ct.card(key, nm)
            if not row:
                skipped += 1
                continue
            try:
                if action == "add_group":
                    new_text, changed = _rewrite_vcard_categories(str(row["text"]), lambda gs: [*gs, grp])
                else:
                    gl = grp.lower()
                    new_text, changed = _rewrite_vcard_categories(
                        str(row["text"]), lambda gs, target=gl: [g for g in gs if g.lower() != target]
                    )
                if not changed:
                    skipped += 1
                    continue
                ct.put(who, bk, nm, new_text.encode("utf-8"), if_match=str(row["etag"]))
                succeeded += 1
            except (vcard.VCardError, ct.Refused) as exc:
                if isinstance(exc, ct.Refused) and exc.status == 507:
                    raise
                errors += 1
        elif action in ("copy_to_book", "move_to_book"):
            if target_book is None:
                raise ct.Refused(400, "invalid-target-book")
            if action == "move_to_book" and bk == target_book:
                skipped += 1
                continue
            row = ct.card(key, nm)
            if not row:
                skipped += 1
                continue
            try:
                was_fav = action == "move_to_book" and ct.is_favorite(who, bk, nm)
                new_uid = uuid.uuid4().hex
                new_name = f"{new_uid}.vcf"
                new_text = _rewrite_vcard_uid(str(row["text"]), new_uid)
                ct.put(who, target_book, new_name, new_text.encode("utf-8"), if_none_match="*")
                if was_fav:
                    ct.set_favorite(who, target_book, new_name, True)
                if action == "move_to_book":
                    ct.delete(who, bk, nm, if_match=str(row["etag"]))
                created.append({"book": target_book, "name": new_name})
                succeeded += 1
            except (vcard.VCardError, ct.Refused) as exc:
                if isinstance(exc, ct.Refused) and exc.status == 507:
                    raise
                errors += 1

    return {
        "status": "ok",
        "action": action,
        "succeeded": succeeded,
        "skipped": skipped,
        "errors": errors,
        "created": created,
    }


def export_selected_vcf(who: Who, items: list[dict[str, str]]) -> dict[str, Any]:
    """Exports selected contacts as raw vCards, strictly scoped to caller-authorized books."""
    if not items or len(items) > 200:
        raise ct.Refused(400, "invalid-bulk-size")
    chunks: list[str] = []
    seen: set[tuple[str, str]] = set()
    for it in items:
        bk = str(it.get("book") or "")
        nm = safe_card_name(str(it.get("name") or ""))
        key = ct.key_of(who, bk)
        if key is None:
            raise ct.Refused(404)
        pair = (bk, nm)
        if pair in seen:
            continue
        seen.add(pair)
        row = ct.card(key, nm)
        if row and row.get("text"):
            chunks.append(str(row["text"]).rstrip("\r\n") + "\r\n")
    return {"vcf": "".join(chunks), "filename": "selected-contacts.vcf", "count": len(chunks)}


# --- First-class group management -----------------------------------------------------------------


def _editable_books(who: Who, book: str | None) -> list[str]:
    if book is not None:
        if ct.key_of(who, book) is None:
            raise ct.Refused(404)
        if not ct.can_change(who, book):
            raise ct.Refused(403, "need-privileges")
        return [book]
    return [b for b in ct.BOOKS if ct.can_change(who, b)]


def rename_group(who: Who, old_name: str, new_name: str, book: str | None = None) -> dict[str, Any]:
    """Renames a group across editable books, losslessly updating CATEGORIES & bumping CardDAV journal."""
    old_clean = _single_line(old_name, 64)
    new_clean = _single_line(new_name, 64)
    if not old_clean or not new_clean:
        raise ct.Refused(400, "invalid-group")
    old_low = old_clean.lower()
    books = _editable_books(who, book)
    updated = 0
    for b in books:
        key = ct.key_of(who, b)
        if key is None:
            continue
        for row in ct.cards(key):
            try:
                new_text, changed = _rewrite_vcard_categories(
                    str(row["text"]),
                    lambda gs: [new_clean if g.lower() == old_low else g for g in gs],
                )
            except vcard.VCardError:
                continue
            if changed:
                ct.put(who, b, str(row["name"]), new_text.encode("utf-8"), if_match=str(row["etag"]))
                updated += 1
    return {"status": "ok", "old_name": old_clean, "new_name": new_clean, "updated": updated}


def delete_group(who: Who, group_name: str, book: str | None = None) -> dict[str, Any]:
    """Removes a group from CATEGORIES on all contacts in editable books & bumps CardDAV journal."""
    clean = _single_line(group_name, 64)
    if not clean:
        raise ct.Refused(400, "invalid-group")
    low = clean.lower()
    books = _editable_books(who, book)
    updated = 0
    for b in books:
        key = ct.key_of(who, b)
        if key is None:
            continue
        for row in ct.cards(key):
            try:
                new_text, changed = _rewrite_vcard_categories(
                    str(row["text"]),
                    lambda gs: [g for g in gs if g.lower() != low],
                )
            except vcard.VCardError:
                continue
            if changed:
                ct.put(who, b, str(row["name"]), new_text.encode("utf-8"), if_match=str(row["etag"]))
                updated += 1
    return {"status": "ok", "name": clean, "updated": updated}


# --- CSV export & import (Google Contacts, Outlook, Generic) --------------------------------------


def _safe_csv_cell(value: Any, *, is_phone: bool = False) -> str:
    """Defends exported CSV cells against spreadsheet formula injection."""
    s = str(value or "").replace("\x00", "")
    if not s:
        return ""
    first = s[0]
    stripped = s.lstrip(" \t\r\n")
    lead = stripped[0] if stripped else ""
    if first in ("=", "@", "\t", "\r", "\n") or lead in ("=", "@"):
        return "'" + s
    if first in ("+", "-") or lead in ("+", "-"):
        if is_phone and first == "+" and _SAFE_PHONE_START_RE.match(s.strip(" ")):
            return s
        return "'" + s
    return s


def export_csv(who: Who, book: str) -> str:
    """Exports all contacts in `book` as UTF-8 CSV with spreadsheet formula-injection defense."""
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    contacts = list_contacts(who, book=book)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(
        [
            "Name",
            "First Name",
            "Last Name",
            "Nickname",
            "Organization",
            "Title",
            "E-mail 1 - Type",
            "E-mail 1 - Value",
            "E-mail 2 - Type",
            "E-mail 2 - Value",
            "Phone 1 - Type",
            "Phone 1 - Value",
            "Phone 2 - Type",
            "Phone 2 - Value",
            "Address 1 - Type",
            "Address 1 - Street",
            "Address 1 - City",
            "Address 1 - Region",
            "Address 1 - Postal Code",
            "Address 1 - Country",
            "Website",
            "Birthday",
            "Labels",
            "Notes",
        ]
    )
    for c in contacts:
        em1 = c["emails"][0] if len(c["emails"]) > 0 else {"type": "", "value": ""}
        em2 = c["emails"][1] if len(c["emails"]) > 1 else {"type": "", "value": ""}
        ph1 = c["phones"][0] if len(c["phones"]) > 0 else {"type": "", "value": ""}
        ph2 = c["phones"][1] if len(c["phones"]) > 1 else {"type": "", "value": ""}
        ad1 = (
            c["addresses"][0]
            if len(c["addresses"]) > 0
            else {"type": "", "street": "", "city": "", "region": "", "postal": "", "country": ""}
        )
        web = c["urls"][0]["value"] if c["urls"] else ""
        labels = " ::: ".join(c["groups"])
        writer.writerow(
            [
                _safe_csv_cell(c["fn"]),
                _safe_csv_cell(c["first_name"]),
                _safe_csv_cell(c["last_name"]),
                _safe_csv_cell(c["nickname"]),
                _safe_csv_cell(c["org"]),
                _safe_csv_cell(c["title"]),
                _safe_csv_cell(em1["type"]),
                _safe_csv_cell(em1["value"]),
                _safe_csv_cell(em2["type"]),
                _safe_csv_cell(em2["value"]),
                _safe_csv_cell(ph1["type"]),
                _safe_csv_cell(ph1["value"], is_phone=True),
                _safe_csv_cell(ph2["type"]),
                _safe_csv_cell(ph2["value"], is_phone=True),
                _safe_csv_cell(ad1["type"]),
                _safe_csv_cell(ad1["street"]),
                _safe_csv_cell(ad1["city"]),
                _safe_csv_cell(ad1["region"]),
                _safe_csv_cell(ad1["postal"]),
                _safe_csv_cell(ad1["country"]),
                _safe_csv_cell(web),
                _safe_csv_cell(c["birthday"]),
                _safe_csv_cell(labels),
                _safe_csv_cell(c["notes"]),
            ]
        )
    return buf.getvalue()


def _detect_csv_format(headers: set[str]) -> str:
    if any(
        h in headers
        for h in (
            "given name",
            "family name",
            "e-mail 1 - value",
            "phone 1 - value",
            "group membership",
            "organization 1 - name",
            "organization name",
        )
    ):
        return "google"
    if any(
        h in headers for h in ("e-mail address", "mobile phone", "business phone", "home street", "business street")
    ):
        return "outlook"
    return "generic"


def _csv_type(raw: str, allowed: tuple[str, ...], default: str) -> str:
    s = (raw or "").strip().lower().lstrip("* ")
    if "work" in s or "business" in s:
        return "work" if "work" in allowed else default
    if "mobile" in s or "cell" in s or "iphone" in s:
        return "cell" if "cell" in allowed else default
    if "home" in s:
        return "home" if "home" in allowed else default
    if "other" in s:
        return "other" if "other" in allowed else default
    return default


def _parse_csv_labels(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"\s*:::\s*|;|,", raw) if ":::" in raw else re.split(r"[;,]", raw)
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = part.strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low.startswith("*") or low in ("mycontacts", "my contacts", "starred", "othercontacts"):
            continue
        if low not in seen:
            seen.add(low)
            out.append(cleaned[:64])
    return out


def _collect_generic_csv_details(
    get,
    emails: list[dict[str, str]],
    phones: list[dict[str, str]],
    addresses: list[dict[str, str]],
    urls: list[dict[str, str]],
) -> None:
    for key, tp in (("email", "home"), ("e-mail", "home"), ("email 1", "home"), ("email 2", "work"), ("mail", "home")):
        ev = get(key)
        if ev and not any(e["value"].lower() == ev.lower() for e in emails):
            emails.append({"type": tp, "value": ev})
    for key, tp in (
        ("phone", "cell"),
        ("mobile", "cell"),
        ("cell", "cell"),
        ("tel", "cell"),
        ("phone 1", "cell"),
        ("phone 2", "home"),
        ("work phone", "work"),
    ):
        pv = get(key)
        if pv and not any(p["value"] == pv for p in phones):
            phones.append({"type": tp, "value": pv})
    st, ci, rg, pc, co = (
        get("street", "address", "street address"),
        get("city"),
        get("state", "region", "province"),
        get("postal", "postal code", "zip", "zip code"),
        get("country"),
    )
    if any((st, ci, rg, pc, co)):
        addresses.append({"type": "home", "street": st, "city": ci, "region": rg, "postal": pc, "country": co})
    web = get("website", "url", "web")
    if web:
        urls.append({"type": "other", "value": web})


def _csv_row_to_payload(row: dict[str, str], fmt: str, *, day_first: bool = False) -> dict[str, Any] | None:
    norm = {str(k).strip().lower(): str(v or "").strip() for k, v in row.items() if k is not None}

    def get(*keys: str) -> str:
        for k in keys:
            val = norm.get(k, "")
            if val:
                return val
        return ""

    emails: list[dict[str, str]] = []
    phones: list[dict[str, str]] = []
    addresses: list[dict[str, str]] = []
    urls: list[dict[str, str]] = []

    if fmt == "google":
        first = get("first name", "given name")
        last = get("last name", "family name")
        fn = get("name") or f"{first} {last}".strip()
        nickname = get("nickname")
        org = get("organization name", "organization 1 - name", "organization", "company")
        title = get("organization title", "organization 1 - title", "title", "job title")
        bday = _normalize_bday(get("birthday"), day_first=day_first)
        notes = get("notes", "note")
        groups = _parse_csv_labels(get("labels", "group membership"))
        for idx in range(1, 10):
            ev = get(f"e-mail {idx} - value")
            if ev:
                et = _csv_type(get(f"e-mail {idx} - type"), ("home", "work", "other"), "home")
                emails.append({"type": et, "value": ev})
            pv = get(f"phone {idx} - value")
            if pv:
                pt = _csv_type(get(f"phone {idx} - type"), ("cell", "home", "work", "other"), "cell")
                phones.append({"type": pt, "value": pv})
            uv = get(f"website {idx} - value")
            if uv:
                ut = _csv_type(get(f"website {idx} - type"), ("home", "work", "other"), "other")
                urls.append({"type": ut, "value": uv})
        if not urls and get("website"):
            urls.append({"type": "other", "value": get("website")})
        for idx in range(1, 5):
            st = get(f"address {idx} - street")
            ci = get(f"address {idx} - city")
            rg = get(f"address {idx} - region")
            pc = get(f"address {idx} - postal code")
            co = get(f"address {idx} - country")
            if any((st, ci, rg, pc, co)):
                at = _csv_type(get(f"address {idx} - type"), ("home", "work", "other"), "home")
                addresses.append({"type": at, "street": st, "city": ci, "region": rg, "postal": pc, "country": co})
    elif fmt == "outlook":
        first = get("first name")
        last = get("last name")
        fn = get("display name", "name") or f"{first} {last}".strip()
        nickname = get("nickname")
        org = get("company", "organization")
        title = get("job title", "title")
        bday = _normalize_bday(get("birthday"), day_first=day_first)
        notes = get("notes", "note")
        groups = _parse_csv_labels(get("categories", "labels", "groups"))
        for key, tp in (
            ("e-mail address", "home"),
            ("e-mail 2 address", "work"),
            ("e-mail 3 address", "other"),
        ):
            ev = get(key)
            if ev:
                emails.append({"type": tp, "value": ev})
        for key, tp in (
            ("mobile phone", "cell"),
            ("home phone", "home"),
            ("home phone 2", "home"),
            ("business phone", "work"),
            ("business phone 2", "work"),
            ("primary phone", "cell"),
            ("other phone", "other"),
        ):
            pv = get(key)
            if pv:
                phones.append({"type": tp, "value": pv})
        for prefix, tp in (("home", "home"), ("business", "work"), ("other", "other")):
            st = get(f"{prefix} street")
            ci = get(f"{prefix} city")
            rg = get(f"{prefix} state", f"{prefix} region")
            pc = get(f"{prefix} postal code")
            co = get(f"{prefix} country", f"{prefix} country/region")
            if any((st, ci, rg, pc, co)):
                addresses.append({"type": tp, "street": st, "city": ci, "region": rg, "postal": pc, "country": co})
        web = get("web page", "website", "url")
        if web:
            urls.append({"type": "other", "value": web})
    else:
        first = get("first name", "first", "given name")
        last = get("last name", "last", "surname", "family name")
        fn = get("name", "full name", "display name", "fn") or f"{first} {last}".strip()
        nickname = get("nickname")
        org = get("organization", "company", "org")
        title = get("title", "job title", "role")
        bday = _normalize_bday(get("birthday", "bday", "birth date"), day_first=day_first)
        notes = get("notes", "note")
        groups = _parse_csv_labels(get("groups", "labels", "tags", "categories"))
        _collect_generic_csv_details(get, emails, phones, addresses, urls)

    if not any((fn, first, last, org, emails, phones)):
        return None
    if not fn:
        fn = org or (emails[0]["value"] if emails else phones[0]["value"])
    return {
        "fn": fn,
        "first_name": first,
        "last_name": last,
        "nickname": nickname,
        "org": org,
        "title": title,
        "emails": emails,
        "phones": phones,
        "addresses": addresses,
        "urls": urls,
        "birthday": bday,
        "groups": groups,
        "notes": notes,
    }


def _dedup_sigs(contact: dict[str, Any]) -> set[str]:
    sigs: set[str] = set()
    fn = " ".join(str(contact.get("fn") or "").lower().split())
    emails = [str(e.get("value") or "").strip().lower() for e in (contact.get("emails") or []) if e.get("value")]
    phones = [_DIGITS_RE.sub("", str(p.get("value") or "")) for p in (contact.get("phones") or [])]
    phones = [d[-10:] for d in phones if len(d) >= 7]
    for em in emails:
        sigs.add(f"em:{fn}|{em}")
    for ph in phones:
        sigs.add(f"ph:{fn}|{ph}")
    if fn and not emails and not phones:
        sigs.add(f"fn:{fn}")
    return sigs


def import_csv(who: Who, book: str, raw_text: str, *, day_first: bool = False) -> dict[str, Any]:
    """Imports contacts from Google Contacts, Outlook, or Generic CSV into `book` with deduplication."""
    key = ct.key_of(who, book)
    if key is None:
        raise ct.Refused(404)
    if not ct.can_change(who, book):
        raise ct.Refused(403, "need-privileges")
    raw_bytes = (raw_text or "").encode("utf-8")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ct.Refused(413, "import-too-large")

    clean_text = (raw_text or "").lstrip("\ufeff")
    try:
        reader = csv.DictReader(io.StringIO(clean_text, newline=""))
        fieldnames = reader.fieldnames
        if not fieldnames:
            return {
                "imported": 0,
                "skipped": 0,
                "errors": 0,
                "format": "generic",
                "truncated": False,
                "total_found": 0,
            }
        rows = []
        total_found = 0
        for row in reader:
            if not any(str(v or "").strip() for k, v in row.items() if k is not None):
                continue
            total_found += 1
            if len(rows) < MAX_IMPORT_CARDS:
                rows.append(row)
        truncated = total_found > len(rows)
    except csv.Error as exc:
        raise ct.Refused(400, "invalid-csv", ("", "Could not parse CSV file.")) from exc

    headers = {str(h).strip().lower() for h in fieldnames if h}
    fmt = _detect_csv_format(headers)

    existing_sigs: set[str] = set()
    for c in list_contacts(who, book=book):
        existing_sigs.update(_dedup_sigs(c))

    imported = 0
    skipped = 0
    errors = 0
    for row in rows:
        payload = _csv_row_to_payload(row, fmt, day_first=day_first)
        if payload is None:
            errors += 1
            continue
        sigs = _dedup_sigs(payload)
        if sigs and (sigs & existing_sigs):
            skipped += 1
            continue
        try:
            uid, vcf_text = build_vcard_text(payload)
            ct.put(who, book, f"{uid}.vcf", vcf_text.encode("utf-8"), if_none_match="*")
            existing_sigs.update(sigs)
            imported += 1
        except ct.Refused as exc:
            if exc.status == 507:
                raise
            if exc.status in (403, 412) and exc.name in ("", "no-uid-conflict"):
                skipped += 1
            else:
                errors += 1
        except vcard.VCardError:
            errors += 1

    return {
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
        "format": fmt,
        "truncated": truncated,
        "total_found": total_found,
    }
