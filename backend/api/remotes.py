"""
Kiboto - Remote & Cloud Storage API
REST endpoints for multi-cloud integration, FUSE mounts, and backup sync.
"""

import asyncio
import html
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.ignored_errors import ignored
from backend.logging_config import in_this_request
from backend.services import outside_page, remote_mounts
from backend.services.rclone_engine import get_rclone_engine

logger = logging.getLogger("Kiboto.RemotesApi")

router = APIRouter(tags=["Remote Storage"])


class RemoteCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    type: str = Field(..., min_length=1, max_length=32)
    parameters: dict[str, Any] = Field(default_factory=dict)


class RemoteTestRequest(BaseModel):
    type: str = Field(..., min_length=1, max_length=32)
    parameters: dict[str, Any] = Field(default_factory=dict)


class RemoteMountRequest(BaseModel):
    remote_path: str = Field("", max_length=1024)
    vfs_cache: str = Field("writes", pattern="^(off|minimal|writes|full)$")
    read_only: bool = False


class RemoteSyncRequest(BaseModel):
    src: str = Field(..., min_length=1)
    dst: str = Field(..., min_length=1)
    action: str = Field("sync", pattern="^(sync|copy|move)$")
    dry_run: bool = False
    ignore_errors: bool = False
    retries: int = 3
    verbose: bool = False
    notify: bool = True


