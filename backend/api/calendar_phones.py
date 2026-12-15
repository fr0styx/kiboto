"""Calendar on phones (ADR 0026, step 1): each person's phone passwords and the household switches.

    GET    /calendar/phones            whether phones may sync calendars and contacts, the user name to
                                       type, the person's phone passwords (when and from where each was
                                       last used)
    POST   /calendar/phones            a new phone password, shown this once
    DELETE /calendar/phones/{id}       removes one of them
    PATCH  /calendar/phones/household  "Let phones sync calendars" (administrators; off by default)
    PATCH  /calendar/phones/contacts   "Let phones sync contacts" (administrators; off by default; mkt-c)
    GET    /calendar/phones/profile    the iPhone set-up file: this address over HTTPS, the user name,
                                       /dav/, no password (step 5; services/calendar_profile.py)

The phones themselves sign in at /dav/ (backend/api/caldav.py, contacts in backend/api/carddav.py)
with the user name and a phone password (backend/services/calendar_devices.py); the account password
never opens /dav/. One phone password opens what the household lets phones sync: calendars, contacts
or both.
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from backend.api.calendar_app import MANAGE, WRITE
from backend.api.calendar_app import who_or_refuse as _who
from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.services import calendar_devices, calendar_profile, contacts_store
from backend.services import calendar_store as cs

router = APIRouter(prefix="/calendar/phones", tags=["Calendar & Notes"])

DAV_PATH = "/dav/"
WHERE = "Open Kiboto at its https:// address at home or through Tailscale, then get the set-up file."
OFF = "Phones don't sync calendars here yet. An administrator can turn it on."


def _any_on(store: dict[str, Any]) -> bool:
    """Phones may sync something: calendars, contacts or both."""
    return cs.phones_on(store) or contacts_store.contacts_on(store)


class PhoneIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="What the phone is called, as Sam's iPhone")


class SwitchIn(BaseModel):
    on: bool


class _Out(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: str = "ok"


class PhonesOut(_Out):
    on: bool = Field(description="Whether the household lets phones sync calendars")
    contacts: bool = Field(False, description="Whether the household lets phones sync contacts (CardDAV)")
    user: str = Field(description="The user name a phone signs in with")
    path: str = Field(description="The address on this server phones are given (CalDAV)")
    passwords: list[dict[str, Any]]


class PhoneMadeOut(_Out):
    password: str = Field(description="The phone password, shown this once")
    item: dict[str, Any]


class SwitchOut(_Out):
    on: bool


def _log(event: str, principal: AuthenticatedPrincipal, name: str) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(
            event,
            "success",
            actor_id=principal.user_id,
            actor_username=principal.username,
            details={"name": name, "scopes": [calendar_devices.SCOPE]},
        )
    except (sqlite3.Error, OSError, ValueError):  # the audit log never stops the change it records
        logger.debug("[Calendar] phone password not recorded in the security log", exc_info=True)


@router.get("", response_model=PhonesOut)
async def calendar_phones(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether phones may sync, the user name a phone signs in with, the address, and the person's
    own phone passwords (names, when and from which address each was last used; never the password)."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    items = await asyncio.to_thread(calendar_devices.listing, who.uid)
    on, contacts = cs.phones_on(store), contacts_store.contacts_on(store)
    return {"on": on, "contacts": contacts, "user": principal.username, "path": DAV_PATH, "passwords": items}


@router.get(
    "/profile",
    response_class=Response,
    responses={200: {"content": {"application/x-apple-aspen-config": {}}, "description": "The set-up file"}},
)
async def calendar_phone_profile(request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The iPhone set-up file (.mobileconfig): a CalDAV account, and a CardDAV one while phones sync
    contacts, at this server's address as the browser reached it, over HTTPS, with the person's user
    name and /dav/. It holds no password: the iPhone asks for a phone password once. Made only over
    HTTPS, from home or Tailscale, while phones may sync; never for plain HTTP, where a phone would
    send its password unencrypted."""
    from backend.api.caldav import from_home_or_tailnet, secure_request

    who = _who(principal)
    refuse_unless_person(principal)
    store = await asyncio.to_thread(cs.load)
    if not _any_on(store):
        raise ApiError(409, OFF, "calendar_phones_off")
    if not secure_request(request):  # HTTPS, or Tailscale's own HTTPS in front on this machine
        raise ApiError(409, WHERE, "calendar_profile_where")
    host = calendar_profile.valid_address(request.url.hostname)
    if not host or not await asyncio.to_thread(from_home_or_tailnet, request):
        raise ApiError(409, WHERE, "calendar_profile_where")
    data = calendar_profile.ios_profile(
        host,
        request.url.port,
        principal.username,
        who.uid,
        calendars=cs.phones_on(store),
        contacts=contacts_store.contacts_on(store),
    )
    return Response(
        content=data,
        media_type="application/x-apple-aspen-config",
        headers={
            "Content-Disposition": 'attachment; filename="Kiboto calendars.mobileconfig"',
            "Cache-Control": "no-store",
        },
    )


@router.post("", response_model=PhoneMadeOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_phone_add(body: PhoneIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A phone password for one phone: it opens the person's calendars and tasks, and their
    contacts while phones sync them, at /dav/ and nothing else. Shown this once; made only from a
    person's own sign-in, while phones may sync."""
    who = _who(principal)
    refuse_unless_person(principal)
    store = await asyncio.to_thread(cs.load)
    if not _any_on(store):
        raise ApiError(409, OFF, "calendar_phones_off")
    if not body.name.strip():
        raise ApiError(422, "Give the phone a name.", "bad_request")
    try:
        password, item = await asyncio.to_thread(calendar_devices.make, who.uid, body.name)
    except ValueError as e:
        raise ApiError(409, str(e), "calendar_phones_full") from e
    _log("api_token.created", principal, item["name"])
    return {"password": password, "item": item}


@router.delete("/{token_id}", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_phone_remove(token_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Removes one of the person's phone passwords: that phone stops syncing at its next try. The
    security log records it, as it records making one."""
    who = _who(principal)
    mine = await asyncio.to_thread(calendar_devices.listing, who.uid)
    name = next((str(p["name"]) for p in mine if p["token_id"] == token_id), "")
    if not await asyncio.to_thread(calendar_devices.remove, who.uid, token_id):
        raise ApiError(404, "No such phone password.", "not_found")
    _log("api_token.removed", principal, name)
    return {"status": "ok"}


@router.patch("/household", response_model=SwitchOut, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_phones_switch(body: SwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns "Let phones sync calendars" on or off for the household. Off, /dav/ answers 404 for
    everyone; the phone passwords stay and work again once it is on."""
    _who(principal)

    def change(store: dict[str, Any]) -> bool:
        store.setdefault("household", {})["phones"] = body.on
        return body.on

    return {"on": await asyncio.to_thread(cs.transact, change)}


@router.patch("/contacts", response_model=SwitchOut, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_phones_contacts(body: SwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns "Let phones sync contacts" on or off for the household (CardDAV: each person's My
    contacts and the shared Household address book). Off, /dav/addressbooks/ answers 404 for
    everyone; the contacts and the phone passwords stay."""
    _who(principal)

    def change(store: dict[str, Any]) -> bool:
        store.setdefault("household", {})["contacts"] = body.on
        return body.on

    return {"on": await asyncio.to_thread(cs.transact, change)}
