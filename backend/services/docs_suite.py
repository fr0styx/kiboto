"""Native Docs office suite service (Wave 3: Docs app).

Supports three native zero-RAM document formats stored directly in user shares:
  - Document (.kdoc.md, .md, .markdown, .txt): structured Markdown rich document
  - Spreadsheet (.ksheet.json, .csv, .tsv): multi-sheet v2 workbook or flat grid + safe client-side formulas
  - Presentation (.kdeck.md): slide deck separated by standalone --- lines with optional theme directive

Storage & spindown invariants:
  - Per-user recent list lives on the system disk (DATA_DIR / "docs_recent.json") written via
    atomic_write_json, so Docs Home, /status, /templates, and DELETE /recent NEVER stat pool/share
    paths or wake sleeping HDDs.
  - All share file I/O enforces resolve_within, per-user path access, symlink refusal (O_NOFOLLOW),
    remote_guard reachability, optimistic ETag (mtime_ns:size) concurrency, and Kiboto OS
    ownership preservation (owned.like_folder / owned.like_before).
  - Heavy office engine detection (Collabora / OnlyOffice) inspects Docker container metadata
    read-only and makes zero network or socket calls in test mode.
"""

from __future__ import annotations

import csv
import errno
import io
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from typing import Any, Literal, TypedDict

from fastapi import HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import docker_client, owned
from backend.auth import AuthenticatedPrincipal
from backend.config import DATA_DIR, logger
from backend.errors import ApiError
from backend.fsutil import atomic_write_json, child_path, resolve_within
from backend.ignored_errors import ignored
from backend.logging_config import one_line
from backend.services import file_versions, remote_guard
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)
from backend.services.standby_paths import asleep_by_words, raise_drive_asleep

DocKind = Literal["doc", "sheet", "deck"]
DeckTheme = Literal["default", "lagoon", "midnight", "paper", "slate"]
CellNumFormat = Literal["auto", "currency", "percent", "fixed2"]
CellAlign = Literal["left", "center", "right"]

MAX_DOC_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for native office files
MAX_RECENT_PER_USER = 30
MAX_SHEET_ROWS = 5000
MAX_SHEET_COLS = 100
MAX_SHEETS_PER_BOOK = 20
MAX_TOTAL_SHEET_CELLS = 100_000
MAX_SLIDES = 200
DEFAULT_SHEET_ROWS = 12
DEFAULT_SHEET_COLS = 6

WRITE_SCOPES = ("system:config", "shares:user_write", "shares:manage", "storage:write", "storage:admin")

DOC_EXTS = (".kdoc.md", ".md", ".markdown", ".txt")
SHEET_EXTS = (".ksheet.json", ".csv", ".tsv")
DECK_EXTS = (".kdeck.md",)
ALL_SUPPORTED_EXTS = (*DECK_EXTS, *SHEET_EXTS, *DOC_EXTS)

DEFAULT_EXT: dict[DocKind, str] = {
    "doc": ".kdoc.md",
    "sheet": ".ksheet.json",
    "deck": ".kdeck.md",
}

DECK_THEMES: tuple[DeckTheme, ...] = ("default", "lagoon", "midnight", "paper", "slate")
ALLOWED_CELL_NUM_FORMATS: tuple[CellNumFormat, ...] = ("auto", "currency", "percent", "fixed2")
ALLOWED_CELL_ALIGNS: tuple[CellAlign, ...] = ("left", "center", "right")

_CELL_KEY_RE = re.compile(r"^(\d+):(\d+)$")
_DECK_THEME_RE = re.compile(r"^\s*<!--\s*kdeck:theme=([a-z0-9_-]+)\s*-->\s*(?:\n|$)", re.IGNORECASE)

