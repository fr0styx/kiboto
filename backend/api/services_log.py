"""Services and logs (Settings, System): the services this machine runs, starting one again, and the
log of Kiboto's parts. Kiboto OS only; administrators only, and the log only for a person who is signed in."""

import asyncio
import datetime
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend import runtime
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    is_person_session,
    refuse_unless_person,
    require_scope,
)
from backend.config import logger
from backend.errors import ApiError
from backend.logging_config import one_line
from backend.services import host_services, journal_log, services_page
from backend.users_db import log_security_event

router = APIRouter(tags=["System"])


def _kiboto_os() -> None:
    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="These services belong to the system Kiboto runs on.")


def _person(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> None:
    refuse_unless_person(principal)


ADMIN = Depends(require_scope("system:config"))
LOG = [ADMIN, Depends(_person), Depends(_kiboto_os)]

Service = Annotated[
    str, Query(max_length=220, description="A service's id, kernel, a failed unit, or empty: all of these")
]
Level = Annotated[Literal["problems", "all"], Query(description="problems: warnings and worse, the same one once")]
Since = Annotated[int, Query(ge=0, lt=1 << 53, description="The oldest time, in millionths of a second")]
Before = Annotated[int, Query(ge=0, lt=1 << 53, description="The newest time, the same; 0 for now")]
Skip = Annotated[int, Query(ge=0, le=journal_log.MAX_SKIP, description="From the last answer, to go on")]
Find = Annotated[str, Query(max_length=journal_log.MAX_FIND, description="Only lines with these words")]


@router.get("/system/machine/services", dependencies=[ADMIN])
async def get_machine_services(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """How each service of Kiboto OS is, and what else on the system has failed. For one that stopped, `why`
    has its last lines from the log (not for an API token)."""
    try:
        return await asyncio.to_thread(services_page.look, is_person_session(principal))
    except RuntimeError as e:
        logger.error("[Services] the services could not be read: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read system services.") from e


@router.post("/system/machine/services/{service_id}/restart", dependencies=[ADMIN])
async def restart_machine_service(
    service_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Starts a service from the fixed list again, through the host door."""
    _kiboto_os()
    try:
        res = await asyncio.to_thread(host_services.restart_service, service_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail="No such service") from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[Services] %s did not start again: %s", one_line(service_id), one_line(str(e)))
        raise ApiError(502, "The service did not start again.", "service_not_restarted") from e
    log_security_event(
        "system.service_restart",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"service": service_id},
    )
    return res


def _known(service: str) -> None:
    if service and not journal_log.may_ask(service):
        raise HTTPException(status_code=404, detail="No such service")


@router.get("/system/machine/log", dependencies=LOG)
async def get_machine_log(
    service: Service = "",
    level: Level = "problems",
    since: Since = 0,
    before: Before = 0,
    skip: Skip = 0,
    find: Find = "",
) -> dict[str, Any]:
    """One look at the log of Kiboto's parts, the newest first: up to 200 rows, about three seconds long. `ended` says
    whether everything since `since` was looked at; if not, ask again with the `before` and `skip` of the
    answer. It holds the services of /system/machine/services, the units that have failed and the kernel's own
    lines; with SSH also sign-ins and the names that were tried. Not in it: what other programs write, sign-ins
    at the machine, commands typed with sudo, and units that run what people typed or scheduled (`closed`).
    Passwords and keys that Kiboto recognizes are hidden."""
    _known(service)
    try:
        return await asyncio.to_thread(journal_log.read, service, level, since, before, skip, find)
    except ValueError as e:
        if str(e) == journal_log.NO_SERVICE:
            raise HTTPException(status_code=404, detail="No such service") from e
        raise HTTPException(status_code=400, detail=str(e)) from e
    except (OSError, RuntimeError) as e:
        if "try again later" in str(e):
            raise ApiError(429, "The log is being read already. Try again in a moment.", "log_busy") from e
        logger.error("[Services] the log could not be read: %s", one_line(str(e)))
        raise ApiError(502, "The log could not be read.", "log_not_read") from e


@router.get("/system/machine/log/file", dependencies=LOG)
def get_machine_log_file(
    service: Service = "", level: Level = "all", since: Since = 0, before: Before = 0, find: Find = ""
) -> StreamingResponse:
    """The same as a text file: at most 50,000 lines or 10 MB. Its first lines say what is hidden in it, and
    after five minutes of looking it ends with a line that says so."""
    _known(service)
    until = before or int(time.time() * services_page.SECOND)
    if since > until:
        raise HTTPException(status_code=400, detail="since must not be after before")
    name = f"kiboto-log-{datetime.date.today().isoformat()}.txt"
    return StreamingResponse(
        services_page.as_file(service=service, level=level, since=since, before=until, find=find.strip()),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )
