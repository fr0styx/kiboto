"""Offsite backup with restic: repositories, versions, browse, restore and checks (Batch 6)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.errors import error_response
from backend.services import backup_apps, box_restore, box_restore_apps
from backend.services import offsite_backup as ob

router = APIRouter(tags=["Offsite backup"])
READ = Depends(require_scope("backup:read", "backup:manage", "system:config"))
MANAGE = Depends(require_scope("backup:manage", "system:config"))
ADMIN = Depends(require_scope("*"))  # a whole-box restore replaces people and settings
STORAGE_ADMIN = Depends(require_scope("storage:admin"))  # a preset makes a cloud remote, as Remote storage does


class RepoIn(BaseModel):
    id: str = Field(min_length=1, max_length=41)
    name: str = Field(default="", max_length=80)
    location: str = Field(min_length=2, max_length=1024)
    paths: list[str] = Field(max_length=50, description="May be empty when the backup includes apps.")
    keep: dict[str, int] = Field(default_factory=dict)
    hour: int | None = Field(default=2, ge=0, le=23)
    rest_user: str = Field(default="", max_length=64)
    rest_password: str = Field(default="", max_length=256)
    lock_days: int = Field(default=0, ge=0, le=3650, description="Object Lock period of the bucket, in days (FEAT-03)")
    apps: bool | None = Field(default=None, description='Holds "Apps and their data"; null keeps it (ADR 0008)')


class KitIn(BaseModel):
    kit: str = Field(min_length=20, max_length=65536, description="The recovery kit text (RES-7)")


class VersionIn(BaseModel):
    snapshot: str = Field(default="latest", min_length=1, max_length=64)


class SettingsVersionIn(VersionIn):
    current_password: str = Field(default="", max_length=256, description="Kiboto OS: your own password")
    recovery_key: str = Field(
        default="", max_length=64, description="Kiboto OS: the recovery key of the machine the settings come from"
    )


class _Answer(Exception):
    """An answer to send instead (the root service's password check)."""

    def __init__(self, response: Any):
        super().__init__("answered")
        self.response = response


class FilesIn(VersionIn):
    apps_overwrite: bool | None = Field(
        default=None, description="During a whole-box restore: whether the backed-up app folders replace older files"
    )


class AppsIn(BaseModel):
    apps: bool


class StopIn(BaseModel):
    stop: bool


class RestoreAppsIn(VersionIn):
    apps: list[str] = Field(min_length=1, max_length=200)
    use_tag: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="Images whose recorded digest is gone: take the tag's current one",
    )


class RestoreIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    target: str = Field(min_length=2, max_length=4096)


