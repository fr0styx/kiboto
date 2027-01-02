"""
Kiboto - Storage Subsystem API Routes
Platform Abstraction Layer (PAL) endpoints for storage pools, array topology,
and network shares (Samba/NFS/WebDAV).
"""

import asyncio
import logging
import os
import shutil
import time
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field

from backend import config
from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, refuse_unless_person, require_scope
from backend.confirmations import require_confirmation
from backend.errors import ApiError, error_response, said
from backend.fsutil import single_name
from backend.hardware.pal import pool_rules, system_disk, worm_locks
from backend.hardware.pal.base import PoolUsedElsewhere
from backend.hardware.pal.pool_rules import POOL_ID_PATTERN, POOL_NAME_PATTERN
from backend.hardware.pal.pool_rules import import_mount as _mount_point
from backend.hardware.pal_storage import (
    PlatformCapabilityError,
    cached_list_pools,
    cached_list_shares,
    get_storage_platform,
    invalidate_storage_cache,
)
from backend.ignored_errors import ignored
from backend.logging_config import one_line

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/storage", tags=["Storage Subsystem & PAL"])


# A pool's name as it reaches zpool/btrfs as an argument: no leading dash ("-a" would be an
# option, export -a exports every pool), no spaces (CodeQL command-line injection)
# a pool's id as the storage tools take it: also no leading / and no .. (pool_rules.pool_id), here
# as in the host door, for a Kiboto that runs the tools itself
PoolId = Annotated[str, Path(pattern=POOL_ID_PATTERN), AfterValidator(pool_rules.pool_id)]


class StorageScrubRequest(BaseModel):
    # pool names go to zpool/btrfs as arguments: no leading dash, no spaces
    pool_id: Annotated[str, AfterValidator(pool_rules.pool_id)] = "unraid_array"
    action: str = Field("start", pattern=r"^[a-z_]{1,16}$")


class StoragePoolCreateRequest(BaseModel):
    name: str
    fs_type: str = "btrfs"
    profile: str = "raid1"
    disks: list[str] = Field(default_factory=list)
    mountpoint: str = ""
    # Formatting is irreversible (SEC-08): the user types the pool name and their password,
    # and must say so explicitly when the disks still hold data.
    confirm_name: str = ""
    current_password: str = ""
    erase_existing_data: bool = False
    encrypt: bool = False
    auto_unlock: bool = True


class StoragePoolExportRequest(BaseModel):
    force: bool = False
    # with force: the programs the administrator saw and agreed to have stopped (FORCE-EJECT)
    pids: list[Annotated[int, Field(ge=2, le=4_194_304)]] = Field(default_factory=list, max_length=64)


class PoolAllowChangesRequest(BaseModel):
    # the person agreed to move the pool's file systems that mount outside its own folder (STORAGE-3)
    rewrite_mountpoints: bool = False


class StoragePoolImportRequest(BaseModel):
    pool_id: str = Field(..., pattern=POOL_NAME_PATTERN)  # a name, never an option or a path
    fs_type: str = Field("zfs", pattern=r"^[a-z0-9]{1,16}$")
    target_mount: Annotated[str | None, AfterValidator(_mount_point)] = None
    guid: str = Field(
        "", pattern=r"^(?:[0-9]{1,24}|[0-9A-Fa-f][0-9A-Fa-f-]{7,39})?$"
    )  # numeric ZFS guid or filesystem UUID shown by discovery
    force: bool = False  # only after the person was told the pool was last used by another system


class StorageShareCreateRequest(BaseModel):
    name: str
    path: str = ""
    comment: str = ""
    security: str = "private"  # B11 (SEC-22): guest access only when chosen
    read_only: bool = False
    export_smb: bool = True
    export_nfs: bool = False
    quota_gb: int | None = Field(default=0, description="Storage quota in GB (0 = unlimited)")
    user_permissions: dict[str, str] | None = Field(
        default_factory=dict, description="User permission matrix: {username: 'rw'|'ro'|'deny'}"
    )
    # every NFS client writes as the file server's user, as SMB does (nfs_engine.FILE_SERVER_UID)
    nfs_squash: str = Field(
        default="all_squash", description="'all_squash' or 'root_squash' (no_root_squash is refused)"
    )
    nfs_anonuid: int = Field(
        default=65534, description="UID squashed clients write as (the file server's user); from 1000, or 65534"
    )
    nfs_anongid: int = Field(
        default=100, description="GID squashed clients write as (the file server's group); from 1000, or 100"
    )
    nfs_sync: bool = Field(default=True, description="True for synchronous commits (ACID), False for async")
    nfs_clients: str = Field(default="", description="Allowed client host or CIDR subnet; empty = this home network")
    timemachine: bool = Field(default=False, description="A Time Machine destination; needs SMB and a size limit")
    nfs_allow_everyone: bool = Field(default=False, description="True to export to every host (*), chosen explicitly")
    encrypt: bool = Field(
        default=False, description="Encrypted as a whole: ZFS's own encryption on a ZFS pool, gocryptfs on others"
    )
    encrypt_password: str = Field(default="", max_length=256, description="The encrypted folder's password")


def nfs_clients_for(clients: str, allow_everyone: bool) -> str:
    """Who an NFS export reaches (B11, SEC-23): what was asked for, this home network when nothing
    was, and every host ("*") only when that was chosen explicitly."""
    from backend.services.nfs_engine import home_network

    clients = (clients or "").strip()
    if clients in ("", "*") and not allow_everyone:
        return home_network()
    return clients


class StoragePoolRenameRequest(BaseModel):
    new_name: str = Field(
        ..., min_length=1, max_length=64, pattern=POOL_NAME_PATTERN, description="New name for storage pool"
    )


SingleName = Annotated[str, AfterValidator(single_name)]


class StorageSnapshotCreateRequest(BaseModel):
    subvolume: SingleName = "@shares"
    snapshot_name: SingleName
    readonly: bool = True
    worm_mode: str | None = Field(default=None, description="Two-Tier WORM mode: 'governance' or 'compliance'")
    retention_days: int | None = Field(
        default=None, ge=1, le=3650, description="WORM retention period in days (1-3650)"
    )


class StorageSnapshotBreakGlassDeleteRequest(BaseModel):
    snapshot_name: SingleName
    reason: str = Field(
        ..., min_length=5, description="Mandatory audit justification for breaking governance WORM lock"
    )


@router.get("/platform", dependencies=[Depends(require_scope("storage:read", "shares:read", "system:view"))])
def get_storage_platform_info() -> dict[str, Any]:
    """
    Returns platform classification (Unraid, TrueNAS, Generic Linux),
    capabilities (observer mode vs active provisioner), and storage busy state.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    return {
        "platform": adapter.get_platform_type().value,
        "capabilities": caps.model_dump(),
        "is_busy": adapter.is_storage_busy(),
        # looking for pools reads the label of every drive; in a container install it finds no
        # device and an import cannot work, so the page does not offer it there (SET-09)
        "can_look_for_pools": bool(caps.can_import_pools) and not _in_container(),
    }


def _in_container() -> bool:
    from backend import runtime

    return runtime.in_container()


def _with_savings(row: dict[str, Any]) -> dict[str, Any]:
    """A pool row with what compression saves on it, where its filesystem says (later-compression)."""
    from backend.hardware import share_compression

    found = share_compression.pool_savings(str(row.get("fs_type") or ""), str(row.get("id") or "") or None)
    if found and found.get("shown") is False:  # btrfs: measured when an administrator asks
        from backend.services import btrfs_savings

        found.update(btrfs_savings.state_of(str(row.get("id") or ""), str(row.get("mountpoint") or "")))
    if found:
        row["compress_savings"] = found
    return row


def _mark_share_destinations(rows: list[dict[str, Any]]) -> None:
    """Only live writable mounts accepted by the share service. A healthy array can have a
    display path like /md0 without a mounted filesystem, even while it reports free space."""
    from backend import door_places
    from backend.hardware import share_compression
    from backend.services.samba_engine import validate_share_path

    options = {m["mountpoint"]: m["options"].split(",") for m in share_compression.read_mounts()}
    writable = {mp for mp, flags in options.items() if "rw" in flags and "ro" not in flags}
    if system_disk.applies():
        writable.intersection_update(door_places.live_pools())
    for row in rows:
        row["share_eligible"] = False
        mp = (row.get("mountpoint") or "").rstrip("/")
        if not mp or mp not in writable or row.get("locked") or row.get("read_only"):
            continue
        try:
            row["share_eligible"] = validate_share_path(mp) == mp and not system_disk.new_share_problem(mp)
        except (ValueError, OSError):
            continue


@router.get("/pools", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_storage_pools() -> dict[str, Any]:
    """
    Returns hierarchical storage pool and array topology, including parity protection,
    data disks, SSD cache tiers, capacity gauges, and health statuses.
    """
    adapter = get_storage_platform()
    pools = cached_list_pools(adapter)
    rows = [_with_savings(_with_erasable(p.model_dump(), p, adapter)) for p in pools]
    caps = adapter.get_capabilities()
    if rows and not caps.is_observer_mode and caps.can_manage_shares:
        _mark_share_destinations(rows)
    if any(r.get("encrypted") for r in rows) and _keys_unseen():
        for r in rows:  # why auto-unlock is off: the stored keys' place did not mount (OS10-STORAGE-9)
            if r.get("encrypted"):
                r["keys_unseen"] = True
    return {
        "platform": adapter.get_platform_type().value,
        "is_observer_mode": caps.is_observer_mode,
        # what this platform can do with a pool: the page draws only those buttons (SET-06)
        "can_trigger_scrub": bool(caps.can_trigger_scrub),
        "can_export_pools": bool(caps.can_export_pools),
        "is_busy": adapter.is_storage_busy(),
        "pools": rows,
        "system_disk_kept_free": system_disk.applies(),  # no shares there: Setup asks for a pool
        # machines and apps' folders put on the system disk before there was a pool (APPSVM-4)
        "left_on_system_disk": _with_apps_pool(system_disk.left_behind()),
    }


def _with_apps_pool(left: dict[str, Any]) -> dict[str, Any]:
    """Apps left on the system disk move only to the apps' pool (STORAGE-7): its name, for the card."""
    if not left.get("apps"):
        return left
    from backend.hardware.pal import pool_registry
    from backend.services import system_disk_move

    try:
        there = system_disk_move.apps_pool()
    except system_disk_move.MoveRefused:
        return left
    row = next((r for r in pool_registry.load() if os.path.realpath(str(r.get("mountpoint") or "/")) == there), None)
    return {**left, "apps_pool": str(row["name"]) if row else os.path.basename(there)}


def _keys_unseen() -> bool:
    """fstab names the shared place of the stored drive keys but it is not mounted at this start: no
    stored key can be read, and one stored now would be hidden again at the next start that mounts it."""
    from backend.services import shared_keys

    return shared_keys.mount_missing()


KEYS_UNSEEN = (
    "This machine's stored drive keys are not available at this start: their place on the system disk "
    "did not mount. No key can be stored now. Restart the machine, then try again."
)


def _with_erasable(row: dict[str, Any], pool: Any, adapter: Any) -> dict[str, Any]:
    """Whether "Delete pool and erase its drives" is offered (S29): a host Kiboto manages, and a
    ZFS, Btrfs or mdadm pool, whose own tool names its drives."""
    from backend.hardware.pal import pool_erase

    caps = adapter.get_capabilities()
    row["erasable"] = bool(caps.can_destroy_pools and not caps.is_observer_mode and pool_erase.kind_of(pool))
    # "Replace a drive": a pool Kiboto manages whose own tool rebuilds onto a new drive
    row["replaceable"] = bool(
        caps.can_destroy_pools
        and not caps.is_observer_mode
        and (pool.fs_type in ("zfs", "btrfs") or str(getattr(pool, "pool_type", "") or "").startswith("md_"))
        and not pool.read_only
    )
    row["growable"] = row["replaceable"] and pool.fs_type in ("zfs", "btrfs")  # "Add a drive": not for arrays
    return row