HEAVY_OFFICE_EXTS = [".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"]
OFFICE_IMPORT_EXTS: tuple[str, ...] = (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp")
OFFICE_KIND_BY_EXT: dict[str, DocKind] = {
    ".docx": "doc",
    ".odt": "doc",
    ".xlsx": "sheet",
    ".ods": "sheet",
    ".pptx": "deck",
    ".odp": "deck",
}


class TemplateMeta(TypedDict):
    id: str
    kind: DocKind
    title: str
    description: str


# Static allowlisted template registry (zero disk I/O).
TEMPLATES: dict[DocKind, tuple[TemplateMeta, ...]] = {
    "doc": (
        {
            "id": "blank",
            "kind": "doc",
            "title": "Blank document",
            "description": "Empty page ready for writing.",
        },
        {
            "id": "meeting_notes",
            "kind": "doc",
            "title": "Meeting notes",
            "description": "Date, attendees, agenda, decisions, and action checklist.",
        },
        {
            "id": "project_brief",
            "kind": "doc",
            "title": "Project brief",
            "description": "Overview, goals, milestone table, and key risks callout.",
        },
        {
            "id": "memo",
            "kind": "doc",
            "title": "Memo",
            "description": "Concise header block, summary, details, and next steps.",
        },
    ),
    "sheet": (
        {
            "id": "blank",
            "kind": "sheet",
            "title": "Blank spreadsheet",
            "description": "Clean 12x6 formula-ready grid.",
        },
        {
            "id": "household_budget",
            "kind": "sheet",
            "title": "Household budget",
            "description": "Planned vs actual monthly budget with summary tab and formulas.",
        },
        {
            "id": "expense_invoice",
            "kind": "sheet",
            "title": "Expense & invoice",
            "description": "Itemized expenses with subtotal, tax rate, and grand total.",
        },
    ),
    "deck": (
        {
            "id": "blank",
            "kind": "deck",
            "title": "Blank presentation",
            "description": "Single clean title slide.",
        },
        {
            "id": "project_update",
            "kind": "deck",
            "title": "Project update",
            "description": "Status highlights, two-column progress, metrics, and next steps.",
        },
        {
            "id": "pitch_deck",
            "kind": "deck",
            "title": "Pitch deck",
            "description": "Lagoon-themed problem, solution, traction, and roadmap slides.",
        },
    ),
}

# Overridable in tests so recent-doc persistence stays isolated from system DATA_DIR.
RECENT_FILE: str | None = None
_RECENT_LOCK = threading.Lock()


def recent_file_path() -> str:
    """Path to the system-disk recent documents JSON file."""
    return RECENT_FILE if RECENT_FILE is not None else os.path.join(DATA_DIR, "docs_recent.json")


def user_key(principal: AuthenticatedPrincipal) -> str:
    """Stable per-user key for recent-document isolation."""
    uid = str(principal.user_id or "").strip()
    if uid:
        return uid
    return str(principal.username or "").strip()


def detect_kind(name: str) -> DocKind:
    """Determines whether a filename is a document, spreadsheet, or presentation."""
    low = os.path.basename(name or "").lower()
    if low.endswith(".kdeck.md"):
        return "deck"
    if low.endswith(SHEET_EXTS):
        return "sheet"
    return "doc"


def is_supported_name(name: str) -> bool:
    """True when the filename has a supported native Docs extension."""
    low = os.path.basename(name or "").lower()
    return any(low.endswith(ext) for ext in ALL_SUPPORTED_EXTS)


def office_ext_of(name: str) -> str:
    """Returns the matching Office import extension (e.g. .docx) or empty string."""
    low = os.path.basename(str(name or "").strip()).lower()
    for ext in OFFICE_IMPORT_EXTS:
        if low.endswith(ext):
            return ext
    return ""


def is_office_import_name(name: str) -> bool:
    """True when the filename is a supported Office import format (.docx/.xlsx/.pptx/.odt/.ods/.odp)."""
    return bool(office_ext_of(name))


def office_target_kind(name: str) -> DocKind:
    """Maps an Office filename to its native Docs kind (doc, sheet, or deck)."""
    ext = office_ext_of(name)
    kind = OFFICE_KIND_BY_EXT.get(ext)
    if kind is None:
        raise ApiError(415, "Unsupported Office file type.", "unsupported_office_type")
    return kind


def office_target_filename(source_name: str, target_name: str | None = None) -> tuple[str, DocKind]:
    """Computes the validated native target filename and DocKind for an imported Office file."""
    kind = office_target_kind(source_name)
    ext = office_ext_of(source_name)
    raw_target = str(target_name or "").strip()
    if raw_target:
        raw_low = raw_target.lower()
        for oext in OFFICE_IMPORT_EXTS:
            if raw_low.endswith(oext):
                raw_target = raw_target[: -len(oext)].strip()
                break
        if kind == "sheet":
            for sext in (".csv", ".tsv"):
                if raw_target.lower().endswith(sext):
                    raw_target = raw_target[: -len(sext)].strip()
                    break
        stem = raw_target
    else:
        base = os.path.basename(str(source_name or "").strip())
        stem = base[: -len(ext)].strip() if ext and base.lower().endswith(ext) else base
        if not stem or stem.startswith("."):
            stem = "Imported"
    result = ensure_extension(stem, kind)
    if kind == "sheet" and not result.lower().endswith(".ksheet.json"):
        raise HTTPException(status_code=400, detail="Imported spreadsheets must use the .ksheet.json format.")
    return result, kind


def list_templates(kind: DocKind | None = None) -> list[TemplateMeta]:
    """Returns static starter template metadata with zero disk I/O."""
    if kind is not None:
        return [TemplateMeta(**item) for item in TEMPLATES.get(kind, ())]
    out: list[TemplateMeta] = []
    for k in ("doc", "sheet", "deck"):
        out.extend(TemplateMeta(**item) for item in TEMPLATES[k])
    return out


def validate_template_id(kind: DocKind, template_id: str | None) -> str | None:
    """Validates an optional template_id against the allowlisted registry for `kind`."""
    if template_id is None:
        return None
    cleaned = str(template_id).strip().lower()
    if not cleaned:
        return None
    allowed = {item["id"] for item in TEMPLATES.get(kind, ())}
    if cleaned not in allowed:
        raise HTTPException(status_code=400, detail="Unknown template for this document type.")
    return cleaned


def _format_hint_from_name(name: str) -> str:
    low = os.path.basename(name or "").lower()
    if low.endswith(".csv"):
        return "csv"
    if low.endswith(".tsv"):
        return "tsv"
    if low.endswith(".txt"):
        return "txt"
    if low.endswith(".md") and not low.endswith((".kdoc.md", ".kdeck.md")):
        return "md"
    return ""


def _sheet_subformat(name: str) -> Literal["ksheet", "csv", "tsv"]:
    low = os.path.basename(name or "").lower()
    if low.endswith(".csv"):
        return "csv"
    if low.endswith(".tsv"):
        return "tsv"
    return "ksheet"


def ensure_extension(name: str, kind: DocKind, format_hint: str = "") -> str:
    """Sanitizes a new document filename and ensures it carries a matching extension."""
    cleaned = str(name or "").strip()
    if not cleaned or "\x00" in cleaned or "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid document name.")
    if cleaned.startswith("."):
        raise HTTPException(status_code=400, detail="Document name cannot start with a dot.")
    low = cleaned.lower()
    if kind == "deck":
        if low.endswith(SHEET_EXTS) or (low.endswith(DOC_EXTS) and not low.endswith(DECK_EXTS)):
            raise HTTPException(status_code=400, detail="File extension does not match document type.")
        result = cleaned if low.endswith(".kdeck.md") else f"{cleaned}.kdeck.md"
    elif kind == "sheet":
        if low.endswith(DECK_EXTS) or low.endswith(DOC_EXTS):
            raise HTTPException(status_code=400, detail="File extension does not match document type.")
        if low.endswith(SHEET_EXTS):
            result = cleaned
        else:
            ext = ".csv" if format_hint == "csv" else (".tsv" if format_hint == "tsv" else ".ksheet.json")
            result = f"{cleaned}{ext}"
    else:
        if low.endswith(DECK_EXTS) or low.endswith(SHEET_EXTS):
            raise HTTPException(status_code=400, detail="File extension does not match document type.")
        if low.endswith(DOC_EXTS):
            result = cleaned
        else:
            ext = ".md" if format_hint == "md" else (".txt" if format_hint == "txt" else ".kdoc.md")
            result = f"{cleaned}{ext}"
    if detect_kind(result) != kind:
        raise HTTPException(status_code=400, detail="File extension does not match document type.")
    return result


