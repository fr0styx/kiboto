"""Kib's Paperwork view (later-paperwork). See backend/services/kib_paperwork.py."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal
from backend.errors import ShownServerError
from backend.services import kib_paperwork
from backend.services.ai_access import require_ai_search

router = APIRouter(tags=["AI"])
NO_MOVE = ("kid", "guest")  # kids read the household's paper, they don't file it (as in Papers)


class PaperworkItem(BaseModel):
    id: int = Field(description="The document's id in Kib's index.")
    path: str = Field(description="Where the document is now.")
    name: str = Field(description="The file's name.")
    kind: str = Field(description="bill (bills and receipts), statement or contract.")
    date: str = Field(description="The date found in it (YYYY-MM-DD), empty when none.")
    year: str = Field(description="The year of that date, empty when none.")
    amount: float | None = Field(description="The total found in it, when one was.")
    currency: str = Field(description="The total's currency code, empty when no total.")
    sender: str = Field(description="Who sent it, when the text says.")
    category: str = Field(description="What it is about (utilities, insurance, tax ...), for the folder offered.")
    root: str = Field(description="The shared or own folder it lives in; the folder offered is inside it.")
    folder: str = Field(description="Its folder now, inside that root.")
    changed: int = Field(description="When the file last changed (seconds).")


class PaperworkMonth(BaseModel):
    month: str = Field(description="YYYY-MM.")
    count: int = Field(description="How many documents are dated in it.")
    totals: list[dict[str, Any]] = Field(description="The sum of the totals found, one per currency.")


class Paperwork(BaseModel):
    on: bool = Field(description="Whether the person turned the Paperwork view on in Kib's settings.")
    may_move: bool = Field(default=False, description="Whether the page offers to file documents (not kids or guests).")
    items: list[PaperworkItem] = Field(default_factory=list)
    months: list[PaperworkMonth] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict, description="Documents per kind, before the filters.")
    years: list[str] = Field(default_factory=list, description="The years the documents are dated in.")


@router.get("/ai/paperwork", response_model=Paperwork)
async def get_paperwork(
    kind: str = Query("", pattern="^(|bill|statement|contract)$"),
    year: str = Query("", pattern=r"^(|\d{4})$"),
    month: str = Query("", pattern=r"^(|\d{4}-\d{2})$"),
    principal: AuthenticatedPrincipal = Depends(require_ai_search),
) -> dict[str, Any]:
    """The bills, receipts, contracts and statements Kib found in the files this person may read, with
    dates, totals and totals per month; empty until they turn the view on. Read from the index alone."""
    from backend.services.rag_engine import get_rag_engine
    from backend.users_db import get_user_by_id

    if str(principal.role_id or "") == "guest":
        raise ShownServerError("Guests don't see the household's paperwork.", status_code=403, error="no_paperwork")
    user = get_user_by_id(principal.user_id) if principal.user_id else None
    if not kib_paperwork.is_on(user):
        return {"on": False}
    out = await asyncio.to_thread(kib_paperwork.listing, get_rag_engine(), principal, kind, year, month)
    return {**out, "may_move": str(principal.role_id or "") not in NO_MOVE}