@router.get("/shares", dependencies=[Depends(require_scope("storage:read", "shares:read", "system:view"))])
def get_storage_shares(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """
    Returns network shares (Samba, NFS, WebDAV) with comment, security level,
    cache tiering settings, and live disk usage statistics.
    """
    adapter = get_storage_platform()
    shares = cached_list_shares(adapter)
    observer = adapter.get_capabilities().is_observer_mode
    rows = [s.model_dump() for s in shares]
    from backend.services import folder_zfs_shares
    from backend.services.encrypted_shares import states

    locks = {**states(), **folder_zfs_shares.states()}  # encrypted shared folders: open or locked, and why
    rows = [{**r, "encryption": locks[r["name"]]} if r["name"] in locks else r for r in rows]
    # a share made before the rule that opens people's private folders as one account (FM-25a):
    # said only to those who can fix it; the others never see the warning and can do nothing about it
    if principal.has_scope("shares:manage"):
        opens = {} if observer else _opens_private_folders()
        rows = [{**r, "opens_private": opens.get(r["name"], [])} for r in rows]
        if not observer:
            from backend.services import folder_convert

            rows = folder_convert.on_rows(rows)  # encrypting a folder by copying, open at start (fconv-1)
    return {"platform": adapter.get_platform_type().value, "is_observer_mode": observer, "shares": rows}


def _opens_private_folders() -> dict[str, list[str]]:
    from backend.services import share_homes_fix as share_homes

    try:
        return share_homes.exposing()
    except (OSError, ValueError, RuntimeError) as e:
        logger.debug("[Storage] Private folder check skipped: %s", one_line(e))
        return {}


class SharePrivateFix(BaseModel):
    action: str = Field(..., max_length=16, description="'narrow' (a folder inside the share's own) or 'unforce'")
    path: str = Field(default="", max_length=4096, description="For 'narrow': the folder the share points at now")


@router.post("/shares/{name}/private-fix", dependencies=[Depends(require_scope("shares:manage"))])
def fix_share_private_folders(
    name: str,
    req: SharePrivateFix,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Fixes a share made before the rule that opens people's private folders (FM-25a): point it at
    a folder inside its own that holds none, or stop opening its files as one account."""
    from backend.errors import SaidError
    from backend.services import share_homes_fix as share_homes
    from backend.users_db import log_security_event

    if get_storage_platform().get_capabilities().is_observer_mode:
        raise HTTPException(status_code=403, detail="Shares on this platform are managed by the host.")
    try:
        done = share_homes.fix(name, req.action, req.path)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=f"Share '{one_line(name)}' not found") from e
    except SaidError as e:
        raise ApiError(400, str(e), "invalid_share", text=e.text) from e
    log_security_event(
        "shares.private_fixed",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"share": name, "action": req.action, "path": req.path, "over": done},
    )
    return {"name": name, "action": req.action, "changed": done, "opens_private": share_homes.exposing().get(name, [])}


@router.get("/overview", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_storage_overview() -> dict[str, Any]:
    """
    Returns unified storage overview: pools, shares, platform info, and physical disk inventories.
    """
    from backend.hardware.hal import DiskDiscoveryHAL

    adapter = get_storage_platform()
    pools = cached_list_pools(adapter)
    shares = cached_list_shares(adapter)
    caps = adapter.get_capabilities()

    assigned_devs = set()
    for p in pools:
        for m in getattr(p, "members", []):
            name = (getattr(m, "device", "") or getattr(m, "name", "")).replace("/dev/", "")
            if name:
                assigned_devs.add(name)

    records = DiskDiscoveryHAL.discover_physical_disks()
    all_disks = []
    unassigned = []
    for r in records:
        # a drive with something mounted from it is in use, whether or not a pool here lists it
        is_assigned = r.dev_name in assigned_devs or r.role == "os" or bool(r.mountpoints)
        d_dict = {
            "dev": r.dev_name,
            "name": r.dev_name,
            "size": getattr(r, "size_formatted", getattr(r, "size_human", "0 GB")),
            "size_bytes": r.size_bytes,
            "model": r.model,
            "serial": r.serial,
            "role": r.role,
            "transport": r.transport,
            "assigned": is_assigned,
        }
        all_disks.append(d_dict)
        if not is_assigned:
            unassigned.append(d_dict)

    return {
        "platform": adapter.get_platform_type().value,
        "is_observer_mode": caps.is_observer_mode,
        "is_busy": adapter.is_storage_busy(),
        "pools": [p.model_dump() for p in pools],
        "shares": [s.model_dump() for s in shares],
        "disks": all_disks,
        "unassigned_disks": unassigned,
    }


@router.get("/disks", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_storage_disks() -> dict[str, Any]:
    """Returns detected physical disks discovered via DiskDiscoveryHAL."""
    from backend.hardware.hal import DiskDiscoveryHAL

    records = DiskDiscoveryHAL.discover_physical_disks()
    return {
        "disks": [
            {
                "dev": r.dev_name,
                "name": r.dev_name,
                "size": getattr(r, "size_formatted", getattr(r, "size_human", "0 GB")),
                "size_bytes": r.size_bytes,
                "model": r.model,
                "serial": r.serial,
                "role": r.role,
                "transport": r.transport,
                "hotplug": bool(getattr(r, "hotplug", False)),
            }
            for r in records
        ]
    }


class DriveDetachRequest(BaseModel):
    serial: str = Field(
        ..., min_length=1, max_length=64, description="Exact drive serial number to verify before detach."
    )


class DriveDetachResponse(BaseModel):
    detached: bool = True
    spun_down: bool = False
    dev: str
    serial: str


class DiskRescanResponse(BaseModel):
    hosts_scanned: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    disks: list[dict[str, Any]] = Field(default_factory=list)


@router.post(
    "/disks/rescan",
    response_model=DiskRescanResponse,
    dependencies=[Depends(require_scope("storage:admin"))],
)
def rescan_storage_disks(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> DiskRescanResponse:
    """Triggers a zero-wake SCSI/SATA/SAS bus rescan for newly inserted hot-swap drives."""
    from backend.hardware.hal import DiskDiscoveryHAL
    from backend.hardware.pal import drive_hotswap
    from backend.services.broadcaster import broadcaster
    from backend.users_db import log_security_event

    refuse_unless_person(principal)
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode or not caps.can_destroy_pools:
        raise ApiError(
            403,
            "Drive bus rescan is only available where Kiboto manages storage.",
            "drive_rescan_unsupported",
        )
    from backend import door

    try:
        res = drive_hotswap.rescan()
    except (drive_hotswap.HotswapError, door.DoorError) as e:
        why = e.key if isinstance(e, drive_hotswap.HotswapError) else "door_error"
        msg = e.reason if isinstance(e, drive_hotswap.HotswapError) else str(e)
        log_security_event(
            "storage.disks_rescan",
            "failure",
            actor_id=getattr(principal, "user_id", None),
            actor_username=principal.username,
            actor_ip=client_ip(request),
            details={"why": why},
        )
        status = 503 if why == "door_error" else 502
        raise ApiError(status, msg, f"drive_rescan_{why}") from e
    invalidate_storage_cache()
    records = DiskDiscoveryHAL.discover_physical_disks(force=True)
    added = list(res.get("added") or [])
    if added:
        broadcaster.broadcast_event("disks_changed", {"added": added, "removed": [], "timestamp": time.time()})
    log_security_event(
        "storage.disks_rescan",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"hosts_scanned": res.get("hosts_scanned") or [], "added": added},
    )
    return DiskRescanResponse(
        hosts_scanned=list(res.get("hosts_scanned") or []),
        added=added,
        disks=[
            {
                "dev": r.dev_name,
                "name": r.dev_name,
                "size": getattr(r, "size_formatted", "0 GB"),
                "size_bytes": r.size_bytes,
                "model": r.model,
                "serial": r.serial,
                "role": r.role,
                "transport": r.transport,
                "hotplug": bool(getattr(r, "hotplug", False)),
            }
            for r in records
        ],
    )


@router.post(
    "/disks/{dev}/detach",
    response_model=DriveDetachResponse,
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.drive.detach"))],
)
def detach_storage_disk(
    req: DriveDetachRequest,
    request: Request,
    dev: str = Path(..., pattern=r"^[a-z][a-z0-9]{0,15}$"),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> DriveDetachResponse:
    """Flushes buffers, spins down a rotational drive, and unregisters it via sysfs device/delete."""
    from backend.hardware.pal import drive_hotswap
    from backend.services.broadcaster import broadcaster
    from backend.users_db import log_security_event

    refuse_unless_person(principal)
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode or not caps.can_destroy_pools:
        raise ApiError(
            403,
            "Drive detach is only available where Kiboto manages storage.",
            "drive_detach_unsupported",
        )
    from backend import door

    try:
        done = drive_hotswap.detach(dev, req.serial)
    except (drive_hotswap.HotswapError, door.DoorError) as e:
        why = e.key if isinstance(e, drive_hotswap.HotswapError) else "door_error"
        msg = e.reason if isinstance(e, drive_hotswap.HotswapError) else str(e)
        log_security_event(
            "storage.drive_detach",
            "failure",
            actor_id=getattr(principal, "user_id", None),
            actor_username=principal.username,
            actor_ip=client_ip(request),
            details={"dev": dev, "why": why},
        )
        if why == "not_found":
            raise ApiError(404, msg, "drive_not_found") from e
        if why in ("unsupported_device", "invalid_serial", "invalid_request"):
            raise ApiError(400, msg, f"drive_detach_{why}") from e
        if why == "door_error":
            raise ApiError(503, msg, "drive_detach_door_error") from e
        raise ApiError(409, msg, f"drive_detach_{why}") from e
    invalidate_storage_cache()
    broadcaster.broadcast_event("disks_changed", {"added": [], "removed": [dev], "timestamp": time.time()})
    log_security_event(
        "storage.drive_detach",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"dev": dev, "spun_down": bool(done.get("spun_down"))},
    )
    return DriveDetachResponse(**done)


@router.post("/scrub", dependencies=[Depends(require_scope("storage:admin"))])
def trigger_storage_scrub(req: StorageScrubRequest) -> dict[str, Any]:
    """
    Initiates or monitors non-destructive array parity check or filesystem scrub.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if not caps.can_trigger_scrub:
        raise HTTPException(
            status_code=403,
            detail=f"Storage scrub is disabled on {adapter.get_platform_type().value}.",
        )
    try:
        res = adapter.trigger_scrub(pool_id=req.pool_id, action=req.action)
        invalidate_storage_cache()
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    # a check that did not start is an error, not an answer with "status": "error" under 200 (SET-06)
    if isinstance(res, dict) and res.get("status") in ("error", "unsupported"):
        why = str(res.get("message") or res.get("output") or "The check could not be started.").strip()
        raise HTTPException(status_code=400 if res["status"] == "unsupported" else 502, detail=why)
    return res


@router.get("/schedule", dependencies=[Depends(require_scope("storage:read"))])
def get_storage_schedule_config() -> dict[str, Any]:
    """Retrieves current automated SMART self-test and storage scrub schedule."""
    from backend.services.scheduler import get_smart_schedule

    return get_smart_schedule()


@router.put("/schedule", dependencies=[Depends(require_scope("storage:admin"))])
def update_storage_schedule_config(req: dict[str, Any]) -> dict[str, Any]:
    """Updates automated SMART self-test and storage scrub schedule."""
    from backend.services.scheduler import save_smart_schedule

    return save_smart_schedule(req)


@router.post(
    "/pools",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.create"))],
    response_model=None,  # a dict, or the refusal as its own JSON response
)
def create_storage_pool(
    req: StoragePoolCreateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any] | JSONResponse:
    """
    Creates a new storage pool. In Observer Mode (e.g. Unraid, TrueNAS),
    this operation is strictly rejected to protect host array parity.
    """
    from backend.hardware.disk_safety import check_disks
    from backend.hardware.pal import pool_rules
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_id

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}. "
            "Storage pools and RAID arrays must be managed authoritatively by the host OS.",
        )
    try:
        pool_rules.new_pool_name(req.name or "")
        mountpoint = pool_rules.new_pool_mount(req.mountpoint)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        layout = pool_rules.pool_layout(req.fs_type, req.profile, len(req.disks))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    _zfs_first(req.fs_type)
    if req.confirm_name != req.name:
        raise HTTPException(status_code=400, detail="Type the pool name to confirm that the disks will be erased.")
    user = get_user_by_id(principal.user_id) if principal and principal.user_id else None
    if not user or not verify_password(req.current_password or "", user.get("password_hash", "")):
        raise HTTPException(status_code=403, detail="Current password is incorrect.")

    resolve = getattr(adapter, "_resolve_disk_path", None)
    disks = [resolve(d) if resolve else (d if d.startswith("/") else f"/dev/{d}") for d in req.disks]
    problems = check_disks(disks, allow_erase=req.erase_existing_data) + [
        {"disk": d, "reason": CHECKED} for d in _checked_now(disks)
    ]
    if problems:
        return error_response(
            409,
            "These disks can't be formatted: " + "; ".join(f"{p['disk']}: {p['reason']}" for p in problems),
            error="disks_not_safe",
            problems=problems,
            erasable=all(p.get("erasable") == "true" for p in problems),
        )
    logger.warning(
        "[Storage] Creating pool '%s' (%s) on %s", one_line(req.name), one_line(req.fs_type), one_line(", ".join(disks))
    )
    try:
        made = adapter.create_pool(
            name=req.name,
            fs_type=req.fs_type,
            profile=layout,
            disks=req.disks,
            mountpoint=mountpoint,
            encrypt=req.encrypt,
            auto_unlock=req.auto_unlock,
        )
        invalidate_storage_cache()
        _first_share_on_the_pool(adapter)
        return made
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except RuntimeError as e:
        logger.error(f"[Storage] Pool '{one_line(req.name)}' was not created: {one_line(e)}")
        raise HTTPException(status_code=500, detail=f"The pool was not created: {e}") from e


CHECKED = "the drive is being checked: stop the new-drive check first, or wait for it to finish"


def _checked_now(paths: list[str]) -> list[str]:
    """The drives a new-drive check or a full check works now (OS9-STORAGE-9)."""
    from backend.services import drive_burn_in

    return drive_burn_in.busy_among([p for p in paths if isinstance(p, str)])


def _refuse_checked(paths: list[str]) -> None:
    busy = _checked_now(paths)
    if busy:
        raise HTTPException(status_code=409, detail=f"{busy[0]}: {CHECKED}.")


def _first_share_on_the_pool(adapter: Any) -> None:
    """On a machine set up for Kiboto the first pool gets the shared folder other installs start with."""
    from backend.services import pool_places
    from backend.services.samba_engine import get_samba_engine

    try:
        pool_places.settle()  # people's home folders go on the first pool too
        made = system_disk.default_share_after_pool(adapter, bool(get_samba_engine().list_shares()))
    # the pool is made: the answer carrying its only recovery key must go out (OS9-STORAGE-20)
    except (ValueError, OSError, RuntimeError, LookupError, TypeError, AttributeError) as e:
        logger.warning("[Storage] The first shared folder was not made on the new pool: %s", one_line(e))
        return
    if made:
        logger.info("[Storage] Shared folder %s made on the first pool", made)


class ShareAccessUpdate(BaseModel):
    # Left out = keep what is saved now (the file manager page sends only shares).
    default_level: str | None = None
    role_defaults: dict[str, str] | None = None
    shares: dict[str, dict[str, Any]] = Field(default_factory=dict)


@router.get("/share-access", dependencies=[Depends(require_scope("shares:manage"))])
def get_share_access() -> dict[str, Any]:
    """Who can use which share in the file manager (SEC-10)."""
    from backend.services.share_access import known_shares, load_config, revision

    cfg = load_config()
    return {
        "revision": revision(cfg),
        "default_level": cfg["default_level"],
        "role_defaults": cfg["role_defaults"],
        "levels": ["none", "read", "write"],
        "shares": [
            {"name": sh["name"], "path": sh["path"], **cfg["shares"].get(sh["name"], {"users": {}})}
            for sh in known_shares()
        ],
    }


@router.get("/connect")
def get_connect_address(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The address a computer at home opens the shared folders with (SET-22, Shares 3): the NAS's
    own address on the home network, not the one this page happens to be reached through."""
    from backend.hardware.net.topology import read_ip

    try:
        ip = str(read_ip() or "")
    except (OSError, ValueError, RuntimeError):
        ip = ""
    return {"address": ip}


@router.get("/share-access/who", dependencies=[Depends(require_scope("shares:manage"))])
def get_share_who() -> dict[str, Any]:
    """Who can really open each shared folder: administrators and role defaults included (SET-22)."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services.share_access import who_can_open
    from backend.users_db import list_users

    try:
        platform = str(get_storage_platform().get_platform_type().value)
    except (AttributeError, ValueError, OSError, RuntimeError):
        platform = ""
    return who_can_open(list_users(), platform)


@router.put("/share-access")
def put_share_access(
    req: ShareAccessUpdate,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("shares:manage")),  # noqa: B008
) -> dict[str, Any]:
    from backend.services.share_access import update_config

    try:
        result = update_config(req.model_dump(), request.headers.get("if-match"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if result is None:
        raise HTTPException(status_code=412, detail="Permissions changed. Reopen the folder and try again.")
    current, saved = result
    from backend.services.samba_engine import refresh_access

    refresh_access()  # SMB follows share access (SEC-28)
    _tell_who_was_given(current, saved, principal)
    return saved


def _tell_who_was_given(before: dict[str, Any], after: dict[str, Any], principal: AuthenticatedPrincipal) -> None:
    """Each person newly given a shared folder hears of it (notifcv-b); never stops the change."""
    from backend.services import share_news

    try:
        given = share_news.newly_given(before, after)
        if given:
            share_news.tell(given, principal.username)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        logger.warning("[Storage] the people given a shared folder could not be told", exc_info=True)


SHARE_LEVELS = {"rw": "write", "ro": "read", "deny": "none"}  # the create dialog's words, in share access


@router.post("/shares")
def create_storage_share(
    req: StorageShareCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_scope("shares:manage")),  # noqa: B008
) -> dict[str, Any]:
    """
    Creates a new network share. In Observer Mode (e.g. Unraid, TrueNAS),
    shares must be created via the host WebGUI or configuration files.
    """
    from backend.services import change_record

    change_record.detail(name=req.name)  # Activity: "Added the shared folder Photos"
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}. "
            "Network shares must be configured via host OS to ensure proper Samba driver integration.",
        )
    if req.timemachine and not req.export_smb:
        raise HTTPException(status_code=400, detail="A Time Machine folder is reached over SMB: keep SMB on for it.")
    if req.timemachine and not (req.quota_gb or 0) > 0:
        raise HTTPException(
            status_code=400,
            detail="Give a Time Machine folder a size limit, so the backups cannot fill the storage.",
        )
    from backend.api.encrypted_shares import abandon, finish, ready

    enc = ready(adapter, req, principal.username or "") if req.encrypt else None
    created: dict[str, Any] | None = None
    try:
        created = adapter.create_share(
            name=req.name,
            path=enc["path"] if enc else req.path,
            comment=req.comment,
            security=req.security,
            read_only=req.read_only,
            export_smb=req.export_smb,
            export_nfs=req.export_nfs,
            # a gocryptfs folder's limit is on its encrypted files; a ZFS one is a dataset like any other
            quota_gb=0 if enc and enc.get("engine") != "zfs" else req.quota_gb or 0,
            user_permissions=req.user_permissions or {},
            nfs_squash=req.nfs_squash,
            nfs_anonuid=req.nfs_anonuid,
            nfs_anongid=req.nfs_anongid,
            nfs_sync=req.nfs_sync,
            nfs_clients=nfs_clients_for(req.nfs_clients, req.nfs_allow_everyone),
        )
        invalidate_storage_cache()
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except ValueError as e:
        # a folder outside the allowed places, a reserved name, a bad client list: say which (SET-01),
        # in the reader's language where the refusal says how
        raise ApiError(400, str(e), "invalid_share", text=getattr(e, "text", None)) from e
    finally:
        if created is None:
            abandon(enc)
    made: dict[str, Any] = created if created is not None else {}
    if enc:
        made.update(finish(adapter, enc))
    if req.quota_gb and not req.timemachine:  # the card shows the limit chosen when it was made (B14)
        from backend.services import share_limits

        share_limits.remember(req.name, int(req.quota_gb))
    people = {u: SHARE_LEVELS[p] for u, p in (req.user_permissions or {}).items() if p in SHARE_LEVELS}
    if people:
        from backend.services.samba_engine import refresh_access
        from backend.services.share_access import grant_many

        grant_many(req.name, people)  # Shares R4: the one access list, for the network and Files
        refresh_access()
        _tell_who_was_given({}, {"shares": {req.name: {"users": people}}}, principal)
    if req.timemachine:
        # no default snapshots: Time Machine deletes its own old backups to make room, and a
        # snapshot would keep what it deleted until the pool is full
        _make_time_machine(req.name, int(req.quota_gb or 0))
        return made
    # a snapshot of a gocryptfs folder would hold only its empty, locked place (ZFS snapshots its dataset)
    if enc and enc.get("engine") != "zfs":
        return made
    try:
        from backend.services import snapshot_service

        snapshot_service.ensure_default(req.name)  # snapshots on by default (FEAT-02)
    except Exception as e:
        logger.warning(f"[Storage] No default snapshots for {one_line(req.name)}: {one_line(e)}")
    return made


GIB = 1024**3


def _time_machine_too_big(share: Any, size_gb: int) -> str:
    """Why this Time Machine size limit can't hold on the folder's pool: more than the pool can
    give it, so Time Machine would fill the pool (and every folder and app on it) first. "" when
    it fits, or when the folder's room can't be told."""
    path = str(getattr(share, "path", "") or "")
    if not size_gb or not path or not os.path.isdir(path):
        return ""
    try:
        room = shutil.disk_usage(path).total  # what this folder has used plus what it may still use
    except OSError:
        return ""
    if size_gb * GIB <= room:
        return ""
    most = max(1, int(room // GIB))
    return (
        f"the pool it is on holds about {most} GB, so Time Machine would fill it before reaching "
        f"{size_gb} GB. Give it at most {most} GB"
    )


def _make_time_machine(name: str, size_gb: int) -> None:
    """Marks the share just created as a Time Machine destination and keeps what it was created
    with (its people lists, read-only). The page used to send a second request that replaced them,
    without a size limit, and hid its failure (SET-01)."""
    from backend.services import nas_name
    from backend.services.samba_engine import get_samba_engine

    engine = get_samba_engine()
    share = engine.get_share(name)
    problem = f"The folder {name} is shared, but Time Machine could not be turned on for it"
    if share is None:
        raise HTTPException(status_code=400, detail=f"{problem}.")
    why = _time_machine_too_big(share, size_gb)
    if why:
        raise HTTPException(status_code=400, detail=f"{problem}: {why}.")
    try:
        engine.add_or_update_share(share.model_copy(update={"timemachine": True, "timemachine_quota_gb": size_gb}))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"{problem}: {e}") from e
    nas_name.refresh()  # a Time Machine share is announced to Macs (FEAT-09)


class TimeMachineUpdate(BaseModel):
    size_gb: int = Field(..., ge=0, le=1_000_000, description="The size limit in GB; 0 stops Mac backups to the folder")


@router.get("/time-machine", dependencies=[Depends(require_scope("shares:manage"))])
def get_time_machine_folders() -> dict[str, Any]:
    """Shares R3: the folders Macs back up to, with their size limits, where Kiboto runs the shares."""
    adapter = get_storage_platform()
    if adapter.get_capabilities().is_observer_mode:
        return {"managed": False, "folders": []}
    from backend.services.samba_engine import get_samba_engine

    folders = [
        {"name": s.name, "size_gb": int(s.timemachine_quota_gb or 0)}
        for s in get_samba_engine().list_shares()
        if s.timemachine
    ]
    return {"managed": True, "folders": folders}


@router.put("/shares/{name}/time-machine", dependencies=[Depends(require_scope("shares:manage"))])
def put_time_machine(name: str, req: TimeMachineUpdate) -> dict[str, Any]:
    """Shares R3: changes a folder's Mac-backup size limit, or stops Mac backups to it, keeping every
    other setting of the share (the share route replaces the whole share)."""
    from backend.services import nas_name
    from backend.services.samba_engine import get_samba_engine

    if get_storage_platform().get_capabilities().is_observer_mode:
        raise HTTPException(status_code=403, detail="The host runs the shares here; change Time Machine there.")
    engine = get_samba_engine()
    share = engine.get_share(name)
    if share is None:
        raise HTTPException(status_code=404, detail=f"There is no shared folder {name}.")
    why = _time_machine_too_big(share, req.size_gb)
    if why:
        raise HTTPException(status_code=400, detail=f"The size limit was not changed: {why}.")
    update = (
        {"timemachine": True, "timemachine_quota_gb": req.size_gb}
        if req.size_gb
        else {"timemachine": False, "timemachine_quota_gb": None}
    )
    try:
        engine.add_or_update_share(share.model_copy(update=update))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    nas_name.refresh()  # Macs see the change in the folders they are offered
    return {"name": name, "size_gb": req.size_gb, "timemachine": bool(req.size_gb)}


class ShareCompressionRequest(BaseModel):
    value: str = Field(
        ...,
        pattern=r"^[a-z0-9][a-z0-9-]{0,15}$",
        description="off, lz4, zstd, zstd-fast, gzip (ZFS) or off, zstd, lzo, zlib (btrfs)",
    )


def _share_path(name: str) -> tuple[Any, str]:
    adapter = get_storage_platform()
    for share in adapter.list_shares():
        if share.name == name and share.mountpoint:
            return adapter, share.mountpoint
    raise HTTPException(status_code=404, detail=f"No share named {name}")


def _share_asleep(path: str) -> bool:
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(path))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        ignored("backend.api.storage._share_asleep")
        return False


class ShareLimitRequest(BaseModel):
    limit_gb: int = Field(ge=0, le=1 << 20, description="The size limit in GB (0 = none)")


@router.get("/shares/{name}/limit", dependencies=[Depends(require_scope("storage:read", "shares:manage"))])
def get_share_limit(name: str) -> dict[str, Any]:
    """A shared folder's size limit as chosen (B14)."""
    from backend.services import share_limits

    adapter, _path = _share_path(name)
    return {
        "name": name,
        "limit_gb": share_limits.limit_gb(name),
        "read_only": bool(adapter.get_capabilities().is_observer_mode),
    }


@router.put("/shares/{name}/limit", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
def set_share_limit(name: str, req: ShareLimitRequest) -> dict[str, Any]:
    """Changes a shared folder's size limit (B14): set in its filesystem where it can hold one, else
    kept for Kiboto's own uploads; the answer says which."""
    from backend.services import share_limits

    adapter, path = _share_path(name)
    if adapter.get_capabilities().is_observer_mode or not hasattr(adapter, "set_share_limit"):
        raise HTTPException(
            status_code=403,
            detail=f"Folder limits are managed by {adapter.get_platform_type().value}; change it in its own settings",
        )
    try:
        res = adapter.set_share_limit(path=path, quota_bytes=req.limit_gb * share_limits.GB)
        invalidate_storage_cache()
    except (ValueError, PlatformCapabilityError) as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    share_limits.remember(name, req.limit_gb)
    return {"name": name, "limit_gb": req.limit_gb, **(res or {})}


@router.get("/shares/{name}/compression", dependencies=[Depends(require_scope("storage:read", "shares:manage"))])
def get_share_compression(name: str) -> dict[str, Any]:
    """What compression a share's data uses now, the ratio where the filesystem reports one, and
    what can be chosen (FEAT-15). A sleeping disk is not woken to read a btrfs folder's setting."""
    from backend.hardware import share_compression

    adapter, path = _share_path(name)
    info = share_compression.read(path, asleep=_share_asleep)
    if adapter.get_capabilities().is_observer_mode:
        info["read_only"] = True
        info["reason"] = f"Set compression in {adapter.get_platform_type().value}'s own settings"
    return info


@router.put("/shares/{name}/compression", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
def set_share_compression(name: str, req: ShareCompressionRequest) -> dict[str, Any]:
    """Change a share's compression; it applies to data written from now on (FEAT-15)."""
    from backend.hardware import share_compression

    adapter, path = _share_path(name)
    if adapter.get_capabilities().is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Compression is managed by {adapter.get_platform_type().value}; change it in its own settings",
        )
    try:
        if _compression_through_door():
            from backend import door

            try:
                return dict(door.call("shares.set_compression", name=name, value=req.value))
            except door.DoorError as e:
                raise share_compression.CompressionError(str(e)) from None
        return share_compression.set_value(path, req.value, asleep=_share_asleep)
    except share_compression.CompressionError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


def _compression_through_door() -> bool:
    """On Kiboto OS the web process has no root: the door sets a share's compression (ADR 0006)."""
    from backend import door, runtime

    return runtime.without_root() and door.available()


@router.post("/pools/{pool_id}/rename", dependencies=[Depends(require_scope("storage:admin"))])
def rename_storage_pool(pool_id: PoolId, req: StoragePoolRenameRequest) -> dict[str, Any]:
    """
    Renames an existing storage pool (OpenZFS or Btrfs) and creates an atomic
    backwards-compatibility symlink to preserve Docker container volume mounts.
    Forbidden in Observer Mode.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}. "
            "Storage pools and array identifiers must be managed authoritatively by the host OS.",
        )
    try:
        res = adapter.rename_pool(pool_id=pool_id, new_name=req.new_name)
        invalidate_storage_cache()
        return res
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:  # the rename did not happen: say why (a 500 hides its reason)
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/pools/{pool_id}",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.delete"))],
)
def delete_storage_pool(pool_id: PoolId) -> dict[str, Any]:
    """
    Destroys/unmounts a storage pool. Forbidden in Observer Mode.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}.",
        )
    try:
        res = adapter.destroy_pool(pool_id=pool_id)
        invalidate_storage_cache()
        return res
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


class DriveReplaceRequest(BaseModel):
    old: str = Field(..., min_length=1, max_length=256)
    new: str = Field(..., min_length=1, max_length=256)
    key: str = Field(default="", max_length=128, description="An encrypted pool's recovery key (B3-10)")


@router.get("/pools/{pool_id}/replace", dependencies=[Depends(require_scope("storage:admin"))])
def get_drive_replace_plan(pool_id: PoolId) -> dict[str, Any]:
    """Whether the pool can rebuild onto a new drive, its drives, the empty drives that fit, and a
    rebuild that is running now."""
    from backend.services import edition_features, spare_copy

    try:
        plan = get_storage_platform().replace_plan(pool_id)
        copying = spare_copy.running_for(pool_id)  # a failing drive copied to a spare is this same rebuild
        return {
            **plan,
            "edition": edition_features.state("drive_replace"),
            **({"spare_copy": copying} if copying else {}),
        }
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post(
    "/pools/{pool_id}/replace",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.drive.replace"))],
)
def replace_pool_drive(
    pool_id: PoolId,
    req: DriveReplaceRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Starts rebuilding one of the pool's drives onto an empty one. Nothing is erased: the new drive
    must hold nothing, and the pool's own tool refuses one that is too small."""
    _refuse_checked([req.new])
    try:
        res = (
            get_storage_platform().replace_drive(pool_id, req.old, req.new, key=req.key.strip())
            if req.key.strip()
            else get_storage_platform().replace_drive(pool_id, req.old, req.new)
        )
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    if not res.get("started"):
        raise HTTPException(status_code=409, detail=str(res.get("message") or "The drive could not be replaced."))
    _tell_when_rebuilt(pool_id, res.get("new") or req.new)
    from backend.users_db import log_security_event

    log_security_event(
        "storage.drive_replace",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "old": res.get("old", ""), "new": res.get("new", "")},
    )
    return res


def _tell_when_rebuilt(pool_id: str, expected: str) -> None:
    """One notification when the new drive is filled (drive_replace.tell_when_rebuilt)."""
    from backend.hardware.pal import drive_replace
    from backend.services.notifications import alert_text, send_notification

    def tell(pool: str) -> None:
        send_notification(
            "Drive replaced",
            f"The new drive of {pool} is filled: the pool keeps its copies again. The old drive can come out.",
            level="info",
            event_type="storage",
            dedup_key=f"rebuilt-{pool}",
            text=alert_text("rebuild_done", pool=pool),
        )

    drive_replace.tell_when_rebuilt(
        pool_id, lambda: get_storage_platform().replace_plan(pool_id), tell, expected=expected
    )


def resume_pool_changes() -> None:
    """Resume verification, never reissue a drive command after a restart."""
    from backend.hardware.pal import pool_registry

    for row in pool_registry.load():
        if row.get("pending_change") and not row.get("ejected"):
            _tell_when_rebuilt(row["name"], "")


class DriveEraseRequest(BaseModel):
    path: str = Field(..., min_length=6, max_length=128)
    confirm: str = Field(..., min_length=1, max_length=128)


@router.post(
    "/drives/erase",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.drive.erase"))],
)
def erase_drive(
    req: DriveEraseRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Erases a used drive so it can replace one of a pool's drives. Only a drive nothing uses (not
    mounted, in no pool, array or LVM, not swap), and only with its serial number typed."""
    try:
        res = get_storage_platform().erase_drive(req.path, req.confirm)
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    if not res.get("erased"):
        raise HTTPException(status_code=409, detail=str(res.get("message") or "The drive was not erased."))
    from backend.users_db import log_security_event

    log_security_event(
        "storage.drive_erase",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"path": req.path},
    )
    return res


class PoolGrowRequest(BaseModel):
    way: str = Field(..., min_length=1, max_length=32)
    to: str = Field(default="", max_length=256)
    drives: list[str] = Field(..., min_length=1, max_length=2)


@router.get("/pools/{pool_id}/grow", dependencies=[Depends(require_scope("storage:admin"))])
def get_pool_grow_plan(pool_id: PoolId) -> dict[str, Any]:
    """The ways the pool can take another drive, the empty drives, and copying that runs now."""
    try:
        return get_storage_platform().grow_plan(pool_id)
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post(
    "/pools/{pool_id}/grow",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.grow"))],
)
def grow_pool(
    pool_id: PoolId,
    req: PoolGrowRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Adds empty drives to the pool with its own tool. Nothing is erased: the drives must hold nothing."""
    _refuse_checked(list(req.drives or []))
    try:
        res = get_storage_platform().grow_pool(pool_id, req.way, req.to, req.drives)
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    if res.get("started") and res.get("way") == "mirror" and res.get("profile") == "single":
        _tell_when_rebuilt(pool_id, "")
    if not res.get("started"):
        raise HTTPException(status_code=409, detail=str(res.get("message") or "The drive could not be added."))
    from backend.users_db import log_security_event

    log_security_event(
        "storage.pool_grow",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "way": res.get("way", ""), "added": res.get("added", [])},
    )
    return res


class PoolEraseRequest(BaseModel):
    confirm_name: str = ""
    current_password: str = ""


def _erase_guard(pool_id: str, req: PoolEraseRequest, principal: AuthenticatedPrincipal) -> Any:
    """The typed name and the password, as for creating a pool; then the platform decides."""
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_username

    if req.confirm_name != pool_id:
        raise HTTPException(status_code=400, detail="Type the pool's name to delete it.")
    user = get_user_by_username(principal.username)
    if not user or not verify_password(req.current_password or "", user.get("password_hash", "")):
        raise HTTPException(status_code=403, detail="Your password was not right.")
    return get_storage_platform()


@router.get("/pools/{pool_id}/erase-plan", dependencies=[Depends(require_scope("storage:admin"))])
def get_pool_erase_plan(pool_id: PoolId) -> Any:
    """Which drives "Delete pool and erase its drives" would erase, each confirmed on disk (S29).
    While a snapshot on the pool holds a compliance lock the erase is refused (409 pool_locked,
    naming each and its date); governance locks come with the plan, for the dialog to warn
    (WORM-ERASE)."""
    adapter = get_storage_platform()
    try:
        plan = adapter.erase_plan(pool_id)
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    held = [x for x in plan.get("locks") or [] if x.get("mode") == "compliance"]
    if held:
        names = ", ".join(str(x["name"]) for x in held)
        return error_response(
            409,
            f"{plan.get('name') or pool_id} can't be erased while snapshots on it hold a compliance lock: {names}.",
            error="pool_locked",
            locks=held,
        )
    root = str(plan.get("mountpoint") or "").rstrip("/")
    shares = [sh.name for sh in adapter.list_shares() if root and _under(str(sh.mountpoint or ""), root)]
    return {**plan, "shares": shares}


def _under(path: str, root: str) -> bool:
    """`path` is `root` or inside it: /mnt/tank2 is not inside /mnt/tank (OS9-STORAGE-25)."""
    return path == root or path.startswith(root + "/")