def _title_from_name(name: str) -> str:
    base = os.path.basename(name or "").strip()
    for ext in (".kdoc.md", ".kdeck.md", ".ksheet.json", ".markdown", ".md", ".txt", ".csv", ".tsv"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    return base.replace("-", " ").replace("_", " ").strip() or "Untitled"


def _doc_template_content(title: str, name: str, *, template_id: str | None, blank: bool) -> str:
    low = name.lower()
    if template_id == "blank" or (template_id is None and blank) or low.endswith(".txt"):
        return f"{title}\n" if low.endswith(".txt") else f"# {title}\n\n"
    if template_id == "meeting_notes":
        return (
            f"# {title}\n\n"
            "**Date:** YYYY-MM-DD  \n"
            "**Attendees:** Name 1, Name 2\n\n"
            "## Agenda\n\n"
            "1. Review progress since last check-in\n"
            "2. Discuss open decisions\n"
            "3. Confirm next milestones\n\n"
            "## Key Decisions\n\n"
            "- Capture agreed outcomes here.\n\n"
            "## Action Items\n\n"
            "- [ ] Follow up on open questions\n"
            "- [ ] Share summary notes with the team\n"
            "- [x] Schedule kickoff meeting\n"
        )
    if template_id == "project_brief":
        return (
            f"# {title}\n\n"
            "## Overview\n\n"
            "Summarize the goal, scope, and expected outcome in two or three sentences.\n\n"
            "## Milestones\n\n"
            "| Phase | Owner | Target | Status |\n"
            "| --- | --- | --- | --- |\n"
            "| Discovery | Team | Week 1 | In progress |\n"
            "| Build | Engineering | Week 3 | Planned |\n"
            "| Launch | Operations | Week 4 | Planned |\n\n"
            "> [!IMPORTANT]\n"
            "> Document key dependencies, constraints, and rollout risks here.\n\n"
            "## Launch Checklist\n\n"
            "- [ ] Finalize design review\n"
            "- [ ] Complete verification tests\n"
        )
    if template_id == "memo":
        return (
            f"# {title}\n\n"
            "**To:** Team  \n"
            "**From:** Author  \n"
            "**Subject:** Summary update\n\n"
            "---\n\n"
            "## Executive Summary\n\n"
            "State the recommendation or key update clearly upfront.\n\n"
            "## Background\n\n"
            "Provide concise context and supporting data.\n\n"
            "## Next Steps\n\n"
            "- [ ] Confirm feedback by Friday\n"
            "- [ ] Proceed with implementation\n"
        )
    return f"# {title}\n\nWrite your notes, lists, tables, or callouts here.\n"


def _sheet_template_content(name: str, *, template_id: str | None, blank: bool) -> str:
    low = name.lower()
    if template_id == "blank" or (template_id is None and blank):
        rows = [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
        return serialize_sheet(rows, name)
    if template_id == "household_budget":
        monthly_rows = [
            ["Category", "Planned", "Actual", "Difference"],
            ["Housing", "1800", "1800", "=B2-C2"],
            ["Groceries", "650", "590", "=B3-C3"],
            ["Utilities", "240", "215", "=B4-C4"],
            ["Transport", "200", "180", "=B5-C5"],
            ["Savings", "500", "500", "=B6-C6"],
            ["Total", "=SUM(B2:B6)", "=SUM(C2:C6)", "=SUM(D2:D6)"],
        ]
        if low.endswith(".ksheet.json"):
            summary_rows = [
                ["Metric", "Value"],
                ["Total Planned", "=Monthly!B7"],
                ["Total Actual", "=Monthly!C7"],
                ["Remaining", "=Monthly!D7"],
                ["Savings Rate", "=Monthly!C6/Monthly!C7"],
            ]
            sheets = [
                {
                    "name": "Monthly",
                    "rows": monthly_rows,
                    "freeze_header": True,
                    "formats": {
                        "0:0": {"bold": True},
                        "0:1": {"bold": True, "align": "right"},
                        "0:2": {"bold": True, "align": "right"},
                        "0:3": {"bold": True, "align": "right"},
                        "6:0": {"bold": True},
                        "6:1": {"bold": True, "num": "currency"},
                        "6:2": {"bold": True, "num": "currency"},
                        "6:3": {"bold": True, "num": "currency"},
                    },
                },
                {
                    "name": "Summary",
                    "rows": summary_rows,
                    "freeze_header": True,
                    "formats": {
                        "0:0": {"bold": True},
                        "0:1": {"bold": True, "align": "right"},
                        "1:1": {"num": "currency"},
                        "2:1": {"num": "currency"},
                        "3:1": {"num": "currency", "bold": True},
                        "4:1": {"num": "percent"},
                    },
                },
            ]
            return serialize_sheet(monthly_rows, name, sheets=sheets, active_sheet=0)
        return serialize_sheet(monthly_rows, name)
    if template_id == "expense_invoice":
        rows = [
            ["Description", "Qty", "Rate", "Amount"],
            ["Consulting hours", "8", "125", "=B2*C2"],
            ["Hardware components", "2", "180", "=B3*C3"],
            ["Shipping", "1", "25", "=B4*C4"],
            ["", "", "Subtotal", "=SUM(D2:D4)"],
            ["", "", "Tax (10%)", "=ROUND(D5*0.10, 2)"],
            ["", "", "Total Due", "=D5+D6"],
        ]
        if low.endswith(".ksheet.json"):
            sheets = [
                {
                    "name": "Invoice",
                    "rows": rows,
                    "freeze_header": True,
                    "formats": {
                        "0:0": {"bold": True},
                        "0:1": {"bold": True, "align": "right"},
                        "0:2": {"bold": True, "align": "right"},
                        "0:3": {"bold": True, "align": "right"},
                        "4:2": {"bold": True},
                        "4:3": {"num": "currency"},
                        "5:3": {"num": "currency"},
                        "6:2": {"bold": True},
                        "6:3": {"bold": True, "num": "currency"},
                    },
                }
            ]
            return serialize_sheet(rows, name, sheets=sheets, active_sheet=0)
        return serialize_sheet(rows, name)
    rows = [
        ["Item", "Quantity", "Unit Price", "Total", "", ""],
        ["Sample item", "2", "15", "=B2*C2", "", ""],
        ["", "", "Grand Total", "=SUM(D2:D2)", "", ""],
    ]
    return serialize_sheet(rows, name)


def _deck_template_content(title: str, *, template_id: str | None, blank: bool) -> str:
    if template_id == "blank" or (template_id is None and blank):
        return f"# {title}\n"
    if template_id == "project_update":
        return (
            f"# {title}\n\n"
            "Quarterly status update\n\n"
            "???\n"
            "Welcome everyone and frame the key highlights for this cycle.\n\n"
            "---\n\n"
            "## Progress Overview\n\n"
            ":::col\n"
            "### Completed\n"
            "- Core rollout finished\n"
            "- Reliability checks green\n"
            ":::col\n"
            "### In Progress\n"
            "- Documentation polish\n"
            "- Performance tuning\n"
            ":::\n\n"
            "???\n"
            "Call out completed milestones on the left and active work on the right.\n\n"
            "---\n\n"
            "## Key Metrics\n\n"
            "| Metric | Target | Current |\n"
            "| --- | --- | --- |\n"
            "| Uptime | 99.9% | 99.95% |\n"
            "| Response time | < 200 ms | 140 ms |\n\n"
            "---\n\n"
            "## Next Steps\n\n"
            "1. Complete final review\n"
            "2. Publish release notes\n"
        )
    if template_id == "pitch_deck":
        return (
            "<!-- kdeck:theme=lagoon -->\n\n"
            f"# {title}\n\n"
            "A clear, focused story for your audience\n\n"
            "???\n"
            "Introduce the vision in one crisp sentence.\n\n"
            "---\n\n"
            "## The Problem\n\n"
            "- Current workflows are slow and fragmented\n"
            "- Teams lose context across tools\n\n"
            "---\n\n"
            "## Our Solution\n\n"
            ":::col\n"
            "### Fast & Local\n"
            "- Zero cloud lock-in\n"
            "- Instant startup\n"
            ":::col\n"
            "### Built for Teams\n"
            "- Clean shared storage\n"
            "- Version history included\n"
            ":::\n\n"
            "---\n\n"
            "## Key Highlight\n\n"
            "> 10x faster everyday collaboration with zero idle overhead.\n\n"
            "---\n\n"
            "## Roadmap & Ask\n\n"
            "1. Expand pilot adoption\n"
            "2. Ship next milestone\n"
        )
    return (
        f"# {title}\n\n"
        "Subtitle or presenter notes\n\n"
        "---\n\n"
        "## Key Highlights\n\n"
        "- First point\n"
        "- Second point\n"
        "- Third point\n\n"
        "---\n\n"
        "## Next Steps\n\n"
        "1. Review draft\n"
        "2. Share with household\n"
    )


def starter_content(
    kind: DocKind,
    name: str,
    *,
    blank: bool = False,
    template_id: str | None = None,
) -> str:
    """Generates clean initial content for a newly created document, spreadsheet, or presentation."""
    validated_tpl = validate_template_id(kind, template_id)
    title = _title_from_name(name)
    if kind == "sheet":
        return _sheet_template_content(name, template_id=validated_tpl, blank=blank)
    if kind == "deck":
        return _deck_template_content(title, template_id=validated_tpl, blank=blank)
    return _doc_template_content(title, name, template_id=validated_tpl, blank=blank)


def normalize_sheet_rows(rows: list[list[Any]]) -> list[list[str]]:
    """Normalizes sheet rows into a bounded rectangular grid of strings."""
    if len(rows) > MAX_SHEET_ROWS:
        raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_ROWS} rows.", "sheet_too_large")
    list_rows = [r for r in rows if isinstance(r, list)]
    max_cols = max((len(r) for r in list_rows), default=0)
    if max_cols > MAX_SHEET_COLS:
        raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_COLS} columns.", "sheet_too_large")
    cols = max(max_cols, 1)
    if len(list_rows) * cols > MAX_TOTAL_SHEET_CELLS:
        raise ApiError(
            413,
            f"Spreadsheet exceeds maximum of {MAX_TOTAL_SHEET_CELLS} total cells.",
            "sheet_too_large",
        )
    out: list[list[str]] = []
    for r in list_rows:
        cells = ["" if v is None else str(v) for v in r[:cols]]
        if len(cells) < cols:
            cells.extend([""] * (cols - len(cells)))
        out.append(cells)
    if not out:
        out = [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
    return out


def normalize_cell_formats(raw_formats: Any, row_count: int, col_count: int) -> dict[str, dict[str, Any]]:
    """Sanitizes per-cell formatting metadata against the allowlisted schema and grid bounds."""
    if not isinstance(raw_formats, dict):
        return {}
    clean: dict[str, dict[str, Any]] = {}
    for key, val in raw_formats.items():
        if not isinstance(key, str) or not isinstance(val, dict):
            continue
        match = _CELL_KEY_RE.match(key.strip())
        if not match:
            continue
        r = int(match.group(1))
        c = int(match.group(2))
        if r < 0 or c < 0 or r >= row_count or c >= col_count:
            continue
        entry: dict[str, Any] = {}
        num = val.get("num")
        if isinstance(num, str) and num in ALLOWED_CELL_NUM_FORMATS and num != "auto":
            entry["num"] = num
        if val.get("bold") is True:
            entry["bold"] = True
        align = val.get("align")
        if isinstance(align, str) and align in ALLOWED_CELL_ALIGNS:
            entry["align"] = align
        if entry:
            clean[f"{r}:{c}"] = entry
    return clean


def _normalize_sheet_name(raw_name: Any, fallback: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw_name or "")).strip()
    cleaned = cleaned[:64].strip()
    return cleaned or fallback