@router.get("/remotes", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
async def list_cloud_remotes():
    """Lists all configured cloud and network storage remotes."""
    engine = get_rclone_engine()
    return await asyncio.to_thread(engine.list_remotes)


@router.get("/remotes/providers", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
async def get_storage_providers():
    """Returns curated list of cloud and network storage providers."""
    engine = get_rclone_engine()
    return engine.get_providers()


def _resolve_masked_oauth_parameters(type_name: str, params: dict[str, Any]) -> dict[str, Any]:
    params = dict(params or {})
    tok = params.get("token")
    if isinstance(tok, str) and tok.startswith("********"):
        # Check if reference contains session_id: ********oauth_ref:{session_id}
        session_id = None
        if "oauth_ref:" in tok:
            session_id = tok.split("oauth_ref:", 1)[1].strip()
        # a person's own sign-in (ADR 0021) is theirs alone: never saved into the shared settings
        if session_id and session_id in _ACTIVE_OAUTH_SESSIONS and not _ACTIVE_OAUTH_SESSIONS[session_id].get("owner"):
            real_tok = _ACTIVE_OAUTH_SESSIONS[session_id].get("token")
            if real_tok:
                params["token"] = real_tok
                return params
        # Fallback to the most recent completed session matching provider type
        for _s_id, s_data in reversed(list(_ACTIVE_OAUTH_SESSIONS.items())):
            if s_data.get("provider_type") == type_name and s_data.get("token") and not s_data.get("owner"):
                params["token"] = s_data["token"]
                break
    return params


def _broadcast_remotes_change(name: str, action: str) -> None:
    """Broadcasts a real-time storage and remotes event to all connected SSE clients."""
    try:
        from backend.services.broadcaster import broadcaster
        from backend.state import Z_STATE

        update_payload = dict(Z_STATE.cached_stats) if Z_STATE.cached_stats else {}
        update_payload["remotes_event"] = {"name": name, "action": action, "timestamp": time.time()}
        broadcaster.broadcast(update_payload, full_data=update_payload)
    except Exception as ex:
        logger.debug(f"[REMOTES] Broadcast notification failed: {ex}")


@router.post("/remotes", dependencies=[Depends(require_scope("storage:admin"))])
async def create_cloud_remote(req: RemoteCreateRequest):
    """Creates or updates a remote cloud storage backend."""
    engine = get_rclone_engine()
    parameters = _resolve_masked_oauth_parameters(req.type, req.parameters)
    try:
        res = await asyncio.to_thread(
            engine.create_remote,
            req.name,
            req.type,
            parameters,
        )
        _broadcast_remotes_change(req.name, "create")
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/remotes/test", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def test_candidate_remote(req: RemoteTestRequest):
    """Tests connectivity and credentials of a remote configuration candidate before saving."""
    engine = get_rclone_engine()
    parameters = _resolve_masked_oauth_parameters(req.type, req.parameters)
    try:
        return await asyncio.to_thread(engine.test_remote_config, req.type, parameters)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/remotes/{name}/test", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def test_existing_remote(name: str):
    """Tests connectivity and credentials of an existing configured remote."""
    engine = get_rclone_engine()
    try:
        return await asyncio.to_thread(engine.test_remote, name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete("/remotes/{name}", dependencies=[Depends(require_scope("storage:admin"))])
async def delete_cloud_remote(name: str):
    """Deletes a remote cloud storage backend."""
    engine = get_rclone_engine()
    try:
        res = await asyncio.to_thread(engine.delete_remote, name)
        from backend.services import remote_meta, share_access

        await asyncio.to_thread(remote_meta.forget_remote, name)  # its sharing goes with it
        share_access.invalidate()
        _broadcast_remotes_change(name, "delete")
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/remotes/{name}/mount", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def mount_cloud_remote(name: str, req: RemoteMountRequest | None = None):
    """Mounts remote cloud storage into /mnt/remotes/{name} via FUSE."""
    engine = get_rclone_engine()
    r_path = req.remote_path if req else ""
    vfs = req.vfs_cache if req else "writes"
    ro = req.read_only if req else False
    try:
        res = await asyncio.to_thread(engine.mount_remote, name, r_path, vfs, ro)
        await asyncio.to_thread(remote_mounts.remember_kept, name, True, r_path)  # back after a restart (ADR 0021)
        _broadcast_remotes_change(name, "mount")
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except (RuntimeError, OSError) as e:  # said: this machine's failure, or the remote out of reach
        raise remote_mounts.mount_error(name, e) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/remotes/{name}/unmount", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def unmount_cloud_remote(name: str):
    """Unmounts /mnt/remotes/{name}."""
    engine = get_rclone_engine()
    try:
        res = await asyncio.to_thread(engine.unmount_remote, name)
        await asyncio.to_thread(remote_mounts.remember_kept, name, False)
        _broadcast_remotes_change(name, "unmount")
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/remotes/{name}/files", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
async def list_remote_files(name: str, path: str = ""):
    """Lists files and folders inside a remote storage location."""
    engine = get_rclone_engine()
    try:
        return await asyncio.to_thread(engine.list_remote_files, name, path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


class SyncPairIn(BaseModel):
    id: str = Field(min_length=1, max_length=41)
    name: str = Field(default="", max_length=80)
    local: str = Field(min_length=2, max_length=1024)
    remote: str = Field(min_length=2, max_length=1024)
    every_hours: int = Field(default=6, ge=1, le=168)
    max_delete: int = Field(default=25, ge=1, le=100)
    direction: Literal["two-way", "push", "pull"] = "two-way"
    conflict_policy: Literal["keep_both", "newer", "keep_nas", "keep_remote"] = "keep_both"
    ignore_filters: list[str] = Field(default_factory=list, max_length=50)
    new: bool = False  # adding, not changing: a taken id gets a free one (NUX-6)


def _sync_errors(fn, *args, **kwargs):
    from backend.services import two_way_sync

    try:
        return fn(*args, **kwargs)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    except two_way_sync.FolderMoved as e:  # the pair's folder here moved: it stopped, nothing ran
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


SYNC_SCOPE = Depends(require_scope("backup:write", "storage:write", "storage:admin"))


@router.get("/sync/pairs", dependencies=[Depends(require_scope("backup:read", "storage:read", "storage:admin"))])
def list_sync_pairs():
    """Two-way syncs between a folder here and a cloud folder (FEAT-06)."""
    from backend.services import two_way_sync

    return {"pairs": two_way_sync.list_pairs()}


@router.put("/sync/pairs", dependencies=[SYNC_SCOPE])
def put_sync_pair(req: SyncPairIn):
    """Adds or changes a two-way sync; it does nothing until its dry run was seen and approved."""
    from backend.services import two_way_sync
    from backend.services.shared_folders import in_a_shared_folder

    # a two-way sync deletes here what was deleted in the cloud: only inside a shared folder
    local_clean = req.local.strip()
    if local_clean.startswith("/") and not in_a_shared_folder(local_clean):
        raise HTTPException(
            status_code=400, detail="The folder on this NAS must be a shared folder or a folder in one."
        )
    return _sync_errors(
        two_way_sync.save_pair,
        req.id,
        req.name,
        local_clean,
        req.remote,
        req.every_hours,
        req.max_delete,
        None,
        req.new,
        direction=req.direction,
        conflict_policy=req.conflict_policy,
        ignore_filters=req.ignore_filters,
    )


@router.delete("/sync/pairs/{pair_id}", dependencies=[SYNC_SCOPE])
def delete_sync_pair(pair_id: str):
    from backend.services import two_way_sync

    if not two_way_sync.delete_pair(pair_id):
        raise HTTPException(status_code=404, detail="No such sync.")
    return {"status": "deleted", "id": pair_id}


@router.post("/sync/pairs/{pair_id}/preview", dependencies=[SYNC_SCOPE])
async def preview_sync_pair(pair_id: str):
    """The dry run: what would be copied each way, deleted, and kept twice as a conflict."""
    from backend.services import two_way_sync

    return await asyncio.to_thread(_sync_errors, two_way_sync.preview, pair_id)


@router.post("/sync/pairs/{pair_id}/approve", dependencies=[SYNC_SCOPE])
def approve_sync_pair(pair_id: str):
    from backend.services import two_way_sync

    return _sync_errors(two_way_sync.approve, pair_id)


@router.post("/sync/pairs/{pair_id}/run", dependencies=[SYNC_SCOPE])
async def run_sync_pair(pair_id: str):
    from backend.services import two_way_sync

    return await asyncio.to_thread(_sync_errors, two_way_sync.run_now, pair_id)


def _local_sides(src: str, dst: str, action: str) -> list[str]:
    """The folders here a job deletes from must be shared folders: a sync deletes from its
    destination what the source has not, and a move empties its source. A sync from the cloud into
    /mnt/user or a drive's top folder would have deleted every other share and app folder there.
    Returns rclone filters that leave Kiboto's own data out on every local side."""
    from backend import encrypted_places
    from backend.fsutil import protected_rclone_excludes
    from backend.services.shared_folders import in_a_shared_folder

    for local, deletes in ((dst, action == "sync"), (src, action == "move")):
        if deletes and local.startswith("/") and not in_a_shared_folder(local):
            raise HTTPException(
                status_code=403,
                detail="A sync deletes from its destination, and a move from its source: "
                "that folder must be a shared folder or a folder in one.",
            )
    flags: list[str] = []
    for local in (src, dst):
        if local.startswith("/"):
            flags += protected_rclone_excludes(local, encrypted_places.roots())
    return flags


def _held_side(raw: str, checked: str, missing_ok: bool = False) -> str:
    """A side here that is in a shared folder: checked from that shared folder down without following
    a link (held_folder), and only that path is handed to rclone. Someone who may write in a shared
    folder could have put a link there pointing at Kiboto's data or a private folder; the job would
    have sent that to the cloud, or written into it. A side outside the shared folders (a USB disk, a
    storage administrator's own place) stays as checked."""
    if not checked.startswith("/"):
        return checked
    from backend.services import held_folder

    try:
        return held_folder.checked_shared(raw.strip(), missing_ok=missing_ok)
    except held_folder.NotShared:
        return checked
    except held_folder.NotHeld:
        raise HTTPException(
            status_code=409,
            detail="That folder is a link, has a link above it in its shared folder, or is not there; "
            "choose the folder itself.",
        ) from None


@router.post("/remotes/sync", dependencies=[Depends(require_scope("backup:write", "storage:write", "storage:admin"))])
async def start_remote_sync(req: RemoteSyncRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Triggers an asynchronous cloud sync/copy/move operation."""
    engine = get_rclone_engine()
    # Storage admins may use any local path; everyone else stays inside the storage pool.
    confine = not principal.has_scope("storage:admin")
    try:
        src = _held_side(req.src, engine.checked_location(req.src, confine_local=confine))
        dst = _held_side(req.dst, engine.checked_location(req.dst, confine_local=confine), missing_ok=True)
        flags = await asyncio.to_thread(_local_sides, src, dst, req.action)
        return engine.start_sync_job(
            src=src,
            dst=dst,
            action=req.action,
            dry_run=req.dry_run,
            ignore_errors=req.ignore_errors,
            retries=req.retries,
            verbose=req.verbose,
            notify=req.notify,
            extra_flags=flags or None,
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/remotes/sync/jobs", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
async def list_sync_jobs():
    """Lists recent and active cloud sync jobs."""
    engine = get_rclone_engine()
    return engine.get_sync_jobs()


@router.get("/remotes/sync/jobs/{job_id}", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
async def get_sync_job_status(job_id: str):
    """Returns detailed real-time telemetry for a specific sync job."""
    engine = get_rclone_engine()
    job = engine.get_sync_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Sync job not found")
    return job


class OAuthStartRequest(BaseModel):
    provider_type: str = Field(..., pattern="^[a-zA-Z0-9_][a-zA-Z0-9_\\-]*$")
    client_id: str | None = Field(None, max_length=512)
    client_secret: str | None = Field(None, max_length=512)


class OAuthExchangeRequest(BaseModel):
    session_id: str
    redirect_url: str


_ACTIVE_OAUTH_SESSIONS: dict[str, dict[str, Any]] = {}


OAUTH_SESSION_SECS = 600  # a finished sign-in waits this long for its Save
# a sign-in nobody finished ends this long after its address was handed out: rclone authorize waits
# for the browser with no limit of its own, and holds the one sign-in port meanwhile (R5-SECSTORE-8)
UNFINISHED_SECS = 180


def _end_session(sid: str) -> None:
    s = _ACTIVE_OAUTH_SESSIONS.pop(sid, None) or {}
    proc = s.get("proc")
    if proc and proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            ignored("backend.api.remotes._end_session")


def _unfinished(s: dict[str, Any]) -> bool:
    return not s.get("completed") and bool(s.get("proc")) and s["proc"].poll() is None


def _cleanup_old_oauth_sessions(owner: str | None = None):
    """Drops the sign-ins older than OAUTH_SESSION_SECS, the unfinished ones older than
    UNFINISHED_SECS, and with `owner` ("" for the admins' Cloud drives page, a person's name for
    their own accounts) every other sign-in of that owner: a new start never ends anyone else's
    sign-in that is still young, nor a finished one waiting for its Save."""
    now = time.time()
    for sid, s in list(_ACTIVE_OAUTH_SESSIONS.items()):
        mine = owner is not None and str(s.get("owner") or "") == owner
        age = now - s.get("started_at", 0)
        if mine or age > OAUTH_SESSION_SECS or (_unfinished(s) and age > UNFINISHED_SECS):
            _end_session(sid)


def drop_sign_ins_of(owner: str) -> None:
    """A deleted account's cloud sign-ins in progress end with it."""
    _cleanup_old_oauth_sessions(owner=str(owner or "").lower() or None)


def _sign_in_running() -> bool:
    return any(s.get("proc") and s["proc"].poll() is None for s in _ACTIVE_OAUTH_SESSIONS.values())


def _by_admin(s: dict[str, Any]) -> bool:
    """A sign-in an administrator started (the admins' Cloud drives page has no owner)."""
    return bool(s.get("admin", not s.get("owner")))


async def _free_auth_port(owner: str, admin: bool = False) -> None:
    """rclone's sign-in listens on one fixed port (the address the providers send people back to),
    so one sign-in runs at a time: another person's running one is refused, never ended, unless an
    administrator starts one while a non-administrator's is unfinished (R5-SECSTORE-8). The refusal
    says how long until the port is free. With none running, an rclone authorize left behind (none
    Kiboto knows of) is stopped."""
    _cleanup_old_oauth_sessions(owner=owner)
    if admin:
        for sid, s in list(_ACTIVE_OAUTH_SESSIONS.items()):
            if _unfinished(s) and not _by_admin(s):
                logger.info("[OAuth] an administrator's sign-in ends %s's unfinished one", s.get("owner"))
                _end_session(sid)
    if _sign_in_running():
        now = time.time()
        left = max(
            [
                UNFINISHED_SECS - (now - s.get("started_at", now))
                for s in _ACTIVE_OAUTH_SESSIONS.values()
                if _unfinished(s)
            ]
            or [0]
        )
        minutes = max(1, -(-int(left) // 60))
        raise HTTPException(
            status_code=409,
            detail=f"Another cloud sign-in is running. Try again in {minutes} minute{'s' if minutes > 1 else ''}.",
            headers={"Retry-After": str(max(1, int(left)))},
        )
    try:
        await asyncio.to_thread(
            lambda: subprocess.run(["pkill", "-9", "-f", "rclone authorize"], capture_output=True, timeout=2)
        )
    except (OSError, subprocess.SubprocessError):
        ignored("backend.api.remotes._free_auth_port")
    await asyncio.sleep(0.15)


@router.post("/remotes/oauth/start", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def start_oauth_session(req: OAuthStartRequest):
    """Initiates an OAuth authorization session via rclone authorize, capturing the cloud login URL."""
    return await start_session_for(req, "")


_STARTING = threading.Lock()  # one start at a time: its rclone is not in the list until it answered


async def start_session_for(req: OAuthStartRequest, owner: str, admin: bool | None = None) -> dict[str, Any]:
    """A sign-in for the admins' Cloud drives page (owner "") or for one person's own accounts;
    `admin`: started by an administrator (the admins' page always is)."""
    if not _STARTING.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another cloud sign-in is starting. Try again in a moment.")
    try:
        return await _start_session(req, owner, admin)
    finally:
        _STARTING.release()


async def _start_session(req: OAuthStartRequest, owner: str, admin: bool | None = None) -> dict[str, Any]:
    by_admin = not owner if admin is None else bool(admin)
    await _free_auth_port(owner, by_admin)

    from backend import rclone_bin as own_rclone

    rclone_bin = shutil.which(own_rclone.path())  # Kiboto's own rclone (SFTP-1)
    if not rclone_bin:
        raise HTTPException(status_code=500, detail="rclone binary not found on system.")

    # "--" ends the options: a client id such as "--log-file=..." stays a value, not an rclone option
    cmd = [rclone_bin, "authorize", "--auth-no-open-browser", "--", req.provider_type]
    if req.client_id and req.client_secret:
        cmd.extend([req.client_id, req.client_secret])

    try:
        proc = await asyncio.to_thread(
            subprocess.Popen,
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start rclone authorize: {e}") from e

    auth_url = ""
    local_url = ""
    port = 53682
    state_param = ""

    start_t = time.time()
    raw_stderr = ""
    while time.time() - start_t < 4.0:
        if proc.poll() is not None:
            _, err = await asyncio.to_thread(proc.communicate)
            raise HTTPException(status_code=500, detail=f"rclone authorize exited prematurely: {err}")
        try:
            if proc.stderr is None:
                break
            line = await asyncio.to_thread(proc.stderr.readline)
            if line:
                raw_stderr += line
                m = re.search(r"http://127\.0\.0\.1:(\d+)/auth\?state=([a-zA-Z0-9_\-]+)", line)
                if m:
                    port = int(m.group(1))
                    state_param = m.group(2)
                    local_url = m.group(0)
                    break
        except Exception:
            ignored("backend.api.remotes.start_oauth_session")
        await asyncio.sleep(0.1)

    if not local_url:
        proc.kill()
        raise HTTPException(status_code=500, detail=f"Failed to capture OAuth listener URL from rclone: {raw_stderr}")

    def _resolve_oauth_redirect(target_url: str) -> str:
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(NoRedirect)
        try:
            opener.open(target_url)
        except urllib.error.HTTPError as e:
            return e.headers.get("Location") or ""
        except Exception as e:
            logger.warning(f"[OAuth] Could not resolve provider redirect: {e}")
        return ""

    try:
        resolved = await asyncio.to_thread(_resolve_oauth_redirect, local_url)
        if resolved:
            auth_url = resolved
    except Exception as e:
        logger.warning(f"[OAuth] Could not resolve provider redirect: {e}")

    if not auth_url:
        auth_url = local_url

    session_id = f"zos_{uuid.uuid4().hex[:12]}"
    session_data = {
        "proc": proc,
        "provider_type": req.provider_type,
        "auth_url": auth_url,
        "local_url": local_url,
        "port": port,
        "state": state_param,
        "started_at": time.time(),
        "token": None,
        "error": None,
        "completed": False,
        "admin": by_admin,
        **({"owner": owner} if owner else {}),
    }
    _ACTIVE_OAUTH_SESSIONS[session_id] = session_data

    def _read_stdout():
        try:
            out, err = proc.communicate(timeout=600)
            token_match = re.search(r"\{[\s\S]*\"access_token\"[\s\S]*\}", out)
            if token_match:
                session_data["token"] = token_match.group(0).strip()
                session_data["completed"] = True
            elif err:
                session_data["error"] = err
        except Exception as e:
            session_data["error"] = str(e)

    t = threading.Thread(target=in_this_request(_read_stdout), daemon=True)
    t.start()

    return {
        "status": "ok",
        "session_id": session_id,
        "provider_type": req.provider_type,
        "auth_url": auth_url,
        "redirect_port": port,
    }


def _resolve_onedrive_drive_details(token_json_str: str) -> tuple[str, str]:
    """Queries Microsoft Graph API to resolve drive_id and drive_type."""
    try:
        tok = json.loads(token_json_str) if isinstance(token_json_str, str) else token_json_str
        acc = tok.get("access_token")
        if not acc:
            return "", "personal"
        req = urllib.request.Request(
            "https://graph.microsoft.com/v1.0/me/drive",
            headers={"Authorization": f"Bearer {acc}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("id", ""), data.get("driveType", "personal")
    except Exception as e:
        logger.warning("[OAuth] Could not query Microsoft Graph for drive details: %s", e)
    return "", "personal"


def _masked_token(session_id: str) -> str:
    """What leaves the server instead of the token: saving a remote swaps it back
    (_resolve_masked_oauth_parameters), so access and refresh tokens never reach a browser."""
    return f"********oauth_ref:{session_id}"


async def _execute_code_exchange(session_id: str, redirect_url: str, require_state: bool = False) -> dict[str, Any]:
    """Helper that forwards redirect code to rclone loopback listener and waits for token resolution.

    require_state: the code must come with the session's state (the whole redirect URL), so a
    bare code from someone else's account cannot be slipped in."""
    session = _ACTIVE_OAUTH_SESSIONS.get(session_id)
    if not session:
        raise HTTPException(
            status_code=404, detail="OAuth authorization session expired or not found. Please restart authentication."
        )

    port = session.get("port", 53682)
    state = session.get("state", "")

    code = ""
    req_state = state
    state_given = False
    raw_url = redirect_url.strip()

    if "?" in raw_url:
        parsed = urllib.parse.urlparse(raw_url)
        params = urllib.parse.parse_qs(parsed.query)
        if "code" in params:
            code = params["code"][0]
        if "state" in params:
            req_state = params["state"][0]
            state_given = True
    elif "&" in raw_url or "code=" in raw_url:
        params = urllib.parse.parse_qs(raw_url)
        if "code" in params:
            code = params["code"][0]
        if "state" in params:
            req_state = params["state"][0]
            state_given = True
    else:
        code = raw_url

    if not code:
        raise HTTPException(status_code=400, detail="Could not find 'code' parameter in provided URL.")

    if require_state and state and not state_given:
        raise HTTPException(
            status_code=400, detail="Paste the whole address the sign-in page went to, not only the code."
        )

    if state and req_state and req_state != state:
        raise HTTPException(status_code=400, detail="OAuth state mismatch. Security verification failed.")

    fwd_url = f"http://127.0.0.1:{port}/?code={urllib.parse.quote(code)}&state={urllib.parse.quote(req_state)}"
    try:
        await asyncio.to_thread(lambda: urllib.request.urlopen(fwd_url, timeout=5))
    except Exception as e:
        logger.info(f"[OAuth] Forwarding to local rclone completed with: {e}")

    for _ in range(25):
        if session.get("completed") and session.get("token"):
            drive_id, drive_type = "", "personal"
            if session.get("provider_type") == "onedrive":
                drive_id, drive_type = _resolve_onedrive_drive_details(session["token"])
            res = {
                "status": "ok",
                "token": _masked_token(session_id),
                "drive_id": drive_id,
                "drive_type": drive_type or "personal",
                "session_id": session_id,
            }
            return res
        if session.get("error"):
            raise HTTPException(status_code=400, detail=f"Authentication failed: {session['error']}")
        await asyncio.sleep(0.2)

    if session.get("token"):
        drive_id, drive_type = "", "personal"
        if session.get("provider_type") == "onedrive":
            drive_id, drive_type = _resolve_onedrive_drive_details(session["token"])
        return {
            "status": "ok",
            "token": _masked_token(session_id),
            "drive_id": drive_id,
            "drive_type": drive_type or "personal",
            "session_id": session_id,
        }

    raise HTTPException(status_code=504, detail="Timed out waiting for Microsoft/Google token exchange.")


@router.post("/remotes/oauth/exchange", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def exchange_oauth_code(req: OAuthExchangeRequest):
    """Receives redirected URL or code, forwards it to rclone's loopback listener, and returns JSON token."""
    return await _execute_code_exchange(req.session_id, req.redirect_url)


@router.post("/remotes/oauth/mobile-exchange")
async def mobile_exchange_oauth_code(req: OAuthExchangeRequest):
    """Allows a mobile phone scanning the QR code to submit authorization code to the active session.

    Open without sign-in (the phone is not signed in), so it answers only whether it worked:
    the desktop that started the sign-in picks the result up from the session status."""
    res = await _execute_code_exchange(req.session_id, req.redirect_url, require_state=True)
    return {"status": res["status"], "session_id": req.session_id}


_OAUTH_CONNECT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="{lang}">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Kiboto - {t_title}</title>
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            background: #090d16;
            color: #f1f5f9;
            padding: 24px 16px;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
        }}
        .card {{
            background: rgba(30, 41, 59, 0.7);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid rgba(255, 255, 255, 0.1);
            border-radius: 20px;
            padding: 26px 20px;
            max-width: 440px;
            width: 100%;
            box-shadow: 0 20px 40px rgba(0,0,0,0.6);
        }}
        .brand {{
            display: flex;
            align-items: center;
            gap: 10px;
            margin-bottom: 16px;
        }}
        .brand-badge {{
            background: linear-gradient(135deg, #0284c7, #0369a1);
            color: white;
            font-size: 11px;
            font-weight: 800;
            padding: 3px 8px;
            border-radius: 5px;
            letter-spacing: 0.5px;
        }}
        h1 {{
            font-size: 19px;
            margin-bottom: 6px;
            font-weight: 700;
        }}
        p.subtitle {{
            font-size: 13px;
            color: #94a3b8;
            margin-bottom: 20px;
            line-height: 1.5;
        }}
        .step {{
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 12px;
            padding: 14px;
            margin-bottom: 14px;
        }}
        .step-title {{
            display: flex;
            align-items: center;
            gap: 6px;
            font-size: 12.5px;
            font-weight: 700;
            color: #e2e8f0;
            margin-bottom: 10px;
        }}
        .step-num {{
            background: #0284c7;
            color: white;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 7px;
            border-radius: 8px;
        }}
        .btn {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            width: 100%;
            padding: 13px;
            border-radius: 8px;
            font-size: 13.5px;
            font-weight: 700;
            border: none;
            cursor: pointer;
            text-decoration: none;
            transition: all 0.2s;
        }}
        .btn-primary {{
            background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%);
            color: white;
            box-shadow: 0 4px 14px rgba(2, 132, 199, 0.4);
        }}
        .btn-success {{
            background: #22c55e;
            color: white;
            box-shadow: 0 4px 14px rgba(34, 197, 94, 0.4);
        }}
        .btn-secondary {{
            background: rgba(255, 255, 255, 0.08);
            border: 1px solid rgba(255, 255, 255, 0.15);
            color: white;
            padding: 10px 14px;
            font-size: 12px;
        }}
        .hint {{
            font-size: 11.5px;
            color: #94a3b8;
            margin-top: 8px;
            line-height: 1.45;
        }}
        .input-row {{
            display: flex;
            gap: 6px;
            margin-top: 8px;
        }}
        input.text-input {{
            flex: 1;
            background: rgba(0, 0, 0, 0.4);
            border: 1px solid rgba(255, 255, 255, 0.15);
            color: white;
            padding: 11px 12px;
            border-radius: 8px;
            font-size: 12px;
            font-family: monospace;
            outline: none;
        }}
        input.text-input:focus {{
            border-color: #0284c7;
        }}
        #status-box {{
            display: none;
            padding: 12px;
            border-radius: 8px;
            font-size: 12.5px;
            line-height: 1.45;
            margin-top: 14px;
            text-align: center;
        }}
    </style>
</head>
<body>
    <div class="card" id="card" data-say="{t_script}">
        <div class="brand">
            <span class="brand-badge">KIBOTO</span>
            <span style="font-size: 12px; color: #64748b; font-weight: 600;">{t_badge}</span>
        </div>
        <h1>{t_title}</h1>
        <p class="subtitle">{t_intro}</p>

        <!-- Step 1 -->
        <div class="step">
            <div class="step-title">
                <span class="step-num">{t_step_1}</span>
                <span>{t_step1}</span>
            </div>
            <a href="{safe_auth_url}" target="_blank" class="btn btn-primary" id="btn-login">
                <span>🌐 {t_sign_in}</span>
            </a>
            <div class="hint">
                📌 {t_hint}
            </div>
        </div>

        <!-- Step 2 -->
        <div class="step">
            <div class="step-title">
                <span class="step-num">{t_step_2}</span>
                <span>{t_step2}</span>
            </div>
            <div class="input-row">
                <input type="text" id="url-input" class="text-input" placeholder="http://localhost:53682/?code=..." aria-label="{t_step2}" />
                <button type="button" class="btn btn-secondary" id="btn-paste" style="width: auto;">📋 {t_paste}</button>
            </div>
            <div style="margin-top: 12px;">
                <button type="button" class="btn btn-success" id="btn-submit">
                    <span>🚀 {t_submit}</span>
                </button>
            </div>
        </div>

        <div id="status-box" role="status"></div>
    </div>

    <script>
        const sid = "{safe_sid}";
        const urlInput = document.getElementById('url-input');
        const pasteBtn = document.getElementById('btn-paste');
        const submitBtn = document.getElementById('btn-submit');
        const statusBox = document.getElementById('status-box');
        const say = JSON.parse(document.getElementById('card').dataset.say);

        pasteBtn.onclick = async () => {{
            try {{
                if (navigator.clipboard && navigator.clipboard.readText) {{
                    const text = await navigator.clipboard.readText();
                    if (text && text.trim()) {{
                        urlInput.value = text.trim();
                        return;
                    }}
                }}
            }} catch(_) {{}}
            const m = prompt(say.paste_prompt);
            if (m && m.trim()) urlInput.value = m.trim();
        }};

        submitBtn.onclick = async () => {{
            const raw = urlInput.value.trim();
            if (!raw) {{
                alert(say.need_url);
                return;
            }}
            submitBtn.disabled = true;
            submitBtn.textContent = '⏳ ' + say.sending;
            statusBox.style.display = 'block';
            statusBox.style.background = 'rgba(14, 165, 233, 0.15)';
            statusBox.style.border = '1px solid rgba(14, 165, 233, 0.3)';
            statusBox.style.color = '#38bdf8';
            statusBox.textContent = '🔄 ' + say.sending;

            try {{
                const res = await fetch('/api/remotes/oauth/mobile-exchange', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{ session_id: sid, redirect_url: raw }})
                }});
                const data = await res.json();
                if (res.ok && data.status === 'ok') {{
                    statusBox.style.background = 'rgba(34, 197, 94, 0.2)';
                    statusBox.style.border = '1px solid rgba(34, 197, 94, 0.4)';
                    statusBox.style.color = '#4ade80';
                    statusBox.textContent = '✅ ' + say.done;
                    submitBtn.style.display = 'none';
                }} else {{
                    throw new Error(say.failed);
                }}
            }} catch (err) {{
                statusBox.style.background = 'rgba(239, 68, 68, 0.2)';
                statusBox.style.border = '1px solid rgba(239, 68, 68, 0.4)';
                statusBox.style.color = '#f87171';
                statusBox.textContent = '❌ ' + say.failed;
                submitBtn.disabled = false;
                submitBtn.textContent = '🚀 ' + say.submit;
            }}
        }};
    </script>
</body>
</html>"""


# the phone page's words: (key, English) by placeholder; the script reads those under _SCRIPT_SAID
_OAUTH_SAID = {
    "badge": ("outside.phone_badge", "Sign in from your phone"),
    "intro": ("outside.phone_intro", "Sign in on this phone and the cloud folder is connected on your Kiboto."),
    "step1": ("outside.phone_step1", "Sign in and allow access"),
    "hint": (
        "outside.phone_hint",
        "When sign-in is done, the browser says it can't reach localhost:53682. That is expected.",
    ),
    "step2": ("outside.phone_step2", "Copy the address from that tab and paste it here"),
    "paste": ("outside.phone_paste", "Paste"),
    "submit": ("outside.phone_submit", "Send to this Kiboto"),
    "paste_prompt": ("outside.phone_paste_prompt", "Paste the address here:"),
    "need_url": ("outside.phone_need_url", "Paste the address first."),
    "sending": ("outside.phone_sending", "Sending to this Kiboto…"),
    "done": ("outside.phone_done", "Connected. You can close this tab: this Kiboto has what it needs."),
    "failed": ("outside.phone_failed", "That didn't work. Check that you copied the whole address and try again."),
}
_SCRIPT_SAID = ("paste_prompt", "need_url", "sending", "done", "failed", "submit")


def _oauth_words(lang: str, provider: str) -> dict[str, str]:
    """The phone page's text in the visitor's language (OS9-UI-7), escaped for HTML."""
    said = {name: outside_page.say(lang, key, en) for name, (key, en) in _OAUTH_SAID.items()}
    words = {f"t_{name}": html.escape(text) for name, text in said.items()}
    words["t_script"] = html.escape(json.dumps({name: said[name] for name in _SCRIPT_SAID}))
    words["t_title"] = html.escape(
        outside_page.say(lang, "outside.phone_title", "Connect {provider}", provider=provider)
    )
    words["t_sign_in"] = html.escape(
        outside_page.say(lang, "outside.phone_sign_in", "Sign in with {provider}", provider=provider)
    )
    for n in (1, 2):
        words[f"t_step_{n}"] = html.escape(outside_page.say(lang, "outside.phone_step", "Step {n}", n=n))
    return words


@router.get("/remotes/oauth/mobile-page", response_class=HTMLResponse)
async def get_mobile_oauth_page(sid: str, request: Request):
    """Serves a mobile-optimized authorization companion page when scanning the QR code."""
    session = _ACTIVE_OAUTH_SESSIONS.get(sid)
    # the phone's language; when it asks for none of Kiboto's, the language of whoever started it
    lang = await asyncio.to_thread(outside_page.language, request.headers, str((session or {}).get("owner") or ""))
    if not session:
        title = outside_page.say(lang, "outside.phone_expired_title", "This sign-in has ended")
        text = outside_page.say(
            lang,
            "outside.phone_expired",
            "It has expired or is already done. Press Refresh on the computer to get a new QR code.",
        )
        return outside_page.message(lang, title, text, 404)

    provider = session.get("provider_type", "cloud")
    provider_name = (
        "Microsoft OneDrive"
        if provider == "onedrive"
        else ("Google Drive" if provider == "drive" else provider.capitalize())
    )
    auth_url = session.get("auth_url", "")
    safe_auth_url = html.escape(auth_url, quote=True)
    safe_sid = html.escape(urllib.parse.quote(sid, safe=""), quote=True)
    html_content = _OAUTH_CONNECT_HTML_TEMPLATE.format(
        lang=lang, safe_auth_url=safe_auth_url, safe_sid=safe_sid, **_oauth_words(lang, provider_name)
    )
    return HTMLResponse(content=html_content)


@router.get(
    "/remotes/oauth/status/{session_id}", dependencies=[Depends(require_scope("storage:admin", "storage:write"))]
)
async def get_oauth_session_status(session_id: str):
    session = _ACTIVE_OAUTH_SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired or not found")
    drive_id, drive_type = "", "personal"
    if session.get("completed") and session.get("token") and session.get("provider_type") == "onedrive":
        drive_id, drive_type = _resolve_onedrive_drive_details(session["token"])
    raw_token = session.get("token")
    masked_token = _masked_token(session_id) if raw_token else None
    return {
        "session_id": session_id,
        "completed": bool(session.get("completed")),
        "token": masked_token,
        "has_token": bool(raw_token),
        "drive_id": drive_id,
        "drive_type": drive_type or "personal",
        "error": session.get("error"),
    }


@router.delete("/remotes/oauth/{session_id}", dependencies=[Depends(require_scope("storage:admin", "storage:write"))])
async def cancel_oauth_session(session_id: str):
    session = _ACTIVE_OAUTH_SESSIONS.pop(session_id, None)
    if session:
        proc = session.get("proc")
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                ignored("backend.api.remotes.cancel_oauth_session")
    return {"status": "ok"}
