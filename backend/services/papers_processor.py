"""Document validation, text/OCR extraction, heuristic metadata filing, and PDF tools for Papers.

Runs purely locally without external network calls or waking sleeping HDDs.
PDF operations use pypdfium2 serialized by `rag_documents.PDFIUM_LOCK` (PDFium is not thread-safe)
with graceful degradation when PDFium is unavailable.
"""

from __future__ import annotations

import datetime
import io
import os
import re
import tempfile
import time
from typing import Any

from backend import owned
from backend.config import logger
from backend.ignored_errors import ignored

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_TXT_EXTRACT_BYTES = 2 * 1024 * 1024
MAX_OCR_STORE_CHARS = 120_000
MAX_PDF_EXTRACT_PAGES = 100
DEFAULT_OCR_PAGES = 12
MAX_OCR_PAGES = 24
OCR_SPARSE_CHARS = 25
OCR_IMAGE_LONG_SIDE = 1600
PREVIEW_WIDTH_THUMB = 400
PREVIEW_WIDTH_FULL = 1200

ALLOWED_MIME_BY_EXT: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
}

CATEGORIES: tuple[str, ...] = (
    "Tax",
    "Utilities",
    "Insurance",
    "Medical",
    "Banking",
    "Housing",
    "Receipts",
    "Legal",
    "Warranty",
    "Education",
    "Travel",
    "Identity",
    "General",
)

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Tax": (
        "tax",
        "irs",
        "w-2",
        "1099",
        "1040",
        "steuer",
        "finanzamt",
        "impot",
        "impuesto",
        "fiscal",
        "vat",
        "withholding",
        "tax return",
    ),
    "Utilities": (
        "electric",
        "electricity",
        "water",
        "gas bill",
        "utility",
        "utilities",
        "internet",
        "broadband",
        "fiber",
        "mobile bill",
        "telecom",
        "power company",
        "kwh",
        "strom",
        "agua",
        "luz",
    ),
    "Insurance": (
        "insurance",
        "policy",
        "policy number",
        "premium",
        "deductible",
        "coverage",
        "claim",
        "versicherung",
        "assurance",
        "seguro",
        "poliza",
    ),
    "Medical": (
        "medical",
        "clinic",
        "hospital",
        "doctor",
        "pharmacy",
        "prescription",
        "dental",
        "health",
        "patient",
        "diagnosis",
        "lab result",
        "arzt",
        "medico",
        "salud",
    ),
    "Banking": (
        "bank",
        "statement",
        "account number",
        "iban",
        "routing",
        "credit card",
        "wire transfer",
        "loan",
        "interest rate",
        "kontoauszug",
        "banco",
    ),
    "Housing": (
        "lease",
        "rent",
        "mortgage",
        "landlord",
        "tenant",
        "hoa",
        "property",
        "deed",
        "apartment",
        "miete",
        "alquiler",
        "hipoteca",
    ),
    "Receipts": (
        "receipt",
        "invoice",
        "subtotal",
        "order #",
        "order number",
        "payment received",
        "paid",
        "purchase",
        "rechnung",
        "quittung",
        "factura",
        "recibo",
    ),
    "Legal": (
        "contract",
        "agreement",
        "notary",
        "attorney",
        "court",
        "certificate",
        "power of attorney",
        "vertrag",
        "contrato",
    ),
    "Warranty": (
        "warranty",
        "guarantee",
        "serial number",
        "model number",
        "extended care",
        "garantie",
        "garantia",
    ),
    "Education": (
        "school",
        "university",
        "tuition",
        "diploma",
        "transcript",
        "enrollment",
        "scholarship",
        "colegio",
        "universidad",
    ),
    "Travel": (
        "boarding pass",
        "itinerary",
        "flight",
        "hotel",
        "reservation",
        "airline",
        "booking",
        "vuelo",
        "reserva",
    ),
    "Identity": (
        "passport",
        "driver license",
        "driver's license",
        "birth certificate",
        "national id",
        "social security",
        "visa",
        "reisepass",
        "pasaporte",
    ),
}

