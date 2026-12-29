"""Native Notes app REST API (Wave 2).

System-disk SQLite store (`DATA_DIR / "notes.db"`, WAL + FTS5) with zero storage-pool
wakes, strict per-user privacy on My Notes (`personal`), shared `household` notebooks
(kids read-only, guests excluded with 403), interactive Markdown checklists, 20-version
revision history, 30-day Recently Deleted, single-note `.md` export, and optional
per-notebook `.md` folder mirroring.
"""

from __future__ import annotations

import asyncio
from email import policy as email_policy
from email.parser import BytesParser
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.errors import ApiError
from backend.services import calendar_store as cs
from backend.services import notes_store as ns

router = APIRouter(prefix="/notes", tags=["Notes"])

WRITE = Depends(require_scope("system:config", "shares:user_write"))

ScopeName = Literal["personal", "household"]


class NotebookCreate(BaseModel):
    scope: ScopeName = "personal"
    name: str = Field(..., min_length=1, max_length=ns.MAX_NOTEBOOK_NAME_LEN)


class NotebookRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=ns.MAX_NOTEBOOK_NAME_LEN)


class NotebookMirrorConfig(BaseModel):
    enabled: bool = False
    folder_path: str = Field(default="", max_length=512)


class NoteCreate(BaseModel):
    notebook_id: str | None = Field(default=None, max_length=64)
    scope: ScopeName = "personal"
    title: str = Field(default="", max_length=ns.MAX_TITLE_LEN)
    body: str = Field(default="", max_length=ns.MAX_NOTE_BYTES)
    tags: list[str] = Field(default_factory=list, max_length=ns.MAX_TAGS_PER_NOTE)
    pinned: bool = False


class NoteUpdate(BaseModel):
    notebook_id: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=ns.MAX_TITLE_LEN)
    body: str | None = Field(default=None, max_length=ns.MAX_NOTE_BYTES)
    tags: list[str] | None = Field(default=None, max_length=ns.MAX_TAGS_PER_NOTE)
    pinned: bool | None = None
    if_match: str = Field(default="", max_length=128)


class ChecklistToggle(BaseModel):
    line_index: int = Field(..., ge=0, le=50_000)
    checked: bool | None = None


class ChecklistBulk(BaseModel):
    action: Literal["uncheck_all", "check_all", "clear_completed"]


class TemplateCreate(BaseModel):
    scope: ScopeName = "personal"
    name: str = Field(..., min_length=1, max_length=ns.MAX_TEMPLATE_NAME_LEN)
    title_template: str = Field(default="", max_length=ns.MAX_TITLE_LEN)
    body: str = Field(default="", max_length=ns.MAX_NOTE_BYTES)
    tags: list[str] = Field(default_factory=list, max_length=ns.MAX_TAGS_PER_NOTE)


class NoteDuplicate(BaseModel):
    notebook_id: str | None = Field(default=None, max_length=64)


def _who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    refuse_unless_person(principal)
    who = cs.who_of(principal)
    if str(getattr(principal, "role_id", "") or "").strip().lower() == "auditor":
        who = cs.Who(who.uid, "auditor", False)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Notes.")
    return who


def who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    """The signed-in person, as the Notes routes take them (notes_locked.py's routes too)."""
    return _who_or_403(principal)


def _map_refused(exc: ns.Refused) -> HTTPException | ApiError:
    if exc.status in (409, 413, 423, 507):
        return ApiError(exc.status, exc.message or "Request refused.", exc.code or "notes_error")
    if exc.status in (400, 403, 404):
        return HTTPException(status_code=exc.status, detail=exc.message or "Request refused.")
    return HTTPException(status_code=exc.status, detail=exc.message or "Notes operation failed.")


