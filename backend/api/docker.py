# Kiboto - Docker Container & Stack Management API Router
import asyncio
import functools
import json
import os
import re
import socket
import struct
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend import helper_access, page_key
from backend.api.pool_first import pool_first
from backend.auth import (
    CLIENT_IP_CTX,
    CLIENT_UA_CTX,
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    require_scope,
    session_cookie,
)
from backend.config import docker_sock, logger
from backend.confirmations import confirm_or_raise, require_confirmation
from backend.errors import ApiError, said
from backend.hardware.docker_stats import container_action, read_docker_containers
from backend.ignored_errors import ignored
from backend.models.schemas import DockerActionRequest

router = APIRouter(tags=["Docker Containers & Stacks"])


def _resolve_read_docker_containers():
    import backend.api.system as sys_mod

    if hasattr(sys_mod, "read_docker_containers") and sys_mod.read_docker_containers != read_docker_containers:
        return sys_mod.read_docker_containers
    return read_docker_containers


def _resolve_container_action():
    import backend.api.system as sys_mod

    if hasattr(sys_mod, "container_action") and sys_mod.container_action != container_action:
        return sys_mod.container_action
    return container_action


@router.get(
    "/docker/containers",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_containers():
    from backend.hardware.docker_stats import note_container_demand

    note_container_demand()
    fn = _resolve_read_docker_containers()
    rows = await asyncio.to_thread(fn)
    from backend.services import app_logos, app_scan

    # each app's icon (app_logos); apps with a fixable Critical or High weakness carry `weakness`
    # (ADR 0009; nothing while it is off)
    return await asyncio.to_thread(lambda: app_scan.annotate(app_logos.annotate(rows)))


@router.get(
    "/docker/summary",
    dependencies=[Depends(require_scope("containers:read", "containers:manage", "system:view"))],
)
async def get_docker_summary() -> dict[str, Any]:
    """How many apps there are and how many run, for widgets and for people who may not see the
    apps themselves: counts only, never a name, an image or a port (ADR 0010)."""
    from backend.hardware.docker_stats import docker_state

    rows = await asyncio.to_thread(_resolve_read_docker_containers())
    running = sum(1 for r in rows or [] if str(r.get("state") or "").lower() == "running")
    state = docker_state()
    return {
        "available": bool(state.get("available")),
        "answering": bool(state.get("answering")),
        "total": len(rows or []),
        "running": running,
        "stopped": len(rows or []) - running,
    }


@router.get(
    "/docker/status",
    dependencies=[Depends(require_scope("containers:read", "containers:manage", "system:view"))],
)
async def get_docker_status():
    """Whether the list of apps can be trusted: {available, answering, as_of, stale, error}.
    With no Docker the list is empty; when Docker stops answering, the list is the last one read."""
    from backend.hardware.docker_stats import docker_state

    return docker_state()


@router.post(
    "/docker/containers/{container_id}/action",
    dependencies=[Depends(require_scope("containers:write", "containers:manage"))],
)
async def post_docker_container_action(
    container_id: str,
    req: DockerActionRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    if helper_access.is_helper(principal) and req.action not in helper_access.APP_ACTIONS:
        # a helper starts and restarts apps, nothing more (mkt-g)
        raise ApiError(403, helper_access.REFUSED_TEXT, helper_access.REFUSED, text=said(helper_access.REFUSED))
    fn = _resolve_container_action()
    res = await asyncio.to_thread(fn, container_id, req.action)
    if not res.get("success"):
        if res.get("why"):  # a taken port or a missing folder: the page says it in the reader's language
            raise ApiError(400, res.get("error") or "Action failed", "start_failed", extra={"why": res["why"]})
        raise HTTPException(status_code=400, detail=res.get("error", "Action failed"))
    return res


class DockerBulkActionRequest(BaseModel):
    # no "delete" here (SET-07): it skipped the server confirmation, the audit entry and the
    # options of DELETE /docker/containers/{id}, and always forced. The page removes a selection
    # one app at a time through that route.
    action: str = Field(..., pattern="^(start|stop|restart|pause|unpause)$")
    container_ids: list[str] = Field(..., min_length=1, max_length=100)
    force: bool = False


@router.post(
    "/docker/containers/bulk-action",
    dependencies=[Depends(require_scope("containers:write", "containers:manage"))],
)
async def post_docker_bulk_action(req: DockerBulkActionRequest):
    results = {}
    fn = _resolve_container_action()
    for cid in req.container_ids:
        if not cid or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", cid):
            results[cid] = {"success": False, "error": "Invalid container ID"}
            continue
        try:
            results[cid] = await asyncio.to_thread(fn, cid, req.action)
        except Exception as e:
            results[cid] = {"success": False, "error": str(e)}

    successful = sum(1 for r in results.values() if r.get("success"))
    return {
        "action": req.action,
        "total": len(req.container_ids),
        "successful": successful,
        "results": results,
    }


@router.get(
    "/docker/containers/{container_id}/compose",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def get_docker_container_compose(container_id: str):
    """The container as a Compose file, its secrets hidden. Administrators and app managers only
    (owner 14 Dec: the Compose tab is theirs); the hidden values come from POST .../compose/shown,
    after an administrator's password (backend/api/app_secrets.py)."""
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services.compose_synthesizer import get_container_compose_data

    data = await asyncio.to_thread(get_container_compose_data, container_id, allow_unmasked=False)
    if "error" in data:
        raise HTTPException(status_code=404, detail=data["error"])
    return data


@router.get(
    "/docker/containers/{container_id}/details",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_container_details(container_id: str):
    """What the app page shows of one container, its secrets hidden: the hidden values come from
    POST .../details/shown, after an administrator's password (backend/api/app_secrets.py)."""
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services.compose_synthesizer import get_container_full_details

    data = await asyncio.to_thread(get_container_full_details, container_id, allow_unmasked=False)
    if "error" in data:
        raise HTTPException(status_code=404, detail=data["error"])
    return data


@router.get(
    "/docker/containers/{container_id}/logs",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_container_logs(container_id: str, tail: int = 200):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services.compose_synthesizer import get_container_logs_chunk

    return await asyncio.to_thread(get_container_logs_chunk, container_id, tail)


@router.get(
    "/docker/containers/{container_id}/logs/stream",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def stream_docker_container_logs(
    request: Request,
    container_id: str,
    tail: int = 100,
    follow: bool = True,
):
    """
    Streams multiplexed stdout/stderr container logs via Server-Sent Events (SSE).
    Decodes Docker 8-byte framing into structured JSON events:
    data: {"stream": "stdout"|"stderr", "ts": "...", "msg": "..."}
    """
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")

    tail_param = max(1, min(5000, int(tail)))

    async def event_generator():
        sock_path = docker_sock()
        if not os.path.exists(sock_path):
            from backend.services.compose_synthesizer import get_container_logs_chunk

            chunk = await asyncio.to_thread(get_container_logs_chunk, container_id, tail_param)
            for line in chunk.get("lines", []):
                yield f"data: {json.dumps(line)}\n\n"
            yield "event: done\ndata: {}\n\n"
            return

        reader = None
        writer = None
        try:
            reader, writer = await asyncio.open_unix_connection(sock_path)
            follow_flag = "1" if follow else "0"
            req_str = (
                f"GET /containers/{container_id}/logs?stdout=1&stderr=1&tail={tail_param}&follow={follow_flag}&timestamps=1 HTTP/1.1\r\n"
                f"Host: localhost\r\n"
                f"Connection: close\r\n\r\n"
            )
            writer.write(req_str.encode("utf-8"))
            await writer.drain()

            header_data = b""
            while b"\r\n\r\n" not in header_data:
                chunk = await reader.read(1024)
                if not chunk:
                    break
                header_data += chunk

            if not header_data:
                yield "event: done\ndata: {}\n\n"
                return

            status_line = header_data.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
            if " 200 " not in status_line:
                yield f"event: error\ndata: {json.dumps({'error': f'Docker daemon returned {status_line}'})}\n\n"
                return

            _, body_prefix = header_data.split(b"\r\n\r\n", 1)
            buf = bytearray(body_prefix)

            while True:
                if await request.is_disconnected():
                    break

                while len(buf) < 8:
                    chunk = await reader.read(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)

                if len(buf) < 8:
                    break

                stream_type = buf[0]
                if stream_type not in (1, 2, 0):
                    line_end = buf.find(b"\n")
                    if line_end == -1:
                        chunk = await reader.read(1024)
                        if not chunk:
                            raw_line = bytes(buf).decode("utf-8", errors="replace").strip()
                            if raw_line:
                                yield f"data: {json.dumps({'stream': 'stdout', 'ts': '', 'msg': raw_line})}\n\n"
                            break
                        buf.extend(chunk)
                        continue
                    raw_line = bytes(buf[:line_end]).decode("utf-8", errors="replace").strip("\r\n")
                    del buf[: line_end + 1]
                    if raw_line:
                        yield f"data: {json.dumps({'stream': 'stdout', 'ts': '', 'msg': raw_line})}\n\n"
                    continue

                payload_len = struct.unpack(">I", buf[4:8])[0]
                while len(buf) < 8 + payload_len:
                    chunk = await reader.read(max(4096, (8 + payload_len) - len(buf)))
                    if not chunk:
                        break
                    buf.extend(chunk)

                if len(buf) < 8 + payload_len:
                    break

                payload = bytes(buf[8 : 8 + payload_len]).decode("utf-8", errors="replace")
                del buf[: 8 + payload_len]

                st_label = "stdout" if stream_type == 1 else ("stderr" if stream_type == 2 else "stdin")
                clean_line = payload.strip("\r\n")
                if not clean_line:
                    continue

                ts = ""
                msg = clean_line
                if len(clean_line) > 30 and clean_line[4] == "-" and clean_line[10] == "T" and " " in clean_line[:35]:
                    parts = clean_line.split(" ", 1)
                    ts = parts[0]
                    msg = parts[1] if len(parts) > 1 else ""

                yield f"data: {json.dumps({'stream': st_label, 'ts': ts, 'msg': msg})}\n\n"

            yield "event: done\ndata: {}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as e:
            logger.error(f"[Docker Stream] Log stream error for {container_id}: {e}")
            yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
        finally:
            if writer:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    ignored("backend.api.docker.stream_docker_container_logs.event_generator")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class DockerResourceUpdateRequest(BaseModel):
    memory_mb: int | None = None
    nano_cpus: float | None = None
    cpu_shares: int | None = None
    restart_policy: str | None = None


@router.post("/docker/containers/{container_id}/resources", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_container_resources(container_id: str, req: DockerResourceUpdateRequest):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services.container_mutator import update_container_resources

    try:
        res = await asyncio.to_thread(
            update_container_resources,
            container_id,
            memory_mb=req.memory_mb,
            nano_cpus=req.nano_cpus,
            cpu_shares=req.cpu_shares,
            restart_policy=req.restart_policy,
        )
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[Docker] Resource update failed for {container_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


class PortMappingItem(BaseModel):
    container_port: int
    host_port: int | None = None
    proto: str = "tcp"
    host_ip: str = "0.0.0.0"


class DockerPortRecreateRequest(BaseModel):
    ports: list[PortMappingItem]
    keep_backup: bool = False


@router.post("/docker/containers/{container_id}/ports", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_container_ports(container_id: str, req: DockerPortRecreateRequest):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services.container_mutator import recreate_container_ports

    try:
        ports_dicts = [p.model_dump() for p in req.ports]
        res = await asyncio.to_thread(
            recreate_container_ports,
            container_id,
            new_port_bindings=ports_dicts,
            keep_backup=req.keep_backup,
        )
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[Docker] Port recreate failed for {container_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


class DockerContainerRecreateRequest(BaseModel):
    name: str | None = None
    image: str | None = None
    env: list[str] | None = None
    binds: list[str] | None = None
    port_bindings: list[PortMappingItem] | None = None
    network_mode: str | None = None
    restart_policy: str | None = None
    pull_image: bool = False
    keep_backup: bool = False
    grace_period_seconds: float = 3.0
    # Kiboto OS: an admin's password (and code) when the container asks for full control of the machine
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    # someone who is not an administrator: the administrator whose password it is (operator_mounts)
    admin_name: str = Field(default="", max_length=128)


def _env_with_secrets(container_id: str, env: list[str] | None) -> list[str] | None:
    """The form's environment with the hidden values put back from the container (secrets_shown)."""
    from backend.services import secrets_shown
    from backend.services.docker_stacks import MASK

    if not env or not any(MASK in str(item) for item in env):
        return env
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    info = fetch_container_raw_inspect(container_id) or {}
    return secrets_shown.restore_env(env, (info.get("Config") or {}).get("Env") or [])


@router.post(
    "/docker/containers/{container_id}/recreate",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_container_recreate(
    container_id: str,
    req: DockerContainerRecreateRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend import confirmations
    from backend.api.elevation_auth import check_for
    from backend.services import elevation_password, operator_mounts
    from backend.services.container_mutator import ElevationNeeded, recreate_container

    reauth = (
        await asyncio.to_thread(check_for, principal, req.current_password, req.mfa_code, req.admin_name)
        if req.current_password
        else None
    )
    action = "docker.container.recreate.elevated"
    confirm_token = request.headers.get("x-confirm-token")
    approved = (
        bool(confirm_token)
        and principal.has_scope("*")
        and confirmations.consume(confirm_token, principal, action, container_id)
    )
    try:
        # the Edit form shows secrets as dots: each one left as it was shown gets its value back
        req.env = await asyncio.to_thread(_env_with_secrets, container_id, req.env)
        ports_dicts = [p.model_dump() for p in req.port_bindings] if req.port_bindings is not None else None
        res = await asyncio.to_thread(
            recreate_container,
            cid=container_id,
            name=req.name,
            image=req.image,
            env=req.env,
            binds=req.binds,
            port_bindings=ports_dicts,
            network_mode=req.network_mode,
            restart_policy=req.restart_policy,
            pull_image=req.pull_image,
            keep_backup=req.keep_backup,
            grace_period_seconds=req.grace_period_seconds,
            approve_elevated=approved,
            reauth=reauth,
            mounts_check=functools.partial(operator_mounts.require, principal, reauth),
        )
        elevation_password.used(reauth)
        return res
    except operator_mounts.AdminNeeded as e:
        return operator_mounts.answer(req.name or container_id, e.reasons)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer(req.name or container_id, e.reasons, principal.user_id or "")
    except elevation_password.PasswordRefused as e:  # the root service did not take the password
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except ElevationNeeded as e:
        if not principal.has_scope("*"):
            raise HTTPException(
                status_code=403,
                detail=f"This change gives the container access to the host ({e}). Only a superadmin can make it.",
            ) from None
        raise confirmations.ConfirmationRequired(
            action, container_id, "invalid" if confirm_token else "missing"
        ) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error("[Docker] Container recreate failed for %s: %s", container_id, e)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/docker/updates/status", dependencies=[Depends(require_scope("containers:read"))])
async def get_docker_updates_status():
    from backend.services.docker_updates import get_cached_update_status

    return await asyncio.to_thread(get_cached_update_status)


@router.post("/docker/updates/check", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_updates_check():
    """Looks for new versions, and only that: apps set to update by themselves are updated by the
    daily look, as jobs with the safe update (update_runs)."""
    from backend.services.docker_updates import check_all_container_updates

    return await asyncio.to_thread(check_all_container_updates, force=True)


class DockerContainerUpdateRequest(BaseModel):
    # Kiboto OS: an admin's password (and code) when the container has full control of the machine
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    # the person confirmed moving its database to another major version (after the 409 that asks)
    confirm_database_upgrade: bool = False
    # run as a job ({"job_id"}) instead of answering when the update is over
    as_job: bool = False


def _database_waiting(app: str, databases: list[dict[str, Any]]):
    """The 409 the page knows: an update moves a database to another major version, which can
    convert its data files; the page offers a backup and sends confirm_database_upgrade."""
    from backend.errors import error_response

    moves = ", ".join(f"{d.get('from')} -> {d.get('to')}" for d in databases)
    return error_response(
        409,
        f"Updating {app} moves its database to another major version ({moves}). Back it up first, then confirm.",
        error="database_upgrade_waiting",
        text=said("database_upgrade_waiting", app=app, moves=moves),
        app=app,
        databases=databases,
    )


def _kept_copy(app: str):
    """The 409 for an update of a copy an earlier update kept as the way back."""
    from backend.errors import error_response
    from backend.services.docker_updates import kept_copy_said

    return error_response(409, kept_copy_said(app), error="kept_copy", text=said("update_kept_copy", app=app))


@router.post(
    "/docker/containers/{container_id}/update-image",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_container_update_image(
    container_id: str,
    req: DockerContainerUpdateRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Updates one container to its newest image. One with full control of the machine asks, on
    Kiboto OS, for an admin's password first (the 409 the page knows), like a recreate."""
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.api.elevation_auth import check_person
    from backend.services import elevation_password, safe_update, update_runs
    from backend.services.docker_updates import DatabaseUpgradeWaiting, KeptCopy, UpdateRunning
    from backend.services.way_back_names import is_kept_copy

    if is_kept_copy(container_id):  # the way back of an earlier update: updating it took its app's ports
        return _kept_copy(container_id)
    body = req or DockerContainerUpdateRequest()
    reauth = (
        await asyncio.to_thread(check_person, principal, body.current_password, body.mfa_code)
        if body.current_password
        else None
    )
    if body.as_job:  # the safe update in the background; the job's line says how it went
        return await asyncio.to_thread(
            update_runs.start_container_job,
            container_id,
            getattr(principal, "username", None),
            body.confirm_database_upgrade,
            reauth,
        )
    try:
        # the safe update: its folders kept first, its health watched after, back when it fails
        # a job in Jobs while it runs, as Update all (update_runs.update_now)
        res = await asyncio.to_thread(
            update_runs.update_now,
            container_id,
            getattr(principal, "username", None),
            body.confirm_database_upgrade,
            reauth,
        )
        elevation_password.used(reauth)
        return res
    except safe_update.RolledBack as e:
        from backend.errors import error_response

        why = str(e.outcome.get("reason") or "")
        extra = {k: v for k, v in e.outcome.items() if k not in ("error", "text")}
        return error_response(
            409,
            str(e),
            error="update_rolled_back",
            text=said("update_rolled_back", app=container_id, reason=why),
            **extra,
        )
    except DatabaseUpgradeWaiting as e:
        return _database_waiting(e.name, [{"name": e.name, "from": e.old, "to": e.new}])
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer(container_id, e.reasons, principal.user_id or "")
    except elevation_password.PasswordRefused as e:  # the root service did not take the password
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except UpdateRunning as e:
        raise ApiError(409, str(e), "app_updating", text=said("app_updating", app=container_id)) from None
    except KeptCopy:
        return _kept_copy(container_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[Docker] Update image failed for {container_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post(
    "/docker/updates/apply-all",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_updates_apply_all(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Updates every app with a new version as one job, app after app, each with the safe update
    (its folders kept first, back when it does not hold up): {"job_id", "apps"}. The job's lines per
    app are at /docker/updates/jobs/{job_id}."""
    from backend.services.update_runs import start_update_all

    return await asyncio.to_thread(start_update_all, getattr(principal, "username", None))


class DockerUpdatePolicyRequest(BaseModel):
    name: str | None = None
    policy: str | None = "notify"  # "notify", "auto", "off"
    policies: dict[str, str] | None = None


@router.get(
    "/docker/updates/policies",
    dependencies=[Depends(require_scope("containers:read"))],
)
async def get_docker_update_policies():
    from backend.services.docker_updates import get_container_update_policies

    return await asyncio.to_thread(get_container_update_policies)


@router.post(
    "/docker/updates/policies",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_update_policies(req: DockerUpdatePolicyRequest):
    from backend.services.docker_updates import set_container_update_policy

    try:
        if req.policies:
            res = {}
            for name, pol in req.policies.items():
                res = await asyncio.to_thread(set_container_update_policy, name, pol)
            return {"status": "success", "policies": res}
        elif req.name:
            res = await asyncio.to_thread(set_container_update_policy, req.name, req.policy or "notify")
            return {"status": "success", "policies": res}
        else:
            raise HTTPException(status_code=400, detail="Must provide container 'name' or 'policies' dictionary.")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[Docker] Failed setting update policy: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


class StackSaveRequest(BaseModel):
    compose_yaml: str
    env_content: str | None = None
    # Kiboto OS, applying: an admin's password (and code) when a part asks for full control of the machine
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    # someone who is not an administrator: the administrator whose password it is (operator_mounts)
    admin_name: str = Field(default="", max_length=128)


class StackActionRequest(BaseModel):
    action: str  # "restart", "stop", "start", "redeploy"


@router.get(
    "/docker/networks/topology",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_network_topology():
    """Docker networks with their attached containers and IPs, for the Network Map."""
    from backend.services import docker_network_topology

    try:
        return await asyncio.to_thread(docker_network_topology.get_network_topology)
    except Exception as e:
        logger.warning("[Docker] Network topology unavailable: %s", e)
        raise HTTPException(status_code=503, detail="Docker network data is unavailable.") from e


@router.get(
    "/docker/stacks",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_stacks():
    from backend.services.docker_stacks import list_all_stacks

    return await asyncio.to_thread(list_all_stacks)


@router.get(
    "/docker/stacks/{stack_name}",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_docker_stack_details(
    stack_name: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A stack, its containers and, for administrators and app managers, its Compose file and .env
    with the secrets hidden (owner 14 Dec: the Compose tab is theirs). The hidden values come from
    POST /docker/stacks/{name}/shown, after an administrator's password (backend/api/app_secrets.py)."""
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name")
    from backend.services.docker_stacks import get_stack_details

    details = await asyncio.to_thread(get_stack_details, stack_name)
    if not details.get("containers") and not details.get("has_real_file"):
        raise HTTPException(status_code=404, detail=f"Stack '{stack_name}' not found")

    from backend.services import secrets_shown

    secrets_shown.hide(details, compose=bool(principal and principal.has_scope("containers:manage")))
    from backend.services import git_stacks

    details["git"] = git_stacks.view(stack_name)  # following a repository: the file is read-only (ADR 0011)
    return details


def _git_keeps_file(stack_name: str, req: "StackSaveRequest") -> None:
    """While an app follows a Git repository its Compose file comes from there: a save or an apply
    from the editor keeps the file as it is and changes only the .env (ADR 0011)."""
    from backend.services import git_stacks

    if git_stacks.following(stack_name):
        from backend.services.docker_stacks import get_stack_details

        req.compose_yaml = str(get_stack_details(stack_name).get("compose_yaml") or req.compose_yaml)


@router.post(
    "/docker/stacks/{stack_name}/save",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_stack_save(stack_name: str, req: StackSaveRequest):
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name")
    from backend.services.docker_stacks import save_stack_config

    await asyncio.to_thread(_git_keeps_file, stack_name, req)
    res = await asyncio.to_thread(save_stack_config, stack_name, req.compose_yaml, req.env_content)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Failed saving stack configuration"))
    return res


@router.post(
    "/docker/stacks/{stack_name}/preview",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_stack_preview(stack_name: str, req: StackSaveRequest):
    """What applying the file would do (Apps decision 4b); nothing changes."""
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name")
    from backend.services.compose_apply import ComposeError
    from backend.services.docker_stacks import preview_stack_apply

    try:
        return await asyncio.to_thread(preview_stack_apply, stack_name, req.compose_yaml, req.env_content)
    except ComposeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/docker/stacks/{stack_name}/create",
    dependencies=[Depends(require_scope("containers:manage")), Depends(pool_first)],
)
async def post_docker_stack_create(
    stack_name: str,
    req: StackSaveRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Adds your own app from a Compose file: refused when the name is taken, then applied like a
    stack (Apps decision 3 with 4b)."""
    from backend.errors import error_response, said
    from backend.services.docker_stacks import new_stack_name_check

    problem = await asyncio.to_thread(new_stack_name_check, stack_name)
    if problem:
        sentence, key, params = problem
        return error_response(409, sentence, error="name_not_free", text=said(key, **params))
    return await post_docker_stack_apply(stack_name, req, request, principal)


@router.post(
    "/docker/stacks/{stack_name}/apply",
    dependencies=[Depends(require_scope("containers:manage")), Depends(pool_first)],
)
async def post_docker_stack_apply(
    stack_name: str,
    req: StackSaveRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Applies the file as a job; host-level access needs a confirmation (Apps decision 4b)."""
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name")
    from backend.api.elevation_auth import check_for
    from backend.confirmations import confirm_or_raise
    from backend.services import elevation_password, operator_mounts
    from backend.services.compose_apply import ComposeError
    from backend.services.docker_stacks import ApplyRunning, preview_stack_apply, start_stack_apply

    try:
        await asyncio.to_thread(_git_keeps_file, stack_name, req)
        preview = await asyncio.to_thread(preview_stack_apply, stack_name, req.compose_yaml, req.env_content)
        elevated = bool(preview["elevated"])
        if elevated:
            confirm_or_raise(request, principal, "docker.stack.apply.elevated", stack_name)
        reauth = (
            await asyncio.to_thread(check_for, principal, req.current_password, req.mfa_code, req.admin_name)
            if req.current_password
            else None
        )
        started = await asyncio.to_thread(
            functools.partial(
                start_stack_apply,
                stack_name,
                req.compose_yaml,
                req.env_content,
                elevated,
                getattr(principal, "username", None),
                reauth,
                mounts_check=functools.partial(operator_mounts.require, principal, reauth),
            )
        )
        elevation_password.used(reauth)
        return started
    except operator_mounts.AdminNeeded as e:
        return operator_mounts.answer(stack_name, e.reasons)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer(stack_name, e.reasons, getattr(principal, "user_id", "") or "")
    except elevation_password.PasswordRefused as e:  # the root service did not take the password
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except ApplyRunning as e:  # one apply of an app at a time
        raise ApiError(409, str(e), "apply_running", text=e.text) from None
    except ComposeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _app_name_ok(stack_name: str) -> None:
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid app name")


@router.post(
    "/docker/stacks/{stack_name}/backup",
    dependencies=[Depends(require_scope("containers:manage", "backup:write", "backup:manage"))],
)
async def post_docker_app_backup(stack_name: str):
    """One archive of a whole app: its Compose file and the folders of all its parts (Apps decision 2)."""
    _app_name_ok(stack_name)
    from backend.services.app_backup import create_stack_backup

    try:
        record = await asyncio.to_thread(create_stack_backup, stack_name)
    except ValueError as e:
        raise ApiError(400, str(e), "app_refused", text=getattr(e, "text", None)) from e
    # the folders left out (media shares, folders this process can't read), so the page says so
    return {"status": "ok", "backup": record, "skipped": record.get("skipped_mounts") or []}


class DockerAppUpdateRequest(BaseModel):
    # the person confirmed moving a part's database to another major version
    confirm_database_upgrade: bool = False


@router.post(
    "/docker/stacks/{stack_name}/update",
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def post_docker_app_update(
    stack_name: str,
    req: DockerAppUpdateRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Updates every part of an app that has a newer image, as a job (Apps decision 2). A part whose
    database would move to another major version asks first (409 database_upgrade_waiting); the
    copy of the app made before every whole-app update is its backup."""
    _app_name_ok(stack_name)
    from backend.services.docker_stacks import ApplyRunning
    from backend.services.whole_app import start_app_update

    confirmed = {"database_ok": True} if req and req.confirm_database_upgrade else {}
    try:
        res = await asyncio.to_thread(start_app_update, stack_name, getattr(principal, "username", None), **confirmed)
    except ApplyRunning as e:  # an apply of its Compose file runs (one change of an app at a time)
        raise ApiError(409, str(e), "apply_running", text=e.text) from None
    except ValueError as e:
        raise ApiError(400, str(e), "app_refused", text=getattr(e, "text", None)) from e
    if res.get("status") == "database_upgrade_waiting":
        return _database_waiting(stack_name, res.get("databases") or [])
    if res.get("status") == "already_updating":
        raise ApiError(
            409, f"{stack_name} is being updated already.", "app_updating", text=said("app_updating", app=stack_name)
        )
    return res


@router.get("/docker/apps/way-back", dependencies=[Depends(require_scope("containers:read", "containers:manage"))])
async def get_docker_apps_way_back() -> dict[str, Any]:
    """The apps whose last update can be undone, and until when (E3); keep_days says how long a kept
    copy no way back remembers stays (the daily look removes it then)."""
    from backend.services.app_center_prefs import keep_days
    from backend.services.app_way_back import way_back

    return {"apps": await asyncio.to_thread(way_back), "keep_days": await asyncio.to_thread(keep_days)}


@router.post("/docker/apps/{app_name}/go-back", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_app_go_back(app_name: str, with_data: bool = False) -> dict[str, Any]:
    """Puts an app back on the version it ran before its last update; it is then set to tell about
    new versions instead of installing them (E3). with_data also puts its folders back as they were
    before the update."""
    _app_name_ok(app_name)
    from backend.services.app_way_back import go_back

    try:
        if with_data:
            return await asyncio.to_thread(go_back, app_name, None, True)
        return await asyncio.to_thread(go_back, app_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.delete(
    "/docker/stacks/{stack_name}",
    dependencies=[
        Depends(require_scope("containers:manage")),
        Depends(require_confirmation("docker.stack.remove")),
    ],
)
async def delete_docker_app(stack_name: str, keep_backup: bool = True):
    """Removes every part of an app; one archive of it is kept first unless asked not to."""
    _app_name_ok(stack_name)
    from backend.services import removed_app_records
    from backend.services.whole_app import remove_app

    try:
        res = await asyncio.to_thread(remove_app, stack_name, keep_backup)
    except ValueError as e:
        raise ApiError(400, str(e), "app_refused", text=getattr(e, "text", None)) from e
    except OSError as e:
        raise ApiError(
            409,
            f"The app was not removed: its backup failed ({e}).",
            "app_backup_failed",
            text=said("app_backup_failed", error=str(e)),
        ) from e
    return await asyncio.to_thread(removed_app_records.after_app, res)


@router.post(
    "/docker/stacks/{stack_name}/action",
    dependencies=[Depends(require_scope("containers:write", "containers:manage"))],
)
async def post_docker_stack_action(stack_name: str, req: StackActionRequest):
    if not stack_name or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name")
    from backend.services.docker_stacks import execute_stack_action

    res = await asyncio.to_thread(execute_stack_action, stack_name, req.action)
    if not res.get("success"):
        if res.get("why"):  # a part refused to start: the same cause and words as a single app's Start
            raise ApiError(
                400,
                res.get("error") or f"Stack action '{req.action}' failed",
                "start_failed",
                extra={"why": res["why"], "part": res.get("part")},
            )
        raise HTTPException(status_code=400, detail=res.get("error") or f"Stack action '{req.action}' failed")
    return res


@router.get(
    "/docker/check_port",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_check_port(port: int, proto: str = "tcp"):
    from backend.services.container_mutator import check_port_available_detailed

    available, in_use_by = await asyncio.to_thread(check_port_available_detailed, port, proto)
    return {"port": port, "proto": proto, "available": available, "in_use_by": in_use_by}


class HostPowersPassword(BaseModel):
    """An administrator's password (and code), for a terminal or a command into an app with host powers."""

    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    # someone who is not an administrator: the administrator whose password it is
    admin_name: str = Field(default="", max_length=128)


class ContainerExecRequest(HostPowersPassword):
    cmd: str


async def _host_powers_refusal(container_id: str, req: HostPowersPassword, principal: Any) -> Any:
    """None when a shell may be opened in this container; otherwise the answer to send instead: the
    409 asking for an administrator's password, for an app with host powers (SEC-3). A wrong
    password is the 403 the dialog shows."""
    from backend.api.elevation_auth import check_for
    from backend.services import operator_mounts, terminal_gate

    needed, reasons = await asyncio.to_thread(terminal_gate.needs_permit, container_id, principal)
    if not needed:
        return None
    if req.current_password:
        reauth = await asyncio.to_thread(check_for, principal, req.current_password, req.mfa_code, req.admin_name)
        if await asyncio.to_thread(operator_mounts.admin_confirmed, reauth):
            from backend.services import secrets_shown
            from backend.users_db import log_security_event

            # a root shell is logged as allowed; any terminal someone else opens, as a passwords view
            # too (the security log's "who saw which app's passwords", A11-QA-5)
            events = ["container.terminal.allowed"] if reasons else []
            if not operator_mounts.is_admin(principal):
                events.append(secrets_shown.EVENT)
            for event in events:
                await asyncio.to_thread(
                    log_security_event,
                    event,
                    "success",
                    actor_id=principal.user_id,
                    actor_username=principal.username,
                    actor_ip=CLIENT_IP_CTX.get(),  # the request's address, as the other rows have it
                    actor_user_agent=CLIENT_UA_CTX.get(),
                    details={
                        "container": container_id,
                        "app": container_id,
                        "reasons": reasons,
                        "allowed_by": reauth.user_id,
                    },
                )
            return None
    return terminal_gate.answer(container_id, reasons, principal)


# a terminal or a command: administrators and app managers only (owner 14 Dec), so a role given only
# "containers:exec" opens none
_TERMINAL = [Depends(require_scope("containers:exec")), Depends(require_scope("containers:manage"))]


@router.post("/docker/containers/{container_id}/terminal/permit", dependencies=_TERMINAL)
async def post_docker_terminal_permit(
    container_id: str,
    req: HostPowersPassword | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """A permit for one terminal into this container ({"permit"}, used within a minute by the
    WebSocket). An app with host powers asks for an administrator's password first (409)."""
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services import terminal_gate

    refused = await _host_powers_refusal(container_id, req or HostPowersPassword(), principal)
    if refused is not None:
        return refused
    return {"permit": terminal_gate.issue(principal.user_id, container_id)}


@router.post("/docker/containers/{container_id}/exec", dependencies=_TERMINAL)
async def post_docker_container_exec(
    container_id: str,
    req: ContainerExecRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    refused = await _host_powers_refusal(container_id, req, principal)
    if refused is not None:
        return refused
    from backend.services.compose_synthesizer import execute_in_container

    res = await asyncio.to_thread(execute_in_container, container_id, req.cmd)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Execution failed"))
    return res


async def _authenticate_ws(websocket: WebSocket, required_scopes: tuple = ("containers:exec",)) -> Any:
    """The signed-in person when they hold one of the scopes; None otherwise; (close code, reason)
    when their session must first change its password or set up two-step sign-in (OS9-9)."""
    from backend.auth import query_credential_allowed

    query_token = query_credential_allowed(
        websocket.query_params.get("ticket") or websocket.query_params.get("token") or ""
    )
    token = (
        query_token
        or session_cookie(websocket.cookies)
        or websocket.cookies.get("session_token")
        or websocket.cookies.get("zat_token")
    )
    if not token:
        return None

    is_cookie_auth = not query_token and bool(
        session_cookie(websocket.cookies)
        or websocket.cookies.get("session_token")
        or websocket.cookies.get("zat_token")
    )
    from backend.auth import (
        AuthenticatedPrincipal,
        get_current_session,
        validate_websocket_origin,
    )

    if not validate_websocket_origin(websocket, is_cookie_auth=is_cookie_auth):
        return None
    if page_key.websocket_refused(token, is_cookie_auth):
        return None  # a sign-in cookie alone opens no terminal: the page asks for a ticket (ADR 0025)

    sess = await asyncio.to_thread(get_current_session, token)
    if not sess:
        return None

    principal = AuthenticatedPrincipal(sess)
    if not principal.has_any_scope(*required_scopes):
        return None
    from backend.auth import websocket_held_back

    return await websocket_held_back(websocket, sess) or principal


@router.websocket("/docker/containers/{container_id}/terminal/ws")
@router.websocket("/docker/containers/{container_id}/exec/ws")
async def websocket_docker_terminal(websocket: WebSocket, container_id: str):
    """
    Interactive bidirectional WebSocket PTY terminal.
    Streams ANSI stdout/stderr directly from container shell and pipes user keystrokes to stdin.
    Supports resize control messages: {"type": "resize", "cols": 120, "rows": 40}.
    """
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        await websocket.close(code=1008, reason="Invalid container ID or name")
        return

    # the same right as the command route: a terminal is a way to run commands (SET-03)
    principal = await _authenticate_ws(websocket, ("containers:exec",))
    if isinstance(principal, tuple):  # what the session must do first, as over HTTP
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if not principal or not principal.has_scope("containers:manage"):  # administrators and app managers
        await websocket.close(code=1008, reason="Unauthorized")
        return
    from backend.services import terminal_gate
    from backend.services.docker_terminal import (
        stream_container_terminal,
        validate_container_shell,
        validate_container_user,
    )

    try:
        shell = validate_container_shell(websocket.query_params.get("shell"))
        user = validate_container_user(websocket.query_params.get("user"))
    except ValueError as exc:
        await websocket.close(code=1008, reason=str(exc))
        return

    # a shell that keeps running after its tab closes (term_sessions): administrators, with keeping on; whether
    # there is room is asked before a permit is used up
    from backend.api.terminal import kept_app_allowed, kept_app_refusal, serve_new_kept_app

    kept = websocket.query_params.get("keep") == "1" and await kept_app_allowed(principal)
    refused = kept_app_refusal(websocket, principal) if kept else ""
    if refused:
        await websocket.accept()
        await websocket.close(code=1008, reason=refused)
        return

    # an app with host powers, or anyone's but an administrator's (it shows the app's passwords,
    # A11-QA-5): only with the permit an administrator's password gave (SEC-3)
    needed, _reasons = await asyncio.to_thread(terminal_gate.needs_permit, container_id, principal)
    if needed and not terminal_gate.take(websocket.query_params.get("permit") or "", principal.user_id, container_id):
        # accepted first: a socket closed before the handshake reaches the page as a plain HTTP 403,
        # and the page could not say why
        await websocket.accept()
        await websocket.close(code=1008, reason="An administrator's password is needed for this app's terminal")
        return

    await websocket.accept()
    from backend.users_db import log_security_event

    await asyncio.to_thread(
        log_security_event,
        "container.terminal",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(websocket),
        details={"container": container_id, "shell": shell, "user": user},
    )
    if kept:
        await serve_new_kept_app(websocket, principal, container_id, shell, user)
        return

    if user:
        await stream_container_terminal(websocket, container_id, shell=shell, user=user)
    else:
        await stream_container_terminal(websocket, container_id, shell=shell)


@router.delete(
    "/docker/containers/{container_id}",
    dependencies=[
        Depends(require_scope("containers:manage")),
        Depends(require_confirmation("docker.container.delete")),
    ],
)
async def delete_docker_container(
    container_id: str,
    force: bool = False,
    remove_volumes: bool = False,  # kept unless asked, as a bulk and a whole-app removal do
    remove_image: bool = False,
    archive_data: bool = True,
):
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        raise HTTPException(status_code=400, detail="Invalid container ID or name")
    from backend.services import change_record
    from backend.services.docker_cleanup import CopyFailed, destroy_container

    if not re.fullmatch(r"[0-9a-f]{12,64}", container_id):  # a name, not a bare id, names the app
        change_record.detail(app=container_id)

    try:
        res = await asyncio.to_thread(
            destroy_container,
            container_id,
            force=force,
            remove_volumes=remove_volumes,
            remove_image=remove_image,
            archive_data=archive_data,
        )
        from backend.services import removed_app_records

        await asyncio.to_thread(removed_app_records.forget, [str(res.get("name") or "")])
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except CopyFailed as e:
        raise HTTPException(status_code=409, detail=str(e)) from e  # nothing was removed
    except Exception as e:
        logger.error(f"[Docker Cleanup] Failed to delete container {container_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "/docker/system/df",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_system_df():
    from backend.services.docker_cleanup import get_docker_system_df

    try:
        return await asyncio.to_thread(get_docker_system_df)
    except Exception as e:
        logger.error(f"[Docker Cleanup] Failed to get system df: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "/docker/apps/space",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_apps_space(folders: bool = False) -> dict[str, Any]:
    """How much space each app uses: Docker's own numbers, and with `folders` the app's folders on
    the NAS, measured now (never on a sleeping drive, and for 20 seconds at most)."""
    from backend.services import app_storage

    try:
        return await asyncio.to_thread(app_storage.measure, folders)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=f"Docker did not answer: {e}") from e


class DockerPruneRequest(BaseModel):
    # off unless it is sent: "Clean up" removed every stopped app by default, also the copy an
    # edit keeps for going back
    prune_containers: bool = False
    prune_images: bool = True
    all_images: bool = False
    prune_volumes: bool = False
    prune_networks: bool = True
    prune_build_cache: bool = True


def _volumes_confirmed(p: "DockerPruneRequest", request: Request, principal: AuthenticatedPrincipal) -> None:
    """Unused volumes hold app data that nothing else keeps: deleting them needs a confirmation
    the server checks (428 until then), as emptying the Recycle Bin does, not only the page's tick."""
    if p.prune_volumes:
        confirm_or_raise(request, principal, "docker.prune.volumes")


@router.post("/docker/system/prune/jobs", dependencies=[Depends(require_scope("containers:manage"))])
async def post_system_prune_job(
    request: Request,
    req: DockerPruneRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Starts the cleanup in the background; poll the job for progress. A running job is returned as is."""
    from backend.services.docker_cleanup import start_prune_job

    p = req or DockerPruneRequest()
    _volumes_confirmed(p, request, principal)
    job, started = start_prune_job(
        prune_containers=p.prune_containers,
        prune_images=p.prune_images or p.all_images,
        all_images=p.all_images,
        prune_volumes=p.prune_volumes,
        prune_networks=p.prune_networks,
        prune_build_cache=p.prune_build_cache,
    )
    return {"job": job, "started": started}


@router.get("/docker/system/prune/jobs/current", dependencies=[Depends(require_scope("containers:manage"))])
async def get_current_prune_job():
    from backend.services.docker_cleanup import get_prune_job

    return {"job": get_prune_job()}


@router.get("/docker/system/prune/jobs/{job_id}", dependencies=[Depends(require_scope("containers:manage"))])
async def get_prune_job_status(job_id: str):
    from backend.services.docker_cleanup import get_prune_job

    job = get_prune_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="No such cleanup job")
    return {"job": job}


@router.post("/docker/system/prune/jobs/{job_id}/cancel", dependencies=[Depends(require_scope("containers:manage"))])
async def cancel_prune_job_route(job_id: str):
    from backend.services.docker_cleanup import cancel_prune_job

    if not cancel_prune_job(job_id):
        raise HTTPException(status_code=409, detail="This cleanup is not running")
    return {"stopping": True}


@router.post("/docker/system/prune", dependencies=[Depends(require_scope("containers:manage"))])
async def post_system_prune(
    request: Request,
    req: DockerPruneRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.docker_cleanup import prune_docker_system

    payload = req or DockerPruneRequest()
    _volumes_confirmed(payload, request, principal)
    try:
        res = await asyncio.to_thread(
            prune_docker_system,
            prune_containers=payload.prune_containers,
            prune_images=payload.prune_images or payload.all_images,
            all_images=payload.all_images,
            prune_volumes=payload.prune_volumes,
            prune_networks=payload.prune_networks,
            prune_build_cache=payload.prune_build_cache,
        )
        return res
    except Exception as e:
        logger.error(f"[Docker Cleanup] Prune failed: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


class DockerHygienePruneRequest(BaseModel):
    image_ids: list[str] = Field(default_factory=list, max_length=200)
    volume_names: list[str] = Field(default_factory=list, max_length=200)
    prune_build_cache: bool = False


@router.get("/docker/hygiene", dependencies=[Depends(require_scope("containers:manage"))])
async def get_docker_hygiene_report():
    """Read-only inspection of reclaimable Docker images, orphaned volumes, and build cache."""
    from backend.services.docker_cleanup import get_docker_hygiene

    try:
        return await asyncio.to_thread(get_docker_hygiene)
    except (RuntimeError, OSError, ValueError) as e:
        logger.error("[Docker Hygiene] Inspection failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/docker/hygiene/prune", dependencies=[Depends(require_scope("containers:manage"))])
async def post_docker_hygiene_prune(
    request: Request,
    req: DockerHygienePruneRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Selectively removes validated unused images, orphaned volumes, and/or build cache."""
    from backend.services.docker_cleanup import prune_docker_hygiene

    if req.volume_names:
        confirm_or_raise(request, principal, "docker.prune.volumes")
    try:
        return await asyncio.to_thread(
            prune_docker_hygiene,
            image_ids=req.image_ids,
            volume_names=req.volume_names,
            prune_build_cache=req.prune_build_cache,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except PermissionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (RuntimeError, OSError) as e:
        logger.error("[Docker Hygiene] Selective prune failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e