_TAG_CUES: tuple[tuple[str, str], ...] = (
    ("invoice", "invoice"),
    ("rechnung", "invoice"),
    ("factura", "invoice"),
    ("receipt", "receipt"),
    ("recibo", "receipt"),
    ("statement", "statement"),
    ("policy", "policy"),
    ("warranty", "warranty"),
    ("contract", "contract"),
    ("lease", "lease"),
    ("passport", "passport"),
    ("tax", "tax"),
    ("medical", "medical"),
    ("utility", "utility"),
    ("insurance", "insurance"),
)

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_SYMBOL_TO_CURRENCY: dict[str, str] = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}

_SENDER_LABEL_RE = re.compile(
    r"(?im)^(?:from|issued\s+by|billed\s+by|bill\s+from|vendor|merchant|company|provider|insurer|sender|remit\s+to)\s*[:\-]\s*([^\n\r]{2,90})$"
)
_ORG_HINT_RE = re.compile(
    r"\b(?:inc\.?|llc|ltd\.?|corp\.?|co\.?|gmbh|ag|s\.a\.|bank|utility|utilities|electric|water|power|energy|insurance|clinic|hospital|medical|telecom|services|authority|department|agency)\b",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2}|19\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])(?!\d)")
_EU_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])\.(20\d{2}|19\d{2})\b")
_US_DATE_RE = re.compile(r"\b(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])/(20\d{2}|19\d{2})\b")
_NAMED_MDY_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2}),?\s+(20\d{2}|19\d{2})\b",
    re.IGNORECASE,
)
_NAMED_DMY_RE = re.compile(
    r"\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(20\d{2}|19\d{2})\b",
    re.IGNORECASE,
)

_EXPIRY_LINE_RE = re.compile(
    r"(?i)(?:expir(?:es|y|ation)|valid\s+(?:until|thru|through)|renew(?:al)?\s*(?:date|by)?|ends?\s+on|ablaufdatum|gültig\s+bis|vence|vencimiento|expire\s+le)[^\n\r]{0,50}"
)

_AMOUNT_LABELED_RE = re.compile(
    r"(?i)(?:total\s+due|amount\s+due|grand\s+total|balance\s+due|total\s+amount|total|amount|summe|betrag|importe)\s*[:\-]?\s*"
    r"(?:(USD|EUR|GBP|CHF|CAD|AUD|JPY|CNY)\s*)?"
    r"([$€£¥])?\s*(\d{1,3}(?:\.\d{3})+,\d{2}|\d{1,3}(?:[,\s]\d{3})+(?:\.\d{2})?|\d+[.,]\d{2}|\d+)(?!\d)"
    r"(?:\s*(USD|EUR|GBP|CHF|CAD|AUD|JPY|CNY))?"
)
_AMOUNT_PLAIN_RE = re.compile(
    r"(?:(USD|EUR|GBP|CHF|CAD|AUD|JPY|CNY)\s*([$€£¥])?|([$€£¥]))\s*(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})"
)


class PdfToolsUnavailable(RuntimeError):
    """Raised when PDF manipulation is requested without a working PDF backend."""


class OcrUnavailable(RuntimeError):
    """Raised when local OCR is requested without a configured local vision model."""


class PageOutOfRange(LookupError):
    """Raised when a requested preview page does not exist in the document."""


