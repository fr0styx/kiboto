"""Native Papers REST API (Wave 2: household paperwork inbox, filing, rules, views, summary, export, PDF tools).

Storage & privacy invariants:
- Metadata, OCR text, tags, custom fields, ASN, SHA-256 hashes, rules, saved views,
  expiry dates, and FTS5 search live in `DATA_DIR/papers.db` (WAL mode on the system disk —
  zero storage-pool/HDD wakes on browse/search/summary/duplicate-check/CSV-export/metadata-only-rules).
- Uploaded/filed binaries live in `DATA_DIR/papers_inbox` (0o600) until filed into the Files share
  (`Papers/<YYYY>/<Category>/<safe_filename>`) via `resolve_within` + `owned`.
- Signed-in people only (`refuse_unless_person`); guests excluded (403); personal papers
  strictly isolated per `user_id`; kids read-only on `household` scope.
- Never logs document titles, senders, amounts, notes, OCR text, rule match strings, or custom field values.
"""

from __future__ import annotations

import asyncio
import os
from email import policy as email_policy
from email.parser import BytesParser
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.errors import ApiError
from backend.ignored_errors import ignored
from backend.services import calendar_store as cs
from backend.services import papers_mail
from backend.services import papers_processor as proc
from backend.services import papers_store as store

router = APIRouter(prefix="/papers", tags=["Papers"])

WRITE = Depends(require_scope("system:config", "shares:user_write"))

ViewName = Literal["inbox", "filed", "expiring", "all"]
ScopeFilter = Literal["personal", "household", "all"]
ScopeValue = Literal["personal", "household"]
RuleField = Literal["any", "title", "sender", "filename", "ocr_text"]
RuleMode = Literal["contains", "all_words", "any_word", "exact"]
RuleScope = Literal["", "personal", "household"]
SortField = Literal["", "updated", "doc_date", "amount", "expiry_date", "title", "asn"]
SortOrder = Literal["asc", "desc"]
BulkAction = Literal["file", "update", "tag_add", "tag_remove", "delete"]

_MULTIPART_OVERHEAD = 256 * 1024


class PaperSettingsUpdate(BaseModel):
    auto_file_enabled: bool | None = None
    auto_file_threshold: float | None = Field(default=None, ge=0.5, le=1.0)
    default_scope: ScopeValue | None = None
    share_root: str | None = Field(default=None, max_length=512)


class PaperMetadataUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    sender: str | None = Field(default=None, max_length=120)
    doc_date: str | None = Field(default=None, max_length=32)
    amount: float | None = Field(default=None, ge=0.0)
    currency: str | None = Field(default=None, max_length=8)
    category: str | None = Field(default=None, max_length=64)
    expiry_date: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=8000)
    scope: ScopeValue | None = None
    asn: int | None = Field(default=None, ge=1, le=9_999_999)
    custom_fields: dict[str, str] | None = None
    ocr_text: str | None = Field(default=None, max_length=120_000)


class PaperRuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=10_000)
    match_field: RuleField = "any"
    match_mode: RuleMode = "contains"
    match_text: str = Field(..., min_length=1, max_length=200)
    set_sender: str = Field(default="", max_length=120)
    set_category: str = Field(default="", max_length=64)
    add_tags: list[str] = Field(default_factory=list, max_length=20)
    set_scope: RuleScope = ""
    auto_file: bool = False


class PaperRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=10_000)
    match_field: RuleField | None = None
    match_mode: RuleMode | None = None
    match_text: str | None = Field(default=None, min_length=1, max_length=200)
    set_sender: str | None = Field(default=None, max_length=120)
    set_category: str | None = Field(default=None, max_length=64)
    add_tags: list[str] | None = Field(default=None, max_length=20)
    set_scope: RuleScope | None = None
    auto_file: bool | None = None


class PaperViewCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    filters: dict[str, Any] = Field(default_factory=dict)