@router.post(
    "/pools/{pool_id}/erase",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.erase"))],
)
def erase_storage_pool(
    pool_id: PoolId, req: PoolEraseRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Deletes the pool and erases its drives: only drives its own tool lists and whose labels carry
    its id; one that cannot be confirmed refuses the whole erase (S29)."""
    adapter = _erase_guard(pool_id, req, principal)
    try:
        done = adapter.erase_pool(pool_id)
        invalidate_storage_cache()
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    from backend.services import places_gone

    places_gone.repair("erase")  # places and home folders that named it wait for the next pool
    _samba_follows_pools()
    return done


def _samba_follows_pools() -> None:
    """A pool erased, exported or taken in: Samba's settings are written again, so no share names a
    folder of a pool that is gone, and the shares of one that came back are served again."""
    from backend.services.samba_engine import refresh_access

    refresh_access()


@router.post(
    "/pools/{pool_id}/export",
    dependencies=[Depends(require_scope("storage:admin"))],
)
def export_storage_pool(pool_id: PoolId, req: StoragePoolExportRequest = StoragePoolExportRequest()) -> Any:  # noqa: B008
    """
    Flushes the write cache and exports/unmounts a storage pool for safe physical detachment.
    While programs hold files on it: 409 pool_in_use with each one's name and number. With force
    and the numbers the administrator agreed to, those are stopped first (Kiboto's own services
    cleanly, others TERM then KILL after 10 s); never the system, a kernel task or Kiboto itself.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if not caps.can_export_pools:
        raise HTTPException(
            status_code=403,
            detail=f"Pool export is disabled on {adapter.get_platform_type().value} in Observer Mode.",
        )
    try:
        done = adapter.export_pool(pool_id=pool_id, force=req.force, pids=list(req.pids) if req.force else [])
        invalidate_storage_cache()
        if isinstance(done, dict) and done.get("status") == "in_use":
            return error_response(
                409, str(done.get("message") or ""), error="pool_in_use", holders=done.get("holders") or []
            )
        _samba_follows_pools()
        return done
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[StorageAPI] Error exporting pool '{one_line(pool_id)}': {one_line(e)}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post(
    "/pools/{pool_id}/allow-changes",
    dependencies=[Depends(require_scope("storage:admin"))],
)
def allow_pool_changes(pool_id: PoolId, req: PoolAllowChangesRequest = PoolAllowChangesRequest()) -> Any:  # noqa: B008
    """Opens for writing a pool that was imported read-only; it is then one of this system's pools.
    A pool with file systems that would mount outside its own folder in the storage folder is left
    as it is until the person agrees to move them (409 mountpoints_outside lists them; then again
    with rewrite_mountpoints, STORAGE-3)."""
    adapter = get_storage_platform()
    allow = getattr(adapter, "allow_changes", None)
    if allow is None or adapter.get_capabilities().is_observer_mode:
        raise HTTPException(status_code=403, detail=f"Not available on {adapter.get_platform_type().value}.")
    try:
        done = allow(pool_id, rewrite=req.rewrite_mountpoints)
        if isinstance(done, dict) and done.get("status") == "asks":
            where = ", ".join(f"{o['dataset']} ({o['mountpoint']})" for o in done.get("outside") or [])
            return error_response(
                409,
                f"These file systems would mount outside {done.get('folder')}: {where}.",
                error="mountpoints_outside",
                folder=done.get("folder"),
                outside=done.get("outside") or [],
            )
        return {
            "status": str(done.get("status") or "") if isinstance(done, dict) else "",
            "pool_id": str(done.get("pool_id") or pool_id) if isinstance(done, dict) else pool_id,
        }
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get(
    "/pools/discover",
    dependencies=[Depends(require_scope("storage:admin", "storage:read"))],
)
def discover_external_storage_pools() -> dict[str, Any]:
    """
    Discovers unimported or detachable external storage pools (e.g. USB/Thunderbolt DAS).
    """
    if _in_container():
        return {"status": "ok", "discovered_pools": [], "available": False}
    adapter = get_storage_platform()
    try:
        discovered = adapter.discover_external_pools()
        return {"status": "ok", "discovered_pools": discovered, "available": True}
    except Exception as e:
        logger.warning(f"[StorageAPI] Error discovering external pools: {e}")
        return {"status": "ok", "discovered_pools": []}


@router.post(
    "/pools/import",
    dependencies=[Depends(require_scope("storage:admin"))],
)
def import_storage_pool(req: StoragePoolImportRequest) -> dict[str, Any]:
    """
    Imports an external storage pool into the platform.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if not caps.can_import_pools:
        raise HTTPException(
            status_code=403,
            detail=f"Pool import is disabled on {adapter.get_platform_type().value} in Observer Mode.",
        )
    more: dict[str, Any] = {k: v for k, v in (("guid", req.guid), ("force", req.force)) if v}
    _zfs_first(req.fs_type)
    try:
        done = adapter.import_pool(pool_id=req.pool_id, fs_type=req.fs_type, target_mount=req.target_mount, **more)
        invalidate_storage_cache()
        if isinstance(done, dict) and done.get("status") == "error":
            # nothing was taken in (the mount by its label failed): an error, not a 200 the page read as done
            raise ApiError(422, str(done.get("message") or "The pool could not be mounted."), "pool_mount_failed")
        from backend.services import moved_in, offsite_backup

        moved_in.fit_if_pending(also=offsite_backup.refit_paths)  # settings from another install wait for it
        _samba_follows_pools()
        keys = ("status", "pool_id", "fs_type", "mountpoint", "read_only", "encrypted", "locked", "message")
        return {k: done[k] for k in keys if k in done} if isinstance(done, dict) else {"status": "imported"}
    except ApiError:
        raise
    except PoolUsedElsewhere as e:
        raise ApiError(409, str(e), "pool_used_elsewhere", text=said("pool_used_elsewhere", pool=req.pool_id)) from e
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:  # no such pool on the drives attached: the name asked for, not a fault here
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[StorageAPI] Error importing pool '{one_line(req.pool_id)}': {one_line(e)}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/shares/{name}",
    dependencies=[Depends(require_scope("shares:manage")), Depends(require_confirmation("share.delete"))],
)
def delete_storage_share(name: str) -> dict[str, Any]:
    """
    Deletes a network share configuration. Forbidden in Observer Mode.
    """
    from backend.services import change_record

    change_record.detail(name=name)
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}.",
        )
    from backend.services import encrypted_shares, folder_zfs_shares

    try:
        encrypted_shares.refuse_while_open(name)
        folder_zfs_shares.refuse_while_open(name)
    except ValueError as e:
        raise ApiError(409, str(e), "encshare_open") from e
    try:
        done = adapter.delete_share(name=name)
        invalidate_storage_cache()
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    from backend.services import share_access, share_limits, snapshot_service

    encrypted_shares.forget(name)  # its encrypted files and key box stay beside its folder
    folder_zfs_shares.forget(name)  # its dataset stays in the pool, encrypted, with its key box

    # its levels, its limit and its snapshot schedule go with it: a new share of the same name
    # starts with no one's (B18), and no schedule fails every hour. Its folder, its files and their
    # snapshots stay, as they always did.
    share_limits.forget(name)
    snapshot_service.delete_schedule(name)
    if share_access.forget_share(name):
        from backend.services.samba_engine import refresh_access

        refresh_access()
    return done


@router.get("/pools/{pool_id}/snapshots", dependencies=[Depends(require_scope("storage:read", "storage:admin"))])
def list_storage_snapshots(pool_id: PoolId) -> list[dict[str, Any]]:
    """
    Lists filesystem subvolume snapshots for a storage pool.
    """
    adapter = get_storage_platform()
    return adapter.list_snapshots(pool_id=pool_id)


@router.post("/pools/{pool_id}/snapshots", dependencies=[Depends(require_scope("storage:admin"))])
def create_storage_snapshot(
    pool_id: PoolId,
    req: StorageSnapshotCreateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """
    Creates an atomic Btrfs subvolume snapshot. Forbidden in Observer Mode. Without a lock asked
    for, the folder's and its pool's "Lock new snapshots for" apply (time-locked snapshots).
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}.",
        )
    lock = _asked_lock(adapter, pool_id, req, principal)
    try:
        res = adapter.create_snapshot(
            pool_id=pool_id,
            subvol_name=req.subvolume,
            snapshot_name=req.snapshot_name,
            readonly=req.readonly,
            **lock,
        )
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    if res.get("status") == "error":  # nothing was made, so this is not a 200
        why = str(res.get("output") or "").strip()[:300]
        raise HTTPException(status_code=409, detail=why or "The snapshot could not be made.")
    return res


def _asked_lock(
    adapter: Any, pool_id: str, req: StorageSnapshotCreateRequest, principal: AuthenticatedPrincipal
) -> dict[str, Any]:
    """The lock a snapshot taken here gets: the one asked for, else the folder's and its pool's
    setting. A lock nobody can lift (compliance) is asked for only by a person signed in, never an
    API key, and for 90 days at most."""
    if req.worm_mode is None:
        from backend.services import snapshot_service

        return snapshot_service.lock_for_new(adapter, pool_id, req.subvolume)
    if req.worm_mode not in worm_locks.MODES:
        raise HTTPException(status_code=400, detail="A lock is 'compliance' or 'governance'.")
    if req.worm_mode == "compliance":
        refuse_unless_person(principal)
        if (req.retention_days or 30) > worm_locks.MAX_COMPLIANCE_DAYS:
            raise HTTPException(status_code=400, detail="A time lock lasts 90 days at most.")
    return {"worm_mode": req.worm_mode, "retention_days": req.retention_days}


@router.delete(
    "/pools/{pool_id}/snapshots/{snapshot_name}",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.snapshot.delete"))],
)
def delete_storage_snapshot(pool_id: PoolId, snapshot_name: str) -> dict[str, Any]:
    """
    Deletes a Btrfs subvolume snapshot. Forbidden in Observer Mode or if WORM locked.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}.",
        )
    try:
        single_name(snapshot_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        res = adapter.delete_snapshot(pool_id=pool_id, snapshot_name=snapshot_name)
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    if res.get("status") == "error":  # nothing was deleted, so this is not a 200
        raise HTTPException(status_code=409, detail=res.get("message") or "The snapshot could not be deleted.")
    return res


@router.post("/pools/{pool_id}/snapshots/break-glass-delete", dependencies=[Depends(require_scope("storage:admin"))])
def break_glass_delete_snapshot(pool_id: PoolId, req: StorageSnapshotBreakGlassDeleteRequest) -> dict[str, Any]:
    """
    Overrides Governance-mode WORM lock to delete a snapshot with mandatory audit logging.
    Forbidden for Compliance-mode WORM locks before retention expiry.
    """
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden in Observer Mode on {adapter.get_platform_type().value}.",
        )
    try:
        res = adapter.delete_snapshot(
            pool_id=pool_id,
            snapshot_name=req.snapshot_name,
            break_glass=True,
            reason=req.reason,
        )
    except PlatformCapabilityError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    if res.get("status") == "error":  # nothing was deleted, so this is not a 200
        raise HTTPException(status_code=409, detail=res.get("message") or "The snapshot could not be deleted.")
    return res


class SmartScheduleUpdateRequest(BaseModel):
    enabled: bool | None = None
    short_test_interval: str | None = None
    short_test_day: int | None = None
    short_test_hour: int | None = None
    extended_test_interval: str | None = None
    extended_test_day: int | None = None
    extended_test_hour: int | None = None
    skip_if_standby: bool | None = None


@router.get("/smart/schedule", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_smart_test_schedule() -> dict[str, Any]:
    """
    Returns current SMART test schedule, intervals, and last execution timestamps, plus
    short_test_when / extended_test_when: {every, day, day_kind ("weekday" 0 = Monday .. 6 =
    Sunday, "month_day" 1-28, or null), hour}.
    """
    from backend.services.scheduler import get_smart_schedule, schedule_view

    return schedule_view(get_smart_schedule())


@router.post("/smart/schedule", dependencies=[Depends(require_scope("storage:admin"))])
def update_smart_test_schedule(req: SmartScheduleUpdateRequest) -> dict[str, Any]:
    """
    Configures automated Short and Extended SMART test schedules. Sleeping drives are never woken
    for them: skip_if_standby is always true, and asking for false answers 400
    {"code": "skip_if_standby_required"}.
    """
    from backend.services.scheduler import save_smart_schedule, schedule_view

    if req.skip_if_standby is False:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "skip_if_standby_required",
                "message": "Automatic self-tests never wake a sleeping drive; this cannot be turned off.",
            },
        )
    payload = {k: v for k, v in req.model_dump().items() if v is not None}
    return schedule_view(save_smart_schedule(payload))


@router.get("/damaged-files", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_damaged_files() -> dict[str, Any]:
    """The files the last check (scrub) found damaged, per pool, as ZFS names them. Empty when
    nothing is damaged or the pools cannot be read."""
    from backend.services import pool_alerts

    return {"pools": pool_alerts.damaged_files()}


@router.get("/smart/failure-predictions", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_smart_failure_predictions() -> list[dict[str, Any]]:
    """
    Every drive's failure outlook, from its Drive Health verdict and how drives with the same
    counters fared in Backblaze's fleet (the separate trend-line estimate is retired; the
    answer keeps its shape).
    """
    from backend.drive_prediction import prediction
    from backend.hardware.disks import _discover_disks

    disks = _discover_disks()
    predictions = []
    for d in disks:
        dev_name = d.get("dev", "")
        if dev_name:
            v_data = prediction(dev_name)
            v_data["model"] = d.get("model", "")
            v_data["serial"] = d.get("serial", "")
            v_data["type"] = d.get("type", "hdd")
            v_data["status"] = d.get("status", "OK")
            predictions.append(v_data)
    return predictions


@router.get("/unraid-api/status", dependencies=[Depends(require_scope("storage:read", "system:view"))])
async def unraid_api_status() -> dict[str, Any]:
    """Array, disks, shares and parity check from the Unraid API (the API link, D5)."""
    from backend.services import unraid_api

    if not unraid_api.configured():
        raise HTTPException(status_code=404, detail="Unraid API not configured (UNRAID_API_URL, UNRAID_API_KEY)")
    try:
        return await asyncio.to_thread(unraid_api.status)
    except unraid_api.UnraidApiError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


# --- where a share's space goes (storage analyzer) --------------------------------------------


class AnalyzeIn(BaseModel):
    share: str = Field(..., min_length=1, max_length=128)


def _share_root(name: str) -> str | None:
    for share in get_storage_platform().list_shares():
        if share.name == name and share.mountpoint and os.path.isdir(share.mountpoint):
            return share.mountpoint
    return None


@router.post("/analysis", dependencies=[Depends(require_scope("storage:admin"))])
def start_storage_analysis(
    req: AnalyzeIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts adding up where a share's space goes (a job; it reads the share's folder listing)."""
    from backend.services import storage_analyzer

    root = _share_root(req.share)
    if not root:
        raise HTTPException(status_code=404, detail="No such share")
    try:
        job_id = storage_analyzer.start(req.share, root, owner=principal.username or None)
    except RuntimeError:
        raise HTTPException(status_code=409, detail="That share is being analysed already") from None
    return {"share": req.share, "job_id": job_id}


