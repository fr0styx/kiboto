"""Helper accounts (mkt-g): Settings › People › Add a helper. An administrator adds a sign-in for a
trusted person for 1 hour, 24 hours, 3 days or 7 days, gives more time (at most 7 days from now) or
ends it. What a helper may do is backend/helper_access.py's; removing one is People's own delete."""

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, refuse_unless_person, require_scope
from backend.errors import ApiError, SaidError
from backend.services import change_record, helper_accounts
from backend.users_db import log_security_event

router = APIRouter(tags=["Helpers"])
Length = Literal["1h", "24h", "3d", "7d"]


class HelperRow(BaseModel):
    id: str
    username: str
    display_name: str
    ends_at: float = Field(description="When the sign-in stops working (seconds since 1970)")
    ended: bool = Field(description="The end time has come: the helper can't sign in")
    note: str = ""
    signed_in: int = Field(0, description="Sessions open now")


class HelperList(BaseModel):
    helpers: list[HelperRow]


class HelperIn(BaseModel):
    name: str = Field(min_length=1, max_length=helper_accounts.NAME_MAX)
    length: Length = "24h"
    note: str = Field(default="", max_length=helper_accounts.NOTE_MAX)


class HelperMade(BaseModel):
    helper: HelperRow
    password: str = Field(description="The helper's password, shown this once")


class MoreTimeIn(BaseModel):
    length: Length = "24h"


def _log(event: str, principal: AuthenticatedPrincipal, request: Request, row: dict) -> None:
    change_record.detail(name=row["display_name"])  # Activity: "Added a helper: Sam"
    log_security_event(
        event,
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"helper": row["username"], "ends_at": int(row["ends_at"])},
    )


@router.get("/helpers", response_model=HelperList, dependencies=[Depends(require_scope("users:read"))])
def get_helpers() -> dict:
    """The helper accounts, the ones still running first."""
    return {"helpers": helper_accounts.listed()}


@router.post("/helpers", response_model=HelperMade)
def post_helper(
    data: HelperIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
) -> dict:
    """Adds a helper: a sign-in name and a password made here, shown once; it stops working at the end."""
    refuse_unless_person(principal)
    try:
        made = helper_accounts.add(data.name, data.length, data.note, made_by=principal.user_id)
    except SaidError as e:
        raise ApiError(400, str(e), "helper_invalid", text=e.text) from None
    _log("helper.added", principal, request, made["helper"])
    return made


def _one(user_id: str, change, *args) -> dict:
    try:
        return change(user_id, *args)
    except LookupError:
        raise ApiError(404, "There is no helper account with that id.", "not_found") from None


@router.post("/helpers/{user_id}/more-time", response_model=HelperRow)
def post_helper_more_time(
    user_id: str,
    data: MoreTimeIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
) -> dict:
    """Gives more time: the helper's sign-in now ends `length` from now (at most 7 days)."""
    refuse_unless_person(principal)
    row = _one(user_id, helper_accounts.extend, data.length)
    _log("helper.extended", principal, request, row)
    return row


@router.post("/helpers/{user_id}/end", response_model=HelperRow)
def post_helper_end(
    user_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
) -> dict:
    """Ends the helper's sign-in now; every session it has ends with it."""
    refuse_unless_person(principal)
    row = _one(user_id, helper_accounts.end)
    _log("helper.ended", principal, request, row)
    return row