class PaperBulkRequest(BaseModel):
    paper_ids: list[str] = Field(..., min_length=1, max_length=100)
    action: BulkAction
    category: str | None = Field(default=None, max_length=64)
    sender: str | None = Field(default=None, max_length=120)
    scope: ScopeValue | None = None
    tags: list[str] | None = Field(default=None, max_length=20)


class PaperExportZipRequest(BaseModel):
    paper_ids: list[str] = Field(..., min_length=1, max_length=100)


class PaperReprocessRequest(BaseModel):
    reread_file: bool = False


class PaperOcrRequest(BaseModel):
    force: bool = False
    max_pages: int = Field(default=12, ge=1, le=24)
    reextract_meta: bool = True
    no_wake: bool = False


class PaperRotateRequest(BaseModel):
    angle: Literal[90, 180, 270] = 90


class PaperImportFileRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    scope: ScopeValue = "personal"
    allow_duplicate: bool = False


class PaperMergeRequest(BaseModel):
    paper_ids: list[str] = Field(..., min_length=2, max_length=20)
    title: str = Field(default="Merged document", min_length=1, max_length=160)
    scope: ScopeValue = "personal"


class PaperSplitRequest(BaseModel):
    pages: str = Field(..., min_length=1, max_length=120)
    title: str = Field(default="", max_length=160)


def _who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    refuse_unless_person(principal)
    who = cs.who_of(principal)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Papers.")
    return who


def _map_err(exc: store.PapersError) -> HTTPException | ApiError:
    if exc.extra is not None:
        return ApiError(exc.status, exc.detail, error=exc.error or "conflict", extra=exc.extra)
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _unlink_quiet(path: str) -> None:
    try:
        if path and os.path.lexists(path) and not os.path.islink(path):
            os.unlink(path)
    except OSError:
        ignored("papers.export_zip.unlink")