def normalize_sheets_book(
    raw_sheets: list[Any],
    active_sheet: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Validates and normalizes a multi-sheet workbook with total cell and tab bounds."""
    if not isinstance(raw_sheets, list) or not raw_sheets:
        raise ApiError(400, "Spreadsheet workbook must contain at least one sheet.", "invalid_sheet")
    if len(raw_sheets) > MAX_SHEETS_PER_BOOK:
        raise ApiError(
            413,
            f"Spreadsheet exceeds maximum of {MAX_SHEETS_PER_BOOK} sheets.",
            "sheet_too_large",
        )
    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    total_cells = 0
    for idx, entry in enumerate(raw_sheets):
        if not isinstance(entry, dict):
            raise ApiError(400, "Each sheet must be an object.", "invalid_sheet")
        raw_rows = entry.get("rows")
        if not isinstance(raw_rows, list):
            raise ApiError(400, "Each sheet must contain a rows array.", "invalid_sheet")
        rows = normalize_sheet_rows(raw_rows)
        row_count = len(rows)
        col_count = len(rows[0]) if rows else 0
        total_cells += row_count * col_count
        if total_cells > MAX_TOTAL_SHEET_CELLS:
            raise ApiError(
                413,
                f"Spreadsheet workbook exceeds maximum of {MAX_TOTAL_SHEET_CELLS} total cells.",
                "sheet_too_large",
            )
        base_name = _normalize_sheet_name(entry.get("name"), f"Sheet {idx + 1}")
        cand = base_name
        suffix = 2
        while cand.lower() in seen_names:
            cand = f"{base_name[:56]} ({suffix})"
            suffix += 1
        seen_names.add(cand.lower())
        freeze_header = bool(entry.get("freeze_header", False))
        formats = normalize_cell_formats(entry.get("formats"), row_count, col_count)
        normalized.append(
            {
                "name": cand,
                "rows": rows,
                "freeze_header": freeze_header,
                "formats": formats,
            }
        )
    try:
        active = int(active_sheet)
    except (TypeError, ValueError):
        active = 0
    active = max(0, min(active, len(normalized) - 1))
    return normalized, active


def _detect_csv_delimiter(content: str, name: str) -> str:
    """Detects ',', ';', or '\t' outside quoted fields across the first 10 non-empty lines."""
    low = os.path.basename(name or "").lower()
    if low.endswith(".tsv"):
        return "\t"
    counts = {",": 0, ";": 0, "\t": 0}
    checked = 0
    for line in (content or "").splitlines():
        if not line.strip():
            continue
        in_quotes = False
        for ch in line:
            if ch == '"':
                in_quotes = not in_quotes
            elif not in_quotes and ch in counts:
                counts[ch] += 1
        checked += 1
        if checked >= 10:
            break
    if counts[";"] > counts[","] and counts[";"] >= counts["\t"]:
        return ";"
    if counts["\t"] > counts[","] and counts["\t"] > counts[";"]:
        return "\t"
    return ","


def parse_sheet(content: str, name: str) -> dict[str, Any]:
    """Parses .ksheet.json (v1 or v2 multi-sheet), .csv, or .tsv text into a normalized spreadsheet payload."""
    content = str(content or "").lstrip("\ufeff")
    low = os.path.basename(name or "").lower()
    if low.endswith(".ksheet.json"):
        try:
            parsed = json.loads(content or "{}")
        except json.JSONDecodeError as exc:
            raise ApiError(400, f"Invalid spreadsheet JSON: {exc.msg}", "invalid_sheet") from None
        if not isinstance(parsed, dict):
            raise ApiError(400, "Spreadsheet JSON must be an object.", "invalid_sheet")
        if isinstance(parsed.get("sheets"), list):
            sheets, active_idx = normalize_sheets_book(parsed["sheets"], parsed.get("active_sheet", 0))
            return {
                "format": "ksheet",
                "delimiter": ",",
                "rows": sheets[active_idx]["rows"],
                "sheets": sheets,
                "active_sheet": active_idx,
            }
        if isinstance(parsed.get("rows"), list):
            rows = normalize_sheet_rows(parsed["rows"])
            sheet_tab = {
                "name": "Sheet 1",
                "rows": rows,
                "freeze_header": bool(parsed.get("freeze_header", False)),
                "formats": normalize_cell_formats(parsed.get("formats"), len(rows), len(rows[0]) if rows else 0),
            }
            return {
                "format": "ksheet",
                "delimiter": ",",
                "rows": rows,
                "sheets": [sheet_tab],
                "active_sheet": 0,
            }
        raise ApiError(400, "Spreadsheet JSON must contain a rows or sheets array.", "invalid_sheet")
    delimiter = _detect_csv_delimiter(content, name)
    reader = csv.reader(io.StringIO(content or ""), delimiter=delimiter)
    raw_rows: list[list[str]] = []
    try:
        for row in reader:
            raw_rows.append(row)
            if len(raw_rows) > MAX_SHEET_ROWS:
                raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_ROWS} rows.", "sheet_too_large")
    except csv.Error:
        raise ApiError(400, "Invalid spreadsheet CSV format.", "invalid_sheet") from None
    rows = (
        normalize_sheet_rows(raw_rows)
        if raw_rows
        else [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
    )
    fmt = "tsv" if low.endswith(".tsv") else "csv"
    return {
        "format": fmt,
        "delimiter": delimiter,
        "rows": rows,
        "sheets": [{"name": "Sheet 1", "rows": rows, "freeze_header": False, "formats": {}}],
        "active_sheet": 0,
    }


_PURE_NUMBER_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)$")


def safe_csv_cell(value: Any) -> str:
    """Neutralizes CSV formula/DDE triggers (including leading whitespace/newlines) while preserving finite numbers."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip()
    if text[0] in ("\t", "\r", "\n") or (stripped and stripped[0] in ("=", "+", "-", "@")):
        if text[0] in ("+", "-") and _PURE_NUMBER_RE.match(text) and math.isfinite(float(text)):
            return text
        return "'" + text
    return text


def serialize_sheet(
    rows: list[list[Any]],
    name: str,
    *,
    delimiter: str | None = None,
    sanitize_formulas: bool = False,
    sheets: list[dict[str, Any]] | None = None,
    active_sheet: int = 0,
) -> str:
    """Serializes a 2D grid or v2 multi-sheet workbook into .ksheet.json, .tsv, or RFC 4180 .csv text."""
    low = os.path.basename(name or "").lower()
    if low.endswith(".ksheet.json") and delimiter is None:
        if sheets is not None:
            norm_sheets, active_idx = normalize_sheets_book(sheets, active_sheet)
            payload: dict[str, Any] = {
                "version": 2,
                "active_sheet": active_idx,
                "sheets": norm_sheets,
            }
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        norm = normalize_sheet_rows(rows)
        return json.dumps({"version": 1, "rows": norm}, indent=2, ensure_ascii=False) + "\n"

    grid_rows = rows
    if sheets is not None:
        norm_sheets, active_idx = normalize_sheets_book(sheets, active_sheet)
        grid_rows = norm_sheets[active_idx]["rows"]
    norm = normalize_sheet_rows(grid_rows)
    sep = delimiter if delimiter is not None else ("\t" if low.endswith(".tsv") else ",")
    out_rows = [[safe_csv_cell(c) for c in r] for r in norm] if sanitize_formulas else norm
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=sep, lineterminator="\n")
    writer.writerows(out_rows)
    result = buf.getvalue()
    if sanitize_formulas and len(result.encode("utf-8")) > MAX_DOC_BYTES:
        raise ApiError(413, "Exported CSV exceeds the 2 MB native Docs limit.", "file_too_large")
    return result


