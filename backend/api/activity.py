"""The Activity screen (administrators and Viewers; Storage admins read file changes in shared folders
only), My activity (everyone), the household's Activity settings, syslog and alerts."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend import activity_options
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    is_person_session,
    refuse_unless_person,
    require_scope,
)
from backend.errors import ApiError, error_response
from backend.services import activity_timeline, activity_unlock, activity_watch, audit_export, change_labels

router = APIRouter(tags=["Activity"])

# audit:read reads the whole household's record; activity:files (Storage admins, 9 Dec answers) reads
# file changes in shared folders only: no sign-ins, devices, addresses or settings changes
FILES_ONLY = "activity:files"
AUDIT = Depends(require_scope("audit:read", FILES_ONLY))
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


class OptionsIn(BaseModel):
    signins: int | None = Field(
        default=None, description="Days sign-ins and changes are kept: 90, 365, 730 or 0 (until deleted)."
    )
    files: int | None = Field(default=None, description="Days file changes and system events are kept: 30, 90 or 180.")
    show_system: bool | None = Field(
        default=None, description="Whether system events show in the household list under Everything."
    )
    ask_password: bool | None = Field(
        default=None, description="Whether the household list asks each reader for their own password first."
    )


NO_KEYS = (
    'The household\'s activity asks for a password first ("Ask for my password first" is on), so an API key '
    "can't read it. Sign in to Kiboto to see it."
)


class UnlockIn(BaseModel):
    current_password: str = Field(default="", max_length=256)


def _unlocked(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> None:
    """With "Ask for my password first" on, the household list shows in a person's session only after
    they gave their own password there (POST /activity/unlock), for activity_unlock.GRACE_SECONDS. An
    API key is refused whatever its scopes (audit:read included): it can't give a password, and a
    copied key must not read what the switch keeps behind one (secfix1). A sign-in proxy without a
    Kiboto session can't give a password either, so the list stays shut for it while the switch is on."""
    if not activity_options.ask_password():
        return
    if principal.is_api_token:
        raise ApiError(403, NO_KEYS, "session_required")
    from backend.services.private_pass import from_request

    if not from_request(principal) or activity_unlock.has(principal):
        return  # Kiboto's own work, or the password was given
    raise ApiError(403, "Enter your password to see the household's activity.", activity_unlock.ERROR)


HOUSEHOLD = [AUDIT, Depends(_unlocked)]


def files_only(principal: AuthenticatedPrincipal) -> bool:
    """A reader with activity:files but not audit:read (a Storage admin)."""
    return not principal.has_scope("audit:read")


def _limit(f: activity_timeline.Filters, principal: AuthenticatedPrincipal) -> activity_timeline.Filters:
    """What this reader may see of the filters asked: a Storage admin gets file changes in shared
    folders only, and no address search; system events come with the System kind, or under every
    kind when the household turned them on."""
    if files_only(principal):
        f.sources, f.shared_only, f.address = ("file",), True, ""
    elif not (f.category == "system" or activity_options.show_system()):
        f.sources = tuple(s for s in f.sources if s != "event")
    return f