def sanitize_segment(name: str, fallback: str = "General") -> str:
    """Returns a single filesystem-safe folder segment with no slashes or dot-traversals."""
    cleaned = re.sub(r"[^A-Za-z0-9 _\-]+", "", str(name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned[:48]


def sanitize_filename(filename: str, ext: str = "") -> str:
    """Returns a safe single filename preserving an allowed extension."""
    base = os.path.basename(str(filename or "").replace("\\", "/").strip())
    stem, orig_ext = os.path.splitext(base)
    use_ext = (ext or orig_ext or ".pdf").lower()
    if use_ext not in ALLOWED_MIME_BY_EXT:
        use_ext = ".pdf"
    safe_stem = re.sub(r"[^A-Za-z0-9._\- ]+", "_", stem).strip(" ._")
    safe_stem = re.sub(r"[_\s]+", "-", safe_stem)
    if not safe_stem or safe_stem in (".", ".."):
        safe_stem = "document"
    return f"{safe_stem[:80]}{use_ext}"


def validate_upload(filename: str, content: bytes, _content_type: str = "") -> tuple[str, str]:
    """Validates filename extension, byte size, and magic bytes. Returns (ext, mime_type)."""
    if not filename or not str(filename).strip():
        raise ValueError("Missing file name.")
    if not content:
        raise ValueError("Uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds the 25 MB upload limit.")
    ext = os.path.splitext(os.path.basename(filename.replace("\\", "/")))[1].lower()
    if ext not in ALLOWED_MIME_BY_EXT:
        raise ValueError("Unsupported file type. Upload PDF, PNG, JPG, WebP, or TXT files.")
    head = content[:32]
    if ext == ".pdf":
        if b"%PDF-" not in content[:1024]:
            raise ValueError("File does not appear to be a valid PDF document.")
    elif ext == ".png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("File does not appear to be a valid PNG image.")
    elif ext in (".jpg", ".jpeg"):
        if not head.startswith(b"\xff\xd8\xff"):
            raise ValueError("File does not appear to be a valid JPEG image.")
    elif ext == ".webp":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            raise ValueError("File does not appear to be a valid WebP image.")
    elif ext == ".txt" and b"\x00" in content[:4096]:
        raise ValueError("Text file contains binary data.")
    return ext, ALLOWED_MIME_BY_EXT[ext]


def _normalize_date(year: int, month: int, day: int) -> str | None:
    try:
        d = datetime.date(year, month, day)
    except ValueError:
        return None
    if not (1950 <= d.year <= 2100):
        return None
    return d.isoformat()


def _find_dates_in(snippet: str) -> list[str]:
    found: list[str] = []
    for m in _ISO_DATE_RE.finditer(snippet):
        iso = _normalize_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso and iso not in found:
            found.append(iso)
    for m in _NAMED_MDY_RE.finditer(snippet):
        mon = _MONTHS.get(m.group(1).lower().rstrip("."))
        if mon:
            iso = _normalize_date(int(m.group(3)), mon, int(m.group(2)))
            if iso and iso not in found:
                found.append(iso)
    for m in _NAMED_DMY_RE.finditer(snippet):
        mon = _MONTHS.get(m.group(2).lower().rstrip("."))
        if mon:
            iso = _normalize_date(int(m.group(3)), mon, int(m.group(1)))
            if iso and iso not in found:
                found.append(iso)
    for m in _EU_DATE_RE.finditer(snippet):
        iso = _normalize_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if iso and iso not in found:
            found.append(iso)
    for m in _US_DATE_RE.finditer(snippet):
        iso = _normalize_date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if iso and iso not in found:
            found.append(iso)
    return found


def _parse_money_str(raw_num: str) -> float | None:
    s = raw_num.replace(" ", "").strip()
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s and len(s.split(",")[-1]) == 2:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        val = float(s)
    except ValueError:
        return None
    if val < 0 or val > 100_000_000:
        return None
    return round(val, 2)


def parse_money(raw_num: str) -> float | None:
    """An amount as written ("1,350.55", "1.350,55", "84,20") as a number; None when it is none."""
    return _parse_money_str(raw_num)


def sender_of(text: str) -> str:
    """Who a document is from, as extract_metadata finds it."""
    return _extract_sender(text)


def _extract_amount_currency(text: str) -> tuple[float | None, str]:
    m = _AMOUNT_LABELED_RE.search(text)
    if m:
        code = (m.group(1) or m.group(4) or "").upper()
        sym = m.group(2) or ""
        val = _parse_money_str(m.group(3))
        if val is not None:
            curr = code or _SYMBOL_TO_CURRENCY.get(sym, "USD")
            return val, curr
    m2 = _AMOUNT_PLAIN_RE.search(text)
    if m2:
        code = (m2.group(1) or "").upper()
        sym = m2.group(2) or m2.group(3) or ""
        val = _parse_money_str(m2.group(4))
        if val is not None:
            curr = code or _SYMBOL_TO_CURRENCY.get(sym, "USD")
            return val, curr
    return None, ""


def _extract_sender(text: str) -> str:
    m = _SENDER_LABEL_RE.search(text)
    if m:
        val = re.sub(r"\s+", " ", m.group(1)).strip(" -:,.")
        if 2 <= len(val) <= 90:
            return val
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:8]
    for ln in lines:
        if 3 <= len(ln) <= 80 and _ORG_HINT_RE.search(ln) and not ln.lower().startswith(("date", "total", "amount")):
            return re.sub(r"\s+", " ", ln).strip(" -:,.")
    return ""


def _classify_category(text: str, filename: str) -> str:
    hay = f"{filename}\n{text}".lower()
    best_cat = "General"
    best_score = 0
    for cat, words in _CATEGORY_KEYWORDS.items():
        score = sum(1 for w in words if w in hay)
        if score > best_score:
            best_score = score
            best_cat = cat
    return best_cat


def _extract_title(text: str, filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename.replace("\\", "/")))[0]
    fallback = re.sub(r"[_\-]+", " ", stem).strip() or "Document"
    for ln in text.splitlines()[:6]:
        clean = re.sub(r"\s+", " ", ln).strip()
        if 4 <= len(clean) <= 100 and not re.match(r"^(?:page\s+\d+|date\s*:|from\s*:|\d+[\s/\-.]\d+)", clean, re.I):
            return clean
    return fallback[:160]


