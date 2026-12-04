"""One start order for apps and virtual machines (ADR 0012): the list, and changing it."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, SaidError

router = APIRouter(tags=["Docker Containers & Stacks"])


class OrderEntry(BaseModel):
    kind: str = Field(max_length=8)
    name: str = Field(max_length=128)
    wait: str = Field(default="healthy", max_length=10)
    seconds: int = Field(default=0, ge=0, le=600)
    limit: int = Field(default=180, ge=10, le=1800)


class OrderBody(BaseModel):
    entries: list[OrderEntry] = Field(default_factory=list, max_length=40)


def _apps() -> list[str]:
    from backend.services.docker_stacks import list_all_stacks

    return sorted({str(s.get("name") or "") for s in list_all_stacks()} - {""})


def _vms() -> list[dict[str, str]]:
    from backend.services import vm_qemu

    return [
        {"id": str(v.get("id")), "name": str(v.get("name") or v.get("id"))} for v in vm_qemu.load_vms() if v.get("id")
    ]


def _picture() -> dict[str, Any]:
    from backend.services import start_order

    return {"entries": start_order.load(), "apps": _apps(), "vms": _vms()}


@router.get(
    "/start-order",
    dependencies=[Depends(require_scope("containers:read", "containers:manage", "vms:read"))],
)
async def get_start_order() -> dict[str, Any]:
    """The whole list in order, with the apps and machines that could be added."""
    return await asyncio.to_thread(_picture)


def _vm_turns(entries: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """The machines in the list in their order, with how each waits: what only someone who may
    manage machines changes. Apps moved around them leave it as it is."""
    return [
        (e.get("name"), e.get("wait") or "healthy", int(e.get("seconds") or 0), int(e.get("limit") or 0))
        for e in entries
        if e.get("kind") == "vm"
    ]


@router.put("/start-order", dependencies=[Depends(require_scope("containers:manage"))])
async def put_start_order(
    body: OrderBody, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Keeps the list. Adding, moving or removing a machine also needs the right to manage
    machines; what runs now counts as started, so the order acts from the next start on."""
    from backend.services import start_order
    from backend.services.container_mutator import docker_request

    entries = [e.model_dump() for e in body.entries]
    if _vm_turns(start_order.load()) != _vm_turns(entries) and not principal.has_any_scope(
        "vms:manage", "system:config"
    ):
        raise HTTPException(
            status_code=403, detail="Changing where a virtual machine starts needs the right to manage machines."
        )

    def keep() -> list[dict[str, Any]]:
        vms = {v["id"] for v in _vms()}
        return start_order.save(entries, set(_apps()), vms, docker_request)

    try:
        kept = await asyncio.to_thread(keep)
    except SaidError as e:
        raise ApiError(400, str(e), str(e.text.get("msg_key") or "").removeprefix("srv."), text=e.text) from None
    return {"entries": kept}