def extract_deck_theme(content: str) -> DeckTheme:
    """Extracts an allowlisted deck theme from a leading `<!-- kdeck:theme=<id> -->` directive."""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    match = _DECK_THEME_RE.match(text)
    if match:
        cand = match.group(1).strip().lower()
        for theme in DECK_THEMES:
            if cand == theme:
                return theme
    return "default"


def strip_deck_theme_header(content: str) -> str:
    """Strips an optional leading `<!-- kdeck:theme=<id> -->` header line before slide splitting."""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    match = _DECK_THEME_RE.match(text)
    if match:
        return text[match.end() :].lstrip("\n")
    return text


def split_slides(content: str) -> list[str]:
    """Splits a Markdown deck into slides on standalone --- separators outside fenced code blocks."""
    body = strip_deck_theme_header(content)
    lines = body.split("\n")
    slides: list[str] = []
    cur: list[str] = []
    in_fence = False
    fence_char = ""
    for line in lines:
        stripped = line.strip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence_char = stripped[:3]
            cur.append(line)
            continue
        if in_fence:
            if stripped.startswith(fence_char):
                in_fence = False
                fence_char = ""
            cur.append(line)
            continue
        if stripped == "---":
            slides.append("\n".join(cur).strip("\n"))
            cur = []
        else:
            cur.append(line)
    slides.append("\n".join(cur).strip("\n"))
    return slides if slides else [""]


def compute_etag(st: os.stat_result) -> str:
    """Optimistic concurrency ETag derived from mtime_ns and size."""
    return f"{st.st_mtime_ns}:{st.st_size}"


def _decode_utf8(raw: bytes, *, allow_latin1: bool = False) -> str:
    if b"\x00" in raw:
        raise ApiError(415, "Binary files cannot be opened in native Docs.", "binary_file")
    try:
        return raw.decode("utf-8-sig").lstrip("\ufeff").replace("\r\n", "\n")
    except UnicodeDecodeError:
        if allow_latin1:
            try:
                return raw.decode("cp1252").lstrip("\ufeff").replace("\r\n", "\n")
            except UnicodeDecodeError:
                return raw.decode("latin-1").lstrip("\ufeff").replace("\r\n", "\n")
        raise ApiError(415, "File is not valid UTF-8 text.", "binary_file") from None


def _encode_utf8(content: str) -> bytes:
    raw = content.replace("\r\n", "\n").encode("utf-8")
    if len(raw) > MAX_DOC_BYTES:
        raise ApiError(413, "Document exceeds the 2 MB native Docs limit.", "file_too_large")
    return raw