def suggest_filing_path(category: str, doc_date: str, filename: str, ext: str = "") -> str:
    """Computes clean household archive path: Papers/<YYYY>/<Category>/<safe_filename>."""
    year = doc_date[:4] if len(doc_date) >= 4 and doc_date[:4].isdigit() else str(datetime.date.today().year)
    safe_cat = sanitize_segment(category, "General")
    safe_name = sanitize_filename(filename, ext)
    return f"Papers/{year}/{safe_cat}/{safe_name}"


def extract_metadata(text: str, filename: str, ext: str = "") -> dict[str, Any]:
    """Extracts structured household paperwork fields and calibrated filing confidence."""
    body = (text or "").strip()
    title = _extract_title(body, filename)
    sender = _extract_sender(body)
    category = _classify_category(body, filename)

    expiry_date = ""
    for m in _EXPIRY_LINE_RE.finditer(body):
        dates = _find_dates_in(m.group(0))
        if dates:
            expiry_date = dates[0]
            break

    all_dates = _find_dates_in(body)
    doc_date = ""
    for d in all_dates:
        if d != expiry_date:
            doc_date = d
            break
    if not doc_date and all_dates and not expiry_date:
        doc_date = all_dates[0]
    if not doc_date:
        fn_dates = _find_dates_in(filename)
        if fn_dates:
            doc_date = fn_dates[0]

    amount, currency = _extract_amount_currency(body)

    hay = f"{filename}\n{body}".lower()
    tags: list[str] = []
    if category != "General":
        tags.append(category.lower())
    for cue, tag in _TAG_CUES:
        if cue in hay and tag not in tags:
            tags.append(tag)
        if len(tags) >= 6:
            break
    if expiry_date and "expiring" not in tags:
        tags.append("expiring")

    score = 0.15
    if len(body) >= 40:
        score += 0.20
    if category != "General":
        score += 0.20
    if sender:
        score += 0.20
    if doc_date:
        score += 0.15
    if amount is not None or expiry_date:
        score += 0.10
    confidence = round(min(1.0, score), 2)

    return {
        "title": title,
        "sender": sender,
        "doc_date": doc_date,
        "amount": amount,
        "currency": currency,
        "category": category,
        "expiry_date": expiry_date,
        "tags": tags,
        "confidence": confidence,
        "suggested_path": suggest_filing_path(category, doc_date, filename, ext),
    }


def pdf_tools_available() -> bool:
    """True when pypdfium2 is importable for PDF text extraction and manipulation."""
    try:
        import pypdfium2  # noqa: F401

        return True
    except ImportError:
        return False


