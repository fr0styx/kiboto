import asyncio
import contextlib
import os
import tempfile
import time
import zipfile
from typing import Annotated, Any, Literal, Optional

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import CLIENT_PREFS_FILE, DATA_DIR, logger
from backend.confirmations import require_confirmation
from backend.disposition import disposition
from backend.errors import ApiError
from backend.fsutil import atomic_write_json, read_json, single_name
from backend.hardware.pal import pool_rules
from backend.hardware.pal_storage import PlatformCapabilityError, get_storage_platform
from backend.logging_config import in_this_request
from backend.paging import PageParams
from backend.services.backup_engine import (
    RestoreBusy,
    delete_backup_job,
    execute_backup_job,
    generate_backup_zip_stream,
    get_backup_history,
    get_backup_jobs,
    restore_backup_archive,
    save_backup_job,
)
from backend.services.broadcaster import broadcaster
from backend.state import Z_STATE

router = APIRouter(tags=["Backup"])


# -------------------------------------------------------------------------
# Pydantic Schemas for backup & Snapshots
# -------------------------------------------------------------------------


class BackupJobModel(BaseModel):
    id: str | None = None
    name: str = Field(..., description="Human-readable job name")
    source_pool: str = Field("default", description="Storage pool ID")
    source_subvolume: str = Field("", description="Subvolume or share name to backup (data jobs)")
    kind: str = Field("data", description="'data' (a pool folder) or 'config' (Kiboto settings, encrypted)")
    local_path: str | None = Field("", description="Folder in the pool for settings backups")
    destination_type: str = Field("remote", description="'remote', 'local_snapshot' or (settings) 'local_folder'")
    remote_name: str | None = Field("", description="Configured Rclone remote name")
    remote_path: str | None = Field("", description="Remote bucket or directory path")
    schedule: str = Field("daily", description="'hourly', 'daily', 'weekly', or 'manual'")
    retention_count: int = Field(7, description="Number of historical snapshots to retain")
    enabled: bool = Field(True, description="Whether scheduled execution is active")
    encrypted: bool = Field(False, description="Enable client-side rclone crypt encryption")
    encryption_password: str | None = Field(None, description="Password for client-side encryption")


SingleName = Annotated[str, AfterValidator(single_name)]


class SnapshotCreateModel(BaseModel):
    pool_id: Annotated[str, AfterValidator(pool_rules.pool_id)] = "default"  # a name, never a path
    subvol_name: SingleName
    snapshot_name: SingleName | None = None
    readonly: bool = True


# -------------------------------------------------------------------------
# Client Preferences
# -------------------------------------------------------------------------


@router.get("/system/client-preferences")
def get_client_preferences():
    """Returns persistent client UI preferences (themes, widgets, window layouts) from DATA_DIR."""
    prefs = read_json(CLIENT_PREFS_FILE, default={})
    return {"status": "ok", "preferences": prefs}


@router.post(
    "/system/client-preferences",
    # One file shared by every user's browser, so only admins write it; other users keep
    # their settings in their own browser.
    dependencies=[Depends(require_scope("system:config"))],
)
async def save_client_preferences(request: Request):
    """Persists client UI preferences into DATA_DIR so they are preserved in backups and cross-device sync."""
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from None
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Preferences must be a JSON dictionary")

    current = await asyncio.to_thread(read_json, CLIENT_PREFS_FILE, {})
    current.update(data)
    await asyncio.to_thread(atomic_write_json, CLIENT_PREFS_FILE, current)

    with Z_STATE.lock:
        Z_STATE.client_preferences = current
        if Z_STATE.cached_stats:
            from backend.services.front_screen import screen_prefs

            Z_STATE.cached_stats["client_preferences"] = screen_prefs(current)  # as the stats send it
            broadcaster.broadcast(Z_STATE.cached_stats, full_data=Z_STATE.cached_stats)
    Z_STATE.lcd_wake.set()

    return {"status": "ok", "message": "Client preferences saved", "preferences": current}


# -------------------------------------------------------------------------
# Configuration Zip Archives (Export / Import)
# -------------------------------------------------------------------------


class ConfigBackupRequest(BaseModel):
    passphrase: str = ""


def _backup_response(passphrase: str) -> StreamingResponse:
    from backend.services.backup_engine import BackupTooLarge

    try:
        buf = generate_backup_zip_stream(passphrase=passphrase)
    except BackupTooLarge as e:  # a restore would refuse it: said, never a file that can't come back
        raise HTTPException(status_code=507, detail=str(e)) from None
    name = f"kiboto_settings_{time.strftime('%Y%m%d_%H%M%S')}.kibak"
    return StreamingResponse(
        buf,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={name}"},
    )


@router.post("/system/backup", dependencies=[Depends(require_scope("*"))])
def download_encrypted_backup(req: ConfigBackupRequest):
    """The settings backup, always encrypted with the given passphrase (AES-256-GCM, scrypt).
    The plain download is gone (SET-06): the file holds the people and their password hashes, the
    server's secret key, the keys of every off-site backup and the cloud accounts."""
    if len(req.passphrase) < 8:
        raise HTTPException(
            status_code=400, detail="A settings backup is always encrypted: use a passphrase of at least 8 characters."
        )
    return _backup_response(req.passphrase)


def _safe_restore_archive(path: str, passphrase: str = "") -> dict:
    with open(path, "rb") as archive_file:
        return restore_backup_archive(archive_file, passphrase=passphrase, staged=True)