def _safe_read_regular(target: str) -> tuple[bytes, os.stat_result]:
    """Reads a regular non-symlink file up to MAX_DOC_BYTES using O_NOFOLLOW | O_NONBLOCK."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HTTPException(status_code=403, detail="Symbolic links cannot be opened in Docs.") from None
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise HTTPException(status_code=403, detail="Permission denied.") from None
        if exc.errno == errno.ENXIO:
            raise ApiError(400, "Only regular files can be opened in Docs.", "not_a_file") from None
        raise HTTPException(status_code=404, detail="Document does not exist.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ApiError(400, "Only regular files can be opened in Docs.", "not_a_file")
        if st.st_size > MAX_DOC_BYTES:
            raise ApiError(413, "Document is too large for native Docs (2 MB limit).", "file_too_large")
        chunks: list[bytes] = []
        total = 0
        while True:
            part = os.read(fd, 65536)
            if not part:
                break
            total += len(part)
            if total > MAX_DOC_BYTES:
                raise ApiError(413, "Document is too large for native Docs (2 MB limit).", "file_too_large")
            chunks.append(part)
        return b"".join(chunks), st
    finally:
        os.close(fd)


def _can_write(path: str, parent: str, target: str, principal: AuthenticatedPrincipal) -> bool:
    if not principal.has_any_scope(*WRITE_SCOPES):
        return False
    try:
        check_user_path_access(path, principal, write=True)
        refuse_encrypted_mount(target)
        refuse_system_folder(target)
    except StarletteHTTPException:
        return False
    if not os.access(parent, os.W_OK | os.X_OK):
        return False
    return not (os.path.exists(target) and not os.access(target, os.W_OK))


def resolve_doc_path(raw_path: str, principal: AuthenticatedPrincipal, *, write: bool) -> tuple[str, str, str]:
    """Resolves and authorizes a share document path strictly within ALLOWED_BROWSE_ROOTS."""
    cleaned = str(raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid path.")
    parts = cleaned.replace("\\", "/").split("/")
    if ".." in parts:
        raise HTTPException(status_code=403, detail="Path traversal is not allowed.")
    remote_guard.require_reachable(cleaned)
    norm = os.path.normpath(cleaned)
    parent_req = os.path.dirname(norm)
    name = os.path.basename(norm)
    if not name or not parent_req or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid file name.")
    check_user_path_access(parent_req, principal, write=write)
    check_user_path_access(norm, principal, write=write)
    refuse_private_inside(norm, principal)
    parent = resolve_within(parent_req, ALLOWED_BROWSE_ROOTS)
    if parent is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    if not os.path.isdir(parent):
        raise HTTPException(status_code=404, detail="Folder does not exist.")
    try:
        target = child_path(parent, name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file name.") from None
    if os.path.islink(target):
        raise HTTPException(status_code=403, detail="Symbolic links cannot be opened in Docs.")
    canonical = resolve_within(target, ALLOWED_BROWSE_ROOTS)
    if canonical is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    if write:
        refuse_encrypted_mount(canonical)
        refuse_system_folder(canonical)
    return parent, canonical, name


_LINK_FALLBACK_ERRNOS = frozenset(
    e
    for e in (
        errno.EPERM,
        getattr(errno, "EOPNOTSUPP", errno.EPERM),
        getattr(errno, "ENOTSUP", errno.EPERM),
        errno.EXDEV,
        errno.EMLINK,
    )
)


def _atomic_write(
    parent: str,
    target: str,
    raw: bytes,
    mode: int,
    before_st: os.stat_result | None,
    *,
    noclobber: bool = False,
) -> os.stat_result:
    tmp_name = f".kiboto-doc-{secrets.token_hex(8)}.tmp"
    tmp_raw = child_path(parent, tmp_name)
    tmp_path = resolve_within(tmp_raw, ALLOWED_BROWSE_ROOTS)
    if tmp_path is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, mode)
    try:
        view = memoryview(raw)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    except OSError:
        os.close(fd)
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    os.close(fd)
    try:
        if noclobber:
            try:
                os.link(tmp_path, target)
                os.unlink(tmp_path)
            except FileExistsError:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
            except OSError as exc:
                if exc.errno == errno.EEXIST:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                    raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
                if exc.errno in _LINK_FALLBACK_ERRNOS:
                    if os.path.lexists(target):
                        if os.path.exists(tmp_path):
                            os.unlink(tmp_path)
                        raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
                    os.replace(tmp_path, target)
                else:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                    raise
        else:
            os.replace(tmp_path, target)
    except OSError:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    if before_st is not None:
        owned.like_before(target, before_st)
    else:
        owned.like_folder(target)
    return os.lstat(target)


def _versions_count(target: str) -> int:
    try:
        return len(file_versions.list_versions(target))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        ignored("docs_suite.versions")
        return 0


def _observe_write(path: str, principal: AuthenticatedPrincipal) -> None:
    from backend.auth import CLIENT_IP_CTX
    from backend.services.ransomware_guard import get_guard

    get_guard().observe("write", path, user=getattr(principal, "username", "") or "", ip=CLIENT_IP_CTX.get())


def _observe_rename(src_path: str, dst_path: str, principal: AuthenticatedPrincipal) -> None:
    from backend.auth import CLIENT_IP_CTX
    from backend.services.ransomware_guard import get_guard

    get_guard().observe(
        "rename",
        src_path,
        user=getattr(principal, "username", "") or "",
        ip=CLIENT_IP_CTX.get(),
        new_path=dst_path,
    )


def _read_recent_store() -> dict[str, list[dict[str, Any]]]:
    path = recent_file_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        users = data.get("users") if isinstance(data, dict) else None
        if isinstance(users, dict):
            return {str(k): list(v) for k, v in users.items() if isinstance(v, list)}
    except (OSError, ValueError, TypeError, KeyError):
        ignored("docs_suite.recent.read")
    return {}


def _write_recent_store(store: dict[str, list[dict[str, Any]]]) -> None:
    try:
        os.makedirs(os.path.dirname(recent_file_path()) or ".", exist_ok=True)
        atomic_write_json(recent_file_path(), {"version": 1, "users": store})
    except (OSError, ValueError, TypeError):
        ignored("docs_suite.recent.write")


def list_recent(principal: AuthenticatedPrincipal) -> list[dict[str, Any]]:
    """Returns the signed-in user's recent documents from system disk (zero HDD wakes)."""
    ukey = user_key(principal)
    if not ukey:
        return []
    with _RECENT_LOCK:
        store = _read_recent_store()
        entries = store.get(ukey, [])
    return [dict(e) for e in entries[:MAX_RECENT_PER_USER]]


def record_recent(
    principal: AuthenticatedPrincipal,
    *,
    path: str,
    name: str,
    kind: DocKind,
    size: int,
) -> None:
    """Records a document in the user's system-disk recent list."""
    ukey = user_key(principal)
    if not ukey:
        return
    entry = {
        "path": path,
        "name": name,
        "kind": kind,
        "size": int(size),
        "updated_at": round(time.time(), 3),
    }
    with _RECENT_LOCK:
        store = _read_recent_store()
        items = [x for x in store.get(ukey, []) if isinstance(x, dict) and x.get("path") != path]
        items.insert(0, entry)
        store[ukey] = items[:MAX_RECENT_PER_USER]
        _write_recent_store(store)


def remove_recent(principal: AuthenticatedPrincipal, path: str) -> bool:
    """Removes a document path from the signed-in user's recent list (system disk only, zero HDD wakes)."""
    ukey = user_key(principal)
    target = str(path or "").strip()
    if not ukey or not target:
        return False
    norm_target = os.path.normpath(target)
    with _RECENT_LOCK:
        store = _read_recent_store()
        existing = store.get(ukey, [])
        kept = [
            x
            for x in existing
            if isinstance(x, dict)
            and x.get("path") != target
            and os.path.normpath(str(x.get("path") or "")) != norm_target
        ]
        removed = len(kept) < len(existing)
        if removed:
            store[ukey] = kept[:MAX_RECENT_PER_USER]
            _write_recent_store(store)
    return removed


def _update_recent_path(
    principal: AuthenticatedPrincipal,
    old_path: str,
    *,
    new_path: str,
    name: str,
    kind: DocKind,
    size: int,
) -> None:
    """Updates an existing recent entry after a rename (system disk only)."""
    ukey = user_key(principal)
    if not ukey:
        return
    entry = {
        "path": new_path,
        "name": name,
        "kind": kind,
        "size": int(size),
        "updated_at": round(time.time(), 3),
    }
    with _RECENT_LOCK:
        store = _read_recent_store()
        items = [x for x in store.get(ukey, []) if isinstance(x, dict) and x.get("path") not in (old_path, new_path)]
        items.insert(0, entry)
        store[ukey] = items[:MAX_RECENT_PER_USER]
        _write_recent_store(store)