@router.get("/analysis/{share}", dependencies=[Depends(require_scope("storage:admin"))])
def get_storage_analysis(share: Annotated[str, Path(min_length=1, max_length=128)]) -> dict[str, Any]:
    """The last analysis of a share (none yet: result is null), and whether one is running."""
    from backend.services import storage_analyzer

    return {"share": share, "running": storage_analyzer.running(share), "result": storage_analyzer.last_result(share)}


class StoragePoolUnlockRequest(BaseModel):
    recovery_key: str = Field(default="", max_length=256)
    remember: bool = False
    use_saved: bool = False


class StoragePoolRotateKeyRequest(BaseModel):
    current_password: str = Field(default="", max_length=256)
    current_key: str = Field(default="", max_length=256)


class StoragePoolConfirmKeyRequest(BaseModel):
    recovery_key: str = Field(default="", max_length=256)


class StoragePoolAutoUnlockRequest(BaseModel):
    enabled: bool
    recovery_key: str = Field(default="", max_length=256)
    current_password: str = Field(default="", max_length=256)
    strict_pcr7: bool = False
    recovery_key_confirmed: bool = False


def _require_manageable_pool_adapter():
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if caps.is_observer_mode or not caps.can_create_pools:
        raise HTTPException(
            status_code=403,
            detail=f"Pool encryption is not managed by Kiboto on {adapter.get_platform_type().value}.",
        )
    return adapter


def _check_admin_password(principal: AuthenticatedPrincipal, password: str) -> None:
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_id

    user = get_user_by_id(principal.user_id) if principal and principal.user_id else None
    if not user or not verify_password(password or "", user.get("password_hash", "")):
        raise HTTPException(status_code=403, detail="Current password is incorrect.")