@router.post(
    "/system/restore", dependencies=[Depends(require_scope("*")), Depends(require_confirmation("system.restore"))]
)
async def restore_backup(request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Restores configuration from a zip archive. Kiboto OS: with your own password too, in the
    X-Current-Password header (409 admin_password_needed until then): the root service then takes
    the restored administrators when the backup is applied (restore_permit). A second restore
    while one is checked or waits answers 409 restore_busy."""
    from backend.services import backup_engine, restore_permit

    try:  # before anything is asked: a second restore never takes the first one's permit away
        release = backup_engine.claim_restore()
    except backup_engine.RestoreBusy as e:
        raise ApiError(409, str(e), "restore_busy") from None
    try:
        return await _restore_upload(request, principal, typed=request.headers.get("x-current-password", ""))
    finally:
        release()


async def _restore_upload(request: Request, principal: AuthenticatedPrincipal, typed: str) -> Any:
    from backend.services import restore_permit

    if (refused := await asyncio.to_thread(restore_permit.asked, principal.user_id or "", typed)) is not None:
        return refused
    tmp_path = None
    staged = False
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
            tmp_path = tmp.name

        async with aiofiles.open(tmp_path, "wb") as f_out:
            async for chunk in request.stream():
                if chunk:
                    await f_out.write(chunk)

        result = await asyncio.to_thread(
            _safe_restore_archive, tmp_path, request.headers.get("x-backup-passphrase", "")
        )
        staged = True
        staged_prefs = os.path.join(
            os.path.dirname(CLIENT_PREFS_FILE), ".restore-staged", os.path.basename(CLIENT_PREFS_FILE)
        )
        client_prefs = await asyncio.to_thread(read_json, staged_prefs, None)
        if client_prefs is None:
            client_prefs = await asyncio.to_thread(read_json, CLIENT_PREFS_FILE, {})

        return {
            "status": "ok",
            "staged": True,  # nothing is applied yet: it waits for the next start (GET /system/restore/staged)
            "message": "The backup is checked and ready. Restart Kiboto to apply it; you will need to sign in again.",
            "restored_files": (result or {}).get("restored"),
            "client_preferences": client_prefs,
        }
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Invalid zip archive") from None
    except RestoreBusy as e:  # staged by another process meanwhile
        raise ApiError(409, str(e), "restore_busy") from None
    except ValueError as ve:
        raise ApiError(400, str(ve), "backup_refused", text=getattr(ve, "text", None)) from ve
    except Exception as e:
        logger.error(f"[BACKUP] Restore failed: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e
    finally:
        if not staged:  # nothing waits: the root service's permit goes too
            await asyncio.to_thread(restore_permit.drop)
        if tmp_path:
            with contextlib.suppress(OSError):
                os.remove(tmp_path)


# -------------------------------------------------------------------------
# backup Jobs & 3-2-1 Pipelines
# -------------------------------------------------------------------------


@router.get("/backup/schedule", dependencies=[Depends(require_scope("backup:read", "backup:manage", "system:config"))])
def list_backup_jobs():
    """Lists all scheduled backup jobs."""
    # Passphrases never leave the server
    jobs = [
        {**j, "encryption_password": None, "has_passphrase": bool(j.get("encryption_password"))}
        for j in get_backup_jobs()
    ]
    return {"status": "ok", "jobs": jobs}


@router.post(
    "/backup/schedule", dependencies=[Depends(require_scope("backup:write", "backup:manage", "system:config"))]
)
def create_or_update_backup_job(job: BackupJobModel):
    """Creates or updates a scheduled backup job. New copies of a folder to a cloud remote are made
    as off-site backups instead (REL-9, decision 8); existing copy jobs can still be edited."""
    from backend.services.backup_engine import NO_NEW_COPY_JOBS, checked_subvolume

    data = job.model_dump() if hasattr(job, "model_dump") else job.dict()
    try:
        if data.get("kind") != "config":
            checked_subvolume(data.get("source_subvolume", ""))
        new = not any(j.get("id") == data.get("id") for j in get_backup_jobs())
        if new and data.get("kind") != "config" and data.get("destination_type", "remote") == "remote":
            raise HTTPException(status_code=409, detail=NO_NEW_COPY_JOBS)
        saved = save_backup_job(data)
    except ValueError as e:
        raise ApiError(400, str(e), "backup_refused", text=getattr(e, "text", None)) from e
    return {
        "status": "ok",
        "job": {**saved, "encryption_password": None, "has_passphrase": bool(saved.get("encryption_password"))},
    }


@router.delete(
    "/backup/schedule/{job_id}", dependencies=[Depends(require_scope("backup:write", "backup:manage", "system:config"))]
)
def remove_backup_job(job_id: str):
    """Deletes a scheduled backup job."""
    success = delete_backup_job(job_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return {"status": "ok", "message": f"Job '{job_id}' deleted."}


@router.post(
    "/backup/schedule/{job_id}/migrate",
    dependencies=[Depends(require_scope("backup:write", "backup:manage", "system:config"))],
)
def migrate_backup_job(job_id: str):
    """Moves a copy job to an off-site (restic) backup: versioned and encrypted (REL-9)."""
    from backend.services.backup_migration import migrate_to_offsite
    from backend.services.offsite_backup import ResticError

    try:
        return migrate_to_offsite(job_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    except ValueError as e:
        raise ApiError(400, str(e), "backup_refused", text=getattr(e, "text", None)) from None
    except ResticError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None


@router.post(
    "/backup/schedule/{job_id}/run",
    dependencies=[Depends(require_scope("backup:write", "backup:manage", "system:config"))],
)
def trigger_backup_job(job_id: str):
    """Starts a backup job in the background. The run reports its result through the job's
    status, the history and a notification: an upload can take hours (ARC-1)."""
    import threading

    from backend.services.backup_engine import get_backup_jobs, is_job_running

    if not any(j.get("id") == job_id for j in get_backup_jobs()):
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    if is_job_running(job_id):
        from backend.errors import ApiError

        raise ApiError(409, "This backup is already running.", "already_running")

    def _run() -> None:
        try:
            execute_backup_job(job_id)
        except Exception as e:
            logger.error(f"[HYPER-BACKUP] Manual execution failed: {e}")

    threading.Thread(target=in_this_request(_run), daemon=True, name=f"BackupJob-{job_id}").start()
    return {"status": "started", "message": "The backup started. You'll get a notification when it finishes."}


@router.get("/backup/history", dependencies=[Depends(require_scope("backup:read", "backup:manage", "system:config"))])
def list_backup_history(page: PageParams = Depends()):
    """Retrieves recent execution history for backup pipelines."""
    rows = get_backup_history(limit=page.fetch)
    return {"status": "ok", "history": page.slice(rows), **page.meta(len(rows))}


# -------------------------------------------------------------------------
# Storage Pool Snapshots & Rollback
# -------------------------------------------------------------------------


@router.get(
    "/backup/snapshots",
    dependencies=[Depends(require_scope("backup:read", "backup:manage", "system:config", "storage:read"))],
)
def list_pool_snapshots(pool_id: str = "default"):
    """Lists filesystem snapshots for a storage pool."""
    pal = get_storage_platform()
    try:
        snaps = pal.list_snapshots(pool_id=pool_id)
        return {"status": "ok", "pool_id": pool_id, "snapshots": snaps}
    except Exception as e:
        logger.error(f"[SNAPSHOTS] Failed to list snapshots for pool {pool_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/system/restore/staged", dependencies=[Depends(require_scope("*"))])
def staged_restore():
    """Whether an uploaded settings backup is waiting for the next restart."""
    from backend.services.backup_engine import staged_restore_info

    return staged_restore_info(DATA_DIR)


@router.delete("/system/restore/staged", dependencies=[Depends(require_scope("*"))])
def discard_staged():
    """Discards the waiting settings backup: the settings stay as they are, and the root service
    forgets that an administrator allowed it to replace the administrators."""
    from backend.services import restore_permit
    from backend.services.backup_engine import discard_staged_restore

    discarded = discard_staged_restore(DATA_DIR)
    restore_permit.drop()
    return {"status": "ok", "discarded": discarded}


@router.post(
    "/system/restore/apply",
    dependencies=[Depends(require_scope("*")), Depends(require_confirmation("system.apply_restore"))],
)
def apply_staged_now():
    """Restarts Kiboto so the waiting settings backup is applied, where Docker starts it again by
    itself; otherwise says that someone has to restart the container."""
    from backend.services.backup_engine import staged_restore_info
    from backend.services.box_restore import restart_to_apply

    if not staged_restore_info(DATA_DIR)["staged"]:
        raise HTTPException(status_code=409, detail="No settings backup is waiting.")
    return {"status": "ok", **restart_to_apply()}


def _refuse_unless(res: Any, good: tuple[str, ...], what: str) -> None:
    """The storage layer answers {"status": "error"} where it fails; that answer was passed on
    under "ok", so "Take a snapshot" and deleting one said they worked when they had not."""
    if isinstance(res, dict) and (res.get("status") in good or res.get("success") is True):
        return
    why = (
        str((res or {}).get("output") or (res or {}).get("error") or "").strip()[:300] if isinstance(res, dict) else ""
    )
    raise HTTPException(status_code=502, detail=f"{what}{': ' + why if why else '.'}")


@router.post(
    "/backup/snapshots",
    dependencies=[Depends(require_scope("backup:write", "backup:manage", "system:config", "storage:admin"))],
)
def create_pool_snapshot(req: SnapshotCreateModel):
    """Creates an atomic filesystem snapshot on the storage platform."""
    from backend.services.backup_engine import MANUAL_TAG, job_snapshot_name
    from backend.services.snapshot_service import lock_for_new

    pal = get_storage_platform()
    snap_name = req.snapshot_name or job_snapshot_name(req.subvol_name, MANUAL_TAG)
    try:
        res = pal.create_snapshot(
            pool_id=req.pool_id,
            subvol_name=req.subvol_name,
            snapshot_name=snap_name,
            readonly=req.readonly,
            **lock_for_new(pal, req.pool_id, req.subvol_name),  # the folder's and its pool's time lock
        )
        _refuse_unless(res, ("created", "ok"), "The snapshot could not be made")
        return {"status": "ok", "result": res}
    except HTTPException:
        raise
    except PlatformCapabilityError as pce:
        raise HTTPException(status_code=400, detail=str(pce)) from pce
    except Exception as e:
        logger.error(f"[SNAPSHOTS] Failed to create snapshot {snap_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/backup/snapshots/{pool_id}/{snapshot_name}",
    dependencies=[
        Depends(require_scope("backup:write", "backup:manage", "system:config", "storage:admin")),
        Depends(require_confirmation("storage.snapshot.delete")),
    ],
)
def delete_pool_snapshot(pool_id: str, snapshot_name: str):
    """Deletes an atomic filesystem snapshot."""
    pal = get_storage_platform()
    try:
        res = pal.delete_snapshot(pool_id=pool_id, snapshot_name=snapshot_name)
        _refuse_unless(res, ("deleted", "ok"), "The snapshot could not be deleted")
        return {"status": "ok", "result": res}
    except HTTPException:
        raise
    except PlatformCapabilityError as pce:
        raise HTTPException(status_code=400, detail=str(pce)) from pce
    except Exception as e:
        logger.error(f"[SNAPSHOTS] Failed to delete snapshot {snapshot_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


# -------------------------------------------------------------------------
# Application & Appdata Backups (Features 21a, 21b, 21c)
# -------------------------------------------------------------------------


class AppBackupRequest(BaseModel):
    reason: str = Field("on-demand", description="'on-demand', 'uninstall', or 'scheduled'")
    custom_name: str | None = Field(None, description="Optional custom name for the backup archive")


class AppRestoreRequest(BaseModel):
    """An app's folders go back only where the app had them, inside the apps' folders: a request
    naming other places is refused (storage re-audit ST-1)."""

    model_config = ConfigDict(extra="forbid")

    recreate_container: bool = Field(True, description="Whether to recreate the container after restoring appdata")


@router.post(
    "/docker/containers/{container_id}/backup",
    dependencies=[Depends(require_scope("containers:manage", "backup:write", "backup:manage"))],
)
async def backup_container_app(container_id: str, req: AppBackupRequest | None = None):
    """Takes an on-demand backup of an installed container app's data and synthesized compose config."""
    from backend.services.app_backup import NoBackupRoom, create_app_backup

    reason = req.reason if req else "on-demand"
    custom_name = req.custom_name if req else None
    try:
        record = await asyncio.to_thread(create_app_backup, container_id, reason=reason, custom_name=custom_name)
        # the folders left out, and why: the page says so beside "backed up"
        return {"status": "ok", "backup": record, "skipped": record.get("skipped_mounts") or []}
    except NoBackupRoom as e:  # no pool, or not enough room on it: said before anything is written
        raise HTTPException(status_code=507, detail=str(e)) from e
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve)) from ve
    except Exception as e:
        logger.error(f"[App Backup] Failed to backup container {container_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "/backup/apps",
    dependencies=[Depends(require_scope("backup:read", "backup:manage", "containers:read"))],
)
async def list_app_backups_endpoint(app_name: str | None = None):
    """Lists saved app data & configuration archives, optionally filtered by app name."""
    from backend.services.app_backup import list_app_backups

    try:
        backups = await asyncio.to_thread(list_app_backups, app_name)
        return {"status": "ok", "backups": backups}
    except Exception as e:
        logger.error(f"[App Backup] Failed to list app backups: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "/backup/apps/{backup_id}/download",
    dependencies=[Depends(require_scope("backup:read", "backup:manage"))],
)
async def download_app_backup(backup_id: str):
    """Downloads an application backup archive (.tar.gz)."""
    from backend.services.app_backup import get_app_backup_path

    filepath = await asyncio.to_thread(get_app_backup_path, backup_id)
    if not filepath or not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail=f"Backup archive '{backup_id}' not found.")
    filename = os.path.basename(filepath)

    def iter_file():
        with open(filepath, "rb") as f:
            while chunk := f.read(65536):
                yield chunk

    return StreamingResponse(
        iter_file(),
        media_type="application/gzip",
        headers={"Content-Disposition": disposition(filename)},
    )


@router.post(
    "/backup/apps/{backup_id}/restore",
    dependencies=[Depends(require_scope("containers:manage", "backup:write", "backup:manage"))],
)
async def restore_app_backup_endpoint(backup_id: str, req: AppRestoreRequest | None = None):
    """Restores application configuration and appdata from a backup archive."""
    from backend.services.app_backup import restore_app_backup

    recreate = req.recreate_container if req else True
    try:
        res = await asyncio.to_thread(restore_app_backup, backup_id, recreate_container=recreate)
        return {"status": "ok", "result": res}
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve)) from ve
    except Exception as e:
        logger.error(f"[App Backup] Failed to restore backup {backup_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/backup/apps/{backup_id}",
    dependencies=[
        Depends(require_scope("containers:manage", "backup:write", "backup:manage")),
        Depends(require_confirmation("backup.delete")),
    ],
)
async def delete_app_backup_endpoint(backup_id: str):
    """Deletes an application backup archive from disk and registry."""
    from backend.services.app_backup import delete_app_backup

    try:
        success = await asyncio.to_thread(delete_app_backup, backup_id)
        if not success:
            raise HTTPException(status_code=404, detail=f"Backup archive '{backup_id}' not found.")
        return {"status": "ok", "message": f"Backup '{backup_id}' deleted."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[App Backup] Failed to delete backup {backup_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


# -------------------------------------------------------------------------
# Restore one app from any backup that holds it (mkt-a): administrators and app managers
# -------------------------------------------------------------------------

_APP_RESTORE_STATUS = {"no_room": 507, "asleep": 409, "busy": 409, "not_found": 404, "unreadable": 502}


class AppRestoreOnePlace(BaseModel):
    kind: Literal["here", "other_pool", "usb", "network", "server", "cloud"] = Field(
        description="where the backup is: the apps' pool, another pool, a USB disk, a network share, a backup server, a cloud"
    )
    name: str = Field(description="the pool, disk, share, server or cloud remote")


class AppRestoreSource(BaseModel):
    id: str = Field(description="archive:<backup id> or offsite:<repository>:<version>")
    kind: Literal["archive", "offsite"]
    when: float = Field(description="when the backup was made (seconds since 1970)")
    place: AppRestoreOnePlace
    size_bytes: int | None = Field(None, description="its size; for an off-site version said once it is checked")
    reason: str = Field("", description="why an app's archive was made: on-demand, uninstall, before an update")
    repo_name: str = Field("", description="the off-site backup's name")
    asleep: bool = Field(description="its drive sleeps: reading it wakes it (Wake and restore)")
    missing: bool = Field(description="its file is not there right now")


class AppRestoreHeldBack(BaseModel):
    repo: str
    name: str
    why: Literal["away", "asleep", "unreadable"] = Field(description="why its versions are not listed now")


class AppRestoreSourcesOut(BaseModel):
    app: str
    folder: str = Field(description="the app's own folder, which an off-site version must hold")
    sources: list[AppRestoreSource] = Field(description="every backup that holds the app, newest first")
    held_back: list[AppRestoreHeldBack] = Field(description="off-site backups not read now, and why")
    replace_offsite: bool = Field(description="an off-site version can replace the app here (else only a copy)")


class AppRestoreCheckOut(BaseModel):
    source: str
    how: Literal["copy", "replace"]
    size_bytes: int
    need_bytes: int = Field(description="the room it needs: its size and a tenth more")
    free_bytes: int = Field(description="the room there is where it goes")
    fits: bool
    where: str = Field(description="the folder it goes into")
    copy_name: str = Field(description="the copy's name ('' for replace)")


class AppRestoreOneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(max_length=300, description="a source id from .../sources")
    how: Literal["copy", "replace"] = Field("copy", description="a new stopped copy (the default), or replace the app")
    wake: bool = Field(False, description="the person chose Wake and restore: its drive may be woken")


class AppRestoreStartOut(BaseModel):
    status: str
    job: str = Field(description="the job in Jobs, with its progress")
    copy_name: str


def _restore_admin(principal: AuthenticatedPrincipal | None) -> bool:
    """An administrator: on Kiboto OS only they may have an off-site version replace an app (the
    root service does it, feat-offsite-replace); app managers get a copy there."""
    return bool(principal) and bool(principal.is_system or principal.has_any_scope("system:config"))


def _app_restore(fn: Any, *args: Any, **kwargs: Any) -> Any:
    from backend.services.app_restore_one import Refused

    try:
        return fn(*args, **kwargs)
    except Refused as e:
        raise ApiError(_APP_RESTORE_STATUS.get(e.code, 400), str(e), e.code, extra=dict(e.params)) from None


@router.get(
    "/backup/app-restore/{app}/sources",
    response_model=AppRestoreSourcesOut,
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def app_restore_sources(
    app: str, wake: bool = False, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Every backup that holds this app (its archives, the off-site versions of its folder), newest
    first. An off-site backup on a sleeping drive is read only with wake=true."""
    from backend.services import app_restore_one

    return await asyncio.to_thread(_app_restore, app_restore_one.sources, app, wake, _restore_admin(principal))


@router.get(
    "/backup/app-restore/{app}/check",
    response_model=AppRestoreCheckOut,
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def app_restore_check(
    app: str,
    source: str,
    how: Literal["copy", "replace"] = "copy",
    wake: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """What restoring one backup takes before anything is written: its size, the room needed and
    free, the copy's name; refused when the backup does not hold the app or its drive sleeps."""
    from backend.services import app_restore_one

    admin = _restore_admin(principal)
    return await asyncio.to_thread(_app_restore, app_restore_one.check, app, source, how, wake, admin)


@router.post(
    "/backup/app-restore/{app}",
    response_model=AppRestoreStartOut,
    dependencies=[Depends(require_scope("containers:manage"))],
)
async def app_restore_start(
    app: str, req: AppRestoreOneRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Restores the app from one backup as a job: a new stopped copy, or in its place (today's folders
    kept). Refused when there is not room for it (507, with need and free)."""
    from backend.services import app_restore_one, change_record

    change_record.detail(app=app)  # Activity: "Restored Jellyfin from a backup"
    owner = principal.username if principal else None
    admin = _restore_admin(principal)
    return await asyncio.to_thread(
        _app_restore, app_restore_one.start, app, req.source, req.how, req.wake, owner=owner, admin=admin
    )
