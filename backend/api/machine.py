"""The machine itself, where Kiboto is its interface: the clock and the SSH switch."""

import asyncio
import os
import subprocess
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend import machine_key
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    refuse_unless_person,
    require_scope,
)
from backend.config import logger
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, data_key_text, said
from backend.services import host_basics

router = APIRouter(tags=["System"])


class MachineUpdate(BaseModel):
    ssh: bool | None = None
    ssh_passwords: bool | None = None
    clock_automatic: bool | None = None


@router.get("/system/machine", dependencies=[Depends(require_scope("system:config"))])
async def get_machine() -> dict[str, Any]:
    """On a machine set up for Kiboto: its name and time zone, whether its clock is set from the
    internet and whether SSH takes sign-ins. Elsewhere only `managed: false`: these belong to the host.
    An administrator's set-up, so only an administrator reads it. `network_name`: the address it answers
    at, and whether the first setup may still give it one (`free`)."""
    now = await asyncio.to_thread(host_basics.status)
    if not now["managed"]:
        return now
    from backend.services import nas_name

    cfg = await asyncio.to_thread(nas_name.config)
    said = await asyncio.to_thread(nas_name.answers) if cfg["enabled"] else None
    real = said["answers"][0] if said else cfg["name"]  # name-2 where another device has the name
    name = {"address": f"{real}.local", "name": cfg["name"], "free": nas_name.never_named(cfg)}
    return {**now, "network_name": name}


