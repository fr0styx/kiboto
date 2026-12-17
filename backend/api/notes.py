"""Native Notes app REST API (Wave 2).

System-disk SQLite store (`DATA_DIR / "notes.db"`, WAL + FTS5) with zero storage-pool
wakes, strict per-user privacy on My Notes (`personal`), shared `household` notebooks
(kids read-only, guests excluded with 403), interactive Markdown checklists, 20-version
revision history, 30-day Recently Deleted, single-note `.md` export, and optional
per-notebook `.md` folder mirroring.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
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


def _who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    refuse_unless_person(principal)
    who = cs.who_of(principal)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Notes.")
    return who


def _map_refused(exc: ns.Refused) -> HTTPException | ApiError:
    if exc.status in (409, 413, 507):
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
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns notebooks, filtered/searched notes, tag counts, trash counts, and role capabilities."""
    who = _who_or_403(principal)

    def _run() -> dict[str, Any]:
        try:
            return ns.overview(who, scope=scope, notebook_id=notebook_id, tag=tag, pinned=pinned, query=q)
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
        },
    )