def _errors(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    except box_restore.RecoveryKeyNeeded:
        raise  # answered as 409 recovery_key_needed by its route
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except ob.ResticError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    except ob.BusyError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.get("/offsite/destinations", dependencies=[MANAGE])
def destinations():
    """Where a new backup could go: USB disks, other NASes mounted here, cloud remotes (FEAT-01)."""
    from backend.services.protection_status import destinations as found

    return found()


@router.get("/offsite", dependencies=[READ])
def overview():
    return {"available": ob.restic_available(), "repos": ob.list_repos(), "apps": backup_apps.summary()}


@router.put("/offsite/repos", dependencies=[MANAGE])
def put_repo(req: RepoIn):
    return _errors(
        ob.save_repo,
        req.id,
        req.name,
        req.location,
        req.paths,
        req.keep,
        req.hour,
        req.rest_user,
        req.rest_password,
        req.lock_days,
        req.apps,
    )


@router.post("/offsite/repos/{repo_id}/apps", dependencies=[MANAGE])
def put_repo_apps(repo_id: str, req: AppsIn):
    """Adds "Apps and their data" to a backup, or answers the offer with no (ADR 0008)."""
    return _errors(ob.set_apps, repo_id, req.apps)


@router.put("/offsite/apps/{name}/stop", dependencies=[MANAGE])
def put_app_stop(name: str, req: StopIn):
    """Whether an app is stopped while it is backed up (off for every app until set; ADR 0008)."""
    return {"stop": _errors(backup_apps.set_stop, name, req.stop)}


class PresetIn(BaseModel):
    fields: dict[str, str] = Field(
        default_factory=dict, max_length=10, description="The provider's own account fields (never sent back)"
    )


class PresetTried(BaseModel):
    ok: bool
    error: str = ""


class PresetPlace(BaseModel):
    location: str = Field(description="Where the backup goes: rclone:<remote>:<bucket>/kiboto-backup or rest:...")
    remote: str = Field(default="", description="The cloud remote made for it (empty for a backup server)")
    lockable: bool = False


class PresetsOut(BaseModel):
    checked: str = Field(description="The day the prices were read on the providers' pages (they change)")
    presets: list[dict[str, Any]]
    sizes: dict[str, int | None] = Field(description="What each shared folder would send, by its path (None: unknown)")


def _preset_errors(fn, *args):
    try:
        return fn(*args)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    except ValueError as e:  # PresetError and the remote's own checks
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/offsite/presets", dependencies=[STORAGE_ADMIN], response_model=PresetsOut)
def offsite_presets():
    """Ready-made places for a new off-site backup (mkt-e): what each asks for, its regions and a dated
    price table, with what each shared folder would send for the monthly estimate."""
    from backend.services import offsite_presets as op

    return {"checked": op.PRICES_CHECKED, "presets": op.presets(), "sizes": op.sizes()}


@router.post("/offsite/presets/{preset_id}/test", dependencies=[STORAGE_ADMIN], response_model=PresetTried)
def offsite_preset_test(preset_id: str, req: PresetIn):
    """Tries the place with the account fields before anything is saved."""
    from backend.services import offsite_presets as op

    return _preset_errors(op.try_place, preset_id, req.fields)


@router.post("/offsite/presets/{preset_id}/connect", dependencies=[STORAGE_ADMIN], response_model=PresetPlace)
def offsite_preset_connect(preset_id: str, req: PresetIn):
    """Tries the place again, then makes it (a new cloud remote, saved as Remote storage saves one) and
    says where the backup goes. Nothing is saved when the try fails."""
    from backend.services import offsite_presets as op

    return _preset_errors(op.connect, preset_id, req.fields)


@router.get("/offsite/lock-presets", dependencies=[READ])
def lock_presets():
    """Cloud services that can lock a copy, with the steps to set a bucket up (FEAT-03)."""
    from backend.services import object_lock

    return {"presets": object_lock.presets()}


@router.post("/offsite/repos/{repo_id}/lock-check", dependencies=[MANAGE])
def lock_check(repo_id: str):
    """Reads the bucket's Object Lock settings from the provider; nothing is written there."""
    return _errors(ob.check_lock, repo_id)


@router.delete("/offsite/repos/{repo_id}", dependencies=[MANAGE])
def delete_repo(repo_id: str):
    if not ob.delete_repo(repo_id):
        raise HTTPException(status_code=404, detail="No such backup.")
    return {"status": "forgotten", "id": repo_id}


@router.post("/offsite/repos/{repo_id}/init", dependencies=[MANAGE])
def init_repo(repo_id: str):
    return _errors(ob.init, repo_id)


@router.get("/offsite/repos/{repo_id}/key", dependencies=[MANAGE])
def get_key(repo_id: str):
    """The repository key: without it nobody, including you, can read the backup."""
    return {"key": _errors(ob.recovery_key, repo_id)}


@router.get("/offsite/repos/{repo_id}/kit", dependencies=[MANAGE])
def get_kit(repo_id: str):
    """The full recovery kit (REL-17): key, location, cloud settings and restore commands."""
    return {"filename": f"kiboto-recovery-{repo_id}.txt", "text": _errors(ob.recovery_kit, repo_id)}


@router.post("/offsite/repos/{repo_id}/kit-saved", dependencies=[MANAGE])
def kit_saved(repo_id: str):
    return {"kit_saved_at": _errors(ob.mark_kit_saved, repo_id)}


@router.post("/offsite/repos/{repo_id}/backup", dependencies=[MANAGE])
def run_backup(repo_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts the backup as a job (REL-16); its progress and result show in Jobs."""
    return _errors(ob.start_backup, repo_id, owner=principal.username if principal else None)


@router.post("/offsite/repos/{repo_id}/check", dependencies=[MANAGE])
def run_check(repo_id: str, read_percent: int = 5):
    return _errors(ob.check_now, repo_id, read_percent)


@router.get("/offsite/repos/{repo_id}/snapshots", dependencies=[READ])
def list_versions(repo_id: str):
    return {"snapshots": _errors(ob.snapshots, repo_id)}


@router.get("/offsite/repos/{repo_id}/snapshots/{snapshot_id}/browse", dependencies=[READ])
def browse(
    repo_id: str, snapshot_id: str, path: str = "/", principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    try:
        return {"entries": _errors(ob.browse, repo_id, snapshot_id, path, principal)}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


@router.post("/offsite/repos/{repo_id}/snapshots/{snapshot_id}/restore", dependencies=[MANAGE])
def restore(
    repo_id: str, snapshot_id: str, req: RestoreIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Starts the restore as a job (REL-16); never over the live files."""
    owner = principal.username if principal else None
    return _errors(ob.start_restore, repo_id, snapshot_id, req.path, req.target, owner=owner)


@router.post("/offsite/connect-kit", dependencies=[ADMIN])
def connect_kit(req: KitIn):
    """Adds the backup a recovery kit describes, without a schedule, and lists its versions and
    settings copies (RES-7). The backup is only read."""
    return _errors(box_restore.connect, req.kit)


@router.get("/offsite/repos/{repo_id}/settings-copies", dependencies=[READ])
def settings_copies(repo_id: str):
    """The copies of Kiboto's settings stored with this backup, newest first (RES-7)."""
    return {"copies": _errors(ob.settings_copies, repo_id)}


@router.post(
    "/offsite/repos/{repo_id}/restore-settings",
    dependencies=[ADMIN, Depends(require_confirmation("system.restore"))],
)
def restore_settings(
    repo_id: str, req: SettingsVersionIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Brings back a settings copy from this backup; Kiboto restarts to apply it when Docker
    starts it again by itself (RES-7). Kiboto OS: with your own password too (409
    admin_password_needed until then): the root service then takes the restored administrators.
    A second restore while one is checked or waits answers 409 restore_busy."""
    from backend.services import backup_engine

    try:  # before anything is asked: a second restore never takes the first one's permit away
        with backup_engine.one_restore():
            return _restore_settings(repo_id, req, principal)
    except backup_engine.RestoreBusy as e:
        return error_response(409, str(e), "restore_busy")


def _restore_settings(repo_id: str, req: SettingsVersionIn, principal: AuthenticatedPrincipal) -> Any:
    from backend.services import restore_permit

    def allowed() -> None:  # once the copy is read and its machine's recovery key typed
        if (refused := restore_permit.asked(principal.user_id or "", req.current_password)) is not None:
            raise _Answer(refused)

    staged = False
    try:
        done = _errors(
            box_restore.restore_settings,
            repo_id,
            req.snapshot,
            recovery_key=req.recovery_key,
            user_id=principal.user_id or "",
            password=req.current_password,  # gitleaks:allow (the typed password field, not a secret)
            before_staging=allowed,
        )
        staged = True
        return done
    except _Answer as a:
        return a.response
    except box_restore.RecoveryKeyNeeded as e:
        return error_response(409, str(e), "recovery_key_needed")
    except PermissionError as e:  # the root service refused the password when it took the data key
        from backend.services import admin_copy

        return admin_copy._refused(e)
    finally:
        if not staged:  # nothing waits: the root service's permit goes too
            restore_permit.drop()


@router.post(
    "/offsite/repos/{repo_id}/restore-all",
    dependencies=[ADMIN, Depends(require_confirmation("offsite.restore_all"))],
)
def restore_all(repo_id: str, req: FilesIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Puts every folder of a backup version back where it was, as a job; files already there
    stay as they are (RES-7). During a whole-box restore the apps' folders come first and replace
    what an app made since; 409 with ask=apps_overwrite when they hold older files (ADR 0008)."""
    owner = principal.username if principal else None
    try:
        return _errors(box_restore.start_files_restore, repo_id, req.snapshot, owner, req.apps_overwrite)
    except box_restore_apps.AskFirst as e:
        return error_response(409, str(e), "ask", ask="apps_overwrite", folders=e.folders)


@router.get("/offsite/repos/{repo_id}/snapshots/{snapshot_id}/apps", dependencies=[READ])
def version_apps(repo_id: str, snapshot_id: str):
    """The apps of a backup version, from the list stored with its settings copy (ADR 0008)."""
    return _errors(box_restore_apps.version_apps, repo_id, snapshot_id, inspect_only=True)


@router.post("/offsite/repos/{repo_id}/restore-apps", dependencies=[ADMIN])
def restore_apps(repo_id: str, req: RestoreAppsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts the ticked apps of a backup version again, as a job (ADR 0008). An app whose recorded
    image digest is gone waits until its image is named in use_tag."""
    owner = principal.username if principal else None
    return _errors(box_restore_apps.start_apps, repo_id, req.snapshot, req.apps, req.use_tag, owner)


@router.get("/offsite/restore-state", dependencies=[READ])
def restore_state():
    """Where a whole-box restore stands: none, files_pending, apps_pending, apps_running or done."""
    return box_restore_apps.state()


@router.delete("/offsite/restore-state", dependencies=[ADMIN])
def close_restore():
    """Closes a whole-box restore; apps no longer wait for it."""
    return {"closed": _errors(box_restore_apps.clear)}