@router.post("/pools/{pool_id}/unlock", dependencies=[Depends(require_scope("storage:admin"))])
def unlock_storage_pool(pool_id: PoolId, req: StoragePoolUnlockRequest) -> dict[str, Any]:
    """Unlocks an encrypted ZFS storage pool using its recovery key or saved TPM credential."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    if req.remember and not req.use_saved and _keys_unseen():
        raise HTTPException(status_code=409, detail=KEYS_UNSEEN)
    try:
        return pool_encryption.unlock_pool(
            pool_id,
            recovery_key=req.recovery_key,
            remember=req.remember,
            use_saved=req.use_saved,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Unlock pool failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not unlock the storage pool.") from e


@router.post(
    "/pools/{pool_id}/lock",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.lock"))],
)
def lock_storage_pool(pool_id: PoolId) -> dict[str, Any]:
    """Unmounts an encrypted ZFS storage pool and unloads its encryption key."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    try:
        return pool_encryption.lock_pool(pool_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


SEALED_TO = ("chip+pcr7", "chip", "disk")  # pool_encryption.seal_key's answers


def _pending_answer(pool_id: str, res: Any) -> dict[str, Any]:
    """Only the fields the page shows, each in its known form: nothing else the root service's answer
    carries (an error's words, say) reaches the browser; what does not fit is logged, not shown."""
    from backend import machine_key

    got = res if isinstance(res, dict) else {}
    key = machine_key.tidy(str(got.get("recovery_key") or ""))
    if got.get("status") != "pending" or not key:
        logger.error("[StorageAPI] Rotate pool key: unexpected answer for %s", pool_id)
        raise RuntimeError("the root service's answer was not a new key")
    return {
        "status": "pending",
        "pool_id": pool_id,
        "recovery_key": key,
        "expires_at": float(got.get("expires_at") or 0),
    }


def _confirmed_answer(pool_id: str, res: Any) -> dict[str, Any]:
    got = res if isinstance(res, dict) else {}
    if got.get("status") != "rotated":
        logger.error("[StorageAPI] Confirm pool key: unexpected answer for %s", pool_id)
        raise RuntimeError("the root service's answer was not a confirmed key")
    sealed = str(got.get("sealed_to") or "")
    answer: dict[str, Any] = {
        "status": "rotated",
        "pool_id": pool_id,
        "auto_unlock": bool(got.get("auto_unlock")),
        "sealed_to": sealed if sealed in SEALED_TO else "",
    }
    if got.get("auto_unlock_failed"):
        answer["auto_unlock_failed"] = True
    if got.get("box_failed"):  # the machine's recovery key would not open the pool (OS9-STORAGE-16)
        answer["box_failed"] = True
    return answer


@router.post(
    "/pools/{pool_id}/rotate-key",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.rotate_key"))],
)
def rotate_storage_pool_key(
    pool_id: PoolId,
    req: StoragePoolRotateKeyRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Step 1 of a key rotation: a new recovery key for an unlocked encrypted pool, returned once.
    The old key keeps working until the new one is confirmed (rotate-key/confirm) within a day."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    _check_admin_password(principal, req.current_password)
    try:
        res = (
            pool_encryption.rotate_key(pool_id, current_key=req.current_key)
            if req.current_key
            else pool_encryption.rotate_key(pool_id)
        )
        return _pending_answer(pool_id, res)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Rotate pool key failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not rotate the pool recovery key.") from e


@router.post("/pools/{pool_id}/rotate-key/confirm", dependencies=[Depends(require_scope("storage:admin"))])
def confirm_storage_pool_key(pool_id: PoolId, req: StoragePoolConfirmKeyRequest) -> dict[str, Any]:
    """Step 2: the new key typed back; only then does the old key stop working. 400 for a key that
    is not the new one, 410 when no new key waits (confirmed, cancelled, or not confirmed in time)."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    try:
        return _confirmed_answer(pool_id, pool_encryption.confirm_key(pool_id, req.recovery_key))
    except FileNotFoundError as e:
        raise HTTPException(status_code=410, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Confirm pool key failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not confirm the new recovery key.") from e


@router.post("/pools/{pool_id}/rotate-key/cancel", dependencies=[Depends(require_scope("storage:admin"))])
def cancel_storage_pool_key(pool_id: PoolId) -> dict[str, Any]:
    """Drops a new key that waits to be confirmed; the old key stays the pool's key."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    try:
        pool_encryption.cancel_key(pool_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Cancel pool key failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not cancel the new recovery key.") from e
    return {"status": "cancelled", "pool_id": pool_id}


@router.put("/pools/{pool_id}/auto-unlock", dependencies=[Depends(require_scope("storage:admin"))])
def set_storage_pool_auto_unlock(
    pool_id: PoolId,
    req: StoragePoolAutoUnlockRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Enables or disables machine/TPM auto-unlock for an encrypted ZFS pool."""
    from backend.hardware.pal import pool_encryption

    _require_manageable_pool_adapter()
    _check_admin_password(principal, req.current_password)
    if req.enabled and _keys_unseen():
        raise HTTPException(status_code=409, detail=KEYS_UNSEEN)
    try:
        if req.strict_pcr7 or req.recovery_key_confirmed:
            return pool_encryption.set_auto_unlock(
                pool_id,
                enabled=req.enabled,
                recovery_key=req.recovery_key,
                strict_pcr7=req.strict_pcr7,
                recovery_key_confirmed=req.recovery_key_confirmed,
            )
        return pool_encryption.set_auto_unlock(pool_id, enabled=req.enabled, recovery_key=req.recovery_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Update pool auto-unlock failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not update pool auto-unlock.") from e


class ZfsAuxAddRequest(BaseModel):
    role: str = Field(..., pattern=r"^(cache|log|spare)$")
    drives: list[str] = Field(..., min_length=1, max_length=4)


class ZfsAuxRemoveRequest(BaseModel):
    device: str = Field(..., min_length=1, max_length=256)


@router.get("/pools/{pool_id}/aux-vdevs", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_aux_vdevs(pool_id: PoolId) -> dict[str, Any]:
    """Lists ZFS cache (L2ARC), write log (SLOG), and hot spare drives plus eligible empty drives."""
    from backend.hardware.pal import zfs_aux

    _require_manageable_pool_adapter()
    try:
        return zfs_aux.plan(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read ZFS aux vdevs failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read ZFS auxiliary drives.") from e


@router.post(
    "/pools/{pool_id}/aux-vdevs",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.aux_add"))],
)
def add_zfs_aux_vdev(
    pool_id: PoolId,
    req: ZfsAuxAddRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Adds empty drive(s) as a ZFS read cache (L2ARC), sync write log (SLOG), or hot spare."""
    from backend.hardware.pal import zfs_aux
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_aux.add(pool_id, req.role, req.drives)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    log_security_event(
        "storage.pool_aux_add",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "role": req.role, "drives": res.get("drives", [])},
    )
    return res


@router.post(
    "/pools/{pool_id}/aux-vdevs/remove",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.aux_remove"))],
)
def remove_zfs_aux_vdev(
    pool_id: PoolId,
    req: ZfsAuxRemoveRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Removes a ZFS read cache (L2ARC), sync write log (SLOG), or hot spare device from a pool."""
    from backend.hardware.pal import zfs_aux
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_aux.remove(pool_id, req.device)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    log_security_event(
        "storage.pool_aux_remove",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "role": res.get("role", ""), "device": res.get("device", "")},
    )
    return res


class ZfsMember(BaseModel):
    kind: str
    name: str
    id: str
    needs_zfs: bool = True


class ZfsAddStatus(BaseModel):
    managed: bool
    ready: bool
    installed: bool | None = None
    loaded: bool | None = None
    busy: bool | None = None
    state: str | None = None
    step: str | None = None
    done_steps: list[str] | None = None
    percent: float | None = None
    error: str | None = None
    secure_boot: str | None = None
    waiting: list[str] | None = None
    members: list[ZfsMember] | None = None


ZFS_NEEDED = "zfs_needed"


def _zfs_first(fs_type: str) -> None:
    """Kiboto OS adds ZFS when it is first needed (ADR 0027): a ZFS pool is made or imported only
    once it is there (409 zfs_needed: the page adds it, then asks again)."""
    from backend.services import zfs_add

    if fs_type == "zfs" and not zfs_add.ready():
        raise ApiError(409, "ZFS is not on this machine yet: add it first, then try again.", ZFS_NEEDED)


@router.get(
    "/zfs",
    response_model=ZfsAddStatus,
    response_model_exclude_none=True,
    dependencies=[Depends(require_scope("storage:read", "system:view"))],
)
async def get_zfs_status(drives: bool = Query(default=False)) -> dict[str, Any]:
    """Kiboto OS: whether ZFS is on this machine, or being added (`state`: ready, adding, restart,
    failed, absent; the step and how far), and while it is not, the ZFS pools in Kiboto's list
    (`waiting`) and, with `drives`, those seen on the drives by their type (`members`; nothing is
    opened, no drive is woken). Kiboto Companion: `managed: false`, `ready: true` (the host's ZFS)."""
    from backend.services import zfs_add

    return await asyncio.to_thread(zfs_add.status, None, drives)


@router.post(
    "/zfs",
    response_model=ZfsAddStatus,
    response_model_exclude_none=True,
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_scope("system:config"))],
)
async def add_zfs(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Kiboto OS: adds ZFS (Debian's zfs-dkms, built for the running kernel, and its tools) in a job
    of its own through the host door's `packages.zfs`, which takes no argument. Administrators only.
    Refused while a Kiboto update or other package work runs. With Secure Boot on it ends asking for
    a restart with the firmware's key screen. Nothing happens when ZFS is there. Written to the
    security log."""
    from backend import runtime
    from backend.services import zfs_add
    from backend.users_db import log_security_event

    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="ZFS belongs to the system Kiboto runs on.")
    try:
        started = await asyncio.to_thread(zfs_add.start)
    except ValueError as e:  # a Kiboto update or other package work runs, or a start from a copy
        raise ApiError(409, str(e), "conflict", text=getattr(e, "text", None)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    if started == "started":
        log_security_event(
            "storage.zfs_add",
            "success",
            actor_id=getattr(principal, "user_id", None),
            actor_username=principal.username,
            actor_ip=client_ip(request),
        )
    return await asyncio.to_thread(zfs_add.status)


class ZfsArcUpdateRequest(BaseModel):
    max_bytes: int = Field(..., ge=0)


@router.get("/zfs/arc", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_arc() -> dict[str, Any]:
    """Returns live OpenZFS ARC and L2ARC cache telemetry and current memory cap."""
    from backend.hardware.pal import zfs_arc

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    data = zfs_arc.read_arc_stats()
    data["editable"] = bool(not caps.is_observer_mode and caps.can_create_pools)
    return data


@router.put("/zfs/arc", dependencies=[Depends(require_scope("storage:admin"))])
def update_zfs_arc(
    req: ZfsArcUpdateRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Sets the ZFS ARC memory cap live (0 = automatic default) and persists it for boot."""
    from backend.hardware.pal import zfs_arc
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_arc.set_arc_max(req.max_bytes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Update ZFS ARC limit failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not update the ZFS ARC memory limit.") from e
    res["editable"] = True
    log_security_event(
        "storage.zfs_arc_max",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"max_bytes": req.max_bytes},
    )
    return res


class ZfsPropertiesUpdateRequest(BaseModel):
    autotrim: str = Field(default="", max_length=16)
    autoexpand: str = Field(default="", max_length=16)
    compression: str = Field(default="", max_length=16)
    atime: str = Field(default="", max_length=16)
    recordsize: str = Field(default="", max_length=16)


class ZfsTrimRequest(BaseModel):
    action: str = Field(default="start", pattern=r"^(start|cancel)$")


@router.get("/pools/{pool_id}/zfs-properties", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_pool_properties(pool_id: PoolId) -> dict[str, Any]:
    """Reads ZFS pool/root-dataset properties (autotrim, autoexpand, compression, atime, recordsize) and TRIM status."""
    from backend.hardware.pal import zfs_properties

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    try:
        data = zfs_properties.get_properties(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    data["editable"] = bool(not caps.is_observer_mode and caps.can_create_pools and not data.get("read_only"))
    return data


@router.put("/pools/{pool_id}/zfs-properties", dependencies=[Depends(require_scope("storage:admin"))])
def update_zfs_pool_properties(
    pool_id: PoolId,
    req: ZfsPropertiesUpdateRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Updates validated ZFS pool and root-dataset properties on a managed host."""
    from backend.hardware.pal import zfs_properties
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_properties.set_properties(
            pool_id,
            autotrim=req.autotrim,
            autoexpand=req.autoexpand,
            compression=req.compression,
            atime=req.atime,
            recordsize=req.recordsize,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    res["editable"] = True
    log_security_event(
        "storage.zfs_properties",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={
            "pool": pool_id,
            "autotrim": res.get("autotrim"),
            "autoexpand": res.get("autoexpand"),
            "compression": res.get("compression"),
            "atime": res.get("atime"),
            "recordsize": res.get("recordsize"),
        },
    )
    return res


@router.post("/pools/{pool_id}/trim", dependencies=[Depends(require_scope("storage:admin"))])
def trim_zfs_pool(
    pool_id: PoolId,
    req: ZfsTrimRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Starts or cancels an on-demand SSD TRIM sweep on a managed ZFS pool."""
    from backend.hardware.pal import zfs_properties
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_properties.trim_pool(pool_id, action=req.action)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    res["editable"] = True
    log_security_event(
        "storage.zfs_trim",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "action": req.action},
    )
    return res


class BtrfsBalanceStartRequest(BaseModel):
    dusage: int = Field(default=50, ge=0, le=100)
    musage: int = Field(default=50, ge=0, le=100)
    full: bool = False


@router.get("/pools/{pool_id}/btrfs-subvolumes", dependencies=[Depends(require_scope("storage:read"))])
def get_btrfs_subvolumes(pool_id: PoolId) -> dict[str, Any]:
    """Returns Btrfs subvolumes, snapshots, read-only flags, and optional qgroup space usage."""
    from backend.hardware.pal import btrfs_subvolumes

    try:
        data = btrfs_subvolumes.list_subvolumes(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read Btrfs subvolumes failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read Btrfs subvolumes.") from e
    return {
        "pool_id": str(data["pool_id"]),
        "mountpoint": str(data["mountpoint"]),
        "total_count": int(data["total_count"]),
        "subvolume_count": int(data["subvolume_count"]),
        "snapshot_count": int(data["snapshot_count"]),
        "readonly_count": int(data["readonly_count"]),
        "quotas_enabled": bool(data["quotas_enabled"]),
        "subvolumes": [
            {
                "id": int(item["id"]),
                "gen": int(item["gen"]),
                "parent_id": int(item["parent_id"]),
                "top_level": int(item["top_level"]),
                "path": str(item["path"]),
                "uuid": str(item["uuid"]),
                "parent_uuid": str(item["parent_uuid"]),
                "received_uuid": str(item["received_uuid"]),
                "is_snapshot": bool(item["is_snapshot"]),
                "read_only": bool(item["read_only"]),
                "referenced_bytes": int(item["referenced_bytes"]) if item.get("referenced_bytes") is not None else None,
                "exclusive_bytes": int(item["exclusive_bytes"]) if item.get("exclusive_bytes") is not None else None,
            }
            for item in list(data["subvolumes"])
        ],
    }


@router.get("/pools/{pool_id}/btrfs-maintenance", dependencies=[Depends(require_scope("storage:read"))])
def get_btrfs_maintenance(pool_id: PoolId) -> dict[str, Any]:
    """Returns Btrfs space allocation breakdown, per-device I/O error counters, and balance progress."""
    from backend.hardware.pal import btrfs_maintenance

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    try:
        data = btrfs_maintenance.status(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read Btrfs maintenance failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read Btrfs maintenance status.") from e
    data["editable"] = bool(not caps.is_observer_mode and caps.can_create_pools and not data.get("read_only"))
    return data


@router.post(
    "/pools/{pool_id}/btrfs-balance",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.pool.btrfs_balance"))],
)
def start_btrfs_balance(
    pool_id: PoolId,
    req: BtrfsBalanceStartRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Starts a background Btrfs balance (filtered by chunk usage % or full) on a managed pool."""
    from backend.hardware.pal import btrfs_maintenance
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = btrfs_maintenance.start_balance(pool_id, dusage=req.dusage, musage=req.musage, full=req.full)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.warning("[StorageAPI] Btrfs balance start failed for %s: %s", one_line(pool_id), one_line(str(e)))
        raise HTTPException(status_code=409, detail="Could not start Btrfs balance.") from e
    res["editable"] = True
    log_security_event(
        "storage.btrfs_balance",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "dusage": req.dusage, "musage": req.musage, "full": req.full},
    )
    return res


@router.post("/pools/{pool_id}/btrfs-balance/cancel", dependencies=[Depends(require_scope("storage:admin"))])
def cancel_btrfs_balance(
    pool_id: PoolId,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Cancels an active background Btrfs balance on a managed pool."""
    from backend.hardware.pal import btrfs_maintenance
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = btrfs_maintenance.cancel_balance(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.warning("[StorageAPI] Btrfs balance cancel failed for %s: %s", one_line(pool_id), one_line(str(e)))
        raise HTTPException(status_code=409, detail="Could not cancel Btrfs balance.") from e
    res["editable"] = True
    log_security_event(
        "storage.btrfs_balance_cancel",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id},
    )
    return res


def _btrfs_pool(pool_id: str) -> Any:
    """A Btrfs pool by its id, for measuring what compression saves on it (later-compression)."""
    pool = next((p for p in get_storage_platform().list_pools() if p.id == pool_id), None)
    if pool is None:
        raise HTTPException(status_code=404, detail="No such pool.")
    if str(pool.fs_type or "").lower() != "btrfs":
        raise HTTPException(status_code=400, detail="Only a Btrfs pool's savings are measured; ZFS keeps its own.")
    return pool


@router.get("/pools/{pool_id}/compress-savings", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_compress_savings(pool_id: PoolId) -> dict[str, Any]:
    """A Btrfs pool's kept measurement of what compression saves, one under way, and whether it can be measured here."""
    from backend.services import btrfs_savings

    pool = _btrfs_pool(pool_id)
    return btrfs_savings.state_of(pool_id, str(pool.mountpoint or ""))


@router.post("/pools/{pool_id}/compress-savings/measure", dependencies=[Depends(require_scope("storage:admin"))])
def measure_compress_savings(
    pool_id: PoolId, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts measuring what compression saves on a Btrfs pool: reads every file (wakes sleeping drives)."""
    from backend.services import btrfs_savings
    from backend.users_db import log_security_event

    pool = _btrfs_pool(pool_id)
    mount = str(pool.mountpoint or "")
    if not btrfs_savings.can_measure(mount):
        raise HTTPException(status_code=409, detail="This pool's savings can be measured on Kiboto OS only.")
    try:
        btrfs_savings.start(pool_id, str(pool.name or pool_id), owner=principal.username)
    except ValueError as e:
        raise HTTPException(status_code=409, detail="This pool is being measured already.") from e
    log_security_event(
        "storage.compress_measure",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id},
    )
    return btrfs_savings.state_of(pool_id, mount)


@router.post("/pools/{pool_id}/compress-savings/cancel", dependencies=[Depends(require_scope("storage:admin"))])
def cancel_compress_savings(pool_id: PoolId) -> dict[str, Any]:
    """Ends the measurement under way on a Btrfs pool; the measurement kept before stays."""
    from backend.services import btrfs_savings

    pool = _btrfs_pool(pool_id)
    if not btrfs_savings.cancel(pool_id):
        raise HTTPException(status_code=409, detail="No measurement of this pool is running.")
    return btrfs_savings.state_of(pool_id, str(pool.mountpoint or ""))


class ZfsDatasetQuotaRequest(BaseModel):
    dataset: str
    quota_bytes: int = Field(ge=0)


@router.get("/pools/{pool_id}/datasets", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_datasets(pool_id: PoolId) -> dict[str, Any]:
    """Lists ZFS datasets in a pool with data vs. snapshot usage, compression ratio, and quotas."""
    from backend.hardware.pal import zfs_datasets

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    try:
        data = zfs_datasets.list_datasets(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] List ZFS datasets failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not list ZFS datasets.") from e
    data["editable"] = bool(not caps.is_observer_mode and caps.can_create_pools and not data.get("read_only"))
    return data


@router.put("/pools/{pool_id}/datasets/quota", dependencies=[Depends(require_scope("storage:admin"))])
def set_zfs_dataset_quota(
    pool_id: PoolId,
    req: ZfsDatasetQuotaRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Sets or clears (0 = unlimited) a ZFS dataset quota on a managed pool."""
    from backend.hardware.pal import zfs_datasets
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_datasets.set_quota(pool_id, dataset=req.dataset, quota_bytes=req.quota_bytes)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    res["editable"] = True
    log_security_event(
        "storage.zfs_dataset_quota",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "dataset": req.dataset, "quota_bytes": req.quota_bytes},
    )
    return res


@router.get("/pools/{pool_id}/zfs-history", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_pool_history(
    pool_id: PoolId,
    limit: int = Query(default=80, ge=1, le=200),
) -> dict[str, Any]:
    """Returns recent OpenZFS command history (`zpool history`) and kernel events (`zpool events`)."""
    from backend.hardware.pal import zfs_history

    try:
        data = zfs_history.get_history(pool_id, limit=limit)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read ZFS history failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read ZFS pool history.") from e
    return {
        "pool_id": str(data["pool_id"]),
        "command_count": int(data["command_count"]),
        "commands": list(data["commands"]),
        "event_count": int(data["event_count"]),
        "error_event_count": int(data["error_event_count"]),
        "events": list(data["events"]),
    }


@router.get("/pools/{pool_id}/zfs-iostat", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_pool_iostat(pool_id: PoolId) -> dict[str, Any]:
    """Returns 1-second live per-vdev and per-drive ZFS IOPS & throughput (`zpool iostat -vHp`)."""
    from backend.hardware.pal import zfs_iostat

    try:
        data = zfs_iostat.get_iostat(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read ZFS iostat failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read ZFS pool I/O statistics.") from e
    return {
        "pool_id": str(data["pool_id"]),
        "sample_seconds": int(data["sample_seconds"]),
        "vdev_count": int(data["vdev_count"]),
        "vdevs": [
            {
                "name": str(item["name"]),
                "kind": str(item["kind"]),
                "alloc_bytes": int(item["alloc_bytes"]),
                "free_bytes": int(item["free_bytes"]),
                "read_iops": int(item["read_iops"]),
                "write_iops": int(item["write_iops"]),
                "read_bytes_per_sec": int(item["read_bytes_per_sec"]),
                "write_bytes_per_sec": int(item["write_bytes_per_sec"]),
                "avg_read_bytes_per_sec": int(item["avg_read_bytes_per_sec"]),
                "avg_write_bytes_per_sec": int(item["avg_write_bytes_per_sec"]),
            }
            for item in list(data["vdevs"])
        ],
    }


@router.get("/pools/{pool_id}/zfs-features", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_pool_features(pool_id: PoolId) -> dict[str, Any]:
    """Returns OpenZFS pool feature flags, compatibility profile, and core pool properties."""
    from backend.hardware.pal import zfs_features

    try:
        data = zfs_features.get_features(pool_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] Read ZFS features failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read ZFS pool features.") from e
    return {
        "pool_id": str(data["pool_id"]),
        "properties": {str(k): str(v) for k, v in dict(data["properties"]).items()},
        "active_count": int(data["active_count"]),
        "enabled_count": int(data["enabled_count"]),
        "disabled_count": int(data["disabled_count"]),
        "total_features": int(data["total_features"]),
        "upgradable": bool(data["upgradable"]),
        "features": [{"name": str(item["name"]), "state": str(item["state"])} for item in list(data["features"])],
    }


@router.get("/nfs/sessions", dependencies=[Depends(require_scope("shares:manage", "storage:read"))])
def get_nfs_sessions() -> dict[str, Any]:
    """Returns live kernel NFS exports (`exportfs -v`) and connected NFSv4/v3 clients."""
    from backend.services import nfs_sessions

    pal = get_storage_platform()
    if pal.get_capabilities().is_observer_mode:
        return {
            "supported": False,
            "export_count": 0,
            "exports": [],
            "client_count": 0,
            "clients": [],
            "v3_mounts": [],
        }
    try:
        data = nfs_sessions.list_sessions()
    except RuntimeError as e:
        logger.error("[StorageAPI] List NFS sessions failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read active NFS clients.") from e
    return {
        "supported": bool(data.get("supported")),
        "export_count": int(data.get("export_count", 0)),
        "exports": list(data.get("exports") or []),
        "client_count": int(data.get("client_count", 0)),
        "clients": list(data.get("clients") or []),
        "v3_mounts": list(data.get("v3_mounts") or []),
    }


class ZfsSnapshotHoldRequest(BaseModel):
    snapshot: str = Field(min_length=3, max_length=330)
    hold: bool


class ZfsSnapshotDeleteRequest(BaseModel):
    snapshot: str = Field(min_length=3, max_length=330)


def _zfs_snaps_payload(data: dict[str, Any], editable: bool) -> dict[str, Any]:
    return {
        "pool_id": str(data["pool_id"]),
        "read_only": bool(data.get("read_only")),
        "editable": bool(editable),
        "snapshot_count": int(data.get("snapshot_count", 0)),
        "held_count": int(data.get("held_count", 0)),
        "total_used_bytes": int(data.get("total_used_bytes", 0)),
        "snapshots": list(data.get("snapshots") or []),
    }


@router.get("/pools/{pool_id}/zfs-snapshots", dependencies=[Depends(require_scope("storage:read"))])
def get_zfs_pool_snapshots(
    pool_id: PoolId,
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    """Lists ZFS snapshots across all datasets in a pool with reclaimable bytes and hold state."""
    from backend.hardware.pal import zfs_snapshots

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    try:
        data = zfs_snapshots.list_snapshots(pool_id, limit=limit)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] List ZFS snapshots failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not list ZFS snapshots.") from e
    editable = bool(not caps.is_observer_mode and caps.can_create_pools and not data.get("read_only"))
    return _zfs_snaps_payload(data, editable)


@router.post("/pools/{pool_id}/zfs-snapshots/hold", dependencies=[Depends(require_scope("storage:admin"))])
def set_zfs_snapshot_hold(
    pool_id: PoolId,
    req: ZfsSnapshotHoldRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Places or releases a ZFS hold (`kiboto-keep`) to protect a snapshot from accidental pruning."""
    from backend.hardware.pal import zfs_snapshots
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    try:
        res = zfs_snapshots.set_hold(pool_id, snapshot=req.snapshot, hold=req.hold)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] ZFS snapshot hold failed: %s", one_line(str(e)))
        raise HTTPException(status_code=409, detail="Could not update ZFS snapshot hold.") from e
    log_security_event(
        "storage.zfs_snapshot_hold",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "snapshot": req.snapshot, "hold": req.hold},
    )
    return _zfs_snaps_payload(res, True)


@router.post("/pools/{pool_id}/zfs-snapshots/delete", dependencies=[Depends(require_scope("storage:admin"))])
def delete_zfs_pool_snapshot(
    pool_id: PoolId,
    req: ZfsSnapshotDeleteRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Deletes an unheld ZFS snapshot in a managed pool to reclaim space."""
    from backend.hardware.pal import zfs_snapshots
    from backend.users_db import log_security_event

    _require_manageable_pool_adapter()
    from backend.services import vm_places

    copies = vm_places.copies_using_snapshot(req.snapshot)
    if copies:  # ZFS would refuse too ("dependent clones"); this says which machines
        raise HTTPException(
            status_code=409,
            detail=f"Linked copies of a virtual machine use this snapshot: {', '.join(copies)}. Delete those copies first.",
        )
    try:
        res = zfs_snapshots.destroy_snapshot(pool_id, snapshot=req.snapshot)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[StorageAPI] ZFS snapshot delete failed: %s", one_line(str(e)))
        raise HTTPException(status_code=409, detail="Could not delete ZFS snapshot.") from e
    log_security_event(
        "storage.zfs_snapshot_destroy",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pool": pool_id, "snapshot": req.snapshot},
    )
    return _zfs_snaps_payload(res, True)


@router.get("/disks/raid-dm", dependencies=[Depends(require_scope("storage:read"))])
def get_block_raid_and_dm() -> dict[str, Any]:
    """Returns read-only Linux MDADM software RAID arrays and Device-Mapper/LUKS/LVM volumes."""
    from backend.hardware import block_raid_dm

    res = block_raid_dm.collect()
    return {
        "available": bool(res.get("available")),
        "degraded_count": int(res.get("degraded_count", 0)),
        "md_arrays": [
            {
                "array": str(a["array"]),
                "state": str(a["state"]),
                "level": str(a["level"]),
                "members": [str(m) for m in list(a.get("members") or [])],
                "active_devices": int(a["active_devices"]),
                "raid_devices": int(a["raid_devices"]),
                "health_map": str(a["health_map"]),
                "degraded": bool(a["degraded"]),
                "sync_action": str(a["sync_action"]),
                "sync_pct": str(a["sync_pct"]),
            }
            for a in list(res.get("md_arrays") or [])
        ],
        "dm_volumes": [
            {"device": str(v["device"]), "name": str(v["name"]), "kind": str(v["kind"])}
            for v in list(res.get("dm_volumes") or [])
        ],
    }


@router.get("/disks/queues", dependencies=[Depends(require_scope("storage:read"))])
def get_block_device_queues() -> dict[str, Any]:
    """Returns read-only block device I/O scheduler, read-ahead, sector size, write cache, and TRIM support."""
    from backend.hardware import block_queues

    res = block_queues.collect()
    return {
        "available": bool(res.get("available")),
        "device_count": int(res.get("device_count", 0)),
        "devices": [
            {
                "device": str(d["device"]),
                "model": str(d["model"]),
                "rotational": bool(d["rotational"]),
                "scheduler": str(d["scheduler"]),
                "available_schedulers": [str(s) for s in list(d.get("available_schedulers") or [])],
                "read_ahead_kb": int(d["read_ahead_kb"]),
                "nr_requests": int(d["nr_requests"]),
                "logical_block_size": int(d["logical_block_size"]),
                "physical_block_size": int(d["physical_block_size"]),
                "trim_supported": bool(d["trim_supported"]),
                "write_cache": str(d["write_cache"]),
                "hint": str(d["hint"]),
            }
            for d in list(res.get("devices") or [])
        ],
    }


@router.get("/disks/nvme-health", dependencies=[Depends(require_scope("storage:read"))])
def get_nvme_controller_health() -> dict[str, Any]:
    """Returns NVMe controller wear, spare capacity, media errors, TBW, and PCIe link speed."""
    from backend.hardware import nvme_health

    data = nvme_health.collect()
    return {
        "available": bool(data.get("available")),
        "controller_count": int(data.get("controller_count", 0)),
        "attention_count": int(data.get("attention_count", 0)),
        "controllers": list(data.get("controllers") or []),
    }


@router.get("/disks/topology", dependencies=[Depends(require_scope("storage:read"))])
def get_disk_block_topology(include_virtual: bool = Query(default=False)) -> dict[str, Any]:
    """Returns read-only Linux block device, partition table, filesystem, and mountpoint tree (`lsblk -J`)."""
    from backend.hardware import block_topology

    try:
        data = block_topology.get_topology(include_virtual=include_virtual)
    except RuntimeError as e:
        logger.error("[StorageAPI] Read block topology failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read disk partition topology.") from e
    return {
        "available": bool(data.get("available")),
        "disk_count": int(data.get("disk_count", 0)),
        "partition_count": int(data.get("partition_count", 0)),
        "devices": list(data.get("devices") or []),
    }


@router.get("/disks/io", dependencies=[Depends(require_scope("storage:read"))])
def get_live_disk_io() -> dict[str, Any]:
    """Samples `/proc/diskstats` for live per-drive throughput, IOPS, queue depth, and % busy without waking sleeping drives."""
    from backend.hardware import disk_io

    res = disk_io.sample_disk_io(interval_s=0.4)
    return {
        "disk_count": int(res.get("disk_count", 0)),
        "sample_ms": int(res.get("sample_ms", 0)),
        "total_read_mb_s": float(res.get("total_read_mb_s", 0.0)),
        "total_write_mb_s": float(res.get("total_write_mb_s", 0.0)),
        "disks": list(res.get("disks") or []),
    }


def _move_pool(pool_name: str) -> str:
    from backend.hardware.pal import pool_registry

    row = pool_registry.find(pool_name)
    if not row or row.get("ejected") or not row.get("mountpoint"):
        raise HTTPException(status_code=404, detail="No such pool here.")
    return str(row["mountpoint"])


@router.get("/system-disk/move/{pool_name}", dependencies=[Depends(require_scope("storage:admin"))])
def get_system_disk_move(pool_name: Annotated[str, Path(pattern=POOL_NAME_PATTERN)]) -> dict[str, Any]:
    """What would move from the system disk to this pool (APPSVM-4): each thing, the room it needs,
    the pool's free space, and whether it fits."""
    from backend.services import system_disk_move

    try:
        return system_disk_move.plan(_move_pool(pool_name))
    except system_disk_move.MoveRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post(
    "/system-disk/move/{pool_name}",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("storage.system_disk_move"))],
)
def post_system_disk_move(
    pool_name: Annotated[str, Path(pattern=POOL_NAME_PATTERN)],
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Moves what stayed on the system disk to this pool, as a job: machines (all off), installer
    images and apps, one at a time; each copied and compared before its source is deleted."""
    from backend.services import system_disk_move

    try:
        return system_disk_move.start(_move_pool(pool_name), owner=principal.username)
    except system_disk_move.MoveRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
