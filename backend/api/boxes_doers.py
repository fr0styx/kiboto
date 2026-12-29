"""Several Kiboto boxes from one place (ADR 0030), batch M5: the actions another household box may ask
here whose code lives in the API layer: Kiboto's own update, restart, shut down and a pool's scrub
(backend/services/boxes_power.py has the rest and the rules).

Each runs the route's own function, as the machines' power does in api/boxes.py: the update its check
first, then the same apply as Settings › Updates (its health gate and way back stay this box's); restart
and shut down the power routes (machines first), a few seconds after the answer; the scrub the storage
route. What went wrong stays in this box's log; the asking box gets only a short reason."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import boxes_act, boxes_power


def _update(_target: str, person: dict[str, Any]) -> dict[str, Any]:
    """Kiboto's update to the newest version of this box's channel: checked here first, then applied as
    Settings › Updates applies it. Refused when Kiboto is up to date or work is running here."""
    from backend.api.system import ApplySystemUpdateRequest, check_system_updates, post_apply_system_update
    from backend.services import update_watch

    boxes_power.on_kiboto_os()
    channel = update_watch.channel()
    try:
        found = asyncio.run(check_system_updates(force=True, channel=channel))
    except StarletteHTTPException as e:
        raise boxes_act.Refused("failed", str(e.detail)[:200]) from None
    if not isinstance(found, dict) or not found.get("update_available"):
        raise boxes_act.Refused("current", "Kiboto is up to date on this box.")
    latest = str(found.get("latest_version") or "")[:40]
    req = ApplySystemUpdateRequest(
        channel=channel, confirmed_version=latest, confirmed_digest=str(found.get("registry_digest") or "")[:80]
    )
    boxes_power.tell("boxes_update", person, latest)
    principal = AuthenticatedPrincipal(user_id=person["user_id"], username=person["username"])
    try:
        out = asyncio.run(post_apply_system_update(req, principal))
    except ApiError as e:
        raise boxes_act.Refused(
            "busy" if e.error == "busy_jobs" else "failed", str(e.detail)[: boxes_act.WHY_CHARS]
        ) from None
    except StarletteHTTPException as e:
        raise boxes_act.Refused("failed", str(e.detail)[: boxes_act.WHY_CHARS]) from None
    if not isinstance(out, dict):  # an answer that asks something of the person here
        raise boxes_act.Refused("on_the_box", "This update asks for a confirmation on the box itself.")
    return {"to": latest, "status": str(out.get("status") or "")[:20]}


def _power(action: str) -> boxes_act.Doer:
    """Restart ("reboot") or shut down ("shutdown") this box with the power routes' own code, a few seconds
    after the answer: refused at once when nothing here can do it."""

    def do(_target: str, person: dict[str, Any]) -> dict[str, Any]:
        from backend.api.system import nothing_in_the_way, system_reboot, system_shutdown
        from backend.services import host_power

        boxes_power.on_kiboto_os()
        able = host_power.can(action)
        if not able.get("ok"):
            raise boxes_act.Refused("on_the_box", str(able.get("why") or "")[:200])
        try:  # what would hold the route back is said now: its own refusal comes after this answer
            nothing_in_the_way()
        except ApiError as e:
            raise boxes_act.Refused("busy", str(e.detail)[:200]) from None
        boxes_power.tell("boxes_restart" if action == "reboot" else "boxes_shutdown", person)
        route = system_reboot if action == "reboot" else system_shutdown
        boxes_power.later(lambda: asyncio.run(route()))
        return {"in": int(boxes_power.POWER_DELAY)}

    return do


def _scrub(target: str, _person: dict[str, Any]) -> dict[str, Any]:
    """A pool's scrub (or an array's parity check) through the storage route: it reads every block, so
    the pool is slower while it runs."""
    from backend.api.storage import StorageScrubRequest, trigger_storage_scrub

    try:
        trigger_storage_scrub(StorageScrubRequest(pool_id=target, action="start"))
    except StarletteHTTPException as e:
        raise boxes_act.Refused("failed", str(e.detail)[:200]) from None
    except ValueError as e:  # not a pool's name
        raise boxes_act.Refused("failed", str(e)[:200]) from None
    return {}


boxes_act.DOERS.update(
    {
        "manage.update.apply": _update,
        "manage.power.restart": _power("reboot"),
        "manage.power.shutdown": _power("shutdown"),
        "manage.pool.scrub": _scrub,
    }
)