def pdf_page_count(file_path: str) -> int:
    """Counts pages in a PDF using pypdfium2 under PDFIUM_LOCK."""
    try:
        import pypdfium2 as pdfium

        from backend.services.rag_documents import PDFIUM_LOCK
    except ImportError:
        return 0
    pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
    with PDFIUM_LOCK:
        doc = None
        try:
            doc = pdfium.PdfDocument(file_path)
            return int(len(doc))
        except (pdf_err, OSError, RuntimeError, ValueError) as exc:
            logger.debug("[Papers] Could not count PDF pages: %s", exc)
            return 0
        finally:
            if doc is not None:
                try:
                    doc.close()
                except (pdf_err, OSError, RuntimeError):
                    ignored("papers_processor.pdf_page_count.close")


def extract_text_and_pages(file_path: str, ext: str) -> tuple[str, int]:
    """Extracts searchable text and page count from a stored document."""
    ext_l = ext.lower()
    if ext_l == ".txt":
        try:
            with open(file_path, "rb") as fh:
                raw = fh.read(MAX_TXT_EXTRACT_BYTES)
            return raw.decode("utf-8", errors="replace")[:MAX_OCR_STORE_CHARS], 1
        except OSError as exc:
            logger.debug("[Papers] Could not read text file: %s", exc)
            return "", 1
    if ext_l == ".pdf":
        pages = pdf_page_count(file_path)
        try:
            import pypdfium2 as pdfium

            pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
        except ImportError:
            pdf_err = RuntimeError
        try:
            from backend.services.rag_documents import pdf_text

            text = pdf_text(file_path, max_pages=MAX_PDF_EXTRACT_PAGES)
            return text[:MAX_OCR_STORE_CHARS], pages
        except (pdf_err, OSError, RuntimeError, ValueError, ImportError) as exc:
            logger.debug("[Papers] Could not extract PDF text: %s", exc)
            return "", pages
    try:
        from PIL import Image

        with Image.open(file_path) as img:
            img.verify()
        return "", 1
    except (OSError, ValueError, RuntimeError, ImportError):
        ignored("papers_processor.extract_text_and_pages.image")
        return "", 1


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    """Parses 1-based page ranges like '1-2', '3', or '1,3-5' into 0-based page indices."""
    if total_pages <= 0:
        raise ValueError("Source PDF has no pages.")
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("Specify pages to extract, such as '1-2' or '3'.")
    indices: list[int] = []
    seen: set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = token.split("-", 1)
            if not (pieces[0].strip().isdigit() and pieces[1].strip().isdigit()):
                raise ValueError(f"Invalid page range: {token}")
            start, end = int(pieces[0].strip()), int(pieces[1].strip())
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"Page range {start}-{end} is outside 1-{total_pages}.")
            for page_no in range(start, end + 1):
                idx = page_no - 1
                if idx not in seen:
                    seen.add(idx)
                    indices.append(idx)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid page number: {token}")
            page_no = int(token)
            if page_no < 1 or page_no > total_pages:
                raise ValueError(f"Page {page_no} is outside 1-{total_pages}.")
            idx = page_no - 1
            if idx not in seen:
                seen.add(idx)
                indices.append(idx)
    if not indices:
        raise ValueError("No valid pages specified.")
    return indices


def _atomic_write_bytes(target_path: str, data: bytes) -> None:
    parent = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".papers-", suffix=".tmp", dir=parent)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
        replaced = True
        owned.like_folder(target_path)
    finally:
        if not replaced:
            try:
                os.unlink(tmp_path)
            except OSError:
                ignored("papers_processor.atomic_write.cleanup")


