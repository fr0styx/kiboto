"""Calendars shared with friends' boxes (Friends' Kiboto F8, ADR 0028), as Calendar's Settings shows
them. The rules are services/fed_calendar.py.

A person shares their own calendars; an administrator the Family calendar and the household's shared
ones; only with a friend's box this box allows Sharing. An administrator picks who here sees each
friend's calendar and whether they may change it. Changing an event of a friend's calendar goes
through Calendar's own routes (calendar_app), which send it to the friend's box."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field

from backend.api.calendar_app import who_or_refuse
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import calendar_store as cs
from backend.services import fed_calendar
from backend.services.calendar_store import CalendarError
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/calendar/friends", tags=["Calendar & Notes"])

WRITE = ("system:config", "shares:user_write")
MANAGE = ("system:config",)
ID = r"^[a-f0-9]{16}$"
LINK_STATUS = {"off": 409, "not_found": 404, "no_sharing": 409, "unreachable": 502}


class FriendsOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    on: bool = Field(description="Whether Friends' Kiboto is on")
    friends: list[dict[str, Any]] = Field(description="Friends' boxes: id, name, whether this box allows them Sharing")
    shareable: list[dict[str, Any]] = Field(description="The calendars the person may share")
    shares: list[dict[str, Any]] = Field(description="How those calendars are shared with friends' boxes")
    incoming: list[dict[str, Any]] | None = Field(default=None, description="Administrators: friends' calendars here")


class ShareIn(BaseModel):
    calendar: str = Field(..., pattern=ID)
    peer: str = Field(..., pattern=ID, description="The friend's box")
    name: str = Field(default="", max_length=64, description="The name the friend's box shows")
    detail: Literal["full", "busy"] = "busy"
    level: Literal["read", "write"] = "read"


class SharePatch(BaseModel):
    detail: Literal["full", "busy"] | None = None
    level: Literal["read", "write"] | None = None


class IncomingPatch(BaseModel):
    members: list[str] | None = Field(default=None, max_length=200)
    everyone: bool | None = None
    level: Literal["read", "write"] | None = Field(default=None, description="This box's level for its people")
    colour: str | None = Field(default=None, max_length=16)


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except CalendarError as e:
        raise ApiError(e.status, str(e), e.code) from None
    except LinkError as e:
        raise ApiError(LINK_STATUS.get(e.key, 400), str(e), f"fed_{e.key}") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


@router.get("", response_model=FriendsOut)
async def calendar_friends(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether Friends' Kiboto is on, the friends' boxes, the calendars the person may share and
    how they are shared; for administrators also the friends' calendars here and their people
    (never their events)."""
    who = who_or_refuse(principal)
    return await _run(lambda: fed_calendar.status(cs.load(), who))


@router.post("/shares", dependencies=[Depends(require_scope(*WRITE))])
async def calendar_friends_share(body: ShareIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Shares a calendar with a friend's box: full details or busy only (busy only is read only), to
    read or to read and change. The same calendar and box again changes how it is shared. 409
    fed_no_sharing when this box does not allow that box Sharing."""
    who = who_or_refuse(principal)
    args = (who, body.calendar, body.peer, body.name, body.detail, body.level, _actor(principal))
    return {"share": await _run(fed_calendar.share, *args)}


@router.patch("/shares/{share_id}", dependencies=[Depends(require_scope(*WRITE))])
async def calendar_friends_change(
    body: SharePatch,
    share_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Changes how a calendar is shared; the friend's box takes it at its next look."""
    who = who_or_refuse(principal)
    return {"share": await _run(fed_calendar.change_share, who, share_id, body.detail, body.level, _actor(principal))}


@router.delete("/shares/{share_id}", dependencies=[Depends(require_scope(*WRITE))])
async def calendar_friends_stop(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Stops sharing a calendar; the friend's box drops its copy."""
    who = who_or_refuse(principal)
    await _run(fed_calendar.stop_share, who, share_id, _actor(principal))
    return {"status": "ok"}


@router.patch("/incoming/{cal_id}", dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_friends_people(
    body: IncomingPatch,
    cal_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Who here sees a friend's calendar (some people or everyone at home; kids look only, guests
    never), whether they may change it (the lower of both boxes' levels counts), and its colour."""
    who_or_refuse(principal)
    cal = await _run(fed_calendar.set_people, cal_id, body.members, body.everyone, body.level, body.colour)
    return {"calendar": {k: cal.get(k) for k in ("id", "name", "everyone", "ours", "level", "colour", "members")}}


@router.post("/sync", dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_friends_sync(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Reads the friends' calendars again now (otherwise every 15 minutes, and soon after they change)."""
    who_or_refuse(principal)
    return {"changed": await _run(fed_calendar.pull_due, float("inf"))}
