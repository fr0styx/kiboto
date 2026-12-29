"""Native Docs hybrid office suite REST API (Wave 3: Docs app).

Provides zero-RAM native editing for Documents (.kdoc.md / .md / .txt), Formula Spreadsheets
(.ksheet.json / .csv / .tsv), and Markdown Presentations (.kdeck.md), plus starter templates,
in-app file lifecycle (rename / save-as / recent removal), and optional Collabora/OnlyOffice
container engine detection.

Security & spindown invariants:
- Real signed-in person sessions only (`refuse_unless_person`); guests are excluded (403).
- Every POST/PUT/DELETE route declares `dependencies=[Depends(require_scope(...))]`.
- `/status`, `/recent`, `DELETE /recent`, `/templates`, and `/engine` NEVER stat pool or share
  folders (zero HDD wakes).
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from email import policy as email_policy
from email.parser import BytesHeaderParser
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.api.files.common import changed, parent_of, record_activity
from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.errors import ApiError
from backend.ignored_errors import ignored
from backend.services import docs_office_import as office_imp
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


class TemplateItem(BaseModel):
    id: str
    kind: svc.DocKind
    title: str
    description: str = ""


class TemplatesResponse(BaseModel):
    status: str = "ok"
    items: list[TemplateItem] = Field(default_factory=list)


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
    default_folder: str = ""
    engine: EngineStatusResponse


class RecentDocsResponse(BaseModel):
    status: str = "ok"
    items: list[RecentDocItem] = Field(default_factory=list)


class RecentDeleteResponse(BaseModel):
    status: str = "ok"
    removed: bool = False


class CellFormat(BaseModel):
    num: svc.CellNumFormat | None = None
    bold: bool | None = None
    align: svc.CellAlign | None = None


class SheetTabPayload(BaseModel):
    name: str = Field(default="Sheet 1", min_length=1, max_length=64)
    rows: list[list[str]] = Field(default_factory=list)
    freeze_header: bool = False
    formats: dict[str, CellFormat] = Field(default_factory=dict)


class SheetPayload(BaseModel):
    format: Literal["ksheet", "csv", "tsv"] = "ksheet"
    delimiter: str = ","
    rows: list[list[str]] = Field(default_factory=list)
    sheets: list[SheetTabPayload] = Field(default_factory=list)
    active_sheet: int = 0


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
    deck_theme: svc.DeckTheme | None = None
    dirs: list[str] = Field(default_factory=list)


class DocCreateRequest(BaseModel):
    folder: str = Field(..., min_length=1, max_length=4096)
    name: str = Field(..., min_length=1, max_length=255)
    kind: svc.DocKind = "doc"
    format_hint: str = Field(default="", max_length=16)
    content: str | None = None
    blank: bool = False
    template_id: str | None = Field(default=None, max_length=64)


class DocSaveRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    content: str | None = None
    rows: list[list[str]] | None = None
    sheets: list[SheetTabPayload] | None = None
    active_sheet: int | None = None
    expected_etag: str | None = None
    force: bool = False


class DocSaveAsRequest(BaseModel):
    folder: str = Field(..., min_length=1, max_length=4096)
    name: str = Field(..., min_length=1, max_length=255)
    kind: svc.DocKind = "doc"
    format_hint: str = Field(default="", max_length=16)
    content: str | None = None
    rows: list[list[str]] | None = None
    sheets: list[SheetTabPayload] | None = None
    active_sheet: int | None = None
    overwrite: bool = False


class DocRenameRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    new_name: str = Field(..., min_length=1, max_length=255)


class ExportCsvRequest(BaseModel):
    name: str = Field(default="spreadsheet.csv", max_length=255)
    rows: list[list[str]] = Field(default_factory=list)
    delimiter: Literal[",", "\t", ";"] = ","
    sheet_name: str | None = Field(default=None, max_length=64)


class ExportCsvResponse(BaseModel):
    status: str = "ok"
    filename: str
    csv: str
    row_count: int
    col_count: int


class DocImportPathRequest(BaseModel):
    source_path: str = Field(..., min_length=1, max_length=4096)
    target_folder: str | None = Field(default=None, max_length=4096)
    target_name: str | None = Field(default=None, max_length=255)
    overwrite: bool = False
    no_wake: bool = False


class DocImportResponse(DocOpenResponse):
    imported_from: str = ""
    warnings: list[str] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


def _person_or_403(principal: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
    refuse_unless_person(principal)
    role = str(principal.role_id or "").lower()
    uid = svc.user_key(principal)
    if not uid or role == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Docs.")
    return principal


def _dump_sheets(sheets: list[SheetTabPayload] | None) -> list[dict[str, Any]] | None:
    if sheets is None:
        return None
    return [tab.model_dump(exclude_none=True) for tab in sheets]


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
        default_folder=svc.default_documents_folder(principal),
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
        template_id=req.template_id,
    )
    record_activity("new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _open_sync(path: str, principal: AuthenticatedPrincipal, *, no_wake: bool = False) -> DocOpenResponse:
    doc = svc.open_document(path, principal, no_wake=no_wake)
    return DocOpenResponse(status="ok", **doc)


def _save_sync(req: DocSaveRequest, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc, existed = svc.save_document(
        req.path,
        principal,
        content=req.content,
        rows=req.rows,
        sheets=_dump_sheets(req.sheets),
        active_sheet=req.active_sheet,
        expected_etag=req.expected_etag,
        force=req.force,
    )
    record_activity("write" if existed else "new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _save_as_sync(req: DocSaveAsRequest, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc, existed = svc.save_as_document(
        req.folder,
        req.name,
        req.kind,
        principal,
        content=req.content,
        rows=req.rows,
        sheets=_dump_sheets(req.sheets),
        active_sheet=req.active_sheet,
        format_hint=req.format_hint,
        overwrite=req.overwrite,
    )
    record_activity("write" if existed else "new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _rename_sync(req: DocRenameRequest, principal: AuthenticatedPrincipal) -> DocOpenResponse:
    doc, old_path = svc.rename_document(req.path, req.new_name, principal)
    if doc["path"] != old_path:
        record_activity("rename", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocOpenResponse(status="ok", dirs=dirs, **doc)


def _sanitize_export_segment(raw: str, max_len: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", raw)
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    return cleaned.strip(" ._")[:max_len].strip(" ._")


def _export_csv_sync(req: ExportCsvRequest) -> ExportCsvResponse:
    raw_name = (req.name or "spreadsheet").replace("\\", "/").strip()
    base = os.path.basename(raw_name) or "spreadsheet"
    for ext in (".ksheet.json", ".tsv", ".csv"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    safe_base = _sanitize_export_segment(base, 80) or "spreadsheet"
    sheet_suffix = ""
    if req.sheet_name:
        safe_sheet = _sanitize_export_segment(req.sheet_name.replace("\\", "/").strip(), 40)
        if safe_sheet:
            sheet_suffix = f"-{safe_sheet}"
    out_ext = ".tsv" if req.delimiter == "\t" else ".csv"
    filename = f"{safe_base}{sheet_suffix}{out_ext}"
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


@router.get("/templates", response_model=TemplatesResponse)
async def get_docs_templates(
    kind: svc.DocKind | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TemplatesResponse:
    """Returns the static starter template registry without touching storage drives."""
    _person_or_403(principal)
    items = svc.list_templates(kind)
    return TemplatesResponse(status="ok", items=[TemplateItem(**i) for i in items])


@router.get("/recent", response_model=RecentDocsResponse)
async def get_docs_recent(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> RecentDocsResponse:
    """Returns the signed-in user's recent documents from system disk without waking storage drives."""
    _person_or_403(principal)
    items = await asyncio.to_thread(svc.list_recent, principal)
    return RecentDocsResponse(status="ok", items=[RecentDocItem(**i) for i in items])


