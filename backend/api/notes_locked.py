"""Locked notebooks in Notes (backend/services/notes_locked.py): lock one of your own notebooks
with a passphrase, open it for 15 minutes in this sign-in, and read and write its notes.

Every route is the owner's alone and needs a person's own sign-in (never an API key, a helper or
an administrator acting for someone). The passphrase is only ever in a request body: never in an
address, a log line or an answer. Wrong passphrases are limited per person (failed_tries).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, extract_token, get_current_principal
from backend.errors import ApiError
from backend.rate_limit import count_failure, failed_tries, rate_limit
from backend.services import notes_locked as nl
from backend.services import notes_store as ns

from .notes import WRITE, ChecklistBulk, ChecklistToggle, NoteCreate, NoteUpdate, read_multipart_image, who_or_403

router = APIRouter(prefix="/notes/locked", tags=["Notes"])

PASSPHRASE_TRIES = Depends(failed_tries("notes.locked_passphrase", 10, 600))
LOCKING = Depends(rate_limit("notes.locked_lock", 10, 600))


class Passphrase(BaseModel):
    passphrase: str = Field(default="", max_length=nl.MAX_PASSPHRASE)


def _session(request: Request) -> str:
    try:
        return nl.session_of(extract_token(request))
    except ns.Refused as exc:
        raise ApiError(exc.status, exc.message, exc.code) from exc


async def _run[T](fn: Callable[[], T], request: Request | None = None) -> T:
    """Runs fn on a worker thread; a refusal becomes the API's error, a wrong passphrase counts."""

    def _go() -> T:
        try:
            return fn()
        except ns.Refused as exc:
            if exc.code == "wrong_passphrase" and request is not None:
                count_failure(request)
            raise ApiError(exc.status, exc.message or "Request refused.", exc.code or "notes_error") from exc

    return await asyncio.to_thread(_go)


