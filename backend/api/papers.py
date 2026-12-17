"""Native Papers REST API (Wave 2: household paperwork inbox, filing, expiry tracking, PDF tools).

Storage & privacy invariants:
- Metadata, OCR text, tags, expiry dates, and FTS5 search live in `DATA_DIR/papers.db`
  (WAL mode on the system disk — zero storage-pool/HDD wakes on browse/search).
- Uploaded/filed binaries live in `DATA_DIR/papers_inbox` until filed into the Files share
  (`Papers/<YYYY>/<Category>/<safe_filename>`) via `resolve_within` + `owned`.
- Signed-in people only (`refuse_unless_person`); guests excluded (403); personal papers
  strictly isolated per `user_id`; kids read-only on `household` scope.
- Never logs document titles, senders, amounts, notes, or OCR text.
"""

from __future__ import annotations

import asyncio
from email import policy as email_policy
from email.parser import BytesParser
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.services import calendar_store as cs
from backend.services import papers_processor as proc
from backend.services import papers_store as store

router = APIRouter(prefix="/papers", tags=["Papers"])

WRITE = Depends(require_scope("system:config", "shares:user_write"))

ViewName = Literal["inbox", "filed", "expiring", "all"]
ScopeFilter = Literal["personal", "household", "all"]
ScopeValue = Literal["personal", "household"]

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


class PaperRotateRequest(BaseModel):
    angle: Literal[90, 180, 270] = 90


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


def _map_err(exc: store.PapersError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _parse_multipart_upload(
    content_type: str,
    raw_body: bytes,
    default_scope: str,
    default_title: str,
) -> tuple[str, bytes, str, str, str]:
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
    return filename, file_bytes, file_mime, scope, title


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


@router.get("")
async def list_papers(
    view: ViewName = "all",
    scope: ScopeFilter = "all",
    category: Annotated[str, Query(max_length=64)] = "",
    q: Annotated[str, Query(max_length=256)] = "",
    expiring_days: Annotated[int, Query(ge=1, le=3650)] = 90,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists and searches papers from the system-disk SQLite/FTS5 index without waking drives."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return store.list_papers(
                who,
                view=view,
                scope=scope,
                category=category,
                q=q,
                expiring_days=expiring_days,
            )
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/upload", status_code=201, dependencies=[WRITE])
async def upload_paper(
    request: Request,
    filename: Annotated[str, Query(max_length=256)] = "",
    scope: Annotated[ScopeValue, Query()] = "personal",
    title: Annotated[str, Query(max_length=160)] = "",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Uploads a document (multipart/form-data or raw body, up to 25 MB), extracts metadata, and optionally auto-files."""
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
        up_name, content, up_mime, up_scope, up_title = _parse_multipart_upload(ctype, raw_body, scope, title)
    else:
        up_name, content, up_mime, up_scope, up_title = filename, raw_body, ctype, scope, title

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


@router.get("/{paper_id}")
async def get_paper(
    paper_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns full metadata and OCR text for one paper."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.get_paper(who, paper_id)}
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/{paper_id}", dependencies=[WRITE])
async def update_paper(
    paper_id: str,
    req: PaperMetadataUpdate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates metadata fields on an inbox or filed paper."""
    who = _who_or_403(principal)
    updates = req.model_dump(exclude_unset=True)

    def _run() -> dict[str, Any]:
        try:
            return {"paper": store.update_paper(who, paper_id, updates)}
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


@router.get("/{paper_id}/download")
async def download_paper(
    paper_id: str,
    inline: Annotated[bool, Query()] = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> FileResponse:
    """Streams the stored document binary with safe Content-Disposition and nosniff headers."""
    who = _who_or_403(principal)

    def _run() -> tuple[str, str, str]:
        try:
            return store.get_download_info(who, paper_id, principal=principal)
        except store.PapersError as exc:
            raise _map_err(exc) from exc

    path, mime, filename = await asyncio.to_thread(_run)
    disposition = "inline" if inline else "attachment"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    if inline:
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(path=path, media_type=mime, headers=headers)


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
