"""Native Docs hybrid office suite REST API (Wave 3: Docs app).

Provides zero-RAM native editing for Documents (.kdoc.md / .md / .txt), Formula Spreadsheets
(.ksheet.json / .csv / .tsv), and Markdown Presentations (.kdeck.md), plus read-only optional
Collabora/OnlyOffice container engine detection.

Security & spindown invariants:
- Real signed-in person sessions only (`refuse_unless_person`); guests are excluded (403).
- Every POST/PUT/DELETE route declares `dependencies=[Depends(require_scope("system:config", "shares:user_write"))]`.
- `/status`, `/recent`, and `/engine` NEVER stat pool or share folders (zero HDD wakes).
"""

from __future__ import annotations

import asyncio
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.api.files.common import changed, parent_of, record_activity
from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.services import docs_suite as svc

router = APIRouter(prefix="/docs", tags=["Docs"])

WRITE = Depends(require_scope(*svc.WRITE_SCOPES))
EXPORT_READ = Depends(require_scope("shares:read", "storage:read", "system:view", *svc.WRITE_SCOPES))


class RecentDocItem(BaseModel):
    path: str
    name: str
    kind: svc.DocKind
    size: int = 0
    updated_at: float = 0.0


class EngineStatusResponse(BaseModel):
    installed: bool = False
    running: bool = False
    engine: str | None = None
    label: str = ""
    container_name: str = ""
    app_center_id: str = "office-suite"
    supported_heavy_formats: list[str] = Field(default_factory=list)


class DocsStatusResponse(BaseModel):
    status: str = "ok"
    formats: list[str] = Field(default_factory=lambda: ["doc", "sheet", "deck"])
    extensions: dict[str, list[str]] = Field(default_factory=dict)
    max_bytes: int = svc.MAX_DOC_BYTES
    recent_count: int = 0
    engine: EngineStatusResponse


class RecentDocsResponse(BaseModel):
    status: str = "ok"
    items: list[RecentDocItem] = Field(default_factory=list)


class SheetPayload(BaseModel):
    format: Literal["ksheet", "csv", "tsv"] = "ksheet"
    delimiter: str = ","
    rows: list[list[str]] = Field(default_factory=list)


class DocOpenResponse(BaseModel):
    status: str = "ok"
    path: str
    name: str
    kind: svc.DocKind
    content: str
    size: int
    mtime_ns: int
    etag: str
    writable: bool
    versions_count: int = 0
    sheet: SheetPayload | None = None
    slides: list[str] | None = None
    dirs: list[str] = Field(default_factory=list)


class DocCreateRequest(BaseModel):
    folder: str = Field(..., min_length=1, max_length=4096)
    name: str = Field(..., min_length=1, max_length=255)
    kind: svc.DocKind = "doc"
    format_hint: str = Field(default="", max_length=16)
    content: str | None = None
    blank: bool = False


class DocSaveRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    content: str | None = None
    rows: list[list[str]] | None = None
    expected_etag: str | None = None
    force: bool = False


class ExportCsvRequest(BaseModel):
    name: str = Field(default="spreadsheet.csv", max_length=255)
    rows: list[list[str]] = Field(default_factory=list)
    delimiter: Literal[",", "\t", ";"] = ","


class ExportCsvResponse(BaseModel):
    status: str = "ok"
    filename: str
    csv: str
    row_count: int
    col_count: int


