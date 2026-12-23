"""Ransomware guard, IP block-list and two-step sign-in policy endpoints (M4, M5)."""

import ipaddress
import threading
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, counter_ip, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.services import ip_block, login_chooser, mfa_policy
from backend.services.ransomware_guard import get_guard

router = APIRouter(prefix="/security", tags=["Security"])


class GuardSettings(BaseModel):
    enabled: bool | None = None
    canaries: bool | None = None
    rename_delete_limit: int | None = Field(default=None, ge=3, le=100000)
    suspicious_limit: int | None = Field(default=None, ge=3, le=100000)


class MfaPolicyIn(BaseModel):
    required_roles: list[str] = Field(default_factory=list, max_length=64)


class LoginChooserChoice(BaseModel):
    on: bool


class BlockRequest(BaseModel):
    ip: str = Field(..., max_length=64)
    reason: str = Field(default="blocked by an admin", max_length=200)
    hours: float | None = Field(default=None, ge=0.1, le=24 * 365)


class IpBlockPolicyIn(BaseModel):
    auto_block_enabled: bool | None = None
    fail_limit: int | None = Field(default=None, ge=3, le=100)
    fail_window_minutes: int | None = Field(default=None, ge=1, le=1440)
    block_hours: float | None = Field(default=None, ge=0.25, le=8760)


class AllowlistEntryIn(BaseModel):
    cidr: str = Field(..., min_length=1, max_length=64)
    note: str = Field(default="", max_length=120)


@router.get("/ransomware", dependencies=[Depends(require_scope("system:config"))])
def ransomware_status() -> dict[str, Any]:
    return get_guard().status()