def rotate_pdf(file_path: str, angle: int) -> tuple[int, int]:
    """Rotates every page of a PDF by 90, 180, or 270 degrees clockwise. Returns (pages, size_bytes)."""
    if angle not in (90, 180, 270):
        raise ValueError("Rotation angle must be 90, 180, or 270 degrees.")
    try:
        import pypdfium2 as pdfium

        from backend.services.rag_documents import PDFIUM_LOCK
    except ImportError as exc:
        raise PdfToolsUnavailable("PDF tools require pypdfium2.") from exc

    pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
    with PDFIUM_LOCK:
        doc = None
        try:
            doc = pdfium.PdfDocument(file_path)
            total = len(doc)
            if total == 0:
                raise ValueError("PDF has no pages to rotate.")
            for i in range(total):
                page = doc[i]
                try:
                    cur = int(page.get_rotation() or 0)
                    page.set_rotation((cur + angle) % 360)
                finally:
                    page.close()
            buf = io.BytesIO()
            doc.save(buf)
            out_bytes = buf.getvalue()
        except pdf_err as exc:
            raise ValueError("Invalid or corrupt PDF document.") from exc
        finally:
            if doc is not None:
                doc.close()
    _atomic_write_bytes(file_path, out_bytes)
    return total, len(out_bytes)


def merge_pdfs(src_paths: list[str], output_path: str) -> tuple[int, int]:
    """Merges two or more PDFs in order into `output_path`. Returns (pages, size_bytes)."""
    if len(src_paths) < 2:
        raise ValueError("Select at least two PDF documents to merge.")
    try:
        import pypdfium2 as pdfium

        from backend.services.rag_documents import PDFIUM_LOCK
    except ImportError as exc:
        raise PdfToolsUnavailable("PDF tools require pypdfium2.") from exc

    pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
    with PDFIUM_LOCK:
        dest = pdfium.PdfDocument.new()
        try:
            for src_path in src_paths:
                src = None
                try:
                    src = pdfium.PdfDocument(src_path)
                    count = len(src)
                    if count > 0:
                        dest.import_pages(src, pages=list(range(count)))
                finally:
                    if src is not None:
                        src.close()
            total = len(dest)
            if total == 0:
                raise ValueError("Selected PDFs contain no pages.")
            buf = io.BytesIO()
            dest.save(buf)
            out_bytes = buf.getvalue()
        except pdf_err as exc:
            raise ValueError("Invalid or corrupt PDF document.") from exc
        finally:
            dest.close()
    _atomic_write_bytes(output_path, out_bytes)
    return total, len(out_bytes)


def split_pdf(src_path: str, pages_spec: str, output_path: str) -> tuple[int, int]:
    """Extracts the 1-based `pages_spec` pages from `src_path` into `output_path`. Returns (pages, size_bytes)."""
    try:
        import pypdfium2 as pdfium

        from backend.services.rag_documents import PDFIUM_LOCK
    except ImportError as exc:
        raise PdfToolsUnavailable("PDF tools require pypdfium2.") from exc

    pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
    with PDFIUM_LOCK:
        src = None
        try:
            src = pdfium.PdfDocument(src_path)
            indices = parse_page_spec(pages_spec, len(src))
            dest = pdfium.PdfDocument.new()
            try:
                dest.import_pages(src, pages=indices)
                buf = io.BytesIO()
                dest.save(buf)
                out_bytes = buf.getvalue()
            finally:
                dest.close()
        except pdf_err as exc:
            raise ValueError("Invalid or corrupt PDF document.") from exc
        finally:
            if src is not None:
                src.close()
    _atomic_write_bytes(output_path, out_bytes)
    return len(indices), len(out_bytes)


def _is_testing_env() -> bool:
    return os.environ.get("TESTING") == "1" or os.environ.get("KIBOTO_TEST_MODE") == "1"


def _vision_config_and_host() -> tuple[dict[str, Any], str]:
    """Reads local AI vision config on the system disk without waking storage pools.
    Never performs network host discovery in TESTING mode."""
    from backend.fsutil import read_json
    from backend.services import rag_embeddings, rag_engine

    saved = read_json(rag_engine.RAG_CONFIG_PATH, {})
    cfg: dict[str, Any] = dict(saved) if isinstance(saved, dict) else {}
    ep = str(cfg.get("vision_endpoint") or "").strip().rstrip("/")
    if ep:
        return cfg, ep
    if _is_testing_env():
        env_h = str(os.environ.get("OLLAMA_HOST") or cfg.get("ollama_host") or "").strip().rstrip("/")
        if env_h and not env_h.startswith(("http://", "https://")):
            env_h = f"http://{env_h}"
        return cfg, env_h or "http://127.0.0.1:11434"
    return cfg, rag_embeddings._resolve_ollama_host()