def _no_place(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries without the address and the device (a Storage admin's view, a kid's own list)."""
    for item in items:
        if isinstance(item, dict):
            item["address"], item["device"] = "", ""
            item.pop("no_block", None)
    return items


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
    """How many days each kind of entry is kept, as the page says it: the household's choice in
    Activity's Settings, else KIBOTO_AUDIT_RETENTION_DAYS for sign-ins and changes (0 = until
    deleted) and 90 days for file activity and system events."""
    return dict(activity_options.state()["retention"])


def readers(with_people: bool = False) -> list[dict[str, Any]]:
    """Every role that may read the household's activity today, Kiboto's own first, so My activity
    and Activity's Settings can say who else sees a person's entries: all of them (audit:read, by
    name or by a wildcard), or `files_only` (activity:files: file changes in shared folders)."""
    from backend import users_db
    from backend.auth import has_scope

    try:
        roles = users_db.list_roles()
    except (sqlite3.Error, OSError):  # the list is words on a page; it must not stop the page
        return []
    out: list[dict[str, Any]] = []
    for r in roles:
        if has_scope(r["scopes"], "audit:read"):
            out.append({"id": r["id"], "name": r["name"], "files_only": False})
        elif has_scope(r["scopes"], FILES_ONLY):
            out.append({"id": r["id"], "name": r["name"], "files_only": True})
    if with_people:  # My activity names them: "Den (administrator) can see all of it"
        _add_people(out)
    return out


def _add_people(out: list[dict[str, Any]]) -> None:
    """Each reader role's people (turned on, up to 6 names): the household's members see who reads
    their record, as they already see each other on the lock screen."""
    from backend import users_db

    try:
        people = users_db.list_users()
    except (sqlite3.Error, OSError):
        return
    for r in out:
        r["people"] = sorted(
            str(u.get("display_name") or u.get("username") or "")
            for u in people
            if u.get("role_id") == r["id"] and str(u.get("status") or "active") == "active"
        )[:6]


def _display_names(usernames: set[str]) -> dict[str, str]:
    """{username: display name} for the people named, where the household gave one: rows and the
    Who list read "Sam", not "sam". A deleted person keeps the name the record has."""
    from backend import users_db

    wanted = {u for u in usernames if u}
    if not wanted:
        return {}
    try:
        people = users_db.list_users()
    except (sqlite3.Error, OSError):
        return {}
    return {
        str(u.get("username")): str(u.get("display_name"))
        for u in people
        if u.get("username") in wanted and u.get("display_name") and u.get("display_name") != u.get("username")
    }


@router.get("/activity", dependencies=HOUSEHOLD)
def activity(
    request: Request,
    f: activity_timeline.Filters = Depends(_filters),
    cursor: str = Query("", max_length=80),
    limit: int = Query(100, ge=1, le=activity_timeline.MAX_LIMIT),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Everything Kiboto recorded, newest first: changes, sign-ins and security events, file
    activity and the event log, filtered and paged on the server. An entry whose address is the
    reader's own, the reverse proxy's or the NAS's says so in `no_block` (it can't be blocked).
    System events come with the System kind, or always when the household turned them on
    (`show_system`); a Storage admin (`files_only`) reads file changes in shared folders only,
    without addresses or devices."""
    from backend.api.security import own_address_judge

    out = activity_timeline.page(_limit(f, principal), limit=limit, cursor=cursor)
    out["retention"] = retention()
    out["show_system"] = activity_options.show_system()
    out["files_only"] = files_only(principal)
    out["names"] = _display_names({str(i.get("person") or "") for i in out.get("items") or [] if isinstance(i, dict)})
    if out["files_only"]:
        _no_place(out.get("items") or [])
        return out
    judge = own_address_judge(request)
    for item in out.get("items") or []:
        if isinstance(item, dict) and item.get("address"):
            kind = judge(str(item["address"]))
            if kind:
                item["no_block"] = kind
    return out


