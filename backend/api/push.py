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


DEVICE_PATTERN = r"^[0-9a-f]{16}$"
DEVICE_ID = Path(..., pattern=DEVICE_PATTERN)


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
    """Your devices with the Kiboto app's pushes: paused or not, how many pushes wait for the app to
    check in, and (a kid's phone) which adult added it."""
    from backend.services import push_queue

    refuse_unless_person(principal)
    waiting = push_queue.waiting()
    out = []
    for s in web_push.subscriptions(principal.username):
        dev = web_push.device_id(s["endpoint"])
        out.append(
            {
                "id": dev,
                "ua": s["ua"],
                "created": s["created"],
                "endpoint_host": s["endpoint"].split("/")[2],
                "paused": bool(s.get("paused")),
                "waiting": waiting.get(dev, 0),
                "linked_by": str(s.get("linked_by") or ""),
            }
        )
    return out


class DeviceChange(BaseModel):
    paused: bool = Field(..., description="True: this device gets no pushes until it is turned on again.")


class DeviceOut(BaseModel):
    id: str
    paused: bool


@router.put("/devices/{device_id}", response_model=DeviceOut)
def change_device(
    req: DeviceChange,
    device_id: str = DEVICE_ID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DeviceOut:
    """Pauses one of your devices, or lets it get pushes again (Notification Center › Where you get them)."""
    refuse_unless_person(principal)
    if not web_push.set_paused(device_id, principal.username, req.paused):
        raise HTTPException(status_code=404, detail="That device was not found among yours.")
    return DeviceOut(id=device_id, paused=req.paused)


class CheckIn(BaseModel):
    device: str = Field(..., pattern=DEVICE_PATTERN, description="The id of this device (GET /push/devices).")


class WaitingPush(BaseModel):
    id: str | None = None
    title: str = ""
    body: str = ""
    level: str = "normal"
    url: str = "/"
    ts: int | float = 0


class CheckInOut(BaseModel):
    messages: list[WaitingPush] = Field(description="Pushes its push service did not take, oldest first.")


@router.post("/check-in", response_model=CheckInOut)
def check_in(req: CheckIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> CheckInOut:
    """The Kiboto app on a phone checks in (when it opens, and after a push): what waited for this
    device comes now and waits no more. Only one of your own devices."""
    from backend.services import push_queue

    refuse_unless_person(principal)
    mine = {web_push.device_id(s["endpoint"]) for s in web_push.subscriptions(principal.username)}
    if req.device not in mine:
        raise HTTPException(status_code=404, detail="That device was not found among yours.")
    return CheckInOut(messages=[WaitingPush(**m) for m in push_queue.take(req.device)])


class KidDevice(BaseModel):
    id: str
    ua: str = ""
    created: float = 0
    linked_by: str = Field(default="", description="The adult who added this phone; empty: it gets no pushes.")


class KidPhones(BaseModel):
    username: str
    display_name: str = ""
    devices: list[KidDevice]


def _adult(principal: AuthenticatedPrincipal) -> None:
    from backend.services.video_lists import adult

    refuse_unless_person(principal)
    if not adult(principal.role_id):
        raise ApiError(403, "Only an adult in the household adds a kid's phone.", "forbidden")


def _kids() -> dict[str, dict[str, Any]]:
    from backend.users_db import list_users

    return {str(u["username"]): u for u in list_users() if u.get("role_id") == "kid" and u.get("status") == "active"}


@router.get("/kids", response_model=list[KidPhones])
def kids_phones(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> list[KidPhones]:
    """The kids' phones with the Kiboto app, for an adult: which ones an adult added (they get pushes
    for Calendar and for folders shared with the kid only) and which wait for one."""
    _adult(principal)
    out = []
    for name, kid in sorted(_kids().items()):
        subs = web_push.subscriptions(name)
        if subs:
            out.append(
                KidPhones(
                    username=name,
                    display_name=str(kid.get("display_name") or ""),
                    devices=[
                        KidDevice(
                            id=web_push.device_id(s["endpoint"]),
                            ua=str(s.get("ua") or ""),
                            created=float(s.get("created") or 0),
                            linked_by=str(s.get("linked_by") or ""),
                        )
                        for s in subs
                    ],
                )
            )
    return out


class KidLink(BaseModel):
    linked: bool = Field(..., description="True adds the phone; False takes it off again.")


class KidLinkOut(BaseModel):
    username: str
    id: str
    linked_by: str


@router.put("/kids/{username}/devices/{device_id}", response_model=KidLinkOut)
def link_kid_phone(
    req: KidLink,
    request: Request,
    username: str = Path(..., min_length=1, max_length=64),
    device_id: str = DEVICE_ID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> KidLinkOut:
    """An adult adds a kid's phone (Calendar and folders shared with the kid reach it), or takes it off."""
    from backend.auth import client_ip
    from backend.users_db import log_security_event

    _adult(principal)
    if username not in _kids():
        raise HTTPException(status_code=404, detail="There is no such kid.")
    if not web_push.link_kid(device_id, username, principal.username, req.linked):
        raise HTTPException(status_code=404, detail="That phone was not found.")
    log_security_event(
        "push.kid_phone." + ("added" if req.linked else "removed"),
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"kid": username, "device": device_id},
    )
    return KidLinkOut(username=username, id=device_id, linked_by=principal.username if req.linked else "")


@router.delete("/devices/{device_id}")
def remove_device(
    device_id: str = DEVICE_ID,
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
    res = web_push.notify(title, body, users=[principal.username], kind=web_push.TEST)
    if not res:
        raise HTTPException(status_code=404, detail="No device of yours has notifications turned on.")
    return {"sent": res}
