"""Papers › From e-mail (later-papers): a person's own mailboxes whose PDF and picture attachments come
into their Papers Inbox (backend/services/papers_mail.py). Every route acts on the caller's own
mailboxes only; kids and guests add none. The app password is taken, never sent back."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person
from backend.errors import ApiError
from backend.rate_limit import rate_limit
from backend.services import calendar_store as cs
from backend.services import papers_mail as mail
from backend.services import papers_store as store

from .papers import WRITE

router = APIRouter(prefix="/papers/mail", tags=["Papers"])

FOLDERS_LIMIT = Depends(rate_limit("papers.mail_folders", 15, 300))
ADD_LIMIT = Depends(rate_limit("papers.mail_add", 10, 600))
CHECK_LIMIT = Depends(rate_limit("papers.mail_check", 10, 300))


class MailboxIn(BaseModel):
    host: str | None = Field(default=None, max_length=253, description="The IMAP server, such as imap.example.com")
    port: int | None = Field(default=None, ge=1, le=65535, description="993 for TLS, 143 for STARTTLS")
    security: Literal["tls", "starttls"] | None = None
    username: str | None = Field(default=None, max_length=254, description="Usually the e-mail address")
    password: str | None = Field(default=None, max_length=512, description="An app password; empty keeps the saved one")
    folder: str | None = Field(default=None, max_length=200, description="The folder to watch, as the server names it")
    after: Literal["read", "move"] | None = Field(default=None, description="Mark the mail read, or move it to Kiboto")
    every_min: int | None = Field(default=None, description="Minutes between looks: 5, 15, 30 or 60")
    max_mb: int | None = Field(default=None, description="Largest attachment taken, in MB: 5, 10, 20 or 25")


class MailboxTryIn(MailboxIn):
    mailbox_id: str = Field(default="", max_length=32, description="A saved mailbox whose password is used")


def _who_or_403(principal: AuthenticatedPrincipal) -> cs.Who:
    refuse_unless_person(principal)
    who = cs.who_of(principal)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests do not have access to Papers.")
    return who


def _refused(exc: mail.MailRefused) -> ApiError:
    return ApiError(exc.status, exc.detail, error=exc.code)


def _payload(req: BaseModel) -> dict[str, Any]:
    return req.model_dump(exclude_none=True)


async def _run(who: cs.Who, fn: Any, *args: Any) -> Any:
    def call() -> Any:
        try:
            return fn(who, *args)
        except mail.MailRefused as exc:
            raise _refused(exc) from exc
        except store.PapersError as exc:
            raise ApiError(exc.status, exc.detail, error=exc.error or "papers") from exc

    return await asyncio.to_thread(call)


@router.get("/accounts")
async def list_mailboxes(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The caller's own mailboxes (never a password), and the choices a mailbox takes."""
    who = _who_or_403(principal)
    boxes = await asyncio.to_thread(mail.mailboxes, who)
    return {"mailboxes": boxes, "allowed": who.kind != "kid", **mail.limits()}


@router.post("/folders", dependencies=[WRITE, FOLDERS_LIMIT])
async def try_mailbox(
    req: MailboxTryIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Signs in with what was typed (or a saved mailbox's password) and lists its folders. Saves nothing."""
    who = _who_or_403(principal)
    data = _payload(req)
    box_id = str(data.pop("mailbox_id", "") or "")
    return await _run(who, mail.try_mailbox, data, box_id)


@router.post("/accounts", status_code=201, dependencies=[WRITE, ADD_LIMIT])
async def add_mailbox(
    req: MailboxIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Adds a mailbox once a sign-in opens its folder; it is looked at from then on."""
    who = _who_or_403(principal)
    return {"mailbox": await _run(who, mail.add_mailbox, _payload(req))}


@router.put("/accounts/{mailbox_id}", dependencies=[WRITE])
async def change_mailbox(
    mailbox_id: str, req: MailboxIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Changes a mailbox; a new server, user name, password or folder signs in again first."""
    who = _who_or_403(principal)
    return {"mailbox": await _run(who, mail.change_mailbox, mailbox_id, _payload(req))}


@router.delete("/accounts/{mailbox_id}", dependencies=[WRITE])
async def remove_mailbox(
    mailbox_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Forgets a mailbox and its password. The mail on the server and the papers it brought stay."""
    who = _who_or_403(principal)
    await _run(who, mail.remove_mailbox, mailbox_id)
    return {"ok": True}


@router.post("/accounts/{mailbox_id}/check", dependencies=[WRITE, CHECK_LIMIT])
async def check_mailbox(
    mailbox_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Looks at the mailbox now, and resumes it when it was paused."""
    who = _who_or_403(principal)
    if who.kind == "kid":
        raise ApiError(403, "Taking in papers from e-mail is for adults.", error="mail_not_for_you")

    def call() -> dict[str, Any]:
        try:
            return mail.check(mailbox_id, who)
        except mail.MailRefused as exc:
            raise _refused(exc) from exc

    return await asyncio.to_thread(call)