@router.delete("/recent", dependencies=[EXPORT_READ], response_model=RecentDeleteResponse)
async def delete_docs_recent(
    path: str = Query(..., min_length=1, max_length=4096),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> RecentDeleteResponse:
    """Removes an entry from the signed-in user's recent list without waking storage drives."""
    _person_or_403(principal)
    removed = await asyncio.to_thread(svc.remove_recent, principal, path)
    return RecentDeleteResponse(status="ok", removed=removed)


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
    no_wake: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Opens a native Document, Spreadsheet, or Presentation from a user share."""
    _person_or_403(principal)
    return await asyncio.to_thread(_open_sync, path, principal, no_wake=no_wake)


@router.put("/save", dependencies=[WRITE], response_model=DocOpenResponse)
async def put_docs_save(
    req: DocSaveRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Atomically saves a native Document, Spreadsheet, or Presentation with ETag conflict checks."""
    _person_or_403(principal)
    return await asyncio.to_thread(_save_sync, req, principal)


@router.post("/save-as", dependencies=[WRITE], response_model=DocOpenResponse)
async def post_docs_save_as(
    req: DocSaveAsRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Saves a copy of a document to a new path with 409 collision protection."""
    _person_or_403(principal)
    return await asyncio.to_thread(_save_as_sync, req, principal)


@router.post("/rename", dependencies=[WRITE], response_model=DocOpenResponse)
async def post_docs_rename(
    req: DocRenameRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocOpenResponse:
    """Renames a native Docs file in place and updates the user's recent list."""
    _person_or_403(principal)
    return await asyncio.to_thread(_rename_sync, req, principal)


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


_IMPORT_MULTIPART_OVERHEAD = 256 * 1024
_MAX_PART_HEADER_BYTES = 16 * 1024
_MAX_FIELD_BYTES = 8 * 1024
_TRUTHY_STRS = frozenset({"1", "true", "yes", "on"})


def _extract_multipart_boundary(content_type: str) -> bytes:
    header_bytes = f"Content-Type: {content_type}\r\n\r\n".encode("latin-1", errors="ignore")
    msg = BytesHeaderParser(policy=email_policy.default).parsebytes(header_bytes)
    if msg.get_content_type().lower() != "multipart/form-data":
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")
    boundary = msg.get_param("boundary")
    if not isinstance(boundary, str) or not boundary.strip():
        raise HTTPException(status_code=400, detail="Missing multipart boundary.")
    return boundary.strip().encode("latin-1", errors="ignore")


class _OfficeMultipartParser:
    """Incremental multipart/form-data parser that streams the uploaded file directly to disk."""

    def __init__(self, boundary: bytes, out_fh: Any) -> None:
        self._delim = b"--" + boundary
        self._out_fh = out_fh
        self.file_seen = False
        self.file_name = ""
        self.file_bytes = 0
        self.fields: dict[str, str] = {}
        self._state = "preamble"
        self._buf = bytearray()
        self._cur_field = ""
        self._cur_is_file = False
        self._cur_field_buf = bytearray()

    def _flush_body(self, data: bytes | bytearray) -> None:
        if not data:
            return
        if self._cur_is_file:
            self.file_bytes += len(data)
            if self.file_bytes > office_imp.MAX_OFFICE_INPUT_BYTES:
                raise ApiError(413, "Office file exceeds the 25 MB import limit.", "file_too_large")
            self._out_fh.write(data)
        elif self._cur_field in ("folder", "name", "overwrite"):
            if len(self._cur_field_buf) + len(data) > _MAX_FIELD_BYTES:
                raise HTTPException(status_code=400, detail="Multipart form field is too large.")
            self._cur_field_buf.extend(data)

    def _finish_part(self) -> None:
        if not self._cur_is_file and self._cur_field in ("folder", "name", "overwrite"):
            self.fields[self._cur_field] = self._cur_field_buf.decode("utf-8", errors="ignore").strip()
            self._cur_field_buf.clear()

    def _consume_after_delim(self, pos: int) -> bool:
        after = pos + len(self._delim)
        if len(self._buf) < after + 2:
            return False
        tail2 = bytes(self._buf[after : after + 2])
        if tail2 == b"--":
            del self._buf[: after + 2]
            self._state = "done"
            return True
        if tail2 == b"\r\n":
            del self._buf[: after + 2]
            self._state = "headers"
            return True
        if tail2[:1] == b"\n":
            del self._buf[: after + 1]
            self._state = "headers"
            return True
        raise HTTPException(status_code=400, detail="Malformed multipart boundary.")

    def _parse_headers(self) -> bool:
        sep_len = 4
        hdr_end = self._buf.find(b"\r\n\r\n")
        if hdr_end < 0:
            hdr_end = self._buf.find(b"\n\n")
            sep_len = 2
        if hdr_end < 0:
            if len(self._buf) > _MAX_PART_HEADER_BYTES:
                raise HTTPException(status_code=400, detail="Multipart part headers are too large.")
            return False
        raw_hdr = bytes(self._buf[:hdr_end]) + b"\r\n\r\n"
        del self._buf[: hdr_end + sep_len]
        hdr_msg = BytesHeaderParser(policy=email_policy.default).parsebytes(raw_hdr)
        part_name = str(hdr_msg.get_param("name", header="content-disposition") or "").strip()
        self._cur_field = part_name
        self._cur_field_buf.clear()
        if part_name == "file" and not self.file_seen:
            self._cur_is_file = True
            self.file_seen = True
            self.file_name = str(hdr_msg.get_filename() or "").strip()
        else:
            self._cur_is_file = False
        self._state = "body"
        return True

    def feed(self, chunk: bytes) -> None:
        if self._state == "done":
            return
        self._buf.extend(chunk)
        while self._state != "done":
            if self._state == "preamble":
                idx = self._buf.find(self._delim)
                if idx < 0:
                    keep = len(self._delim) + 4
                    if len(self._buf) > keep:
                        del self._buf[:-keep]
                    break
                if not self._consume_after_delim(idx):
                    break
            elif self._state == "headers":
                if not self._parse_headers():
                    break
            else:
                idx = self._buf.find(self._delim)
                if idx >= 0:
                    body_end = idx
                    if body_end >= 2 and self._buf[body_end - 2 : body_end] == b"\r\n":
                        body_end -= 2
                    elif body_end >= 1 and self._buf[body_end - 1 : body_end] == b"\n":
                        body_end -= 1
                    self._flush_body(self._buf[:body_end])
                    self._finish_part()
                    if not self._consume_after_delim(idx):
                        del self._buf[:idx]
                        self._state = "preamble"
                        break
                else:
                    keep = len(self._delim) + 4
                    if len(self._buf) > keep:
                        self._flush_body(self._buf[:-keep])
                        del self._buf[:-keep]
                    break


async def _stream_office_multipart(
    request: Request,
    *,
    default_folder: str | None,
    default_name: str | None,
    default_overwrite: bool,
) -> tuple[str, str, str, str | None, bool]:
    """Streams a multipart/form-data Office upload directly to a bounded temp file without RAM buffering."""
    ctype = str(request.headers.get("content-type") or "")
    boundary = _extract_multipart_boundary(ctype)
    max_total = office_imp.MAX_OFFICE_INPUT_BYTES + _IMPORT_MULTIPART_OVERHEAD
    cl_raw = str(request.headers.get("content-length") or "").strip()
    if cl_raw.isdigit() and int(cl_raw) > max_total:
        raise ApiError(413, "Office file exceeds the 25 MB import limit.", "file_too_large")

    tmp_fd, tmp_path = tempfile.mkstemp(prefix="kiboto-office-", suffix=".bin")
    tmp_fh = os.fdopen(tmp_fd, "wb")
    parser = _OfficeMultipartParser(boundary, tmp_fh)
    total_bytes = 0
    succeeded = False
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            total_bytes += len(chunk)
            if total_bytes > max_total:
                raise ApiError(413, "Office file exceeds the 25 MB import limit.", "file_too_large")
            parser.feed(chunk)
        tmp_fh.flush()
        if parser._state != "done":
            raise HTTPException(status_code=400, detail="Incomplete multipart upload.")
        if not parser.file_seen or parser.file_bytes == 0:
            raise HTTPException(status_code=400, detail="An Office file upload is required.")
        succeeded = True
    finally:
        try:
            tmp_fh.close()
        except OSError:
            ignored("docs_app.import.close_tmp")
        if not succeeded:
            try:
                os.unlink(tmp_path)
            except OSError:
                ignored("docs_app.import.unlink_tmp")

    folder = parser.fields.get("folder") or (default_folder or "").strip()
    target_name = parser.fields.get("name") or (default_name.strip() if default_name else None)
    if "overwrite" in parser.fields:
        overwrite = parser.fields["overwrite"].lower() in _TRUTHY_STRS
    else:
        overwrite = default_overwrite
    return tmp_path, parser.file_name, folder, target_name, overwrite


def _import_file_sync(
    tmp_path: str,
    source_name: str,
    folder: str,
    target_name: str | None,
    overwrite: bool,
    principal: AuthenticatedPrincipal,
) -> DocImportResponse:
    doc, existed, warnings, stats = office_imp.import_office_from_file(
        tmp_path,
        source_name,
        folder,
        principal,
        target_name=target_name,
        overwrite=overwrite,
    )
    record_activity("write" if existed else "new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocImportResponse(
        status="ok",
        dirs=dirs,
        imported_from=source_name,
        warnings=warnings,
        stats=stats,
        **doc,
    )


def _import_path_sync(req: DocImportPathRequest, principal: AuthenticatedPrincipal) -> DocImportResponse:
    doc, existed, imported_from, warnings, stats = office_imp.import_office_from_path(
        req.source_path,
        principal,
        target_folder=req.target_folder,
        target_name=req.target_name,
        overwrite=req.overwrite,
        no_wake=req.no_wake,
    )
    record_activity("write" if existed else "new_file", doc["path"], principal)
    dirs = changed([parent_of(doc["path"])], principal)
    return DocImportResponse(
        status="ok",
        dirs=dirs,
        imported_from=imported_from,
        warnings=warnings,
        stats=stats,
        **doc,
    )


@router.post("/import", dependencies=[WRITE], response_model=DocImportResponse)
async def post_docs_import(
    request: Request,
    folder: str | None = Query(default=None, max_length=4096),
    name: str | None = Query(default=None, max_length=255),
    overwrite: bool = Query(default=False),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocImportResponse:
    """Streams an uploaded Office file (.docx/.xlsx/.pptx/.odt/.ods/.odp) and converts it into a native Docs file."""
    _person_or_403(principal)
    tmp_path, source_name, dest_folder, target_name, do_overwrite = await _stream_office_multipart(
        request,
        default_folder=folder,
        default_name=name,
        default_overwrite=overwrite,
    )
    try:
        return await asyncio.to_thread(
            _import_file_sync,
            tmp_path,
            source_name,
            dest_folder,
            target_name,
            do_overwrite,
            principal,
        )
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            ignored("docs_app.import.cleanup")


@router.post("/import-path", dependencies=[WRITE], response_model=DocImportResponse)
async def post_docs_import_path(
    req: DocImportPathRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DocImportResponse:
    """Imports an existing Office file from a share into a native Docs file beside it without altering the original."""
    _person_or_403(principal)
    return await asyncio.to_thread(_import_path_sync, req, principal)