def _map_write_os_error(exc: OSError, action: str, name: str) -> HTTPException:
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return HTTPException(status_code=403, detail="Permission denied or folder is read-only.")
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return HTTPException(status_code=507, detail=f"Not enough free space to {action} document.")
    logger.warning("[Docs] Failed to %s %s: %s", action, one_line(name), one_line(exc))
    return HTTPException(status_code=500, detail=f"Unable to {action} document.")


def default_documents_folder(principal: AuthenticatedPrincipal) -> str:
    """Returns the user's default Documents folder path without stating any storage drives."""
    username = str(getattr(principal, "username", "") or "").strip()
    if not username:
        return ""
    from backend.services import user_spaces

    home = str(user_spaces.home_of(username) or "").strip()
    if not home:
        return ""
    return os.path.join(os.path.normpath(home), "Documents")


def _maybe_ensure_default_documents(folder_clean: str, principal: AuthenticatedPrincipal) -> None:
    """Creates the user's own Documents subfolder if their home exists and is writable."""
    default_dir = default_documents_folder(principal)
    if not default_dir or os.path.normpath(folder_clean) != os.path.normpath(default_dir):
        return
    if os.path.isdir(default_dir):
        return
    home = os.path.dirname(default_dir)
    if not home or not os.path.isdir(home):
        return
    check_user_path_access(default_dir, principal, write=True)
    refuse_private_inside(default_dir, principal)
    canonical_home = resolve_within(home, ALLOWED_BROWSE_ROOTS)
    if canonical_home is None:
        return
    try:
        target = child_path(canonical_home, "Documents")
    except ValueError:
        return
    refuse_encrypted_mount(target)
    refuse_system_folder(target)
    try:
        owned.make_dirs(target)
    except OSError:
        ignored("docs_suite._maybe_ensure_default_documents")


def create_document(
    folder: str,
    name: str,
    kind: DocKind,
    principal: AuthenticatedPrincipal,
    *,
    content: str | None = None,
    format_hint: str = "",
    blank: bool = False,
    template_id: str | None = None,
) -> dict[str, Any]:
    """Creates a new document, spreadsheet, or presentation atomically inside a share folder."""
    validated_tpl = validate_template_id(kind, template_id)
    filename = ensure_extension(name, kind, format_hint=format_hint)
    folder_clean = str(folder or "").strip()
    if not folder_clean or "\x00" in folder_clean:
        raise HTTPException(status_code=400, detail="Destination folder is required.")
    _maybe_ensure_default_documents(folder_clean, principal)
    raw_target = os.path.join(folder_clean, filename)
    parent, target, final_name = resolve_doc_path(raw_target, principal, write=True)
    if os.path.exists(target):
        raise ApiError(409, "A file with that name already exists.", "docs_exists")
    text = starter_content(kind, final_name, blank=blank, template_id=validated_tpl) if content is None else content
    raw = _encode_utf8(text)
    if kind == "sheet":
        parse_sheet(text, final_name)
    try:
        st = _atomic_write(parent, target, raw, 0o600, None, noclobber=True)
    except OSError as exc:
        raise _map_write_os_error(exc, "create", final_name) from None
    _observe_write(target, principal)
    record_recent(principal, path=target, name=final_name, kind=kind, size=st.st_size)
    return _build_doc_payload(target, final_name, kind, text, st, writable=True, versions_count=0)


def open_document(path: str, principal: AuthenticatedPrincipal, *, no_wake: bool = False) -> dict[str, Any]:
    """Opens a document, spreadsheet, or presentation from a share."""
    if no_wake and asleep_by_words(path):
        raise_drive_asleep(path)
    parent, target, name = resolve_doc_path(path, principal, write=False)
    if not os.path.isdir(target) and not is_supported_name(name):
        raise ApiError(415, "This file type is not supported by native Docs.", "unsupported_doc_type")
    raw, st = _safe_read_regular(target)
    allow_latin1 = name.lower().endswith((".csv", ".tsv"))
    text = _decode_utf8(raw, allow_latin1=allow_latin1)
    kind = detect_kind(name)
    writable = _can_write(path, parent, target, principal)
    versions_count = _versions_count(target)
    record_recent(principal, path=target, name=name, kind=kind, size=st.st_size)
    return _build_doc_payload(target, name, kind, text, st, writable=writable, versions_count=versions_count)


def _prepare_save_text(
    kind: DocKind,
    name: str,
    *,
    content: str | None = None,
    rows: list[list[Any]] | None = None,
    sheets: list[dict[str, Any]] | None = None,
    active_sheet: int | None = None,
) -> tuple[str, bool]:
    if kind == "sheet" and sheets is not None:
        return serialize_sheet(rows or [], name, sheets=sheets, active_sheet=active_sheet or 0), False
    if kind == "sheet" and rows is not None:
        return serialize_sheet(rows, name), False
    if content is not None:
        return content, kind == "sheet"
    raise HTTPException(status_code=400, detail="Either content, rows, or sheets must be provided.")


