"""The background file tasks: list, live stream, pause, resume, cancel, clear.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.api.files.common import _assert_task_owner, _task_owner_filter
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services.path_access import check_user_path_access

router = APIRouter()


@router.get(
    "/fs/transfers",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
def fs_list_transfers(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import transfer_manager

    tasks = transfer_manager.list_tasks(owner=_task_owner_filter(principal))
    return {"status": "ok", "tasks": [t for t in tasks if not _shut(t, principal)]}


def _shut(task: dict, principal: AuthenticatedPrincipal | None) -> bool:
    """Another person's task in a private folder still shut to this administrator: its paths and
    the file it is at are left out of their list and stream, like the folder (FM-19)."""
    from backend.services import private_pass

    if not principal or str(task.get("owner") or "").lower() == (principal.username or "").lower():
        return False
    paths = [*(task.get("sources") or []), task.get("destination") or "", task.get("current_file") or ""]
    return any(p and private_pass.shut_to(str(p), principal, resolve=False) for p in paths)


def _for_me(payload: dict, owner: str | None, me: str) -> dict | None:
    """The event as this person may see it, or None. A followed folder's change (dir_changed,
    ADR 0019) goes to its followers only, without the list of who they are; a task, or whose
    change it was (fs_change: the folders to load again, FM-1), to its owner (everyone's, for
    an administrator)."""
    if "to" in payload:
        return {k: v for k, v in payload.items() if k != "to"} if me in payload["to"] else None
    if owner is not None and (payload.get("task") or payload).get("owner") != owner:
        return None
    return payload


def _for_principal(payload: dict, owner: str | None, principal: AuthenticatedPrincipal) -> dict | None:
    """_for_me, and never a task in another person's private folder that is shut (FM-19)."""
    me = ((principal.username or "").lower() or "-") if principal else ""
    seen = _for_me(payload, owner, me)
    if seen is not None and isinstance(seen.get("task"), dict) and _shut(seen["task"], principal):
        return None
    return seen


@router.get(
    "/fs/transfers/stream",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_transfers_stream(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.fs_transfer import transfer_manager

    loop = asyncio.get_running_loop()
    queue = asyncio.Queue(maxsize=100)
    transfer_manager.register_listener(queue, loop)

    async def event_generator():
        try:
            owner = _task_owner_filter(principal)
            tasks = [t for t in transfer_manager.list_tasks(owner=owner) if not _shut(t, principal)]
            initial_data = json.dumps({"event": "snapshot", "tasks": tasks})
            yield f"event: snapshot\ndata: {initial_data}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    payload = _for_principal(payload, owner, principal)
                    if payload is None:
                        continue
                    evt_type = payload.get("event", "update")
                    data_str = json.dumps(payload)
                    yield f"event: {evt_type}\ndata: {data_str}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            return
        finally:
            transfer_manager.unregister_listener(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/fs/transfers/{task_id}/skipped",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
def fs_transfer_skipped(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Every item a finished copy or move left out, with where each was going: Jobs lists the first
    100, and "Retry skipped" sends all of them again (A11-REL-2). Only the task's owner, or an
    administrator for whom its folders are open, sees them."""
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    task = transfer_manager.get_task(task_id)
    if task is None or _shut(task, principal):
        raise HTTPException(status_code=404, detail="Task not found")
    return {"status": "ok", "items": transfer_manager.skipped_of(task_id, everyone=True)}


@router.post(
    "/fs/transfers/{task_id}/pause",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_pause_transfer(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    ok = transfer_manager.pause_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Task not found or cannot be paused")
    return {"status": "ok", "paused": True}


def _check_again(task_id: str, principal: AuthenticatedPrincipal) -> None:
    """A transfer a restart stopped runs on, or is undone, only with the rights the person has now:
    they may have lost a folder while the machine was down. 403 otherwise."""
    from backend.services.fs_transfer import transfer_manager

    task = transfer_manager.interrupted_task(task_id)
    if task is None:
        return
    check_user_path_access(task.destination, principal, write=True)
    for src in task.sources:
        if task.action == "move":  # taken from its folder (or put back there by an undo)
            check_user_path_access(os.path.dirname(src.rstrip("/\\")) or src, principal, write=True)
        else:
            check_user_path_access(src, principal)


@router.post(
    "/fs/transfers/{task_id}/resume",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_resume_transfer(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    if transfer_manager.resume_task(task_id):
        return {"status": "ok", "resumed": True}
    _check_again(task_id, principal)
    task = transfer_manager.resume_interrupted(task_id)  # stopped by a restart (REL-25)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found or cannot be resumed")
    return {"status": "ok", "resumed": True, "task": task.to_dict()}


@router.post(
    "/fs/transfers/{task_id}/undo",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_undo_transfer(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Undoes a transfer a restart interrupted: copies to the Recycle Bin, moved items back."""
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    _check_again(task_id, principal)
    res = transfer_manager.undo_interrupted(task_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Only a transfer stopped by a restart can be undone")
    return res


@router.post(
    "/fs/transfers/{task_id}/dismiss",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_dismiss_transfer(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Forgets a transfer a restart interrupted, after clearing its unfinished files."""
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    res = transfer_manager.dismiss_interrupted(task_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Only a transfer stopped by a restart can be dismissed")
    return {"status": "ok", **res}


@router.post(
    "/fs/transfers/{task_id}/cancel",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_cancel_transfer(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import transfer_manager

    _assert_task_owner(task_id, principal)
    ok = transfer_manager.cancel_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Task not found or cannot be cancelled")
    return {"status": "ok", "cancelled": True}


@router.delete(
    "/fs/transfers/completed",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_clear_completed_transfers(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import transfer_manager

    # A person clears only their own finished tasks; a files administrator, everyone's (SEC-11).
    cleared = transfer_manager.clear_completed_tasks(owner=_task_owner_filter(principal))
    return {"status": "ok", "cleared_count": cleared}