@router.post("/{notebook_id}/lock", dependencies=[WRITE, LOCKING])
async def lock_notebook(
    notebook_id: str,
    req: Passphrase,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Locks one of your own notebooks with a passphrase. Without it the notes can't be read again."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.lock(who, session, notebook_id, req.passphrase))


@router.post("/{notebook_id}/open", dependencies=[PASSPHRASE_TRIES])
async def open_notebook(
    notebook_id: str,
    req: Passphrase,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Opens a locked notebook for 15 minutes in this sign-in."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.open_notebook(who, session, notebook_id, req.passphrase), request)


@router.post("/{notebook_id}/close")
async def close_notebook(
    notebook_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Locks an open notebook again now."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.close_notebook(who, session, notebook_id))


@router.post("/{notebook_id}/remove", dependencies=[WRITE, PASSPHRASE_TRIES])
async def remove_lock(
    notebook_id: str,
    req: Passphrase,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Takes the lock off with the passphrase: the notes become plain notes again."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.remove_lock(who, session, notebook_id, req.passphrase), request)


@router.get("/{notebook_id}/notes")
async def list_locked_notes(
    notebook_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """The notes of an open locked notebook (423 while it is locked)."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.list_notes(who, session, notebook_id))


@router.post("/{notebook_id}/notes", status_code=201, dependencies=[WRITE])
async def create_locked_note(
    notebook_id: str,
    req: NoteCreate,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Writes a new note into an open locked notebook."""
    who, session = who_or_403(principal), _session(request)
    note = await _run(
        lambda: nl.create_note(
            who, session, notebook_id, title=req.title, body=req.body, tags=req.tags, pinned=req.pinned
        )
    )
    return {"note": note}


@router.get("/{notebook_id}/notes/{note_id}")
async def get_locked_note(
    notebook_id: str,
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """One note of an open locked notebook."""
    who, session = who_or_403(principal), _session(request)
    return {"note": await _run(lambda: nl.get_note(who, session, notebook_id, note_id))}


@router.put("/{notebook_id}/notes/{note_id}", dependencies=[WRITE])
async def update_locked_note(
    notebook_id: str,
    note_id: str,
    req: NoteUpdate,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Saves a note of an open locked notebook. Notes stay in their locked notebook."""
    who, session = who_or_403(principal), _session(request)
    if req.notebook_id and req.notebook_id != notebook_id:
        raise ApiError(409, "Notes in a locked notebook stay there. Remove the lock to move them.", "note_locked_move")
    note = await _run(
        lambda: nl.update_note(
            who,
            session,
            notebook_id,
            note_id,
            title=req.title,
            body=req.body,
            tags=req.tags,
            pinned=req.pinned,
            if_match=req.if_match,
        )
    )
    return {"note": note}


@router.post("/{notebook_id}/notes/{note_id}/checklist", dependencies=[WRITE])
async def toggle_locked_checklist(
    notebook_id: str,
    note_id: str,
    req: ChecklistToggle,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Ticks or clears one checklist line of a locked note."""
    who, session = who_or_403(principal), _session(request)
    note = await _run(
        lambda: nl.toggle_checklist(who, session, notebook_id, note_id, req.line_index, checked=req.checked)
    )
    return {"note": note}


@router.post("/{notebook_id}/notes/{note_id}/checklist/bulk", dependencies=[WRITE])
async def bulk_locked_checklist(
    notebook_id: str,
    note_id: str,
    req: ChecklistBulk,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Ticks, clears or removes the done lines of a locked note's checklist."""
    who, session = who_or_403(principal), _session(request)
    return {"note": await _run(lambda: nl.bulk_checklist(who, session, notebook_id, note_id, req.action))}


@router.delete("/{notebook_id}/notes/{note_id}", dependencies=[WRITE])
async def delete_locked_note(
    notebook_id: str,
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Deletes a note of an open locked notebook for good (it does not go to Recently Deleted)."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.delete_note(who, session, notebook_id, note_id))


def _download(data: bytes | str, filename: str, media: str) -> Response:
    cls: type[Response] = PlainTextResponse if isinstance(data, str) else Response
    return cls(
        content=data,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{notebook_id}/export.zip")
async def export_locked_notebook(
    notebook_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """The open notebook's notes as .md files in a .zip, readable without the passphrase."""
    who, session = who_or_403(principal), _session(request)
    data, filename = await _run(lambda: nl.export_zip(who, session, notebook_id))
    return _download(data, filename, "application/zip")


@router.get("/{notebook_id}/notes/{note_id}/export.md", response_class=PlainTextResponse)
async def export_locked_note(
    notebook_id: str,
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """One note of an open locked notebook as a Markdown file."""
    who, session = who_or_403(principal), _session(request)
    note = await _run(lambda: nl.get_note(who, session, notebook_id, note_id))
    filename = ns.safe_markdown_filename(note["title"], note["id"])
    return _download(ns.render_note_markdown(note), filename, "text/markdown; charset=utf-8")


@router.post("/{notebook_id}/notes/{note_id}/images", status_code=201, dependencies=[WRITE])
async def upload_locked_note_image(
    notebook_id: str,
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Uploads, sanitizes, and AES-GCM-encrypts an inline image for a note in an open locked notebook."""
    who, session = who_or_403(principal), _session(request)
    raw_bytes, filename, part_ct, alt = await read_multipart_image(request)
    asset = await _run(
        lambda: nl.create_image(
            who, session, notebook_id, note_id, raw_bytes, filename=filename, content_type=part_ct, alt=alt
        )
    )
    return {"asset": asset}


@router.get("/{notebook_id}/notes/{note_id}/images")
async def list_locked_note_images(
    notebook_id: str,
    note_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists inline images attached to a note in an open locked notebook."""
    who, session = who_or_403(principal), _session(request)
    assets = await _run(lambda: nl.list_images(who, session, notebook_id, note_id))
    return {"assets": assets}


@router.get("/{notebook_id}/images/{asset_id}")
async def get_locked_note_image(
    notebook_id: str,
    asset_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Decrypts and serves an inline image of an open locked notebook (never cached)."""
    who, session = who_or_403(principal), _session(request)
    data, meta = await _run(lambda: nl.get_image(who, session, notebook_id, asset_id))
    return Response(
        content=data,
        media_type=str(meta.get("mime_type") or "image/webp"),
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@router.delete("/{notebook_id}/notes/{note_id}/images/{asset_id}", dependencies=[WRITE])
async def delete_locked_note_image(
    notebook_id: str,
    note_id: str,
    asset_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, str]:
    """Permanently deletes an encrypted inline image from a note in an open locked notebook."""
    who, session = who_or_403(principal), _session(request)
    return await _run(lambda: nl.delete_image(who, session, notebook_id, note_id, asset_id))
