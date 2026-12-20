"""What a machine's page reads and does beyond its record: the usage graphs for 1 h / 24 h / 7 days
(vm_stats keeps them on the system disk), Undo changes for settings that wait for a restart
(vm_pending), and putting the guest tools in (vm_guest_tools). Included before backend/api/vms.py with the other /vms routers.
"""

from __future__ import annotations

import asyncio
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.state import add_event, event_text

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class VmUsageReply(BaseModel):
    """One range of a machine's readings, oldest first; a machine that was off has gaps."""

    range: str = Field(..., description="1h, 24h or 7d.")
    step_s: int = Field(..., description="Seconds each point stands for (an average of the readings in it).")
    t: list[int] = Field(default_factory=list, description="Each point's start (Unix seconds).")
    cpu: list[float | None] = Field(default_factory=list, description="Processor, percent of its own CPUs.")
    ram: list[float | None] = Field(default_factory=list, description="Memory held, percent of what it was given.")
    disk: list[float | None] = Field(default_factory=list, description="Disk reads and writes, bytes a second.")
    down: list[float | None] = Field(default_factory=list, description="Network to the machine, bytes a second.")
    up: list[float | None] = Field(default_factory=list, description="Network from the machine, bytes a second.")


class VmUndoReply(BaseModel):
    """The settings put back, and the machine as the list shows it now."""

    undone: list[str] = Field(default_factory=list, description="The settings put back.")
    vm: dict[str, Any] = Field(default_factory=dict)


def _find(vm_id: str) -> dict[str, Any]:
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu._load_vms() if v.get("id") == vm_id), None)
    if vm is None:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return vm


@router.get(
    "/{vm_id}/usage",
    dependencies=[Depends(require_scope("vms:read", "system:config"))],
    response_model=VmUsageReply,
)
def get_vm_usage(vm_id: VmId, range: str = Query("1h", pattern="^(1h|24h|7d)$")):  # noqa: A002
    """A machine's processor, memory, disk and network over the last hour, day or week."""
    from backend.services import vm_stats

    _find(vm_id)
    return VmUsageReply(**vm_stats.usage(vm_id, range))


@router.post(
    "/{vm_id}/undo-changes",
    dependencies=[Depends(require_scope("vms:manage", "system:config"))],
    response_model=VmUndoReply,
)
async def undo_vm_changes(vm_id: VmId):
    """Puts back the settings changed while the machine runs, as it started with them."""
    from backend.services import vm_pending, vm_qemu, vm_view

    def run() -> tuple[list[str], dict[str, Any]]:
        with vm_qemu.VMS_LOCK:
            vm = _find(vm_id)
            fields = vm_pending.undo_fields(vm)
            saved = vm_qemu.save_fields(vm_id, fields) if fields else vm
        return sorted(fields), saved or vm

    undone, vm = await asyncio.to_thread(run)
    if undone:
        add_event(
            "info",
            "VM Updated",
            f"VM '{vm.get('name')}': the changes waiting for a restart were undone.",
            event_text("vm_updated", name=vm.get("name")),
        )
    running = vm.get("state") in vm_qemu.ALIVE_STATES
    return VmUndoReply(undone=undone, vm=vm_view.light(vm, running))


# ---- the guest tools: put them in from the machine's page (vm_guest_tools) ----

MANAGE = [Depends(require_scope("vms:manage", "system:config"))]


class GuestToolsReply(BaseModel):
    """How the guest tools go into this machine."""

    system: str = Field(..., description="linux, windows, bsd or other: the machine's kind of system.")
    family: str = Field("", description="apt, dnf, zypper, apk or pacman when the Linux system is known, else empty.")
    command: str = Field("", description="The one line that installs the agent and turns it on (Linux, family known).")
    commands: list[str] = Field(default_factory=list, description="Every family's line, when the family is not known.")
    disc: str = Field(
        "", description="Windows: the guest tools disc's file name on this NAS; empty when it is not here."
    )
    disc_in: bool = Field(False, description="Windows: the machine is set to have that disc in its second CD drive.")
    exe: str = Field("", description="Windows: the file to run from the disc.")


class GuestDiscReply(BaseModel):
    """The guest tools disc was put in the machine."""

    disc: str = Field(..., description="The disc's file name.")
    inserted_now: bool = Field(..., description="It is in the running machine now; else from its next start.")
    exe: str = Field(..., description="The file to run from the disc.")


@router.get("/{vm_id}/guest-tools", dependencies=MANAGE, response_model=GuestToolsReply)
def get_guest_tools(vm_id: VmId):
    """How to put the guest tools in: the line to paste into a Linux machine's terminal for its
    family of systems (apt, dnf, zypper, apk, pacman), or for Windows the guest tools disc and its file."""
    from backend.services import vm_guest_tools, vm_host

    return GuestToolsReply(**vm_guest_tools.how(_find(vm_id), vm_host.scan_isos))


@router.post("/{vm_id}/guest-tools/disc", dependencies=MANAGE, response_model=GuestDiscReply)
def insert_guest_tools_disc(vm_id: VmId):
    """Puts the guest tools disc (virtio-win, from the catalog) into a Windows machine's second CD
    drive: at once when the running machine has a drive for it, and from every start after. 409
    vm_tools_disc_missing when the disc is not on this NAS yet (download it from the catalog first)."""
    from backend.errors import ApiError
    from backend.services import vm_guest_tools, vm_host, vm_qemu, vm_store

    vm = _find(vm_id)
    if str(vm.get("os_family") or "") != "windows":
        raise ApiError(400, "The guest tools disc is for Windows machines.", "vm_tools_not_windows")
    found = vm_guest_tools.disc_file(vm_host.scan_isos())
    path = vm_store._confined(found, vm_store._vm_iso_roots(), "file") if found else None
    if not path:
        raise ApiError(
            409,
            "The guest tools disc is not on this NAS yet: download it from the catalog first.",
            "vm_tools_disc_missing",
            extra={"catalog_id": vm_guest_tools.DISC_ID},
        )
    vm_qemu.save_fields(vm_id, {"driver_iso_path": path})
    now = vm_qemu.is_qemu_process_alive(vm_id) and vm_guest_tools.insert_now(vm_id, path, vm_qemu.qmp_engine.execute)
    add_event(
        "info",
        "VM Updated",
        f"VM '{vm.get('name')}': the guest tools disc was put in.",
        event_text("vm_updated", name=vm.get("name")),
    )
    return GuestDiscReply(disc=os.path.basename(path), inserted_now=bool(now), exe=vm_guest_tools.TOOLS_EXE)