class _TempFileResponse(FileResponse):
    """FileResponse subclass that guarantees temp file deletion even if streaming raises or disconnects."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            _unlink_quiet(str(self.path))


def _parse_bool_flag(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_multipart_upload(
    content_type: str,
    raw_body: bytes,
    default_scope: str,
    default_title: str,
    default_allow_dup: bool = False,
) -> tuple[str, bytes, str, str, str, bool]:
    """Parses a multipart/form-data upload using Python stdlib (no python-multipart dependency)."""
    header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="ignore")
    msg = BytesParser(policy=email_policy.default).parsebytes(header_block + raw_body)
    if not msg.is_multipart():
        raise HTTPException(status_code=400, detail="Invalid multipart upload.")
    filename = ""
    file_bytes = b""
    file_mime = ""
    scope = default_scope
    title = default_title
    allow_dup = default_allow_dup
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name == "file":
            filename = str(part.get_filename() or "")
            payload = part.get_payload(decode=True)
            file_bytes = payload if isinstance(payload, bytes) else b""
            file_mime = str(part.get_content_type() or "")
        elif name == "scope":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                scope = payload.decode("utf-8", errors="ignore").strip() or default_scope
        elif name == "title":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                title = payload.decode("utf-8", errors="ignore").strip()
        elif name == "allow_duplicate":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                allow_dup = allow_dup or _parse_bool_flag(payload.decode("utf-8", errors="ignore"))
    return filename, file_bytes, file_mime, scope, title, allow_dup


# --- Settings -------------------------------------------------------------------------------------


@router.get("/settings")
async def get_papers_settings(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns the signed-in person's Papers preferences and capabilities."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return store.get_settings(who)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/settings", dependencies=[WRITE])
async def put_papers_settings(
    req: PaperSettingsUpdate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates Papers settings such as auto-file high-confidence toggle."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return store.update_settings(
                who,
                principal=principal,
                auto_file_enabled=req.auto_file_enabled,
                auto_file_threshold=req.auto_file_threshold,
                default_scope=req.default_scope,
                share_root=req.share_root,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


# --- Auto-Matching Rules --------------------------------------------------------------------------


@router.get("/rules")
async def list_paper_rules(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists the signed-in person's auto-matching filing rules."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"rules": store.list_rules(who)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/rules", status_code=201, dependencies=[WRITE])
async def create_paper_rule(
    req: PaperRuleCreate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates an auto-matching filing rule."""
    who = _who_or_403(principal)
    data = req.model_dump()

    def _run() -> dict[str, Any]:
        try:
            return {"rule": store.create_rule(who, data)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/rules/apply", dependencies=[WRITE])
async def apply_paper_rules(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, int]:
    """Runs enabled auto-matching rules against writable inbox papers."""
    who = _who_or_403(principal)

    def _run() -> dict[str, int]:
        try:
            return store.apply_rules_to_inbox(who, principal=principal)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/rules/{rule_id}", dependencies=[WRITE])
async def update_paper_rule(
    rule_id: str,
    req: PaperRuleUpdate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates an existing auto-matching filing rule."""
    who = _who_or_403(principal)
    data = req.model_dump(exclude_unset=True)

    def _run() -> dict[str, Any]:
        try:
            return {"rule": store.update_rule(who, rule_id, data)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/rules/{rule_id}", dependencies=[WRITE])
async def delete_paper_rule(
    rule_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes an auto-matching filing rule."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            store.delete_rule(who, rule_id)
            return {"status": "ok"}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


# --- Saved Smart Views ----------------------------------------------------------------------------


@router.get("/views")
async def list_paper_views(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists the signed-in person's saved smart views."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"views": store.list_views(who)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/views", status_code=201, dependencies=[WRITE])
async def create_paper_view(
    req: PaperViewCreate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates a saved smart view capturing active filters and sort order."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"view": store.create_view(who, req.name, req.filters)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/views/{view_id}", dependencies=[WRITE])
async def delete_paper_view(
    view_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes a saved smart view."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            store.delete_view(who, view_id)
            return {"status": "ok"}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


# --- Spending & Tax Summary -----------------------------------------------------------------------


@router.get("/summary")
async def get_papers_summary(
    year: Annotated[str, Query(max_length=8)] = "",
    scope: ScopeFilter = "all",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns per-currency spending & tax summary directly from SQLite without waking drives."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return store.get_summary(who, year=year, scope=scope)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


# --- Bulk Actions & Exports -----------------------------------------------------------------------


@router.post("/bulk", dependencies=[WRITE])
async def bulk_papers(
    req: PaperBulkRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Applies a bulk action (file, update, tag_add, tag_remove, delete) to up to 100 papers."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return store.bulk_papers(
                who,
                req.paper_ids,
                req.action,
                category=req.category,
                sender=req.sender,
                scope=req.scope,
                tags=req.tags,
                principal=principal,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/export.csv")
async def export_papers_csv(
    view: ViewName = "all",
    scope: ScopeFilter = "all",
    category: Annotated[str, Query(max_length=64)] = "",
    year: Annotated[str, Query(max_length=8)] = "",
    tag: Annotated[str, Query(max_length=64)] = "",
    sender: Annotated[str, Query(max_length=120)] = "",
    has_amount: Annotated[bool | None, Query()] = None,
    duplicates_only: Annotated[bool, Query()] = False,
    q: Annotated[str, Query(max_length=256)] = "",
    expiring_days: Annotated[int, Query(ge=1, le=3650)] = 90,
    sort: SortField = "",
    order: SortOrder = "desc",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Exports filtered papers metadata as a spreadsheet-safe CSV directly from SQLite (zero HDD wakes)."""
    who = _who_or_403(principal)

    def _run() -> str:
        try:
            return store.export_papers_csv(
                who,
                view=view,
                scope=scope,
                category=category,
                year=year,
                tag=tag,
                sender=sender,
                has_amount=has_amount,
                duplicates_only=duplicates_only,
                q=q,
                expiring_days=expiring_days,
                sort=sort,
                order=order,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    csv_text = await asyncio.to_thread(_run)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="kiboto-papers-export.csv"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/export.zip")
async def export_papers_zip(
    req: PaperExportZipRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> FileResponse:
    """Exports up to 100 readable papers (max 200 MB) as a ZIP with index.csv and YYYY/Category/ layout."""
    who = _who_or_403(principal)

    def _run() -> str:
        try:
            return store.export_papers_zip(who, req.paper_ids, principal=principal)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    tmp_zip = await asyncio.to_thread(_run)
    resp = None
    try:
        resp = _TempFileResponse(
            path=tmp_zip,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="kiboto-papers-export.zip"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            },
        )
        return resp
    finally:
        if resp is None:
            _unlink_quiet(tmp_zip)


# --- Listing, Upload & Merge ----------------------------------------------------------------------


@router.get("")
async def list_papers(
    view: ViewName = "all",
    scope: ScopeFilter = "all",
    category: Annotated[str, Query(max_length=64)] = "",
    year: Annotated[str, Query(max_length=8)] = "",
    tag: Annotated[str, Query(max_length=64)] = "",
    sender: Annotated[str, Query(max_length=120)] = "",
    has_amount: Annotated[bool | None, Query()] = None,
    duplicates_only: Annotated[bool, Query()] = False,
    q: Annotated[str, Query(max_length=256)] = "",
    expiring_days: Annotated[int, Query(ge=1, le=3650)] = 90,
    sort: SortField = "",
    order: SortOrder = "desc",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists and searches papers from the system-disk SQLite/FTS5 index without waking drives."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            listed = store.list_papers(
                who,
                view=view,
                scope=scope,
                category=category,
                year=year,
                tag=tag,
                sender=sender,
                has_amount=has_amount,
                duplicates_only=duplicates_only,
                q=q,
                expiring_days=expiring_days,
                sort=sort,
                order=order,
                limit=limit,
                offset=offset,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc
        return {**listed, "mail_paused": papers_mail.paused_count(who.uid)}  # mailboxes that stopped (later-papers)

    return await asyncio.to_thread(_run)


@router.post("/upload", status_code=201, dependencies=[WRITE])
async def upload_paper(
    request: Request,
    filename: Annotated[str, Query(max_length=256)] = "",
    scope: Annotated[ScopeValue, Query()] = "personal",
    title: Annotated[str, Query(max_length=160)] = "",
    allow_duplicate: Annotated[bool, Query()] = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Uploads a document (multipart/form-data or raw body, up to 25 MB), checks SHA-256 duplicates, extracts metadata, runs rules, and optionally auto-files."""
    who = _who_or_403(principal)
    ctype = str(request.headers.get("content-type") or "")
    is_multipart = ctype.lower().startswith("multipart/form-data")
    limit = proc.MAX_UPLOAD_BYTES + (_MULTIPART_OVERHEAD if is_multipart else 0)

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail="File exceeds the 25 MB upload limit.")
        chunks.append(chunk)
    raw_body = b"".join(chunks)

    if is_multipart:
        up_name, content, up_mime, up_scope, up_title, up_allow_dup = _parse_multipart_upload(
            ctype, raw_body, scope, title, allow_duplicate
        )
    else:
        up_name, content, up_mime, up_scope, up_title, up_allow_dup = (
            filename,
            raw_body,
            ctype,
            scope,
            title,
            allow_duplicate,
        )

    if len(content) > proc.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the 25 MB upload limit.")
    if up_scope not in ("personal", "household"):
        raise HTTPException(status_code=400, detail="Scope must be 'personal' or 'household'.")

    def _run() -> dict[str, Any]:
        try:
            paper, auto_filed = store.upload_paper(
                who,
                filename=up_name,
                content=content,
                content_type=up_mime,
                scope=up_scope,
                title_override=up_title,
                allow_duplicate=up_allow_dup,
                principal=principal,
            )
            return {"paper": paper, "auto_filed": auto_filed}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/import-file", status_code=201, dependencies=[WRITE])
async def import_paper_from_file(
    req: PaperImportFileRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Imports an existing readable file from the NAS into Papers without round-tripping through the browser."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        from backend.config import ALLOWED_BROWSE_ROOTS
        from backend.fsutil import no_link_below, resolve_within
        from backend.services.path_access import check_user_path_access

        if os.path.islink(req.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        resolved = resolve_within(req.path, ALLOWED_BROWSE_ROOTS)
        if not resolved:
            raise HTTPException(status_code=403, detail="Path is outside allowed folders.")
        matched_root = next((r for r in ALLOWED_BROWSE_ROOTS if resolve_within(req.path, [r]) == resolved), None)
        if not matched_root or not no_link_below(matched_root, req.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        check_user_path_access(resolved, principal, write=False)
        if not os.path.isfile(resolved):
            raise HTTPException(status_code=404, detail="File not found.")
        try:
            size = os.path.getsize(resolved)
        except OSError as exc:
            raise HTTPException(status_code=404, detail="File not found.") from exc
        if size > proc.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds the 25 MB upload limit.")
        try:
            with open(resolved, "rb") as fh:
                content = fh.read(proc.MAX_UPLOAD_BYTES + 1)
        except OSError as exc:
            raise HTTPException(status_code=404, detail="File could not be read.") from exc
        if len(content) > proc.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds the 25 MB upload limit.")
        try:
            paper, auto_filed = store.upload_paper(
                who,
                filename=os.path.basename(resolved),
                content=content,
                scope=req.scope,
                allow_duplicate=req.allow_duplicate,
                principal=principal,
            )
            return {"paper": paper, "auto_filed": auto_filed}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/merge", status_code=201, dependencies=[WRITE])
async def merge_papers(
    req: PaperMergeRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Merges two or more PDF papers into a new PDF in the inbox."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            paper = store.merge_papers(who, req.paper_ids, req.title, req.scope, principal=principal)
            return {"paper": paper}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


# --- Single-Paper Routes --------------------------------------------------------------------------


@router.get("/{paper_id}")
async def get_paper(
    paper_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns full metadata, OCR text, custom fields, ASN, and duplicate matches for one paper."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            paper = store.get_paper(who, paper_id)
        except store.PapersError as exc:
            raise _map_err(exc) from exc
        source = papers_mail.source_of(who, paper_id)  # the mail it came in (later-papers)
        return {"paper": {**paper, "mail": source} if source else paper}

    return await asyncio.to_thread(_run)


@router.put("/{paper_id}", dependencies=[WRITE])
async def update_paper(
    paper_id: str,
    req: PaperMetadataUpdate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates metadata, ASN, custom fields, or OCR text on an inbox or filed paper."""
    who = _who_or_403(principal)
    updates = req.model_dump(exclude_unset=True)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.update_paper(who, paper_id, updates, principal=principal)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{paper_id}", dependencies=[WRITE])
async def delete_paper(
    paper_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes a paper record and its stored file."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            store.delete_paper(who, paper_id, principal=principal)
            return {"status": "ok"}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/file", dependencies=[WRITE])
async def file_paper(
    paper_id: str,
    req: PaperMetadataUpdate | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """1-click Accept & File: applies optional edits and archives the file into Papers/<YYYY>/<Category>/."""
    who = _who_or_403(principal)
    updates = req.model_dump(exclude_unset=True) if req is not None else {}

    def _run() -> dict[str, Any]:
        try:
            paper = store.file_paper(who, paper_id, updates=updates, principal=principal)
            return {"paper": paper}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/assign-asn", dependencies=[WRITE])
async def assign_paper_asn(
    paper_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Atomically assigns the next Archive Serial Number (MAX(asn)+1) within the paper's scope."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.assign_next_asn(who, paper_id)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/reprocess", dependencies=[WRITE])
async def reprocess_paper(
    paper_id: str,
    req: PaperReprocessRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Re-runs metadata extraction and enabled rules (default reread_file=False avoids waking storage pools)."""
    who = _who_or_403(principal)
    reread = bool(req.reread_file) if req is not None else False

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.reprocess_paper(who, paper_id, reread_file=reread, principal=principal)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{paper_id}/download", response_model=None)
async def download_paper(
    paper_id: str,
    inline: Annotated[bool, Query()] = False,
    if_none_match: Annotated[str | None, Header()] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Streams the stored document binary with safe Content-Disposition, nosniff, and sha256 ETag/304.
    Matching If-None-Match short-circuits 304 from SQLite metadata without touching or waking disks."""
    who = _who_or_403(principal)
    disposition = "inline" if inline else "attachment"

    def _run() -> Response:
        try:
            stored_path, mime, filename, sha256 = store.get_download_meta(who, paper_id)
            etag = f'"{sha256}"' if sha256 else ""
            headers = {
                "Content-Disposition": f'{disposition}; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-cache" if inline else "private, no-store",
            }
            if etag:
                headers["ETag"] = etag
            if inline:
                mime_l = (mime or "").lower().split(";", 1)[0].strip()
                if mime_l == "application/pdf" or (mime_l.startswith("image/") and mime_l != "image/svg+xml"):
                    headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'self'; object-src 'self'"
                else:
                    headers["Content-Security-Policy"] = "sandbox"
            if etag and if_none_match and etag in if_none_match:
                return Response(status_code=304, headers=headers)
            path = store.verify_download_path(stored_path, principal=principal)
            return FileResponse(path=path, media_type=mime, headers=headers)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/rotate", dependencies=[WRITE])
async def rotate_paper(
    paper_id: str,
    req: PaperRotateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Rotates all pages of a PDF paper clockwise by 90, 180, or 270 degrees."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.rotate_paper(who, paper_id, req.angle, principal=principal)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/split", status_code=201, dependencies=[WRITE])
async def split_paper(
    paper_id: str,
    req: PaperSplitRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Extracts a 1-based page range (e.g. '1-2' or '3') from a PDF into a new paper in the inbox."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.split_paper(who, paper_id, req.pages, req.title, principal=principal)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{paper_id}/ocr", dependencies=[WRITE])
async def ocr_paper(
    paper_id: str,
    req: PaperOcrRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Runs local Vision OCR on a PDF or image paper, updates FTS5, and fills missing metadata."""
    who = _who_or_403(principal)
    opts = req or PaperOcrRequest()

    def _run() -> dict[str, Any]:
        try:
            return store.ocr_paper(
                who,
                paper_id,
                force=opts.force,
                max_pages=opts.max_pages,
                reextract_meta=opts.reextract_meta,
                no_wake=opts.no_wake,
                principal=principal,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{paper_id}/page/{page_no}", response_model=None)
async def get_paper_page(
    paper_id: str,
    page_no: Annotated[int, Path(ge=1)],
    w: Annotated[int, Query(ge=1, le=4000)] = 400,
    no_wake: Annotated[bool, Query()] = False,
    if_none_match: Annotated[str | None, Header()] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Serves a system-disk cached WebP preview for a single document page (400px or 1200px) without waking drives."""
    who = _who_or_403(principal)

    def _run() -> Response:
        try:
            meta = store.get_page_preview_meta(who, paper_id, page_no, w)
            headers = {
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=86400",
                "Content-Security-Policy": "default-src 'none'",
            }
            etag = str(meta.get("etag") or "")
            if etag:
                headers["ETag"] = etag
            if etag and if_none_match and etag in if_none_match:
                return Response(status_code=304, headers=headers)
            cache_path, raw_bytes = store.render_or_get_page_preview(meta, no_wake=no_wake, principal=principal)
            if cache_path:
                return FileResponse(path=cache_path, media_type="image/webp", headers=headers)
            return Response(content=raw_bytes or b"", media_type="image/webp", headers=headers)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)