@router.get("/activity/groups", dependencies=HOUSEHOLD)
def activity_groups(
    by: Literal["person", "address"] = "person",
    f: activity_timeline.Filters = Depends(_filters),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """How many entries each person or address has under the same filters (by person only for a
    Storage admin, who reads no addresses)."""
    if by == "address" and files_only(principal):
        raise HTTPException(status_code=403, detail="Storage admins see file changes, not addresses.")
    groups = activity_timeline.groups(_limit(f, principal), by)
    names = _display_names({str(g.get("key") or "") for g in groups}) if by == "person" else {}
    return {"by": by, "groups": groups, "names": names}


@router.get("/activity/summary", dependencies=HOUSEHOLD)
def activity_summary(
    f: activity_timeline.Filters = Depends(_filters),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Counts for the household's "This week" card (the last 7 days unless `since` is given):
    entries by kind, failed sign-ins and sign-ins from a new device."""
    if f.since is None:
        f.since = time.time() - 7 * 86400
    counts = activity_timeline.summary(_limit(f, principal))
    if files_only(principal):  # a Storage admin: file changes only, no sign-in figures (not even 0)
        kept = {k: counts.get(k, 0) for k in ("files", "many_at_once")}
        return {"since": f.since, "counts": kept, "files_only": True}
    return {"since": f.since, "counts": counts}


@router.post("/activity/unlock", dependencies=[AUDIT])
async def unlock_household(data: UnlockIn, request: Request) -> Any:
    """The reader's own password, for the household list while "Ask for my password first" is on: it
    shows in this browser session for activity_unlock.GRACE_SECONDS. Wrong ones count toward a lock
    of the account's tries; every entry, right or wrong, is written to the security log."""
    from backend.api.auth import (
        authenticated_user,
        clear_failures,
        lockout_remaining,
        rate_limited,
        recheck_signin,
        register_failure,
    )
    from backend.users_db import log_security_event

    user = authenticated_user(request)
    if not user:
        return error_response(401, "Sign in first.", error="unauthorized")
    if not is_person_session(user):
        return error_response(403, "Only a person signed in to Kiboto can do this.", error="session_required")
    key = f"activity-unlock:{user['id']}"
    wait = lockout_remaining(key)
    if wait > 0:
        return rate_limited(wait)
    note = {"actor_id": user["id"], "actor_username": user["username"], "actor_ip": client_ip(request)}
    if not await recheck_signin(user, data.current_password):
        register_failure(key, is_ip=False)
        log_security_event("activity.unlock_refused", "failure", **note)
        return error_response(403, "That password isn't right.", error="invalid_credentials")
    clear_failures(key)
    try:
        until = activity_unlock.grant(get_current_principal(request))
    except ValueError as e:  # a token or a sign-in proxy: no session to keep it open in
        return error_response(403, str(e), error="session_required")
    minutes = activity_unlock.GRACE_SECONDS // 60
    log_security_event("activity.unlocked", "success", details={"minutes": minutes}, **note)
    return {"status": "ok", "until": until, "minutes": minutes}


@router.get("/activity/export", dependencies=HOUSEHOLD)
def activity_export(
    request: Request,
    format: Literal["csv", "json"] = "csv",
    f: activity_timeline.Filters = Depends(_filters),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Exactly what the filters leave, as CSV or JSON, up to audit_export.MAX_ROWS of the newest; when
    more match, the file and the X-Kiboto-Truncated header say so. The export itself is recorded."""
    rows = activity_timeline.everything(_limit(f, principal), audit_export.MAX_ROWS + 1)
    if files_only(principal):
        _no_place(rows)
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
    return _exported(request, principal, rows, chosen, stopped_at, format)


def _exported(
    request: Request,
    principal: AuthenticatedPrincipal,
    rows: list[dict[str, Any]],
    chosen: dict[str, Any],
    stopped_at: int,
    format: str,
    mine: bool = False,
) -> Response:
    """The file of an export, recorded as one (activity.exported)."""
    from backend.users_db import log_security_event

    details = {"rows": len(rows), "format": format, "filters": chosen, "truncated": bool(stopped_at)}
    log_security_event(
        "activity.exported",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        actor_user_agent=request.headers.get("user-agent", "")[:300],
        details={**details, "mine": True} if mine else details,
    )
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if format == "json":
        body, media = audit_export.timeline_json(rows, chosen, stopped_at), "application/json"
    else:
        body, media = audit_export.timeline_csv(rows, stopped_at), "text/csv; charset=utf-8"
    headers = {
        "Content-Disposition": f'attachment; filename="kiboto-{"my-" if mine else ""}activity-{day}.{format}"',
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
    is asked: the account comes from the session, not from a parameter. A kid's list carries no
    addresses or devices (9 Dec answers)."""
    refuse_unless_person(principal)
    _check(category, "")
    if not principal.user_id:
        return {"items": [], "next": None, "readers": readers(), "retention": retention()}
    out = activity_timeline.page(_mine(principal, since, until, category, q), limit=limit, cursor=cursor)
    if principal.role_id == "kid":
        _no_place(out.get("items") or [])
    out["readers"] = readers(with_people=True)
    out["retention"] = retention()
    out["oldest"] = activity_timeline.oldest(principal.user_id, principal.username or "")
    return out


@router.get("/activity/mine/export")
def my_activity_export(
    request: Request,
    format: Literal["csv", "json"] = "csv",
    since: float | None = Query(None, ge=0),
    until: float | None = Query(None, ge=0),
    category: str = Query("", max_length=16),
    q: str = Query("", max_length=200),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Download mine: the signed-in person's own entries under the same filters as their list, never
    anyone else's (the account comes from the session). A kid's list stays on the screen: no file."""
    refuse_unless_person(principal)
    if principal.role_id == "kid":
        raise HTTPException(status_code=403, detail="A kid's activity can't be downloaded.")
    _check(category, "")
    rows = (
        activity_timeline.everything(_mine(principal, since, until, category, q), audit_export.MAX_ROWS + 1)
        if principal.user_id
        else []
    )
    stopped_at = audit_export.MAX_ROWS if len(rows) > audit_export.MAX_ROWS else 0
    rows = rows[: audit_export.MAX_ROWS]
    chosen = {
        k: v for k, v in {"since": since, "until": until, "category": category, "q": q}.items() if v not in (None, "")
    }
    return _exported(request, principal, rows, chosen, stopped_at, format, mine=True)


def _mine(
    principal: AuthenticatedPrincipal, since: float | None, until: float | None, category: str = "", q: str = ""
) -> activity_timeline.Filters:
    return activity_timeline.Filters(
        since=since,
        until=until,
        user_id=principal.user_id,
        username=principal.username,
        category=category,
        q=q.strip(),
        sources=("change", "security", "file"),
        homes=_homes(),
    )


@router.get("/activity/mine/summary")
def my_activity_summary(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The person's own "This week" counts (kids see these above their list)."""
    refuse_unless_person(principal)
    since = time.time() - 7 * 86400
    if not principal.user_id:
        return {"since": since, "counts": {}}
    return {"since": since, "counts": activity_timeline.summary(_mine(principal, since, None))}


@router.get("/activity/mine/attention")
def my_activity_attention(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """What in the person's own record needs a look: sign-ins from a new device (14 days) and
    repeated wrong passwords (7 days). The page leaves out what they marked "This was me"."""
    refuse_unless_person(principal)
    out = activity_timeline.attention(principal.user_id or "", time.time())
    if principal.role_id == "kid":  # a kid's list names no address (9 Dec answers)
        for item in [*out["new_devices"], *([out["wrong_passwords"]] if out["wrong_passwords"] else [])]:
            item["address"] = ""
    return out


@router.get("/activity/options", dependencies=[AUDIT])
def activity_options_read() -> dict[str, Any]:
    """The household's keep times and whether system events show under Everything, with the
    roles that read the household's activity."""
    return {**activity_options.state(), "readers": readers(with_people=True)}


@router.put("/activity/options", dependencies=[ADMIN])
def activity_options_save(req: OptionsIn) -> dict[str, Any]:
    """Saves the keep times (chosen from the lists), the System events switch and Ask for my
    password first."""
    try:
        state = activity_options.save(req.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {**state, "readers": readers()}


@router.get("/activity/settings", dependencies=[ADMIN])
def activity_settings() -> dict[str, Any]:
    """Syslog forwarding and activity alerts, with how sending is going, and the household's
    keep times."""
    return {
        **activity_watch.public_state(),
        "options": activity_options.state(),
        "export_max": audit_export.MAX_ROWS,  # Advanced: the most rows in one download
    }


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
