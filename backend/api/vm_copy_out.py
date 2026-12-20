"""Copy files out of a running machine into a folder on the NAS, through its guest tools
(vm_copy_out). For those who look after the machines, into a folder they may write to, checked as
Files checks an upload. Included before backend/api/vms.py with the other /vms routers.
"""

from __future__ import annotations

import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
MANAGE = [Depends(require_scope("vms:manage", "system:config"))]


class CopyOutStatusReply(BaseModel):
    """Whether files can be copied out of the machine now."""

    ready: bool = Field(..., description="The machine runs and its guest tools can read files.")
    reason: str = Field(
        "", description="Why not: off (not running), no_agent (no guest tools), no_file_access (file reading off)."
    )
    system: str = Field(..., description="windows or unix: the form of a path inside the machine.")
    folders: bool = Field(False, description="A whole folder can be copied too (Linux with find); else single files.")
    max_bytes: int = Field(..., description="The most one copy may take, in bytes.")


class CopyOutRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096, description="The full path inside the machine.")
    destination_dir: str = Field(..., min_length=1, max_length=4096, description="The NAS folder to copy into.")


class CopyOutReply(BaseModel):
    """The copy runs as a job; it lands in the folder under a free name."""

    job_id: str = Field(..., description="The job in the Jobs centre (GET /api/jobs).")
    name: str = Field(..., description="The name it is copied as (a free one, '(2)', if that is taken).")


def _machine(vm_id: str) -> tuple[dict[str, Any], bool]:
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), None)
    if vm is None:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return vm, vm.get("state") == "running" and vm_qemu.is_qemu_process_alive(vm_id)


def _refused(e: Any) -> ApiError:
    from backend.services import vm_view

    slug = "vm_copy_" + str(e.text_key).rsplit(".e_", 1)[-1]
    return vm_view.refusal(e.status, str(e), slug, e.text_key, e.params)


@router.get("/{vm_id}/copy-out", dependencies=MANAGE, response_model=CopyOutStatusReply)
def copy_out_status(vm_id: VmId):
    """Whether files can be copied out of the machine now: it must run with its guest tools, and
    those must allow reading files. Asks the guest tools, so it may take up to two seconds."""
    from backend.services import vm_copy_out

    vm, running = _machine(vm_id)
    return CopyOutStatusReply(**vm_copy_out.status(vm, running), max_bytes=vm_copy_out.MAX_BYTES)


def writable_folder(path: str, principal: AuthenticatedPrincipal) -> str:
    """The folder as Files checks an upload's: a right to write, the folder's own level for this
    person, inside the shared folders and there. Its real path."""
    from backend.api.files.browse import WRITE_SCOPES
    from backend.api.files.common import contained
    from backend.services.path_access import check_user_path_access

    if not any(principal.has_scope(s) for s in WRITE_SCOPES):
        raise ApiError(403, "You may not write to folders on this NAS.", "vm_copy_no_write")
    check_user_path_access(path, principal, write=True)
    real = contained(path, must_exist=True)
    if not os.path.isdir(real):
        raise ApiError(400, "Choose a folder to copy into.", "vm_copy_not_folder")
    return real


@router.post("/{vm_id}/copy-out", dependencies=MANAGE, response_model=CopyOutReply)
def copy_out_start(
    vm_id: VmId, req: CopyOutRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Copies a file (or, in a Linux machine, a folder) out of the running machine into a NAS folder
    the person may write to, as a job of the Jobs centre. 409 with text_key when the machine is off,
    has no guest tools, or they don't allow reading files; 404 when the path can't be opened."""
    from backend.services import vm_copy_out

    folder = writable_folder(req.destination_dir, principal)
    vm, running = _machine(vm_id)
    try:
        state = vm_copy_out.status(vm, running)
        return CopyOutReply(**vm_copy_out.start(vm, req.path, folder, principal.username or "", state))
    except vm_copy_out.CopyOutRefused as e:
        raise _refused(e) from None