def ocr_engine_status() -> dict[str, Any]:
    """Detects whether a local Vision OCR model is configured without waking HDDs or probing in TESTING=1."""
    from backend.services import vision_queue

    try:
        cfg, host = _vision_config_and_host()
    except (OSError, ValueError, RuntimeError, TypeError):
        ignored("papers_processor.ocr_engine_status.config")
        return {"ocr_available": False, "ocr_engine": None, "ocr_model": None}

    model: str | None = None
    picker = vision_queue.pick_model
    is_default_picker = getattr(picker, "__module__", "") == "backend.services.vision_queue"
    if _is_testing_env() and not cfg.get("vision_model") and is_default_picker:
        hit = vision_queue._MODEL_CACHE.get(host)
        if hit and time.time() - hit[0] < 600:
            model = hit[1]
    else:
        try:
            model = picker(cfg, host)
        except (OSError, ValueError, RuntimeError, TypeError):
            ignored("papers_processor.ocr_engine_status.pick_model")
            model = None

    if model:
        return {"ocr_available": True, "ocr_engine": "vision", "ocr_model": str(model)}
    return {"ocr_available": False, "ocr_engine": None, "ocr_model": None}


def _image_to_ocr_jpeg(file_path: str, max_side: int = OCR_IMAGE_LONG_SIDE) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(file_path) as raw_im:
        im = ImageOps.exif_transpose(raw_im) or raw_im
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        return buf.getvalue()


def ocr_document(
    file_path: str,
    ext: str,
    *,
    max_pages: int = DEFAULT_OCR_PAGES,
    force: bool = False,
) -> tuple[str, int, str]:
    """Runs local Vision OCR on a PDF (sparse/scanned pages or all pages when force=True) or image.

    Returns (text, ocr_pages_processed, ocr_engine). Never makes external network calls.
    """
    ext_l = (ext or "").lower()
    if ext_l not in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("Local OCR is only supported for PDF and image documents.")

    status = ocr_engine_status()
    model = status.get("ocr_model")
    if not status.get("ocr_available") or not model:
        raise OcrUnavailable("No local vision model is configured for OCR. Configure one in Settings > AI.")

    from backend.services import vision_queue

    _cfg, host = _vision_config_and_host()

    if ext_l == ".pdf":
        try:
            import pypdfium2 as pdfium

            from backend.services.rag_documents import PDFIUM_LOCK
        except ImportError as exc:
            raise PdfToolsUnavailable("PDF OCR requires pypdfium2.") from exc

        limit = max(1, min(int(max_pages or DEFAULT_OCR_PAGES), MAX_OCR_PAGES))
        pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
        embedded_by_page: dict[int, str] = {}
        jpegs_to_ocr: dict[int, bytes] = {}
        page_count = 0

        with PDFIUM_LOCK:
            doc = None
            try:
                doc = pdfium.PdfDocument(file_path)
                page_count = min(len(doc), limit)
                for idx in range(page_count):
                    page = doc[idx]
                    try:
                        textpage = page.get_textpage()
                        try:
                            embedded = (textpage.get_text_range() or "").strip()
                        finally:
                            textpage.close()
                        embedded_by_page[idx] = embedded
                        if force or len(embedded) < OCR_SPARSE_CHARS:
                            w_pt, h_pt = page.get_size()
                            scale = min(4.0, float(OCR_IMAGE_LONG_SIDE) / max(float(w_pt), float(h_pt), 1.0))
                            bitmap = page.render(scale=scale)  # pyright: ignore[reportArgumentType]
                            try:
                                pil_img = bitmap.to_pil().convert("RGB")
                                pil_img.thumbnail((OCR_IMAGE_LONG_SIDE, OCR_IMAGE_LONG_SIDE))
                                buf = io.BytesIO()
                                pil_img.save(buf, format="JPEG", quality=88)
                                jpegs_to_ocr[idx] = buf.getvalue()
                            finally:
                                bitmap.close()
                    finally:
                        page.close()
            except pdf_err as exc:
                raise ValueError("Invalid or corrupt PDF document.") from exc
            finally:
                if doc is not None:
                    doc.close()

        ocr_pages = 0
        parts: list[str] = []
        for idx in range(page_count):
            if idx in jpegs_to_ocr:
                part = vision_queue.ocr_image_bytes(jpegs_to_ocr[idx], str(model), host).strip()
                ocr_pages += 1
                chosen = part or embedded_by_page.get(idx, "")
            else:
                chosen = embedded_by_page.get(idx, "")
            if chosen:
                parts.append(chosen)
        return "\n\n".join(parts)[:MAX_OCR_STORE_CHARS], ocr_pages, "vision"

    from PIL import Image

    try:
        jpeg_bytes = _image_to_ocr_jpeg(file_path, max_side=OCR_IMAGE_LONG_SIDE)
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or unreadable image document.") from exc
    text = vision_queue.ocr_image_bytes(jpeg_bytes, str(model), host).strip()
    return text[:MAX_OCR_STORE_CHARS], 1, "vision"


