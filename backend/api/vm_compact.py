"""Free N GB on a machine's Disk fact (vm_compact): what the confirm says, the job that makes the
disk smaller, and removing the disk as it was once the machine has started from the smaller one.

Who may: the people who manage machines (vms:manage), as for a disk's size and a machine's delete;
going back to the kept copy (the smaller disk and what was written to it since are deleted) only an
administrator (system:config), feat-vm-keptcopy.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import vm_compact, vm_qemu

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
MANAGE = [Depends(require_scope("vms:manage", "system:config"))]
ADMIN = [Depends(require_scope("system:config"))]

vm_qemu.AFTER_STOP.append(vm_compact.look_after_stop)  # "Free N GB" is read while the drive is awake


class FreeSpaceCheck(BaseModel):
    id: str
    name: str
    why: str | None = Field(
        None,
        description="Why it can't be done now: running, copying, kept, backup, linked, no_disk, format, holes, "
        "reads_other, snapshots, encrypted, space. None when it can.",
    )
    refusal: str | None = Field(None, description="The same in plain English.")
    reclaim_bytes: int = Field(0, description="About how much space comes back once the kept copy is removed.")
    allocated_bytes: int = Field(0, description="What the disk file takes on its pool now.")
    needs_bytes: int = Field(0, description="The free space the smaller copy needs beside the disk.")
    free_bytes: int = Field(0, description="The free space beside the disk now.")
    held_by_snapshots: bool = Field(
        False,
        description="Snapshots of the machine's storage hold the space: it comes back only when they expire, "
        "and until then the pool holds the smaller copy as well.",
    )


class FreeSpaceReply(BaseModel):
    job_id: str = Field(..., description="The Jobs entry that writes, checks and switches to the smaller disk.")


class KeptRemoved(BaseModel):
    removed: int = Field(0, description="How many files were deleted.")


class WentBack(BaseModel):
    bytes: int = Field(0, description="What the disk file takes on its pool now.")


def _find(vm_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    vms = vm_qemu._load_vms()
    vm = next((v for v in vms if v.get("id") == vm_id), None)
    if vm is None:
        raise ApiError(404, "Virtual machine not found.", "not_found")
    return vm, vms


@router.get("/{vm_id}/free-space", dependencies=MANAGE, response_model=FreeSpaceCheck)
async def free_space_check(vm_id: VmId):
    """Whether the machine's disk can be made smaller now and about how much comes back (reads the
    disk: the confirm asks for it)."""

    def run() -> FreeSpaceCheck:
        vm, vms = _find(vm_id)
        got = vm_compact.check(vm, vms, vm_qemu._is_qemu_process_alive)
        why = got["why"]
        return FreeSpaceCheck(
            id=vm_id,
            name=str(vm.get("name") or vm_id),
            why=why,
            refusal=vm_compact.REASONS[why] if why else None,
            reclaim_bytes=got["reclaim"],
            allocated_bytes=got["allocated"],
            needs_bytes=got["needs"],
            free_bytes=got["free"],
            held_by_snapshots=bool(got.get("held")),
        )

    return await asyncio.to_thread(run)


@router.post("/{vm_id}/free-space", dependencies=MANAGE, response_model=FreeSpaceReply)
async def free_space(vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes the machine's disk smaller, as a Jobs entry; only while it is off, and the disk as it
    was stays beside it until the machine has started from the smaller one."""
    vm, vms = await asyncio.to_thread(_find, vm_id)
    code = vm_compact.quick_refusal(vm, vms, vm_qemu._is_qemu_process_alive)
    if code:
        raise ApiError(409, vm_compact.REASONS[code], "vm_free_refused")
    owner = str(getattr(principal, "username", "") or "") or None
    return FreeSpaceReply(job_id=vm_compact.start(vm_id, str(vm.get("name") or vm_id), owner))


@router.post("/{vm_id}/free-space/kept/remove", dependencies=MANAGE, response_model=KeptRemoved)
async def remove_kept_copy(vm_id: VmId):
    """Deletes the disk as it was before it was made smaller, once the machine has started from the
    smaller one."""

    def run() -> int:
        with vm_qemu.VMS_LOCK:
            vm, vms = _find(vm_id)
            try:
                removed = vm_compact.remove_kept(vm, vms)
            except ValueError as e:
                raise ApiError(409, str(e), "vm_kept_copy_stays") from None
            vm_qemu.save_fields(vm_id, {}, ("compact_kept",))
        return len(removed)

    return KeptRemoved(removed=await asyncio.to_thread(run))


@router.post("/{vm_id}/free-space/kept/go-back", dependencies=ADMIN, response_model=WentBack)
async def go_back_to_kept_copy(vm_id: VmId):
    """The disk as it was before it was made smaller becomes the machine's disk again; the smaller
    disk, and everything the machine wrote to it since, is deleted. Only while the machine is off."""

    def run() -> int:
        try:
            return int(vm_compact.go_back(vm_id)["bytes"])
        except vm_compact.BackRefused as e:
            raise ApiError(409, str(e), "vm_go_back_refused", extra={"why": e.code}) from None
        except ValueError as e:
            raise ApiError(404, str(e), "not_found") from None

    return WentBack(bytes=await asyncio.to_thread(run))