@router.put("/system/machine", dependencies=[Depends(require_scope("system:config"))])
async def put_machine(
    req: MachineUpdate, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns SSH or setting the clock from the internet on or off. Turning SSH on is confirmed
    first (428 until then): it opens the machine's command line to the network."""
    now = await asyncio.to_thread(host_basics.status)
    if not now["managed"]:
        raise HTTPException(status_code=409, detail="These settings belong to the system Kiboto runs on.")
    if req.ssh and not now["ssh"]["on"]:
        confirm_or_raise(request, principal, "system.ssh_on", str(now["host_name"]))
    if req.ssh_passwords and now.get("ssh_passwords") is False:
        confirm_or_raise(request, principal, "system.ssh_passwords_on", str(now["host_name"]))
    done = True
    if req.ssh is not None:
        done = await asyncio.to_thread(host_basics.set_ssh, req.ssh) and done
    if req.ssh_passwords is not None:
        done = await asyncio.to_thread(host_basics.choose_ssh_passwords, req.ssh_passwords) and done
    if req.clock_automatic is not None:
        done = await asyncio.to_thread(host_basics.set_clock_automatic, req.clock_automatic) and done
    if not done:
        raise HTTPException(status_code=502, detail="The machine did not take the change.")
    return await asyncio.to_thread(host_basics.status)


# --- the data key and its recovery key -----------------------------------------------------------
class RecoveryKeyIn(BaseModel):
    recovery_key: str = Field(min_length=1, max_length=64)


class KeyChangeIn(BaseModel):
    current_password: str = Field(default="", max_length=256, description="Kiboto OS: your own password")


def _admin_password(password: str) -> Any:
    """Kiboto OS: a new recovery key is made only with an administrator's own password, which the
    root service checks itself (409 admin_password_needed until it is typed). None when it may go on."""
    from backend.services import admin_copy, admin_verifiers

    return admin_copy.needed() if admin_verifiers.applies() and not password else None


def _refused(e: PermissionError) -> Any:
    from backend.services import admin_copy

    return admin_copy._refused(e)


def _key_changed(principal: AuthenticatedPrincipal) -> None:
    """The household hears the recovery key changed (the machine's screen says it too)."""
    from backend.services.notifications import alert_text, send_notification

    who = principal.username or "An administrator"
    try:
        send_notification(
            "Recovery key changed",
            f"{who} made a new recovery key. The one before no longer works. If nobody here did that,"
            " make a new one in Settings, then Security.",
            level="warning",
            event_type="security",
            text=alert_text("recovery_key_changed", who=who),
        )
    except (OSError, ValueError, RuntimeError, TypeError) as e:  # a notice never undoes the change
        logger.warning("[Machine] Could not tell that the recovery key changed: %s", e)


def _key_error(status: int, e: machine_key.MachineKeyError) -> ApiError | HTTPException:
    """The key could not be opened or sealed: in the reader's language where that is the reason."""
    text = data_key_text(str(e))
    return ApiError(status, str(e), "data_key", text=text) if text else HTTPException(status, detail=str(e))


def _key_or_404() -> None:
    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/system/machine/key", dependencies=[Depends(require_scope("system:config"))])
async def get_machine_key() -> dict[str, Any]:
    """Whether this machine keeps its data key sealed to itself, to what (its security chip or its
    system disk), whether it could open it, and whether the recovery key still has to be written
    down. Never a key. Where Kiboto is a guest only `managed: false`."""
    return await asyncio.to_thread(machine_key.status)


@router.post("/system/machine/key/recovery-key", dependencies=[Depends(require_scope("system:config"))])
async def show_recovery_key() -> dict[str, Any]:
    """The recovery key, while it is waiting to be written down (409 afterwards: Kiboto no longer has it)."""
    _key_or_404()
    key = await asyncio.to_thread(machine_key.recovery_key_to_write_down)
    if not key:
        raise HTTPException(status_code=409, detail="The recovery key was written down; Kiboto no longer has it.")
    return {"recovery_key": key}


@router.post("/system/machine/key/written-down", dependencies=[Depends(require_scope("system:config"))])
async def recovery_key_written_down() -> dict[str, Any]:
    """The person has the recovery key: Kiboto forgets it."""
    _key_or_404()
    await asyncio.to_thread(machine_key.written_down)
    return await asyncio.to_thread(machine_key.status)


@router.post("/system/machine/key/unlock", dependencies=[Depends(require_scope("system:config"))])
async def unlock_machine_key(req: RecoveryKeyIn) -> dict[str, Any]:
    """Opens the data key with the recovery key after a new board or a restored system, seals it to
    the machine as it is now, and starts Kiboto again so the AI data opens."""
    _key_or_404()
    try:
        await asyncio.to_thread(machine_key.unlock, req.recovery_key)
    except machine_key.MachineKeyError as e:
        raise _key_error(400, e) from None
    restarting = await asyncio.to_thread(host_basics.restart_kiboto)
    return {**await asyncio.to_thread(machine_key.status), "restarting": restarting}


@router.post("/system/machine/key/new-recovery-key", dependencies=[Depends(require_scope("system:config"))])
async def new_recovery_key(
    request: Request,
    data: KeyChangeIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Makes a new recovery key; the one before stops working. Kiboto OS: with your own password
    (409 admin_password_needed until then). Confirmed first (428 until then)."""
    _key_or_404()
    password = data.current_password if data else ""  # gitleaks:allow (the typed password field, not a secret)
    if (ask := _admin_password(password)) is not None:
        return ask
    confirm_or_raise(request, principal, "system.new_recovery_key", host_basics.host_name())
    try:
        await asyncio.to_thread(
            machine_key.renew_recovery_key,
            user_id=principal.user_id or "",
            password=password,  # gitleaks:allow (the typed password field, not a secret)
        )
    except machine_key.MachineKeyError as e:
        raise _key_error(409, e) from None
    except PermissionError as e:
        return _refused(e)
    _key_changed(principal)
    from backend.services import pool_copy

    await asyncio.to_thread(pool_copy.refresh_key_boxes)  # encrypted pools open with the new key too (A1)
    return await asyncio.to_thread(machine_key.status)


@router.post("/system/machine/key/replace", dependencies=[Depends(require_scope("system:config"))])
async def replace_data_key(
    request: Request,
    data: KeyChangeIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Replaces the data key everywhere (E1): a new data key and a new recovery key; the encrypted
    pools' key boxes take it at once, and Kiboto starts again so the AI data and the settings copies
    move to it. Kiboto OS: with your own password (409 admin_password_needed until then).
    Confirmed first (428 until then)."""
    _key_or_404()
    password = data.current_password if data else ""  # gitleaks:allow (the typed password field, not a secret)
    if (ask := _admin_password(password)) is not None:
        return ask
    confirm_or_raise(request, principal, "system.replace_data_key", host_basics.host_name())
    try:
        done = await asyncio.to_thread(
            machine_key.replace_data_key,
            user_id=principal.user_id or "",
            password=password,  # gitleaks:allow (the typed password field, not a secret)
        )
    except machine_key.MachineKeyError as e:
        raise _key_error(409, e) from None
    except PermissionError as e:
        return _refused(e)
    _key_changed(principal)
    restarting = await asyncio.to_thread(host_basics.restart_kiboto)
    return {**await asyncio.to_thread(machine_key.status), "pools": done.get("pools", {}), "restarting": restarting}


# --- the settings copy on the pools ----------------------------------------------------------------
@router.get("/system/settings-copy", dependencies=[Depends(require_scope("system:config"))])
async def get_settings_copy() -> dict[str, Any]:
    """Per pool, when the copy of Kiboto's settings on it was last written and whether the last
    try failed. No pool is touched to answer. Where Kiboto is a guest only `managed: false`."""
    from backend.services import pool_copy

    return await asyncio.to_thread(pool_copy.status)


@router.post("/system/settings-copy/now", dependencies=[Depends(require_scope("system:config"))])
async def copy_settings_now() -> dict[str, Any]:
    """Writes the copy now to every pool whose drives are awake; a sleeping pool is left asleep
    and keeps the copy it has. Says per pool what happened."""
    from backend.services import pool_copy

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    done = await asyncio.to_thread(pool_copy.copy_if_due, None, True)
    return {**await asyncio.to_thread(pool_copy.status), "done": done}


class SettingsRestoreIn(BaseModel):
    key: str = Field(min_length=3, max_length=64)
    recovery_key: str = Field(min_length=1, max_length=64)
    current_password: str = Field(default="", max_length=256, description="Kiboto OS: your own password")


@router.get("/system/settings-copy/found", dependencies=[Depends(require_scope("system:config"))])
async def get_found_settings() -> dict[str, Any]:
    """The settings of other installs that the last look found on the drives. No drive is touched."""
    from backend.services import pool_copy

    return {"found": await asyncio.to_thread(pool_copy.found)}


class SettingsLookIn(BaseModel):
    recovery_key: str = Field(default="", max_length=64, description="Opens encrypted pools while looking (A1)")


@router.post("/system/settings-copy/look", dependencies=[Depends(require_scope("system:config"))])
async def look_for_settings(req: SettingsLookIn | None = None) -> dict[str, Any]:
    """Looks on every pool, in use or not, for the settings an earlier Kiboto left there. Reads the
    drives, so it wakes them. Pools this system does not use are opened read-only and closed again;
    with the recovery key of the install that made them, encrypted ones too."""
    from backend.services import pool_copy

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    typed = machine_key.tidy(req.recovery_key) if req and req.recovery_key else ""
    if req and req.recovery_key.strip() and not typed:
        raise ApiError(400, machine_key.NOT_THE_KEY, "recovery_key")  # never a look that skipped it quietly
    return {"found": await asyncio.to_thread(pool_copy.look, None, typed)}


@router.post("/system/settings-copy/restore", dependencies=[Depends(require_scope("system:config"))])
async def restore_found_settings(
    req: SettingsRestoreIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Brings back the settings of a found copy with the recovery key of the install that wrote it,
    and starts Kiboto again. The settings this install has now are saved first. Kiboto OS: with
    your own password too (409 admin_password_needed until then): that install's recovery key
    becomes this machine's."""
    from backend.services import pool_copy

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    if (ask := _admin_password(req.current_password)) is not None:
        return ask
    from backend.services import backup_engine

    try:  # one restore at a time: a second one wrote into the same staged folder
        release = backup_engine.claim_restore()
    except backup_engine.RestoreBusy as e:
        raise ApiError(409, str(e), "restore_busy") from None
    try:
        done = await asyncio.to_thread(
            pool_copy.restore,
            req.key,
            req.recovery_key,
            principal.user_id or "",
            req.current_password,  # gitleaks:allow (the typed password field, not a secret)
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except PermissionError as e:
        return _refused(e)
    except backup_engine.RestoreBusy as e:  # staged by another process meanwhile
        raise ApiError(409, str(e), "restore_busy") from None
    finally:
        release()
    _key_changed(principal)
    return {**done, "restarting": await asyncio.to_thread(host_basics.restart_kiboto)}


# --- the held kernel, ZFS and Docker ---------------------------------------------------------------
@router.get("/system/host-set", dependencies=[Depends(require_scope("system:config"))])
async def get_host_set() -> dict[str, Any]:
    """The held packages: installed, offered by Debian and tested with this release; which can move
    now and which wait for a tested release. Where Kiboto is a guest only `managed: false`."""
    from backend.services import host_set

    return await asyncio.to_thread(host_set.status)


@router.post("/system/host-set/check", dependencies=[Depends(require_scope("system:config"))])
async def check_host_set() -> dict[str, Any]:
    """Asks Debian what it offers now, then answers as GET does."""
    from backend.services import host_set

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    if not await asyncio.to_thread(host_set.check):
        raise HTTPException(status_code=502, detail="Debian's package lists could not be read. Is the machine online?")
    return await asyncio.to_thread(host_set.status)


@router.post("/system/host-set/apply", dependencies=[Depends(require_scope("system:config"))])
async def apply_host_set(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Brings the held packages to the versions this release was tested with. Confirmed first."""
    from backend.services import host_set

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (OS10-OS-4)
        raise ApiError(409, FROM_COPY_SAID[0], "from_copy", text=said(FROM_COPY_SAID[1]))
    confirm_or_raise(request, principal, "system.host_set", host_basics.host_name())
    try:
        started = await asyncio.to_thread(host_set.start)
    except ValueError as e:  # a Kiboto update runs: one at a time (package_work)
        raise ApiError(409, str(e), "conflict", text=getattr(e, "text", None)) from e
    if not started:
        raise HTTPException(status_code=409, detail="There is nothing to bring up to date, or it is already running.")
    return await asyncio.to_thread(host_set.status)


@router.post("/system/host-set/debian", dependencies=[Depends(require_scope("system:config"))])
async def install_debian_updates(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Installs Debian's point releases that are waiting (A10): a copy of the system first, the held
    packages stay held, no restart. Confirmed first."""
    from backend.services import debian_updates, host_set

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if running_from_copy():  # installed into the copy, it is gone at the next start (A8)
        raise ApiError(409, FROM_COPY_SAID[0], "from_copy", text=said(FROM_COPY_SAID[1]))
    confirm_or_raise(request, principal, "system.debian_updates", host_basics.host_name())
    try:
        started = await asyncio.to_thread(debian_updates.start)
    except ValueError as e:  # a Kiboto update runs: one at a time (package_work)
        raise ApiError(409, str(e), "conflict", text=getattr(e, "text", None)) from e
    if not started:
        raise ApiError(
            409,
            "There is nothing to install, or it is already running.",
            "debian_updates",
            text=said("debian_updates_nothing"),
        )
    return await asyncio.to_thread(host_set.status)


class SecurityUpdatesChoice(BaseModel):
    on: bool


@router.put("/system/host-set/security", dependencies=[Depends(require_scope("system:config"))])
async def set_security_updates(
    req: SecurityUpdatesChoice, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Debian's security fixes by themselves, on or off (B6d). Turning them off is confirmed first."""
    from backend.services import host_set, security_updates

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    if not req.on:
        confirm_or_raise(request, principal, "system.security_off", host_basics.host_name())
    await asyncio.to_thread(security_updates.set_choice, req.on)
    return await asyncio.to_thread(host_set.status)


class NtpServersUpdate(BaseModel):
    servers: list[str] = Field(default_factory=list, max_length=6)


def _ntp_payload(raw: dict[str, Any]) -> dict[str, Any]:
    # the machine's own time, taken as the answer is made: a proxy in front may replace the Date header
    now_ms = int(time.time() * 1000)
    if not raw.get("managed"):
        return {"managed": False, "now_ms": now_ms}
    return {
        "managed": True,
        "now_ms": now_ms,
        "can": bool(raw.get("can")),
        "automatic": bool(raw.get("automatic")),
        "in_step": bool(raw.get("in_step")),
        "server": str(raw.get("server") or ""),
        "server_ip": str(raw.get("server_ip") or ""),
        "stratum": raw.get("stratum") if isinstance(raw.get("stratum"), int) else None,
        "offset": str(raw.get("offset") or ""),
        "jitter": str(raw.get("jitter") or ""),
        "poll_interval": str(raw.get("poll_interval") or ""),
        "servers": [str(s) for s in (raw.get("servers") or [])],
    }


@router.get("/system/machine/ntp", dependencies=[Depends(require_scope("system:config"))])
async def get_machine_ntp() -> dict[str, Any]:
    """Returns this machine's time and, on Kiboto OS, live NTP synchronization telemetry and the configured servers."""
    from backend.services import host_ntp

    return _ntp_payload(await asyncio.to_thread(host_ntp.status))


@router.put("/system/machine/ntp", dependencies=[Depends(require_scope("system:config"))])
async def put_machine_ntp(
    req: NtpServersUpdate,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Configures custom NTP time servers (or clears to system defaults) on Kiboto OS."""
    from backend import runtime
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_ntp
    from backend.users_db import log_security_event

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="These settings belong to the system Kiboto runs on.")
    try:
        res = await asyncio.to_thread(host_ntp.set_servers, req.servers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[MachineAPI] Update NTP servers failed: %s", one_line(str(e)))
        raise HTTPException(status_code=502, detail="Could not update NTP time servers.") from e
    log_security_event(
        "system.ntp_servers_set",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"servers": res.get("servers", [])},
    )
    return _ntp_payload(res)


def _services_payload(raw: dict[str, Any]) -> dict[str, Any]:
    if not raw.get("managed"):
        return {"managed": False, "total_count": 0, "active_count": 0, "failed_count": 0, "services": []}
    return {
        "managed": True,
        "total_count": int(raw.get("total_count", 0)),
        "active_count": int(raw.get("active_count", 0)),
        "failed_count": int(raw.get("failed_count", 0)),
        "services": list(raw.get("services") or []),
    }


@router.get("/system/machine/services", dependencies=[Depends(require_scope("system:config"))])
async def get_machine_services() -> dict[str, Any]:
    """Returns live systemd status of core NAS services on Kiboto OS."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_services

    try:
        data = await asyncio.to_thread(host_services.list_services)
    except RuntimeError as e:
        logger.error("[MachineAPI] List host services failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read system services.") from e
    return _services_payload(data)


@router.get("/system/machine/services/{service_id}/logs", dependencies=[Depends(require_scope("system:config"))])
async def get_machine_service_logs(
    service_id: str,
    lines: int = Query(default=80, ge=1, le=200),
) -> dict[str, Any]:
    """Returns recent journalctl log lines for an allowlisted core NAS service on Kiboto OS."""
    from backend import runtime
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_services

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="These logs belong to the system Kiboto runs on.")
    try:
        data = await asyncio.to_thread(host_services.service_logs, service_id, lines)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[MachineAPI] Read service logs failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read service journal logs.") from e
    return {
        "id": str(data.get("id") or ""),
        "unit": str(data.get("unit") or ""),
        "label": str(data.get("label") or ""),
        "line_count": int(data.get("line_count", 0)),
        "lines": [str(ln) for ln in (data.get("lines") or [])],
    }


@router.post("/system/machine/services/{service_id}/restart", dependencies=[Depends(require_scope("system:config"))])
async def restart_machine_service(
    service_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Restarts a safe allowlisted core NAS service on Kiboto OS through the host door."""
    from backend import runtime
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_services
    from backend.users_db import log_security_event

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="These services belong to the system Kiboto runs on.")
    try:
        res = await asyncio.to_thread(host_services.restart_service, service_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[MachineAPI] Restart host service failed: %s", one_line(str(e)))
        raise HTTPException(status_code=502, detail="Could not restart system service.") from e
    log_security_event(
        "system.service_restart",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"service": service_id},
    )
    return {"status": "restarted", "service_id": str(res.get("service_id") or service_id), **_services_payload(res)}


class PowerProfileUpdate(BaseModel):
    profile: str = Field(min_length=1, max_length=32)


def _power_profile_payload(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "supported": bool(raw.get("supported")),
        "editable": bool(raw.get("editable")),
        "driver": str(raw.get("driver") or ""),
        "profile": str(raw.get("profile") or ""),
        "governor": str(raw.get("governor") or ""),
        "available_governors": [str(g) for g in (raw.get("available_governors") or [])],
        "epp": str(raw.get("epp") or ""),
        "available_epps": [str(p) for p in (raw.get("available_epps") or [])],
        "cur_mhz": raw.get("cur_mhz") if isinstance(raw.get("cur_mhz"), int) else None,
        "min_mhz": raw.get("min_mhz") if isinstance(raw.get("min_mhz"), int) else None,
        "max_mhz": raw.get("max_mhz") if isinstance(raw.get("max_mhz"), int) else None,
        "core_count": int(raw.get("core_count", 0)),
    }


@router.get("/system/machine/power-profile", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_power_profile() -> dict[str, Any]:
    """Returns live CPU frequency scaling governor, EPP, clock speeds, and active power profile."""
    from backend.services import host_power_profile

    return _power_profile_payload(await asyncio.to_thread(host_power_profile.status))


@router.put("/system/machine/power-profile", dependencies=[Depends(require_scope("system:config"))])
async def put_machine_power_profile(
    req: PowerProfileUpdate,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Switches CPU power profile (powersave, balanced, performance) on Kiboto OS and persists across reboots."""
    from backend import runtime
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_power_profile
    from backend.users_db import log_security_event

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="CPU power settings belong to the system Kiboto runs on.")
    try:
        res = await asyncio.to_thread(host_power_profile.set_profile, req.profile)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[MachineAPI] Set CPU power profile failed: %s", one_line(str(e)))
        raise HTTPException(status_code=502, detail="Could not apply CPU power profile.") from e
    log_security_event(
        "system.power_profile_set",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"profile": res.get("profile", req.profile)},
    )
    return _power_profile_payload(res)


@router.get("/system/machine/kernel-diagnostics", dependencies=[Depends(require_scope("system:config"))])
async def get_machine_kernel_diagnostics(
    include_warnings: bool = Query(default=False),
    limit: int = Query(default=80, ge=1, le=200),
) -> dict[str, Any]:
    """Returns kernel/BIOS/UEFI metadata and recent dmesg hardware/kernel error entries."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_kernel_diag

    try:
        res = await asyncio.to_thread(host_kernel_diag.collect, include_warnings, limit)
    except RuntimeError as e:
        logger.error("[MachineAPI] Read kernel diagnostics failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read kernel diagnostics.") from e
    return {
        "dmesg_available": bool(res.get("dmesg_available")),
        "dmesg_note": str(res.get("dmesg_note") or ""),
        "include_warnings": bool(res.get("include_warnings")),
        "entry_count": int(res.get("entry_count", 0)),
        "storage_error_count": int(res.get("storage_error_count", 0)),
        "memory_error_count": int(res.get("memory_error_count", 0)),
        "entries": list(res.get("entries") or []),
        "firmware": dict(res.get("firmware") or {}),
    }


@router.get("/system/machine/hardware-inventory", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_hardware_inventory() -> dict[str, Any]:
    """Returns attached PCIe and USB hardware devices with kernel driver and IOMMU group info."""
    from backend.services import hardware_inventory

    res = await asyncio.to_thread(hardware_inventory.collect)
    return {
        "pci_count": int(res.get("pci_count", 0)),
        "usb_count": int(res.get("usb_count", 0)),
        "pci_devices": list(res.get("pci_devices") or []),
        "usb_devices": list(res.get("usb_devices") or []),
    }


class NvidiaCard(BaseModel):
    slot: str
    pci_id: str
    driver: str


class NvidiaDriverStatus(BaseModel):
    managed: bool
    cards: list[NvidiaCard]
    docs: str
    installed: bool | None = None
    in_use: bool | None = None
    restart: bool | None = None
    busy: bool | None = None
    failed: str | None = None
    secure_boot: str | None = None
    can_switch: bool | None = None
    commands: list[str] | None = None


class NvidiaDriverChoice(BaseModel):
    on: bool


@router.get(
    "/system/machine/nvidia",
    response_model=NvidiaDriverStatus,
    response_model_exclude_none=True,
    dependencies=[Depends(require_scope("system:config"))],
)
async def get_nvidia_driver() -> dict[str, Any]:
    """Settings › Hardware & power › Graphics: the NVIDIA cards found, whether NVIDIA's own driver is
    installed and in use, whether it is being installed or removed now, and the commands that install
    it by hand. Kiboto Companion: `managed: false` and the cards only, as the host owns its drivers."""
    from backend.services import nvidia_driver

    return await asyncio.to_thread(nvidia_driver.status)


@router.put(
    "/system/machine/nvidia",
    response_model=NvidiaDriverStatus,
    response_model_exclude_none=True,
    dependencies=[Depends(require_scope("system:config"))],
)
async def put_nvidia_driver(
    req: NvidiaDriverChoice, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Installs (on) or removes (off) NVIDIA's own driver on Kiboto OS, in a unit of its own through
    the host door's `packages.nvidia` (only on/off; the packages are Kiboto's fixed list). Never
    restarts the machine: the driver loads at the next start. Written to the security log."""
    from backend import runtime
    from backend.services import nvidia_driver
    from backend.users_db import log_security_event

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="Graphics drivers belong to the system Kiboto runs on.")
    try:
        started = await asyncio.to_thread(nvidia_driver.start, req.on)
    except ValueError as e:  # a Kiboto update runs, a start from a copy, or no card
        raise ApiError(409, str(e), "conflict", text=getattr(e, "text", None)) from e
    if not started:
        raise HTTPException(status_code=409, detail="NVIDIA's driver is being installed or removed already.")
    log_security_event(
        "system.nvidia_on" if req.on else "system.nvidia_off",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=getattr(principal, "username", None),
        actor_ip=client_ip(request),
    )
    return await asyncio.to_thread(nvidia_driver.status)


@router.get("/system/machine/logins", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_logins(limit: int = Query(default=40, ge=1, le=100)) -> dict[str, Any]:
    """Returns active host login sessions (`who`) and recent accepted/failed SSH auth events."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_logins

    try:
        res = await asyncio.to_thread(host_logins.get_logins, limit)
    except RuntimeError as e:
        logger.error("[MachineAPI] Read host logins failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read host login sessions.") from e
    return {
        "available": bool(res.get("available")),
        "active_count": int(res.get("active_count", 0)),
        "recent_count": int(res.get("recent_count", 0)),
        "failed_count": int(res.get("failed_count", 0)),
        "active_sessions": [
            {
                "user": str(s["user"]),
                "terminal": str(s["terminal"]),
                "since": str(s["since"]),
                "source": str(s["source"]),
            }
            for s in list(res.get("active_sessions") or [])
        ],
        "recent_events": [
            {
                "timestamp": str(ev["timestamp"]),
                "outcome": str(ev["outcome"]),
                "method": str(ev["method"]),
                "user": str(ev["user"]),
                "source": str(ev["source"]),
            }
            for ev in list(res.get("recent_events") or [])
        ],
    }


@router.get("/system/machine/timers", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_timers() -> dict[str, Any]:
    """Returns scheduled systemd maintenance timers (next/last run times and activated units)."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_timers

    try:
        res = await asyncio.to_thread(host_timers.list_timers)
    except RuntimeError as e:
        logger.error("[MachineAPI] Read host timers failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read scheduled system timers.") from e
    return {
        "available": bool(res.get("available")),
        "total_count": int(res.get("total_count", 0)),
        "scheduled_count": int(res.get("scheduled_count", 0)),
        "timers": [
            {
                "unit": str(item["unit"]),
                "activates": str(item.get("activates") or ""),
                "category": str(item.get("category") or "system"),
                "scheduled": bool(item.get("scheduled")),
                "next_epoch": int(item["next_epoch"]) if item.get("next_epoch") is not None else None,
                "next_iso": str(item.get("next_iso") or ""),
                "last_epoch": int(item["last_epoch"]) if item.get("last_epoch") is not None else None,
                "last_iso": str(item.get("last_iso") or ""),
            }
            for item in list(res.get("timers") or [])
        ],
    }


@router.get("/system/machine/hugepages", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_hugepages() -> dict[str, Any]:
    """Returns Transparent HugePages policy, static HugePages allocation, and NUMA topology."""
    from backend.services import host_hugepages

    res = await asyncio.to_thread(host_hugepages.collect)
    return {
        "available": bool(res.get("available")),
        "thp_enabled": str(res.get("thp_enabled") or ""),
        "thp_defrag": str(res.get("thp_defrag") or ""),
        "hugepages_total": int(res.get("hugepages_total", 0)),
        "hugepages_free": int(res.get("hugepages_free", 0)),
        "hugepages_rsvd": int(res.get("hugepages_rsvd", 0)),
        "hugepage_size_kb": int(res.get("hugepage_size_kb", 0)),
        "anon_hugepages_bytes": int(res.get("anon_hugepages_bytes", 0)),
        "numa_node_count": int(res.get("numa_node_count", 0)),
        "numa_nodes": [
            {
                "node": int(n["node"]),
                "cpus": str(n["cpus"]),
                "mem_total_bytes": int(n["mem_total_bytes"]),
                "mem_free_bytes": int(n["mem_free_bytes"]),
            }
            for n in list(res.get("numa_nodes") or [])
        ],
        "hint": str(res.get("hint") or ""),
    }


@router.get("/system/machine/interrupts", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_interrupts(limit: int = Query(default=25, ge=5, le=60)) -> dict[str, Any]:
    """Returns top hardware IRQ interrupt sources and CPU affinity balance from `/proc/interrupts`."""
    from backend.services import host_irqs

    res = await asyncio.to_thread(host_irqs.collect, "/proc", limit)
    return {
        "available": bool(res.get("available")),
        "cpu_count": int(res.get("cpu_count", 0)),
        "total_irqs": int(res.get("total_irqs", 0)),
        "imbalanced_count": int(res.get("imbalanced_count", 0)),
        "irqs": [
            {
                "irq": str(r["irq"]),
                "description": str(r["description"]),
                "total": int(r["total"]),
                "top_cpu": int(r["top_cpu"]),
                "top_cpu_pct": float(r["top_cpu_pct"]),
                "imbalanced": bool(r["imbalanced"]),
            }
            for r in list(res.get("irqs") or [])
        ],
    }


@router.get("/system/machine/clocksource", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_clocksource() -> dict[str, Any]:
    """Returns active kernel clocksource and core kernel hardening sysctl posture."""
    from backend.services import host_clocksource

    res = await asyncio.to_thread(host_clocksource.collect)
    return {
        "available": bool(res.get("available")),
        "current_clocksource": str(res.get("current_clocksource") or ""),
        "available_clocksources": [str(c) for c in list(res.get("available_clocksources") or [])],
        "aslr_level": int(res["aslr_level"]) if res.get("aslr_level") is not None else None,
        "kptr_restrict": int(res["kptr_restrict"]) if res.get("kptr_restrict") is not None else None,
        "dmesg_restrict": int(res["dmesg_restrict"]) if res.get("dmesg_restrict") is not None else None,
        "unprivileged_bpf_disabled": (
            int(res["unprivileged_bpf_disabled"]) if res.get("unprivileged_bpf_disabled") is not None else None
        ),
        "ptrace_scope": int(res["ptrace_scope"]) if res.get("ptrace_scope") is not None else None,
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
    }


@router.get("/system/machine/acpi-wakeup", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_acpi_wakeup() -> dict[str, Any]:
    """Returns supported kernel sleep states and armed `/proc/acpi/wakeup` devices."""
    from backend.services import host_acpi_wakeup

    res = await asyncio.to_thread(host_acpi_wakeup.collect)
    return {
        "available": bool(res.get("available")),
        "sleep_states": [str(s) for s in list(res.get("sleep_states") or [])],
        "mem_sleep_active": str(res.get("mem_sleep_active") or ""),
        "mem_sleep_modes": [str(m) for m in list(res.get("mem_sleep_modes") or [])],
        "enabled_count": int(res.get("enabled_count", 0)),
        "total_count": int(res.get("total_count", 0)),
        "devices": [
            {
                "device": str(d["device"]),
                "sleep_state": str(d["sleep_state"]),
                "enabled": bool(d["enabled"]),
                "sysfs_node": str(d["sysfs_node"]),
            }
            for d in list(res.get("devices") or [])
        ],
    }


@router.get("/system/machine/inotify", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_inotify(limit: int = Query(default=15, ge=5, le=50)) -> dict[str, Any]:
    """Returns kernel inotify/AIO limits and top processes holding inotify watches."""
    from backend.services import host_inotify

    res = await asyncio.to_thread(host_inotify.collect, "/proc", limit)
    return {
        "available": bool(res.get("available")),
        "max_user_watches": int(res.get("max_user_watches", 0)),
        "max_user_instances": int(res.get("max_user_instances", 0)),
        "max_queued_events": int(res.get("max_queued_events", 0)),
        "aio_nr": int(res.get("aio_nr", 0)),
        "aio_max_nr": int(res.get("aio_max_nr", 0)),
        "active_instances": int(res.get("active_instances", 0)),
        "active_watches": int(res.get("active_watches", 0)),
        "watch_usage_pct": float(res.get("watch_usage_pct", 0.0)),
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
        "consumers": [
            {
                "pid": int(c["pid"]),
                "name": str(c["name"]),
                "instances": int(c["instances"]),
                "watches": int(c["watches"]),
            }
            for c in list(res.get("consumers") or [])
        ],
    }


@router.get("/system/machine/vmstat", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_vmstat() -> dict[str, Any]:
    """Returns kernel VM OOM kill counters, reclaim stalls, swap activity, and `/proc/sys/vm` settings."""
    from backend.services import host_vmstat

    res = await asyncio.to_thread(host_vmstat.collect)
    return {
        "available": bool(res.get("available")),
        "oom_kills": int(res.get("oom_kills", 0)),
        "alloc_stalls": int(res.get("alloc_stalls", 0)),
        "compact_stalls": int(res.get("compact_stalls", 0)),
        "major_page_faults": int(res.get("major_page_faults", 0)),
        "swap_in_pages": int(res.get("swap_in_pages", 0)),
        "swap_out_pages": int(res.get("swap_out_pages", 0)),
        "swappiness": int(res["swappiness"]) if res.get("swappiness") is not None else None,
        "vfs_cache_pressure": int(res["vfs_cache_pressure"]) if res.get("vfs_cache_pressure") is not None else None,
        "dirty_ratio": int(res["dirty_ratio"]) if res.get("dirty_ratio") is not None else None,
        "dirty_background_ratio": int(res["dirty_background_ratio"])
        if res.get("dirty_background_ratio") is not None
        else None,
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
    }


@router.get("/system/machine/thermal-zones", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_thermal_zones() -> dict[str, Any]:
    """Returns Linux sysfs thermal zones, trip points, and cooling device throttling state."""
    from backend.services import host_thermal_zones

    res = await asyncio.to_thread(host_thermal_zones.collect)
    return {
        "available": bool(res.get("available")),
        "throttling_count": int(res.get("throttling_count", 0)),
        "zones": [
            {
                "zone": str(z["zone"]),
                "type": str(z["type"]),
                "temp_c": float(z["temp_c"]) if z.get("temp_c") is not None else None,
                "critical_c": float(z["critical_c"]) if z.get("critical_c") is not None else None,
                "trip_points": [
                    {"type": str(tp["type"]), "temp_c": float(tp["temp_c"])} for tp in list(z.get("trip_points") or [])
                ],
            }
            for z in list(res.get("zones") or [])
        ],
        "cooling_devices": [
            {
                "device": str(c["device"]),
                "type": str(c["type"]),
                "cur_state": int(c["cur_state"]),
                "max_state": int(c["max_state"]),
                "throttled": bool(c["throttled"]),
            }
            for c in list(res.get("cooling_devices") or [])
        ],
    }


@router.get("/system/machine/pcie-links", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_pcie_links() -> dict[str, Any]:
    """Returns PCIe endpoint link speed/width negotiation and flags downgraded links."""
    from backend.services import host_pcie_links

    res = await asyncio.to_thread(host_pcie_links.collect)
    return {
        "available": bool(res.get("available")),
        "device_count": int(res.get("device_count", 0)),
        "downgraded_count": int(res.get("downgraded_count", 0)),
        "devices": [
            {
                "address": str(d["address"]),
                "driver": str(d["driver"]),
                "vendor": str(d["vendor"]),
                "device_id": str(d["device_id"]),
                "current_speed": str(d["current_speed"]),
                "max_speed": str(d["max_speed"]),
                "current_width": int(d["current_width"]),
                "max_width": int(d["max_width"]),
                "power_state": str(d["power_state"]),
                "downgraded": bool(d["downgraded"]),
                "hint": str(d["hint"]),
            }
            for d in list(res.get("devices") or [])
        ],
    }


@router.get("/system/machine/cpu-mitigations", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_cpu_mitigations() -> dict[str, Any]:
    """Returns CPU microcode revision, SMT status, and Linux kernel vulnerability mitigations."""
    from backend.services import host_cpu_mitigations

    res = await asyncio.to_thread(host_cpu_mitigations.collect)
    return {
        "available": bool(res.get("available")),
        "model": str(res.get("model") or ""),
        "microcode": str(res.get("microcode") or ""),
        "cache_size": str(res.get("cache_size") or ""),
        "smt": str(res.get("smt") or ""),
        "vulnerable_count": int(res.get("vulnerable_count", 0)),
        "mitigated_count": int(res.get("mitigated_count", 0)),
        "not_affected_count": int(res.get("not_affected_count", 0)),
        "vulnerabilities": [
            {"name": str(v["name"]), "state": str(v["state"]), "detail": str(v["detail"])}
            for v in list(res.get("vulnerabilities") or [])
        ],
    }


@router.get("/system/machine/failed-units", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_failed_units(limit: int = Query(default=40, ge=5, le=100)) -> dict[str, Any]:
    """Returns failed systemd units and recent current-boot error journal lines."""
    from backend.services import host_failed_units

    res = await asyncio.to_thread(host_failed_units.collect, limit)
    return {
        "available": bool(res.get("available")),
        "failed_count": int(res.get("failed_count", 0)),
        "units": [
            {
                "unit": str(u["unit"]),
                "load": str(u["load"]),
                "active": str(u["active"]),
                "sub": str(u["sub"]),
                "description": str(u["description"]),
            }
            for u in list(res.get("units") or [])
        ],
        "boot_errors": [str(line) for line in list(res.get("boot_errors") or [])],
    }


@router.get("/system/machine/hardware-security", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_hardware_security() -> dict[str, Any]:
    """Returns TPM 2.0 presence, EFI Secure Boot state, kernel entropy, and CPU crypto offload flags."""
    from backend.services import host_security_hw

    res = await asyncio.to_thread(host_security_hw.collect)
    return {
        "tpm_present": bool(res.get("tpm_present")),
        "tpm_version": str(res.get("tpm_version") or ""),
        "tpm_devices": [str(d) for d in list(res.get("tpm_devices") or [])],
        "secure_boot": str(res.get("secure_boot") or "efi_unknown"),
        "entropy_bits": int(res.get("entropy_bits", 0)),
        "entropy_pool_bits": int(res.get("entropy_pool_bits", 0)),
        "hw_rng": str(res.get("hw_rng") or ""),
        "aes_ni": bool(res.get("aes_ni")),
        "crypto_flags": [str(f) for f in list(res.get("crypto_flags") or [])],
    }


@router.get("/system/machine/fd-limits", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_fd_limits(limit: int = Query(default=15, ge=5, le=50)) -> dict[str, Any]:
    """Returns kernel open file descriptor totals (`fs/file-nr`) and top per-process FD holders."""
    from backend.services import host_fd_limits

    res = await asyncio.to_thread(host_fd_limits.collect, "/proc", limit)
    return {
        "available": bool(res.get("available")),
        "allocated_fds": int(res.get("allocated_fds", 0)),
        "max_fds": int(res.get("max_fds", 0)),
        "usage_pct": float(res.get("usage_pct", 0.0)),
        "threads_max": int(res.get("threads_max", 0)),
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
        "top_holders": [
            {"pid": int(h["pid"]), "name": str(h["name"]), "fd_count": int(h["fd_count"])}
            for h in list(res.get("top_holders") or [])
        ],
    }


@router.get("/system/machine/boot-environments", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_boot_environments():
    """Return OS root resilience status (mirror/LUKS/filesystem) and pre-upgrade boot snapshots."""
    from backend.services import boot_environments

    return await asyncio.to_thread(boot_environments.boot_environment_status)


class StartOnceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=96, pattern=r"^@kiboto-pre-[A-Za-z0-9._-]+$")


class CopyChoiceRequest(StartOnceRequest):
    current_password: str = Field(
        default="", max_length=256, description="A copy older than the release floor: your own password"
    )


async def _older_copy(op: str, here: Any, req: StartOnceRequest, principal: AuthenticatedPrincipal) -> Any:
    """The root service's operation on a copy; a copy holding a Kiboto older than the release floor
    only with the person's own password, which the root service checks itself (OS10-DOOR-7). Returns
    the operation's answer, or the response asking for the password (409 admin_password_needed) or
    saying it was wrong (403)."""
    from backend import door
    from backend.services import release_floor

    try:
        return await asyncio.to_thread(
            door.via,
            op,
            here,
            name=req.name,
            user_id=principal.user_id or "",
            password=getattr(req, "current_password", ""),  # gitleaks:allow (the typed password field)
        )
    except (PermissionError, ValueError) as e:
        if (asked := release_floor.refused_by_root(e)) is None:
            raise
        return asked


@router.post("/system/machine/boot-environments/start-once", dependencies=[Depends(require_scope("system:config"))])
async def start_from_copy_once(
    req: CopyChoiceRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """The next start runs this copy kept before an update, the one after it the usual system (A4).
    Kiboto never restarts the machine: the person does, when ready. A copy older than the release
    floor only with your own password (409 admin_password_needed until then)."""
    from fastapi.responses import JSONResponse

    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    try:
        res = await _older_copy("boot.start_once", boot_environments.start_once, req, principal)
    except ValueError as e:
        raise ApiError(409, str(e), "boot_once", text=getattr(e, "text", None)) from e
    if isinstance(res, JSONResponse):
        return res
    return await asyncio.to_thread(boot_environments.boot_environment_status)


@router.delete("/system/machine/boot-environments/start-once", dependencies=[Depends(require_scope("system:config"))])
async def cancel_start_from_copy_once():
    """The next start is the usual system after all (A4)."""
    from backend import door
    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    await asyncio.to_thread(door.via, "boot.cancel_once", boot_environments.cancel_once)
    return await asyncio.to_thread(boot_environments.boot_environment_status)


@router.post("/system/machine/boot-environments/delete", dependencies=[Depends(require_scope("system:config"))])
async def delete_boot_environment(
    req: StartOnceRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Deletes a copy of the system kept before an update: on a full system disk, what it holds on to
    comes free. Confirmed first."""
    from backend import door
    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    confirm_or_raise(request, principal, "system.boot_delete", req.name)
    try:
        await asyncio.to_thread(door.via, "boot.delete_copy", boot_environments.delete_copy, name=req.name)
    except ValueError as e:
        raise ApiError(409, str(e), "boot_delete", text=getattr(e, "text", None)) from e
    return await asyncio.to_thread(boot_environments.boot_environment_status)


@router.get("/system/machine/boot-environments/promote-preview", dependencies=[Depends(require_scope("system:config"))])
async def preview_promote_boot_environment(
    name: str = Query(..., min_length=1, max_length=96, pattern=r"^@kiboto-pre-[A-Za-z0-9._-]+$"),
):
    """What making this copy the main system would put back (accounts made, deleted or changed since)
    and what it keeps from today (passwords changed since, keys added since), for the confirmation."""
    from backend import door
    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    try:
        return await asyncio.to_thread(door.via, "boot.promote_preview", boot_environments.promote_preview, name=name)
    except ValueError as e:
        raise ApiError(409, str(e), "boot_promote", text=getattr(e, "text", None)) from e


@router.post("/system/machine/boot-environments/promote", dependencies=[Depends(require_scope("system:config"))])
async def promote_boot_environment(
    req: CopyChoiceRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """This copy becomes the main system at the next start; the current system is kept as a copy.
    The copy swaps itself in at that start (the running system can't be swapped while it runs).
    Kiboto never restarts the machine: the person does, when ready. `promote`: the copy chosen to
    become the main system at the next start. `carried`: what the copy keeps
    from today: `keys` (key files added to it) and `passwords` (accounts whose password is today's).
    `folders`: people's private folders that move into it at that start (`move`) and those that stay
    where they are because its place has something in it (`stay`). A person's own sign-in only, and
    confirmed first (428): it puts every account and key back as the copy had them. A copy older than
    the release floor only with your own password too (409 admin_password_needed until then)."""
    from fastapi.responses import JSONResponse

    from backend.config import logger
    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    if boot_environments.running_from_copy():
        sentence, said_as = boot_environments.FROM_COPY_SAID
        raise ApiError(409, sentence, "boot_promote", text=said(said_as))
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.boot_promote", req.name)
    try:
        res = await _older_copy("boot.promote_copy", boot_environments.promote_copy, req, principal)
    except ValueError as e:
        raise ApiError(409, str(e), "boot_promote", text=getattr(e, "text", None)) from e
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] making %s the main system failed: %s", req.name, e)
        raise ApiError(
            500, "The copy could not be made the main system. The next start is the current system.", "boot_promote"
        ) from e
    if isinstance(res, JSONResponse):
        return res
    status = await asyncio.to_thread(boot_environments.boot_environment_status)
    carried = res.get("carried") if isinstance(res.get("carried"), dict) else {}
    return {
        **status,
        "promote": str(res.get("promote") or req.name),  # an older root service did not say it
        "previous_saved_as": res.get("previous_saved_as", ""),
        "carried": {k: list(carried.get(k) or []) for k in ("keys", "passwords")},
        "folders": _folders(res.get("folders")),
    }


def _folders(raw: Any, parts: tuple[str, ...] = ("move", "stay")) -> dict[str, list[dict[str, str]]]:
    """The door's answer on private folders, only the fields the page reads."""
    raw = raw if isinstance(raw, dict) else {}
    keys = ("path", "person", "why")
    return {
        part: [{k: str(f.get(k) or "") for k in keys} for f in raw.get(part) or [] if isinstance(f, dict)][:50]
        for part in parts
    }


@router.post("/system/machine/boot-environments/bring-back", dependencies=[Depends(require_scope("system:config"))])
async def bring_back_boot_folders(
    req: StartOnceRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The private folders a copy of the system still holds go back into the running system, each into
    its empty place, without rolling the system back (a copy that was the main system before "Make
    permanent" moved them along). `moved`: the folders brought back; `stay`: those left in the copy,
    with `why` (`not_empty`: the running system has something there; `same_place`: it has its own
    folder there; `failed`: the move was refused, said in the log). A person's own sign-in only, and
    confirmed first (428)."""
    from backend import door
    from backend.config import logger
    from backend.services import boot_environments

    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")
    if boot_environments.running_from_copy():
        sentence, said_as = boot_environments.FROM_COPY_SAID
        raise ApiError(409, sentence, "boot_bring_back", text=said(said_as))
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.boot_bring_back", req.name)
    try:
        res = await asyncio.to_thread(door.via, "boot.bring_back", boot_environments.bring_back_folders, name=req.name)
    except ValueError as e:
        raise ApiError(409, str(e), "boot_bring_back", text=getattr(e, "text", None)) from e
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] bringing folders back from %s failed: %s", req.name, e)
        raise ApiError(
            500, "The folders could not be brought back. They are still in the copy.", "boot_bring_back"
        ) from e
    status = await asyncio.to_thread(boot_environments.boot_environment_status)
    return {**status, **_folders(res, ("moved", "stay"))}


class SshAdminKeysRequest(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=20, description="Public SSH keys, one per item")
    current_password: str = Field(..., min_length=1, max_length=256)
    mfa_code: str = Field(default="", max_length=32, description="The second sign-in step, when the account has one")


@router.get("/system/machine/ssh-admin", dependencies=[Depends(require_scope("system:config"))])
async def get_ssh_admin() -> dict[str, Any]:
    """The administrator account for SSH keys (A9): whether it is there, and its keys' fingerprints."""
    from backend.services import ssh_admin

    return await asyncio.to_thread(ssh_admin.status)


@router.put("/system/machine/ssh-admin", dependencies=[Depends(require_scope("system:config"))])
async def put_ssh_admin(
    req: SshAdminKeysRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Sets the keys that sign in over SSH as the administrator account (A9). The person's password
    and, when their account has it, their second sign-in step are asked again: a key is a shell on
    the machine, so a page session alone is not enough."""
    from backend.api.auth import lockout_remaining, rate_limited, register_failure
    from backend.passwords import verify_password
    from backend.services import ssh_admin
    from backend.totp import verify_totp_code
    from backend.users_db import consume_user_recovery_code, get_user_by_id, get_user_mfa

    user = get_user_by_id(principal.user_id) if principal and principal.user_id else None
    if not user:
        raise HTTPException(status_code=403, detail="Sign in again first.")
    lock_key = f"ssh-admin:{user['id']}"
    wait = lockout_remaining(lock_key)
    if wait > 0:
        return rate_limited(wait)
    ok = await asyncio.to_thread(verify_password, req.current_password, user.get("password_hash", ""))
    mfa = get_user_mfa(user["id"]) or {}
    from backend.services.passkeys import has_passkeys
    from backend.users_db import log_security_event

    def note(status: str, why: str = "") -> None:
        log_security_event(
            "machine.ssh_admin_keys",
            status,
            actor_id=user["id"],
            actor_username=user.get("username"),
            details={"keys": len(req.keys), **({"why": why} if why else {})},
        )

    if ok and not mfa.get("mfa_secret") and has_passkeys(user["id"]):
        # a passkey is this account's second step, and it can't be asked again here: the password
        # alone was enough (C3-4). A code from an authenticator app is asked instead.
        note("failure", "passkey_only")
        raise ApiError(
            403,
            "Changing SSH keys asks for a code from an authenticator app. Set one up under Security first.",
            "reauth_needs_code",
            text=said("ssh_admin_needs_code"),
        )
    code = req.mfa_code.strip()
    recovery = False  # a recovery code is used up only once the keys are set: the root service checks it too
    if ok and mfa.get("mfa_secret"):
        from backend.services.ssh_reauth import recovery_hashes
        from backend.totp import verify_and_consume_recovery_code

        if not (code and verify_totp_code(mfa["mfa_secret"], code, user_id=user["id"])):
            recovery = bool(code) and verify_and_consume_recovery_code(recovery_hashes(user["id"]), code)[0]
            ok = recovery
    if not ok:
        register_failure(lock_key, is_ip=False)
        note("failure", "reauth")
        raise ApiError(403, "The password or the code is not right.", "reauth_failed", text=said("ssh_admin_reauth"))
    try:
        done = await asyncio.to_thread(ssh_admin.set_keys, req.keys, user["id"], req.current_password, code)
        if recovery:
            await asyncio.to_thread(consume_user_recovery_code, user["id"], code)
        note("success")
        return done
    except PermissionError as e:  # the root service did not confirm the password, or the ticket ran out
        register_failure(lock_key, is_ip=False)
        note("failure", "door_reauth")
        raise ApiError(403, str(e), "reauth_failed", text=said("ssh_admin_reauth")) from e
    except ValueError as e:
        note("failure", "refused")
        raise ApiError(422, str(e), "ssh_key", text=getattr(e, "text", None)) from e
    except RuntimeError as e:
        note("failure", "not_set")
        raise ApiError(409, str(e), "ssh_admin") from e


class RestoredSettingsRequest(BaseModel):
    kinds: list[str] = Field(..., min_length=1, max_length=4, description="network, ntp, arc_max, power_profile")


@router.get("/system/machine/restored-settings", dependencies=[Depends(require_scope("system:config"))])
async def get_restored_settings() -> dict[str, Any]:
    """The machine's settings a restore brought from another machine, and what they would change
    here (A2); `offer` is null when there are none."""
    from backend.services import machine_settings

    return {"offer": await asyncio.to_thread(machine_settings.offer)}


@router.post("/system/machine/restored-settings", dependencies=[Depends(require_scope("system:config"))])
async def apply_restored_settings(req: RestoredSettingsRequest) -> dict[str, Any]:
    """Puts the chosen ones back: the network files as a trial with the usual way back (A2)."""
    from backend.services import machine_settings

    if any(k not in machine_settings.KINDS for k in req.kinds):
        raise HTTPException(status_code=422, detail="Unknown kind of setting.")
    try:
        return await asyncio.to_thread(machine_settings.apply, req.kinds)
    except ValueError as e:
        raise ApiError(409, str(e), "restored_settings", text=getattr(e, "text", None)) from e
    except RuntimeError as e:
        raise ApiError(409, str(e), "restored_settings") from e


@router.delete("/system/machine/restored-settings", dependencies=[Depends(require_scope("system:config"))])
async def dismiss_restored_settings() -> dict[str, Any]:
    """The settings from the other machine are not wanted here (A2)."""
    from backend.services import machine_settings

    await asyncio.to_thread(machine_settings.dismiss)
    return {"offer": None}


@router.get("/system/machine/boot-profile", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_boot_profile(limit: int = Query(default=30, ge=5, le=100)) -> dict[str, Any]:
    """Returns systemd boot timing stages and slowest startup units (`systemd-analyze`)."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import host_boot

    try:
        res = await asyncio.to_thread(host_boot.get_boot_profile, limit)
    except RuntimeError as e:
        logger.error("[MachineAPI] Read boot profile failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read system boot profile.") from e
    return {
        "available": bool(res.get("available")),
        "summary": str(res.get("summary") or ""),
        "total_ms": int(res.get("total_ms", 0)),
        "firmware_ms": int(res.get("firmware_ms", 0)),
        "loader_ms": int(res.get("loader_ms", 0)),
        "kernel_ms": int(res.get("kernel_ms", 0)),
        "initrd_ms": int(res.get("initrd_ms", 0)),
        "userspace_ms": int(res.get("userspace_ms", 0)),
        "units": [
            {
                "unit": str(u["unit"]),
                "duration_text": str(u["duration_text"]),
                "duration_ms": int(u["duration_ms"]),
            }
            for u in list(res.get("units") or [])
        ],
    }


@router.get("/system/machine/modules", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_kernel_modules() -> dict[str, Any]:
    """Returns loaded Linux kernel modules and hardware drivers from `/proc/modules`."""
    from backend.services import host_modules

    res = await asyncio.to_thread(host_modules.collect)
    return {
        "available": bool(res.get("available")),
        "total_count": int(res.get("total_count", 0)),
        "total_bytes": int(res.get("total_bytes", 0)),
        "modules": [
            {
                "name": str(m["name"]),
                "size_bytes": int(m["size_bytes"]),
                "ref_count": int(m["ref_count"]),
                "used_by": [str(u) for u in list(m.get("used_by") or [])],
                "state": str(m["state"]),
                "category": str(m["category"]),
            }
            for m in list(res.get("modules") or [])
        ],
    }


@router.get("/system/machine/cron", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_cron_jobs() -> dict[str, Any]:
    """Returns system crontab entries (`/etc/crontab`, `/etc/cron.d/*`) and periodic cron scripts."""
    from backend.services import host_cron

    res = await asyncio.to_thread(host_cron.collect)
    return {
        "available": bool(res.get("available")),
        "total_count": int(res.get("total_count", 0)),
        "crontab_count": int(res.get("crontab_count", 0)),
        "periodic_count": int(res.get("periodic_count", 0)),
        "jobs": [
            {
                "schedule": str(j["schedule"]),
                "user": str(j["user"]),
                "command": str(j["command"]),
                "source": str(j["source"]),
                "kind": str(j["kind"]),
            }
            for j in list(res.get("jobs") or [])
        ],
    }


@router.get("/system/machine/processes", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_processes(
    sort_by: str = Query(default="memory", pattern="^(memory|cpu)$"),
    limit: int = Query(default=30, ge=5, le=100),
) -> dict[str, Any]:
    """Returns top Linux processes sorted by resident memory (RSS) or cumulative CPU time."""
    from backend.config import HOST_PROC
    from backend.services import host_processes

    def _collect() -> dict[str, Any]:
        proc_root = HOST_PROC if HOST_PROC and os.path.isdir(HOST_PROC) else "/proc"
        return host_processes.collect(proc_root, sort_by, limit)

    res = await asyncio.to_thread(_collect)
    return {
        "available": bool(res.get("available")),
        "total_processes": int(res.get("total_processes", 0)),
        "running_count": int(res.get("running_count", 0)),
        "zombie_count": int(res.get("zombie_count", 0)),
        "sort_by": str(res.get("sort_by") or "memory"),
        "processes": [
            {
                "pid": int(p["pid"]),
                "ppid": int(p.get("ppid", 0)),
                "name": str(p["name"]),
                "command": str(p["command"]),
                "state": str(p["state"]),
                "threads": int(p["threads"]),
                "rss_bytes": int(p["rss_bytes"]),
                "vm_swap_bytes": int(p.get("vm_swap_bytes", 0)),
                "uid": int(p["uid"]) if p.get("uid") is not None else None,
                "cpu_seconds": float(p["cpu_seconds"]),
                "cpu_percent": float(p["cpu_percent"]) if p.get("cpu_percent") is not None else None,
                "container_id": str(p["container_id"]) if p.get("container_id") else None,
                "vm_name": str(p["vm_name"]) if p.get("vm_name") else None,
            }
            for p in list(res.get("processes") or [])
        ],
    }


@router.get("/system/machine/mounts", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_mounts() -> dict[str, Any]:
    """Returns mounted local filesystems with byte usage, inode utilization, and read-only mount alerts."""
    from backend.services import host_mounts

    res = await asyncio.to_thread(host_mounts.collect)
    return {
        "available": bool(res.get("available")),
        "mount_count": int(res.get("mount_count", 0)),
        "attention_count": int(res.get("attention_count", 0)),
        "mounts": [
            {
                "device": str(m["device"]),
                "mountpoint": str(m["mountpoint"]),
                "fstype": str(m["fstype"]),
                "read_only": bool(m["read_only"]),
                "options": str(m["options"]),
                "total_bytes": int(m["total_bytes"]),
                "used_bytes": int(m["used_bytes"]),
                "avail_bytes": int(m["avail_bytes"]),
                "space_pct": float(m["space_pct"]),
                "inodes_total": int(m["inodes_total"]),
                "inodes_used": int(m["inodes_used"]),
                "inode_pct": float(m["inode_pct"]) if m.get("inode_pct") is not None else None,
                "status": str(m["status"]),
                "hint": str(m.get("hint") or ""),
            }
            for m in list(res.get("mounts") or [])
        ],
    }


@router.get("/system/machine/sysctl", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_sysctl() -> dict[str, Any]:
    """Returns curated Linux kernel sysctl parameters (memory, network, inotify, kernel) with NAS advisories."""
    from backend.services import host_sysctl

    res = await asyncio.to_thread(host_sysctl.collect)
    return {
        "total_count": int(res.get("total_count", 0)),
        "attention_count": int(res.get("attention_count", 0)),
        "parameters": [
            {
                "key": str(p["key"]),
                "category": str(p["category"]),
                "label": str(p["label"]),
                "value": str(p["value"]),
                "status": str(p["status"]),
                "hint": str(p.get("hint") or ""),
            }
            for p in list(res.get("parameters") or [])
        ],
    }


@router.get("/system/machine/pressure", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_machine_resource_pressure() -> dict[str, Any]:
    """Returns Linux PSI (CPU/memory/I/O contention), detailed RAM breakdown, and swap/ZRAM usage."""
    from backend.services import resource_pressure

    res = await asyncio.to_thread(resource_pressure.collect)
    return {
        "psi_supported": bool(res.get("psi_supported")),
        "psi": dict(res.get("psi") or {}),
        "memory": dict(res.get("memory") or {}),
        "swap_count": int(res.get("swap_count", 0)),
        "swaps": list(res.get("swaps") or []),
    }