def normalize_preview_width(width: int) -> int:
    """Clamps preview widths strictly to 400 (thumbnail) or 1200 (lightbox) pixels."""
    return PREVIEW_WIDTH_FULL if int(width) >= 800 else PREVIEW_WIDTH_THUMB


def render_page_webp(file_path: str, ext: str, *, page_no: int = 1, width: int = PREVIEW_WIDTH_THUMB) -> bytes:
    """Renders one document page or image as a WebP preview (max width 400 or 1200)."""
    from PIL import Image, ImageOps

    ext_l = (ext or "").lower()
    if ext_l == ".txt":
        raise ValueError("Page preview is not available for plain text files.")
    if ext_l not in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("Page preview is not available for this file type.")
    if page_no < 1:
        raise PageOutOfRange("Page number must be at least 1.")

    target_w = normalize_preview_width(width)
    max_h = target_w * 3

    if ext_l == ".pdf":
        try:
            import pypdfium2 as pdfium

            from backend.services.rag_documents import PDFIUM_LOCK
        except ImportError as exc:
            raise PdfToolsUnavailable("PDF previews require pypdfium2.") from exc

        pdf_err = getattr(pdfium, "PdfiumError", RuntimeError)
        with PDFIUM_LOCK:
            doc = None
            try:
                doc = pdfium.PdfDocument(file_path)
                total = len(doc)
                if page_no > total:
                    raise PageOutOfRange(f"Page {page_no} is outside 1-{total}.")
                page = doc[page_no - 1]
                try:
                    w_pt, h_pt = page.get_size()
                    if w_pt <= 0 or h_pt <= 0:
                        raise ValueError("Invalid PDF page dimensions.")
                    scale = min(4.0, float(target_w) / float(w_pt), float(max_h) / float(h_pt))
                    bitmap = page.render(scale=scale)  # pyright: ignore[reportArgumentType]
                    try:
                        pil_img = bitmap.to_pil().convert("RGB")
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except pdf_err as exc:
                raise ValueError("Invalid or corrupt PDF document.") from exc
            finally:
                if doc is not None:
                    doc.close()
        if pil_img.width > target_w or pil_img.height > max_h:
            pil_img.thumbnail((target_w, max_h))
        buf = io.BytesIO()
        pil_img.save(buf, format="WEBP", quality=82, method=4)
        return buf.getvalue()

    if page_no != 1:
        raise PageOutOfRange("Image documents only have 1 page.")
    try:
        with Image.open(file_path) as raw_im:
            im = ImageOps.exif_transpose(raw_im) or raw_im
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            if im.width > target_w or im.height > max_h:
                im.thumbnail((target_w, max_h))
            buf = io.BytesIO()
            im.save(buf, format="WEBP", quality=82, method=4)
            return buf.getvalue()
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or unreadable image document.") from exc