def _person_or_403(principal: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
    refuse_unless_person(principal)
    role = str(principal.role_id or "").lower()
    uid = svc.user_key(principal)
    if not uid or role == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Docs.")
    return principal


def _status_sync(principal: AuthenticatedPrincipal) -> DocsStatusResponse:
    recent = svc.list_recent(principal)
    engine = svc.detect_office_engine()
    return DocsStatusResponse(
        status="ok",
        formats=["doc", "sheet", "deck"],
        extensions={
            "doc": list(svc.DOC_EXTS),
            "sheet": list(svc.SHEET_EXTS),
            "deck": list(svc.DECK_EXTS),
        },
        max_bytes=svc.MAX_DOC_BYTES,
        recent_count=len(recent),
        engine=EngineStatusResponse(**engine),
    )


def _create_sync(req: DocCreateRequest, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc = svc.create_document(
        req.folder,
        req.name,
        req.kind,
        principal,
        content=req.content,
        format_hint=req.format_hint,
        blank=req.blank,
    )
    record_activity("new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _open_sync(path: str, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc = svc.open_document(path, principal)
    return DocOpenResponse(status="ok", **doc)


def _save_sync(req: DocSaveRequest, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc, existed = svc.save_document(
        req.path,
        principal,
        content=req.content,
        rows=req.rows,
        expected_etag=req.expected_etag,
        force=req.force,
    )
    record_activity("write" if existed else "new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _export_csv_sync(req: ExportCsvRequest) -> ExportCsvResponse:
    base = os.path.basename((req.name or "spreadsheet").strip()) or "spreadsheet"
    for ext in (".ksheet.json", ".tsv", ".csv"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    out_ext = ".tsv" if req.delimiter == "\t" else ".csv"
    filename = f"{base or 'spreadsheet'}{out_ext}"
    norm = svc.normalize_sheet_rows(req.rows) if req.rows else [[""]]
    csv_text = svc.serialize_sheet(norm, filename, delimiter=req.delimiter, sanitize_formulas=True)
    return ExportCsvResponse(
        status="ok",
        filename=filename,
        csv=csv_text,
        row_count=len(norm),
        col_count=len(norm[0]) if norm else 0,
    )


@router.get("/status", response_model=DocsStatusResponse)
async def get_docs_status(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocsStatusResponse:
    """Returns native Docs capabilities, recent count, and optional office engine state."""
    _person_or_403(principal)
    return await asyncio.to_thread(_status_sync, principal)


@router.get("/recent", response_model=RecentDocsResponse)
async def get_docs_recent(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> RecentDocsResponse:
    """Returns the signed-in user's recent documents from system disk without waking storage drives."""
    _person_or_403(principal)
    items = await asyncio.to_thread(svc.list_recent, principal)
    return RecentDocsResponse(status="ok", items=[RecentDocItem(**i) for i in items])


@router.post("/create", dependencies=[WRITE], response_model=DocOpenResponse)
async def post_docs_create(
    req: DocCreateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Creates a new native Document, Spreadsheet, or Presentation inside a user share."""
    _person_or_403(principal)
    return await asyncio.to_thread(_create_sync, req, principal)


@router.get("/open", response_model=DocOpenResponse)
async def get_docs_open(
    path: str = Query(..., min_length=1, max_length=4096),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Opens a native Document, Spreadsheet, or Presentation from a user share."""
    _person_or_403(principal)
    return await asyncio.to_thread(_open_sync, path, principal)


@router.put("/save", dependencies=[WRITE], response_model=DocOpenResponse)
async def put_docs_save(
    req: DocSaveRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Atomically saves a native Document, Spreadsheet, or Presentation with ETag conflict checks."""
    _person_or_403(principal)
    return await asyncio.to_thread(_save_sync, req, principal)


@router.post("/export-csv", dependencies=[EXPORT_READ], response_model=ExportCsvResponse)
async def post_docs_export_csv(
    req: ExportCsvRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> ExportCsvResponse:
    """Exports a spreadsheet grid to RFC 4180 CSV or TSV text."""
    _person_or_403(principal)
    return await asyncio.to_thread(_export_csv_sync, req)


@router.get("/engine", response_model=EngineStatusResponse)
async def get_docs_engine(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> EngineStatusResponse:
    """Checks whether an optional heavy office engine (Collabora/OnlyOffice) is installed or running."""
    _person_or_403(principal)
    info = await asyncio.to_thread(svc.detect_office_engine)
    return EngineStatusResponse(**info)