def save_document(
    path: str,
    principal: AuthenticatedPrincipal,
    *,
    content: str | None = None,
    rows: list[list[Any]] | None = None,
    sheets: list[dict[str, Any]] | None = None,
    active_sheet: int | None = None,
    expected_etag: str | None = None,
    force: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Saves changes to a document with optimistic ETag conflict detection and atomic writes."""
    parent, target, name = resolve_doc_path(path, principal, write=True)
    kind = detect_kind(name)
    exists = os.path.exists(target)
    before_st: os.stat_result | None = None
    mode = 0o600
    if exists:
        _, before_st = _safe_read_regular(target)
        cur_etag = compute_etag(before_st)
        if not force and expected_etag is not None and expected_etag != cur_etag:
            raise ApiError(
                409,
                "Document changed on disk since you opened it.",
                "docs_conflict",
                extra={
                    "current_etag": cur_etag,
                    "current_mtime_ns": before_st.st_mtime_ns,
                    "current_size": before_st.st_size,
                },
            )
        mode = stat.S_IMODE(before_st.st_mode) or 0o600

    text, needs_sheet_parse = _prepare_save_text(
        kind,
        name,
        content=content,
        rows=rows,
        sheets=sheets,
        active_sheet=active_sheet,
    )
    raw = _encode_utf8(text)
    if needs_sheet_parse:
        parse_sheet(text, name)
    try:
        st = _atomic_write(parent, target, raw, mode, before_st)
    except OSError as exc:
        raise _map_write_os_error(exc, "save", name) from None

    _observe_write(target, principal)
    versions_count = _versions_count(target)
    record_recent(principal, path=target, name=name, kind=kind, size=st.st_size)
    payload = _build_doc_payload(target, name, kind, text, st, writable=True, versions_count=versions_count)
    return payload, exists


def save_as_document(
    folder: str,
    name: str,
    kind: DocKind,
    principal: AuthenticatedPrincipal,
    *,
    content: str | None = None,
    rows: list[list[Any]] | None = None,
    sheets: list[dict[str, Any]] | None = None,
    active_sheet: int | None = None,
    format_hint: str = "",
    overwrite: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Saves a copy of a document to a destination folder and filename with collision protection."""
    filename = ensure_extension(name, kind, format_hint=format_hint)
    folder_clean = str(folder or "").strip()
    if not folder_clean or "\x00" in folder_clean:
        raise HTTPException(status_code=400, detail="Destination folder is required.")
    raw_target = os.path.join(folder_clean, filename)
    parent, target, final_name = resolve_doc_path(raw_target, principal, write=True)
    exists = os.path.exists(target)
    before_st: os.stat_result | None = None
    mode = 0o600
    if exists:
        if not overwrite:
            raise ApiError(409, "A file with that name already exists.", "docs_exists")
        _, before_st = _safe_read_regular(target)
        mode = stat.S_IMODE(before_st.st_mode) or 0o600

    target_kind = detect_kind(final_name)
    text, needs_sheet_parse = _prepare_save_text(
        target_kind,
        final_name,
        content=content,
        rows=rows,
        sheets=sheets,
        active_sheet=active_sheet,
    )
    raw = _encode_utf8(text)
    if needs_sheet_parse:
        parse_sheet(text, final_name)
    try:
        st = _atomic_write(parent, target, raw, mode, before_st, noclobber=not overwrite)
    except OSError as exc:
        raise _map_write_os_error(exc, "save", final_name) from None

    _observe_write(target, principal)
    versions_count = _versions_count(target)
    record_recent(principal, path=target, name=final_name, kind=target_kind, size=st.st_size)
    payload = _build_doc_payload(
        target, final_name, target_kind, text, st, writable=True, versions_count=versions_count
    )
    return payload, exists


def rename_document(
    path: str,
    new_name: str,
    principal: AuthenticatedPrincipal,
) -> tuple[dict[str, Any], str]:
    """Renames a document in place without clobbering, validating name/kind/format and updating recents."""
    src_parent, src_target, src_name = resolve_doc_path(path, principal, write=True)
    raw, src_st = _safe_read_regular(src_target)
    text = _decode_utf8(raw)
    kind = detect_kind(src_name)
    fmt_hint = _format_hint_from_name(src_name)
    final_name = ensure_extension(new_name, kind, format_hint=fmt_hint)
    if kind == "sheet" and _sheet_subformat(final_name) != _sheet_subformat(src_name):
        raise HTTPException(status_code=400, detail="Cannot change spreadsheet format while renaming.")

    dst_raw = os.path.join(src_parent, final_name)
    _, dst_target, verified_name = resolve_doc_path(dst_raw, principal, write=True)
    if dst_target == src_target:
        versions_count = _versions_count(src_target)
        payload = _build_doc_payload(
            src_target, src_name, kind, text, src_st, writable=True, versions_count=versions_count
        )
        return payload, src_target

    if os.path.lexists(dst_target):
        raise ApiError(409, "A file with that name already exists.", "docs_exists")

    try:
        try:
            os.link(src_target, dst_target)
        except FileExistsError:
            raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
        except OSError as link_exc:
            if link_exc.errno == errno.EEXIST:
                raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
            if link_exc.errno in _LINK_FALLBACK_ERRNOS:
                if os.path.lexists(dst_target):
                    raise ApiError(409, "A file with that name already exists.", "docs_exists") from None
                os.rename(src_target, dst_target)
            else:
                raise
        else:
            try:
                os.unlink(src_target)
            except OSError:
                if os.path.lexists(dst_target):
                    try:
                        os.unlink(dst_target)
                    except OSError:
                        ignored("docs_suite.rename.rollback")
                raise
    except ApiError:
        raise
    except OSError as exc:
        raise _map_write_os_error(exc, "rename", verified_name) from None

    st = os.lstat(dst_target)
    new_kind = detect_kind(verified_name)
    _observe_rename(src_target, dst_target, principal)
    versions_count = _versions_count(dst_target)
    _update_recent_path(
        principal,
        src_target,
        new_path=dst_target,
        name=verified_name,
        kind=new_kind,
        size=st.st_size,
    )
    payload = _build_doc_payload(
        dst_target, verified_name, new_kind, text, st, writable=True, versions_count=versions_count
    )
    return payload, src_target


def _build_doc_payload(
    target: str,
    name: str,
    kind: DocKind,
    text: str,
    st: os.stat_result,
    *,
    writable: bool,
    versions_count: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": target,
        "name": name,
        "kind": kind,
        "content": text,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "etag": compute_etag(st),
        "writable": writable,
        "versions_count": versions_count,
        "sheet": None,
        "slides": None,
        "deck_theme": None,
    }
    if kind == "sheet":
        out["sheet"] = parse_sheet(text, name)
    elif kind == "deck":
        out["deck_theme"] = extract_deck_theme(text)
        out["slides"] = split_slides(text)
    return out


def _list_docker_containers() -> list[dict[str, Any]]:
    """Read-only Docker container listing. Zero socket or network calls in test mode."""
    if os.environ.get("TESTING") == "1" or os.environ.get("KIBOTO_TEST_MODE") == "1":
        return []
    try:
        status, data = docker_client.request("GET", "/containers/json?all=1", timeout=3.0)
        if status == 200 and isinstance(data, list):
            return [c for c in data if isinstance(c, dict)]
    except (docker_client.DockerError, OSError, RuntimeError, ValueError, TypeError):
        ignored("docs_suite.engine.docker")
    return []


def detect_office_engine() -> dict[str, Any]:
    """Detects whether Collabora Online, OnlyOffice, or Office suite is installed/running."""
    containers = _list_docker_containers()
    found: dict[str, Any] | None = None
    for c in containers:
        image = str(c.get("Image") or "").lower()
        names = [str(n).lstrip("/") for n in (c.get("Names") or []) if n]
        cname = names[0] if names else ""
        cname_low = cname.lower()
        raw_labels = c.get("Labels")
        labels: dict[str, Any] = raw_labels if isinstance(raw_labels, dict) else {}
        project = str(labels.get("com.docker.compose.project") or "").lower()
        running = str(c.get("State") or "").lower() == "running"

        engine: str | None = None
        label = ""
        if "collabora" in image or "collabora" in cname_low:
            engine = "collabora"
            label = "Collabora Online"
        elif "onlyoffice" in image or "onlyoffice" in cname_low:
            engine = "onlyoffice"
            label = "OnlyOffice"
        elif "office-suite" in cname_low or "office-suite" in project:
            engine = "office-suite"
            label = "Office suite (Nextcloud + Collabora)"

        if engine is not None:
            candidate = {
                "installed": True,
                "running": running,
                "engine": engine,
                "label": label,
                "container_name": cname,
            }
            if running:
                found = candidate
                break
            if found is None:
                found = candidate

    base: dict[str, Any] = {
        "installed": False,
        "running": False,
        "engine": None,
        "label": "",
        "container_name": "",
        "app_center_id": "office-suite",
        "supported_heavy_formats": list(HEAVY_OFFICE_EXTS),
    }
    if found is not None:
        base.update(found)
    return base