@router.get("/overview")
async def get_notes_overview(
    scope: Annotated[str | None, Query()] = None,
    notebook_id: Annotated[str | None, Query(max_length=64)] = None,
    tag: Annotated[str, Query(max_length=64)] = "",
    pinned: Annotated[bool, Query()] = False,
    q: Annotated[str, Query(max_length=200)] = "",
    include_body: Annotated[bool, Query()] = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns notebooks, filtered/searched notes, tag counts, trash counts, and role capabilities.
    Full Markdown `body` is omitted by default (fetch via `GET /api/notes/{id}` or pass `?include_body=1`)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.overview(
                who,
                scope=scope,
                notebook_id=notebook_id,
                tag=tag,
                pinned=pinned,
                query=q,
                include_body=include_body,
            )
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/notebooks", status_code=201, dependencies=[WRITE])
async def create_notebook(
    req: NotebookCreate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates a personal (`My Notes`) or shared (`Household`) notebook."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"notebook": ns.create_notebook(who, req.scope, req.name)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/notebooks/{notebook_id}", dependencies=[WRITE])
async def rename_notebook(
    notebook_id: str,
    req: NotebookRename,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Renames an existing notebook."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"notebook": ns.rename_notebook(who, notebook_id, req.name)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/notebooks/{notebook_id}", dependencies=[WRITE])
async def delete_notebook(
    notebook_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Deletes a notebook and moves its notes to 30-day Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.delete_notebook(who, notebook_id, principal=principal)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/notebooks/{notebook_id}/mirror", dependencies=[WRITE])
async def configure_notebook_mirror(
    notebook_id: str,
    req: NotebookMirrorConfig,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Configures optional `.md` folder mirroring for a notebook (validated share subfolder)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            nb = ns.configure_notebook_mirror(
                who, notebook_id, enabled=req.enabled, folder_path=req.folder_path, principal=principal
            )
            return {"notebook": nb}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/notebooks/{notebook_id}/mirror/sync", dependencies=[WRITE])
async def sync_notebook_mirror(
    notebook_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Explicitly mirrors all active notes in a notebook as `.md` files into its configured folder."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.sync_notebook_mirror(who, notebook_id, principal=principal)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/deleted")
async def list_deleted_notes(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists 30-day Recently Deleted notes recoverable by the signed-in person."""
    who = _who_or_403(principal)
    items = await asyncio.to_thread(ns.list_deleted, who)
    return {"items": items}


@router.post("/deleted/{note_id}/restore", dependencies=[WRITE])
async def restore_deleted_note(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Restores a soft-deleted note from Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"note": ns.restore_deleted(who, note_id, principal=principal)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/deleted/{note_id}", dependencies=[WRITE])
async def purge_one_deleted_note(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Permanently purges one note from Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"status": "ok", "removed": ns.purge_deleted(who, note_id)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/deleted", dependencies=[WRITE])
async def empty_deleted_notes(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Permanently empties Recently Deleted for the caller's editable notes."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"status": "ok", "removed": ns.purge_deleted(who, None)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/templates")
async def list_note_templates(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists personal and shared Household note templates readable by the signed-in person."""
    who = _who_or_403(principal)
    templates = await asyncio.to_thread(ns.list_templates, who)
    return {"templates": templates}


@router.post("/templates", status_code=201, dependencies=[WRITE])
async def create_note_template(
    req: TemplateCreate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates a reusable personal or Household note template (kids 403 on Household)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            tpl = ns.create_template(
                who,
                scope=req.scope,
                name=req.name,
                title_template=req.title_template,
                body=req.body,
                tags=req.tags,
            )
            return {"template": tpl}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/templates/{template_id}", dependencies=[WRITE])
async def delete_note_template(
    template_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes a reusable note template."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            return ns.delete_template(who, template_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


_IMPORT_MULTIPART_OVERHEAD = 2 * 1024 * 1024
_IMAGE_MULTIPART_OVERHEAD = 256 * 1024


def _etag_matches(if_none_match: str, etag: str) -> bool:
    raw = str(if_none_match or "").strip()
    if not raw:
        return False
    if raw == "*":
        return True
    target = etag.strip()
    for token in raw.split(","):
        cand = token.strip()
        if cand.startswith("W/"):
            cand = cand[2:].strip()
        if cand == target:
            return True
    return False


async def read_multipart_image(request: Request) -> tuple[bytes, str, str, str]:
    """Reads and parses a single multipart/form-data image upload (`file` + optional `alt`) via stdlib."""
    ctype = str(request.headers.get("content-type") or "")
    if not ctype.lower().startswith("multipart/form-data"):
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")
    limit = ns.MAX_IMAGE_UPLOAD_BYTES + _IMAGE_MULTIPART_OVERHEAD
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise ApiError(413, "Image exceeds the 10 MB size limit.", "image_too_large")
        chunks.append(chunk)
    raw_body = b"".join(chunks)
    header_block = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="ignore")
    msg = BytesParser(policy=email_policy.default).parsebytes(header_block + raw_body)
    if not msg.is_multipart():
        raise HTTPException(status_code=400, detail="Invalid multipart upload.")
    file_bytes: bytes | None = None
    filename = "image"
    part_ct = ""
    alt = ""
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        raw = payload if isinstance(payload, bytes) else b""
        if name == "file":
            file_bytes = raw
            filename = str(part.get_filename() or "image")
            part_ct = str(part.get_content_type() or "")
        elif name == "alt":
            alt = raw.decode("utf-8", errors="ignore").strip()[:200]
    if file_bytes is None:
        raise HTTPException(status_code=400, detail="No image file uploaded.")
    if len(file_bytes) > ns.MAX_IMAGE_UPLOAD_BYTES:
        raise ApiError(413, "Image exceeds the 10 MB size limit.", "image_too_large")
    return file_bytes, filename, part_ct, alt


def _parse_multipart_import(
    content_type: str,
    raw_body: bytes,
    default_notebook_id: str | None,
    default_scope: str,
) -> tuple[list[tuple[str, bytes]], str | None, str]:
    """Parses a multipart/form-data `.md` upload using Python stdlib (no python-multipart dependency)."""
    header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="ignore")
    msg = BytesParser(policy=email_policy.default).parsebytes(header_block + raw_body)
    if not msg.is_multipart():
        raise HTTPException(status_code=400, detail="Invalid multipart upload.")
    files: list[tuple[str, bytes]] = []
    nb_id = default_notebook_id
    scope = default_scope
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        raw = payload if isinstance(payload, bytes) else b""
        if name in ("files", "file"):
            fname = str(part.get_filename() or "note.md")
            files.append((fname, raw))
        elif name == "notebook_id":
            nb_id = raw.decode("utf-8", errors="ignore").strip() or None
        elif name == "scope":
            val = raw.decode("utf-8", errors="ignore").strip()
            if val:
                scope = val
    return files, nb_id, scope


@router.post("/import", dependencies=[WRITE])
async def import_notes_markdown(
    request: Request,
    notebook_id: Annotated[str | None, Query(max_length=64)] = None,
    scope: Annotated[ScopeName, Query()] = "personal",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Imports up to 50 `.md`/`.markdown`/`.txt` files via multipart/form-data into a writable notebook."""
    who = _who_or_403(principal)
    ctype = str(request.headers.get("content-type") or "")
    if not ctype.lower().startswith("multipart/form-data"):
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")

    limit = ns.MAX_IMPORT_TOTAL_BYTES + _IMPORT_MULTIPART_OVERHEAD
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise ApiError(413, "Total import size exceeds the 10 MB limit.", "import_too_large")
        chunks.append(chunk)
    raw_body = b"".join(chunks)

    payloads, target_nb_id, target_scope = _parse_multipart_import(ctype, raw_body, notebook_id, scope)
    if target_scope not in ("personal", "household"):
        raise HTTPException(status_code=400, detail="Unknown notebook scope.")
    if not payloads:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    def _run() -> dict[str, Any]:
        try:
            return ns.import_markdown_files(
                who,
                payloads,
                notebook_id=target_nb_id,
                scope=target_scope,
                principal=principal,
            )
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/notebooks/{notebook_id}/export.zip")
async def export_notebook_zip(
    notebook_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Exports all active notes in a readable notebook as a `.zip` archive of `.md` files."""
    who = _who_or_403(principal)

    def _run() -> tuple[bytes, str]:
        try:
            return ns.export_notes_zip(who, notebook_id=notebook_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    data, filename = await asyncio.to_thread(_run)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/export.zip")
async def export_all_notes_zip(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Exports all active readable notes as a structured `.zip` archive of `.md` files."""
    who = _who_or_403(principal)

    def _run() -> tuple[bytes, str]:
        try:
            return ns.export_notes_zip(who, notebook_id=None)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    data, filename = await asyncio.to_thread(_run)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("", status_code=201, dependencies=[WRITE])
async def create_note(
    req: NoteCreate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Creates a new note in a personal or shared Household notebook."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.create_note(
                who,
                notebook_id=req.notebook_id,
                scope=req.scope,
                title=req.title,
                body=req.body,
                tags=req.tags,
                pinned=req.pinned,
                principal=principal,
            )
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/images/{asset_id}")
async def get_note_image(
    asset_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Serves a sanitized WebP inline note image (ACL-checked, ETag/304, nosniff, CSP none)."""
    who = _who_or_403(principal)

    def _run() -> tuple[bytes, dict[str, Any]]:
        try:
            return ns.get_note_image(who, asset_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    data, meta = await asyncio.to_thread(_run)
    etag = f'"{meta["sha256"]}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
    }
    if _etag_matches(request.headers.get("if-none-match", ""), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=str(meta.get("mime_type") or "image/webp"), headers=headers)


@router.get("/{note_id}")
async def get_note(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Fetches a single active note if the caller is permitted to read it."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"note": ns.get_note(who, note_id)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.put("/{note_id}", dependencies=[WRITE])
async def update_note(
    note_id: str,
    req: NoteUpdate,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates a note, recording a revision snapshot on meaningful changes."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.update_note(
                who,
                note_id,
                title=req.title,
                body=req.body,
                tags=req.tags,
                pinned=req.pinned,
                notebook_id=req.notebook_id,
                if_match=req.if_match,
                principal=principal,
            )
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{note_id}/checklist", dependencies=[WRITE])
async def toggle_note_checklist(
    note_id: str,
    req: ChecklistToggle,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Toggles a Markdown checklist line (`- [ ]` <-> `- [x]`) directly."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.toggle_checklist(who, note_id, req.line_index, checked=req.checked, principal=principal)
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{note_id}/checklist/bulk", dependencies=[WRITE])
async def bulk_note_checklist(
    note_id: str,
    req: ChecklistBulk,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Applies a fence-safe bulk checklist transform (saving a revision snapshot first)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.bulk_checklist(who, note_id, req.action, principal=principal)
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{note_id}/links")
async def get_note_links(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns outgoing `[[links]]` and privacy-filtered incoming backlinks for a note."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.get_note_links(who, note_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{note_id}/duplicate", status_code=201, dependencies=[WRITE])
async def duplicate_note(
    note_id: str,
    req: NoteDuplicate | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Duplicates a readable note (read-only Household notes copy into the caller's personal notebook)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.duplicate_note(
                who,
                note_id,
                notebook_id=req.notebook_id if req else None,
                principal=principal,
            )
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{note_id}", dependencies=[WRITE])
async def delete_note(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Soft-deletes a note into 30-day Recently Deleted."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            return ns.soft_delete_note(who, note_id, principal=principal)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{note_id}/revisions")
async def get_note_revisions(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists automatic revision snapshots (up to 20) for a note."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"revisions": ns.list_revisions(who, note_id)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{note_id}/revisions/{rev_id}/diff")
async def diff_note_revision(
    note_id: str,
    rev_id: int,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns a line-by-line diff comparing a saved revision snapshot against the current note."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.diff_revision(who, note_id, rev_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.post("/{note_id}/revisions/{rev_id}/restore", dependencies=[WRITE])
async def restore_note_revision(
    note_id: str,
    rev_id: int,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Restores a saved revision snapshot with one click (saving current content first)."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            note = ns.restore_revision(who, note_id, rev_id, principal=principal)
            return {"note": note}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{note_id}/export.md", response_class=PlainTextResponse)
async def export_note_markdown(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> PlainTextResponse:
    """Exports a single note as a Markdown `.md` file download."""
    who = _who_or_403(principal)

    def _run() -> tuple[str, str]:
        try:
            note = ns.get_note(who, note_id)
            return ns.render_note_markdown(note), ns.safe_markdown_filename(note["title"], note["id"])
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    content, filename = await asyncio.to_thread(_run)
    return PlainTextResponse(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{note_id}/images", status_code=201, dependencies=[WRITE])
async def upload_note_image(
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Uploads, sanitizes (EXIF-stripped WebP), and attaches an inline image to a note."""
    who = _who_or_403(principal)
    raw_bytes, filename, part_ct, alt = await read_multipart_image(request)

    def _run() -> dict[str, Any]:
        try:
            asset = ns.create_note_image(who, note_id, raw_bytes, filename=filename, content_type=part_ct, alt=alt)
            return {"asset": asset}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.get("/{note_id}/images")
async def list_note_images(
    note_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists inline image assets attached to a readable note."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return {"assets": ns.list_note_images(who, note_id)}
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)


@router.delete("/{note_id}/images/{asset_id}", dependencies=[WRITE])
async def delete_note_image(
    note_id: str,
    asset_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes an inline image attached to an editable note."""
    who = _who_or_403(principal)

    def _run() -> dict[str, str]:
        try:
            return ns.delete_note_image(who, note_id, asset_id)
        except ns.Refused as exc:
            raise _map_refused(exc) from exc

    return await asyncio.to_thread(_run)
