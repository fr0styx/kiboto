"""The Activity screen (administrators and Auditors), My activity (everyone), syslog and alerts."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, refuse_unless_person, require_scope
from backend.services import activity_timeline, activity_watch, audit_export, change_labels

router = APIRouter(tags=["Activity"])

AUDIT = Depends(require_scope("audit:read"))
ADMIN = Depends(require_scope("system:config"))


class SyslogIn(BaseModel):
    enabled: bool
    host: str = Field(default="", max_length=253)
    port: int = Field(default=514, ge=1, le=65535)
    transport: Literal["udp", "tcp"] = "udp"
    tls: bool = False
    verify: bool = True
    categories: list[str] = Field(default_factory=lambda: list(activity_watch.DEFAULT_CATEGORIES), max_length=6)


class AlertsIn(BaseModel):
    alerts: dict[str, bool] = Field(default_factory=dict)


def _check(category: str, trigger: str) -> None:
    if category and category not in change_labels.CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Unknown category {category!r}")
    if trigger and trigger not in activity_timeline.TRIGGERS:
        raise HTTPException(status_code=400, detail=f"Unknown trigger {trigger!r}")


def _homes() -> str:
    from backend.services.user_spaces import homes_root

    return homes_root()


def _filters(
    since: float | None = Query(None, ge=0),
    until: float | None = Query(None, ge=0),
    person: str = Query("", max_length=64),
    address: str = Query("", max_length=80),
    category: str = Query("", max_length=16),
    trigger: str = Query("", max_length=16),
    q: str = Query("", max_length=200),
) -> activity_timeline.Filters:
    _check(category, trigger)
    return activity_timeline.Filters(
        since=since,
        until=until,
        person=person.strip(),
        address=address.strip(),
        category=category,
        trigger=trigger,
        q=q.strip(),
        homes=_homes(),
    )


def retention() -> dict[str, int]:
    """How many days each kind of entry is kept, as the intro says it: sign-ins and changes follow
    KIBOTO_AUDIT_RETENTION_DAYS (0 = until deleted); file activity and system events are fixed."""
    from backend import event_store
    from backend.services import change_record, file_activity

    return {
        "signins": change_record.retention_days(),
        "files": file_activity.RETENTION_DAYS,
        "events": event_store.RETENTION_DAYS,
    }


def readers() -> list[dict[str, str]]:
    """Every role that may read the whole household's activity today (it holds audit:read, by name
    or by a wildcard), Kiboto's own first, so My activity can say who else sees a person's entries."""
    from backend import users_db
    from backend.auth import has_scope

    try:
        roles = users_db.list_roles()
    except (sqlite3.Error, OSError):  # the list is words on a page; it must not stop the page
        return []
    return [{"id": r["id"], "name": r["name"]} for r in roles if has_scope(r["scopes"], "audit:read")]


@router.get("/activity", dependencies=[AUDIT])
def activity(
    request: Request,
    f: activity_timeline.Filters = Depends(_filters),
    cursor: str = Query("", max_length=80),
    limit: int = Query(100, ge=1, le=activity_timeline.MAX_LIMIT),
) -> dict[str, Any]:
    """Everything Kiboto recorded, newest first: changes, sign-ins and security events, file
    activity and the event log, filtered and paged on the server. An entry whose address is the
    reader's own, the reverse proxy's or the NAS's says so in `no_block` (it can't be blocked)."""
    from backend.api.security import own_address_judge

    out = activity_timeline.page(f, limit=limit, cursor=cursor)
    out["retention"] = retention()
    judge = own_address_judge(request)
    for item in out.get("items") or []:
        if isinstance(item, dict) and item.get("address"):
            kind = judge(str(item["address"]))
            if kind:
                item["no_block"] = kind
    return out


@router.get("/activity/groups", dependencies=[AUDIT])
def activity_groups(
    by: Literal["person", "address"] = "person",
    f: activity_timeline.Filters = Depends(_filters),
) -> dict[str, Any]:
    """How many entries each person or address has under the same filters."""
    return {"by": by, "groups": activity_timeline.groups(f, by)}


@router.get("/activity/export", dependencies=[AUDIT])
def activity_export(
    request: Request,
    format: Literal["csv", "json"] = "csv",
    f: activity_timeline.Filters = Depends(_filters),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Exactly what the filters leave, as CSV or JSON, up to audit_export.MAX_ROWS of the newest; when
    more match, the file and the X-Kiboto-Truncated header say so. The export itself is recorded."""
    from backend.users_db import log_security_event

    rows = activity_timeline.everything(f, audit_export.MAX_ROWS + 1)
    stopped_at = audit_export.MAX_ROWS if len(rows) > audit_export.MAX_ROWS else 0
    rows = rows[: audit_export.MAX_ROWS]
    chosen = {
        k: v
        for k, v in {
            "since": f.since,
            "until": f.until,
            "person": f.person,
            "address": f.address,
            "category": f.category,
            "trigger": f.trigger,
            "q": f.q,
        }.items()
        if v not in (None, "")
    }
    log_security_event(
        "activity.exported",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        actor_user_agent=request.headers.get("user-agent", "")[:300],
        details={"rows": len(rows), "format": format, "filters": chosen, "truncated": bool(stopped_at)},
    )
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if format == "json":
        body, media = audit_export.timeline_json(rows, chosen, stopped_at), "application/json"
    else:
        body, media = audit_export.timeline_csv(rows, stopped_at), "text/csv; charset=utf-8"
    headers = {
        "Content-Disposition": f'attachment; filename="kiboto-activity-{day}.{format}"',
        "Cache-Control": "no-store",
    }
    if stopped_at:
        headers["X-Kiboto-Truncated"] = str(stopped_at)  # the page says the newest only were saved
    return Response(content=body, media_type=media, headers=headers)


