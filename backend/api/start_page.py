"""The start page kept by the browser (later-sw): the administrator's switch. See backend/services/start_page.py."""

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool

from backend.auth import require_scope
from backend.services import start_page

router = APIRouter(tags=["System"])


class StartPage(BaseModel):
    keep: StrictBool = Field(
        description="Browsers keep Kiboto's start page: it opens at once and says when it can't be reached."
    )


@router.get("/system/start-page", response_model=StartPage, dependencies=[Depends(require_scope("system:view"))])
def get_start_page() -> dict[str, Any]:
    """Whether browsers keep Kiboto's start page (off unless turned on)."""
    return {"keep": start_page.keeps(fresh=True)}


@router.put("/system/start-page", response_model=StartPage, dependencies=[Depends(require_scope("system:config"))])
def put_start_page(req: StartPage) -> dict[str, Any]:
    """Turns keeping the start page on or off; off makes every browser drop its copy at its next visit."""
    return {"keep": start_page.set_keep(req.keep)}
