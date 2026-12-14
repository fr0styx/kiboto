"""What a machine's page reads and does beyond its record: the usage graphs for 1 h / 24 h / 7 days
(vm_stats keeps them on the system disk) and Undo changes for settings that wait for a restart
(vm_pending). Included before backend/api/vms.py with the other /vms routers.
"""

from __future__ import annotations

import asyncio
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