@router.get("/activity/mine")
def my_activity(
    since: float | None = Query(None, ge=0),
    until: float | None = Query(None, ge=0),
    category: str = Query("", max_length=16),
    q: str = Query("", max_length=200),
    cursor: str = Query("", max_length=80),
    limit: int = Query(50, ge=1, le=activity_timeline.MAX_LIMIT),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """The signed-in person's own sign-ins, devices and changes; never anyone else's, whatever
    is asked: the account comes from the session, not from a parameter."""
    refuse_unless_person(principal)
    _check(category, "")
    if not principal.user_id:
        return {"items": [], "next": None, "readers": readers()}
    f = activity_timeline.Filters(
        since=since,
        until=until,
        user_id=principal.user_id,
        username=principal.username,
        category=category,
        q=q.strip(),
        sources=("change", "security", "file"),
        homes=_homes(),
    )
    out = activity_timeline.page(f, limit=limit, cursor=cursor)
    out["readers"] = readers()
    return out


@router.get("/activity/settings", dependencies=[ADMIN])
def activity_settings() -> dict[str, Any]:
    """Syslog forwarding and activity alerts, with how sending is going."""
    return activity_watch.public_state()


@router.put("/activity/syslog", dependencies=[ADMIN])
def save_syslog(req: SyslogIn) -> dict[str, Any]:
    """Saves where the copy of the activity goes. Off by default; the server's certificate is
    checked over TLS unless turned off."""
    values = req.model_dump()
    values["host"] = values["host"].strip()
    if req.enabled or values["host"]:
        why = activity_watch.validate_host(values["host"])
        if why:
            raise HTTPException(status_code=400, detail=why)
    if req.tls and req.transport != "tcp":
        raise HTTPException(status_code=400, detail="TLS needs TCP.")
    bad = [c for c in req.categories if c not in change_labels.CATEGORIES]
    if bad:
        raise HTTPException(status_code=400, detail=f"Unknown category {bad[0]!r}")
    activity_watch.save_syslog(values)
    return activity_watch.public_state()


@router.post("/activity/syslog/test", dependencies=[ADMIN])
def test_syslog(req: SyslogIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Sends one test entry with the settings given (saved or not) and says how it went."""
    host = req.host.strip()
    why = activity_watch.validate_host(host)
    if why:
        raise HTTPException(status_code=400, detail=why)
    if req.tls and req.transport != "tcp":
        raise HTTPException(status_code=400, detail="TLS needs TCP.")
    ok, error, kind = activity_watch.test_message({**req.model_dump(), "host": host}, by=principal.username)
    return {"ok": ok, "error": error, "error_kind": kind}


@router.put("/activity/alerts", dependencies=[ADMIN])
def save_alerts(req: AlertsIn) -> dict[str, Any]:
    """Which kinds of activity send an alert through the notification channels."""
    unknown = [k for k in req.alerts if k not in activity_watch.ALERT_KINDS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown alert {unknown[0]!r}")
    activity_watch.save_alerts(req.alerts)
    return activity_watch.public_state()
