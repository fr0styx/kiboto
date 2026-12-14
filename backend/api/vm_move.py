"""Where machines live › Change on the Virtual Machines Settings page (vm_move), and the note a
machine keeps when it could not be saved as it was at a NAS shutdown (vm_save).

The places offered are the pools Kiboto manages here (Kiboto OS): <pool>/vms for machines' disks
and <pool>/vms/isos for disc images, each with its free space from the last reading while its drives
were awake (place_space); no drive is woken to list them. Elsewhere none is offered: machines stay
where Kiboto keeps them. Included before backend/api/vms.py, so /vms/household/moves is matched before
/vms/{vm_id}.
"""

from __future__ import annotations

import asyncio
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.state import add_event, event_text

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
ADMIN = [Depends(require_scope("system:config"))]


def place_choices() -> list[dict[str, Any]]:
    """The pools machines and disc images may live on: [{"pool", "machines", "images", "asleep",
    "space"}]. Only on a machine Kiboto manages; [] elsewhere."""
    from backend import runtime

    if not runtime.managed_host():
        return []
    from backend.api.files.browse import asleep_by_words
    from backend.hardware.pal import pool_registry
    from backend.services import place_space

    out = []
    for row in pool_registry.load():
        mount = str(row.get("mountpoint") or "")
        if not mount or row.get("ejected"):
            continue
        asleep = asleep_by_words(mount)
        out.append(
            {
                "pool": str(row.get("name") or os.path.basename(mount)),
                "machines": os.path.join(mount, "vms"),
                "images": os.path.join(mount, "vms", "isos"),
                "asleep": asleep,
                "space": place_space.reading(mount, asleep),
            }
        )
    return out


def offered(key: str, value: str) -> bool:
    """A place the page may set: "" (where they always went) or one of place_choices()."""
    return value == "" or any(c[key] == value for c in place_choices())


def old_copies(vms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The machines whose old disks are kept after a move: ready once each started from the new place."""
    out = []
    for v in vms:
        mf = v.get("moved_from")
        if isinstance(mf, dict):
            out.append(
                {
                    "id": v.get("id"),
                    "name": v.get("name") or v.get("id"),
                    "bytes": int(mf.get("bytes") or 0),
                    "ready": bool(mf.get("started")),
                }
            )
    return out


class MoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(..., min_length=1, max_length=1024, description="A place from the household's choices.")
    ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]] = Field(..., min_length=1, max_length=64)


class MoveReply(BaseModel):
    job_id: str = Field(..., description="The Jobs entry that copies, checks and switches the disks.")


class MoveMachine(BaseModel):
    id: str
    name: str
    bytes: int = Field(0, description="The size of its own disk files.")
    refusal: str | None = Field(None, description="Why it can't move there now, in plain words.")
    why: str | None = Field(
        None, description="The same as a code: running, copying, old_copies, linked, has_links, no_disk, there, space."
    )


class MoveList(BaseModel):
    to: str
    machines: list[MoveMachine] = Field(default_factory=list)


class OldCopiesReply(BaseModel):
    removed: int = Field(0, description="How many old disk files were deleted.")


class NoteReply(BaseModel):
    vm: dict[str, Any] = Field(default_factory=dict)


def _checked_place(to: str) -> str:
    if not offered("machines", to):
        raise ApiError(400, "Pick a place for machines on a pool.", "vm_place_not_offered")
    return to


@router.get("/household/moves", dependencies=ADMIN, response_model=MoveList)
def list_moves(to: str):
    """The machines and whether each can move its disks to `to` now (the move dialog's list)."""
    from backend.services import vm_move, vm_qemu

    place = _checked_place(to)
    vms = vm_qemu._load_vms()
    out = []
    for vm in vms:
        own = vm_move.disks(vm)
        why = vm_move.refusal_code(vm, vms, vm_qemu._is_qemu_process_alive, place)
        out.append(
            MoveMachine(
                id=str(vm.get("id")),
                name=str(vm.get("name") or vm.get("id")),
                bytes=sum(os.path.getsize(p) for _, _, p in own),
                refusal=vm_move.REASONS[why] if why else None,
                why=why,
            )
        )
    return MoveList(to=place, machines=out)


@router.post("/household/moves", dependencies=ADMIN, response_model=MoveReply)
async def move_disks(body: MoveBody, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Moves the chosen machines' disks to a new place, as one Jobs entry (each machine only while
    it is off; its old disks stay until it has started from there once)."""
    from backend.services import vm_move, vm_qemu

    place = _checked_place(body.to)
    vms = vm_qemu._load_vms()
    ids = list(dict.fromkeys(body.ids))
    for vm_id in ids:
        vm = next((v for v in vms if v.get("id") == vm_id), None)
        if vm is None:
            raise ApiError(404, "Virtual machine not found.", "not_found")
        why = vm_move.refusal(vm, vms, vm_qemu._is_qemu_process_alive, place)
        if why:
            raise ApiError(409, f"{vm.get('name') or vm_id}: {why}", "vm_move_refused")
    job_id = vm_move.start(ids, place, str(getattr(principal, "username", "") or "") or None)
    return MoveReply(job_id=job_id)


@router.post("/{vm_id}/old-copies/remove", dependencies=ADMIN, response_model=OldCopiesReply)
async def remove_old_copies(vm_id: VmId):
    """Deletes the old copies of a machine's disks once it has started from its new place."""
    from backend.services import vm_move, vm_qemu

    def run() -> tuple[int, str]:
        with vm_qemu.VMS_LOCK:
            vms = vm_qemu._load_vms()
            vm = next((v for v in vms if v.get("id") == vm_id), None)
            if vm is None:
                raise ApiError(404, "Virtual machine not found.", "not_found")
            try:
                removed = vm_move.remove_old(vm, vms)
            except vm_move.MoveRefused as e:
                raise ApiError(409, str(e), "vm_old_copies_kept") from None
            vm_qemu.save_fields(vm_id, {}, ("moved_from",))
        return len(removed), str(vm.get("name") or vm_id)

    n, name = await asyncio.to_thread(run)
    add_event(
        "info",
        "VM Old Copies Removed",
        f"The old copies of {name}'s disks were deleted.",
        event_text("vm_old_copies_removed", name=name),
    )
    return OldCopiesReply(removed=n)


@router.post(
    "/{vm_id}/save-note/dismiss",
    dependencies=[Depends(require_scope("vms:manage", "system:config"))],
    response_model=NoteReply,
)
async def dismiss_save_note(vm_id: VmId):
    """Takes away the note that the machine could not be saved at the last NAS shutdown."""
    from backend.services import vm_qemu, vm_view

    def run() -> dict[str, Any]:
        with vm_qemu.VMS_LOCK:
            vm = next((v for v in vm_qemu._load_vms() if v.get("id") == vm_id), None)
            if vm is None:
                raise ApiError(404, "Virtual machine not found.", "not_found")
            return vm_qemu.save_fields(vm_id, {}, ("save_failed",)) or vm

    vm = await asyncio.to_thread(run)
    return NoteReply(vm=vm_view.light(vm, vm.get("state") in ("running", "paused", "shutting_down")))
