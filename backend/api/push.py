"""Web Push subscription endpoints (M1)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.errors import ApiError
from backend.services import web_push

router = APIRouter(prefix="/push", tags=["Push notifications"])
# A person's phones and browsers, and the alerts sent to them, are the person's own: an API token
# (or a ticket made from one) may not add, list, remove or test them (OS9-UI-1)


class SubKeys(BaseModel):
    p256dh: str = Field(..., max_length=200)
    auth: str = Field(..., max_length=100)


class Subscription(BaseModel):
    endpoint: str = Field(..., max_length=1024)
    keys: SubKeys


class Unsubscribe(BaseModel):
    endpoint: str = Field(..., max_length=1024)


@router.get("/vapid-public-key")
def vapid_public_key(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, str]:
    return {"key": web_push.public_key()}


@router.post("/subscribe")
def subscribe(req: Subscription, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    refuse_unless_person(principal)
    try:
        web_push.subscribe(principal.username, req.model_dump(), request.headers.get("user-agent", ""))
    except web_push.EndpointTaken as e:
        raise ApiError(409, str(e), "push_taken") from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"status": "ok"}


@router.post("/unsubscribe")
def unsubscribe(req: Unsubscribe, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    refuse_unless_person(principal)
    return {"removed": web_push.unsubscribe(req.endpoint, principal.username)}


@router.get("/devices")
def devices(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> list[dict[str, Any]]:
    refuse_unless_person(principal)
    return [
        {
            "id": web_push.device_id(s["endpoint"]),
            "ua": s["ua"],
            "created": s["created"],
            "endpoint_host": s["endpoint"].split("/")[2],
        }
        for s in web_push.subscriptions(principal.username)
    ]


@router.delete("/devices/{device_id}")
def remove_device(
    device_id: str = Path(..., pattern=r"^[0-9a-f]{16}$"),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, bool]:
    """Stops notifications to one of your devices (a lost phone, an old browser)."""
    refuse_unless_person(principal)
    if not web_push.remove_device(device_id, principal.username):
        raise HTTPException(status_code=404, detail="That device was not found among yours.")
    return {"removed": True}


@router.post("/test", dependencies=[Depends(require_scope("system:config", "users:read", "system:view"))])
def test_push(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    refuse_unless_person(principal)
    from backend.services.notifications import alert_text, in_language, person_language

    title, body = in_language(
        "Kiboto test",
        "Notifications reach this device.",
        alert_text("test_push"),
        person_language(principal.username),
    )
    res = web_push.notify(title, body, users=[principal.username])
    if not res:
        raise HTTPException(status_code=404, detail="No device of yours has notifications turned on.")
    return {"sent": res}