@router.put("/ransomware", dependencies=[Depends(require_scope("system:config"))])
def ransomware_settings(
    req: GuardSettings,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    from backend.users_db import log_security_event

    changes = {k: v for k, v in req.model_dump().items() if v is not None}
    res = get_guard().update_settings(**req.model_dump())
    log_security_event(
        "ransomware.settings.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details=changes,
    )
    return res


@router.post("/ransomware/unfreeze", dependencies=[Depends(require_scope("system:config"))])
def ransomware_unfreeze(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    return get_guard().unfreeze(
        by=principal.username,
        actor_id=principal.user_id,
        actor_ip=counter_ip(request),
    )


@router.post("/ransomware/test-alert", dependencies=[Depends(require_scope("system:config"))])
def ransomware_test_alert(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Send a non-destructive Ransomware Guard test alert (never freezes shares or touches disks)."""
    from backend.services.notifications import send_notification
    from backend.users_db import log_security_event

    msg = f"Test alert sent by {principal.username}. No shares were frozen and no disks or files were touched."
    res = send_notification(
        "Kiboto Ransomware Guard test alert",
        msg,
        level="warning",
        event_type="security",
        dedup_key=f"ransomware-test-{int(time.time())}",
        record=True,
    )
    log_security_event(
        "ransomware.test_alert",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details={"test": True},
    )
    return {"status": "ok", "sent": True, "result": res}


@router.get("/ip-blocks", dependencies=[Depends(require_scope("system:config"))])
def list_ip_blocks() -> list[dict[str, Any]]:
    return ip_block.list_blocks()


@router.post("/ip-blocks", dependencies=[Depends(require_scope("system:config"))])
def add_ip_block(req: BlockRequest, request: Request) -> dict[str, Any]:
    try:
        ipaddress.ip_address(req.ip)
    except ValueError:
        raise HTTPException(status_code=400, detail="Not an IP address") from None
    kind = own_address_judge(request)(req.ip)
    if kind:
        from backend.errors import ApiError, said

        raise ApiError(
            400, OWN_ADDRESS_WORDS[kind], "block_own_address", text=said(f"block_own_{kind}"), extra={"kind": kind}
        )
    seconds = int(req.hours * 3600) if req.hours else None
    if not ip_block.block(req.ip, req.reason, seconds=seconds):
        raise HTTPException(status_code=400, detail="Loopback and trusted addresses can't be blocked")
    return {"status": "ok"}


OWN_ADDRESS_WORDS = {
    "self": "This is your own address: blocking it would shut you out of Kiboto. It can't be blocked here.",
    "proxy": "This is the reverse proxy's address: blocking it would block everyone behind the proxy. "
    "It can't be blocked here.",
    "nas": "This address is this Kiboto itself: blocking it would cut Kiboto off from its own services. It can't be blocked here.",
}


def own_address_judge(request: Request) -> Callable[[str], str]:
    """A judge of addresses that are never blocked by hand: "self" for the address this request
    is counted under, "proxy" for the reverse proxy's (a configured trusted proxy, or the peer this
    request came through when that peer is a proxy), "nas" for an address of this machine's own
    interfaces; "" for any other. This machine's addresses are read once per judge."""
    from backend.auth import client_ip, counter_ip, is_ip_in_trusted_proxies
    from backend.services import ssrf_guard

    def addr(text: str) -> Any:
        try:
            return ipaddress.ip_address(str(text or "").split("%")[0])
        except ValueError:
            return None

    mine = {addr(client_ip(request)), addr(counter_ip(request))} - {None}
    peer = addr(request.client.host if request.client else "")
    behind_proxy = peer is not None and peer not in mine
    nas: set[Any] | None = None

    def kind(ip: str) -> str:
        nonlocal nas
        a = addr(ip)
        if a is None:
            return ""
        if a in mine:
            return "self"
        if is_ip_in_trusted_proxies(str(a)) or (behind_proxy and a == peer):
            return "proxy"
        if nas is None:
            nas = {addr(x) for x in ssrf_guard.own_addresses()} - {None}
        return "nas" if a in nas else ""

    return kind


@router.delete("/ip-blocks/{ip}", dependencies=[Depends(require_scope("system:config"))])
def remove_ip_block(ip: str) -> dict[str, Any]:
    if not ip_block.unblock(ip):
        raise HTTPException(status_code=404, detail="Not blocked")
    return {"status": "ok"}


@router.get("/ip-block-policy", dependencies=[Depends(require_scope("system:config"))])
def get_ip_block_policy() -> dict[str, Any]:
    return ip_block.get_policy()


_IP_POLICY_ERROR_DETAILS: dict[str, str] = {
    "empty_cidr": "Enter an IP address or CIDR range.",
    "invalid_cidr": "Not a valid IP address or CIDR range.",
    "wildcard_cidr": "Wildcard networks (0.0.0.0/0 or ::/0) are not allowed.",
    "invalid_fail_limit": "Failed attempts limit must be between 3 and 100.",
    "invalid_window": "Time window must be between 1 and 1440 minutes.",
    "invalid_block_hours": "Block duration must be between 0.25 and 8760 hours.",
    "allowlist_limit": "Allowlist limit reached (100 entries).",
    "env_readonly": "Environment trusted IP entries (KIBOTO_TRUSTED_IPS) cannot be removed here.",
}


@router.put("/ip-block-policy", dependencies=[Depends(require_scope("system:config"))])
def put_ip_block_policy(
    req: IpBlockPolicyIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend.users_db import log_security_event

    try:
        updated = ip_block.update_policy(**req.model_dump())
    except ip_block.IpPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_IP_POLICY_ERROR_DETAILS.get(e.code, "Invalid IP block policy.")
        ) from None
    log_security_event(
        "security.ip_block_policy.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details=updated,
    )
    return updated


@router.get("/ip-allowlist", dependencies=[Depends(require_scope("system:config"))])
def get_ip_allowlist() -> dict[str, Any]:
    return {"entries": ip_block.list_allowlist()}


@router.post("/ip-allowlist", dependencies=[Depends(require_scope("system:config"))])
def post_ip_allowlist(
    req: AllowlistEntryIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend.users_db import log_security_event

    try:
        entry = ip_block.add_allowlist(req.cidr, note=req.note, added_by=principal.username)
    except ip_block.IpPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_IP_POLICY_ERROR_DETAILS.get(e.code, "Invalid allowlist entry.")
        ) from None
    log_security_event(
        "security.ip_allowlist.added",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details={"cidr": entry["cidr"], "note": entry["note"]},
    )
    return {"status": "ok", "entry": entry, "entries": ip_block.list_allowlist()}


@router.delete("/ip-allowlist/{cidr:path}", dependencies=[Depends(require_scope("system:config"))])
def delete_ip_allowlist(
    cidr: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend.users_db import log_security_event

    try:
        norm_cidr = ip_block.normalize_cidr(cidr)
        removed = ip_block.remove_allowlist(norm_cidr)
    except ip_block.IpPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_IP_POLICY_ERROR_DETAILS.get(e.code, "Invalid allowlist entry.")
        ) from None
    if not removed:
        raise HTTPException(status_code=404, detail="Allowlist entry not found")
    log_security_event(
        "security.ip_allowlist.removed",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details={"cidr": norm_cidr},
    )
    return {"status": "ok", "entries": ip_block.list_allowlist()}


@router.post(
    "/rotate-secret-key",
    dependencies=[Depends(require_scope("*")), Depends(require_confirmation("security.rotate_key"))],
)
def rotate_secret_key_route():
    """Replaces the install's secret key and re-encrypts two-factor secrets and backup passphrases.
    Use it when someone may have copied the data folder."""
    from backend.services.key_rotation import rotate_secret_key

    try:
        return {"status": "ok", **rotate_secret_key()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _mfa_policy_view() -> dict[str, Any]:
    from backend.services import passkeys
    from backend.users_db import list_users

    with_passkey = passkeys.users_with_passkeys()  # a passkey is a second step too (RES-3)
    people: dict[str, int] = {}  # per role: active people without two-step sign-in (not directory sign-ins)
    for u in list_users():
        protected = u.get("mfa_enabled") or u["id"] in with_passkey
        if u.get("status", "active") == "active" and not protected and u.get("idp_type") != "oidc":
            people[u["role_id"]] = people.get(u["role_id"], 0) + 1
    return {"required_roles": sorted(mfa_policy.required_roles()), "without_two_step": people}


class OutsideCheckIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    enabled: bool


def _outside_checks_view() -> dict[str, Any]:
    from backend import outside_checks

    st = outside_checks.state()
    return {"checks": [{"name": name, "enabled": st[name]} for name in outside_checks.CHECKS]}


@router.get("/outside-checks", dependencies=[Depends(require_scope("system:config"))])
def get_outside_checks() -> dict[str, Any]:
    """The checks that ask a service outside the home, and whether each is on (all off by default)."""
    return _outside_checks_view()


@router.put("/outside-checks", dependencies=[Depends(require_scope("system:config"))])
def put_outside_check(
    req: OutsideCheckIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend import outside_checks
    from backend.users_db import log_security_event

    try:
        outside_checks.set_enabled(req.name, req.enabled)
    except KeyError:
        raise HTTPException(status_code=400, detail=f"Unknown check: {req.name}") from None
    if req.name == "weakness_feed" and req.enabled:
        from backend.services import weakness_feed

        threading.Thread(target=weakness_feed.refresh, name="weakness-feed", daemon=True).start()
    log_security_event(
        "security.outside_check.changed",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details={"name": req.name, "enabled": req.enabled},
    )
    return _outside_checks_view()


@router.get("/mfa-policy", dependencies=[Depends(require_scope("system:config"))])
def get_mfa_policy() -> dict[str, Any]:
    """Which roles must use two-step sign-in; per role, how many people still have to set it up."""
    return _mfa_policy_view()


@router.put("/mfa-policy", dependencies=[Depends(require_scope("system:config"))])
def put_mfa_policy(
    req: MfaPolicyIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend.services import passkeys
    from backend.users_db import get_role, get_user_by_id, log_security_event

    unknown = [r for r in req.required_roles if not get_role(r)]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown role: {', '.join(unknown)}")
    me = get_user_by_id(principal.user_id) if principal.user_id else None
    if (
        me
        and me.get("role_id") in req.required_roles
        and not me.get("mfa_enabled")
        and not passkeys.has_passkeys(me["id"])
        and not (me.get("idp_type") == "oidc" and not me.get("password_hash"))
    ):
        raise HTTPException(
            status_code=409,
            detail="Turn on two-step sign-in for yourself first: your own role would require it.",
        )
    roles = mfa_policy.set_required_roles(req.required_roles)
    from backend.services import security_policy

    security_policy.note_badge_change()
    log_security_event(
        "security.mfa_policy.update",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        details={"required_roles": roles},
    )
    return _mfa_policy_view()


@router.get("/login-chooser", dependencies=[Depends(require_scope("system:config"))])
def get_login_chooser() -> dict[str, Any]:
    """Whether the sign-in page lists the people (D10)."""
    return {"on": login_chooser.on()}


@router.put("/login-chooser", dependencies=[Depends(require_scope("system:config"))])
def put_login_chooser(req: LoginChooserChoice) -> dict[str, Any]:
    """The switch under Security: off by default, since the list shows every account's name to anyone
    who can open the sign-in page (D10)."""
    return {"on": login_chooser.set_choice(req.on)}
