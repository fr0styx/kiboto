"""The Virtual Machines Settings page: the household's settings for every machine (vm_household)
and what the page shows beside them, all read here so every value on the page comes from the
server: the memory the NAS keeps, where machines live, which machines start with the NAS and in
what order, who may make and use machines, the backup plans and a few host facts for experts.

Included before backend/api/vms.py, so /vms/household is matched before /vms/{vm_id}. Reads no
pool: the paths are the recorded places, and nothing here lists a folder.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import has_scope, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.services import vm_household

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
READ = [Depends(require_scope("vms:read", "system:config"))]
MAKERS = ("vms:manage", "system:config")  # who may make machines (the create route's scopes)
USERS = ("vms:write", "vms:console", "vms:manage", "system:config")  # who may open a machine's screen


class HouseholdBody(BaseModel):
    """The settings to change; those left out stay as they are."""

    model_config = ConfigDict(extra="forbid")
    memory: str | None = Field(None, pattern="^(auto|fixed)$")
    memory_gb: float | None = Field(None, ge=1.0, le=1024.0)
    network: str | None = Field(None, pattern="^(private|home)$")
    start_none: bool | None = None
    shutdown_wait_s: int | None = Field(None, ge=60, le=600)
    clipboard: bool | None = None
    backup_plan: str | None = Field(None, pattern="^([a-f0-9]{12})?$")
    auto_snapshots: bool | None = None
    makers: str | None = Field(None, pattern="^(admins|adults)$")
    cpu_kept: int | None = Field(None, ge=0, le=64)
    screen_scale: str | None = Field(None, pattern="^(fit|actual)$")
    keyboard_layout: str | None = Field(None, max_length=8)
    shutdown_mode: str | None = Field(None, pattern="^(shutdown|save)$")
    disks_place: str | None = Field(None, max_length=1024)
    images_place: str | None = Field(None, max_length=1024)
    containers: bool | None = None


def _memory(settings: dict[str, Any]) -> dict[str, Any]:
    from backend.services import vm_host

    total = vm_host._get_host_memory_bytes() / 1024**3
    budget = vm_host.calculate_vm_budget(int(total * 1024**3), [])
    return {
        "total_gb": round(total, 1),
        "kept_gb": budget["host_reserve_gb"],
        "auto_kept_gb": max(2.0, round(0.10 * total, 2)),
        "machines_gb": budget["safe_max_vm_ram_gb"],
        "mode": settings["memory"],
    }


def _starts(vms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The machines that start with the NAS, in their turn: those in the shared start order of apps
    and machines first (ADR 0012), then the others by their own order. then_wait_s is the wait
    before the next one; ready: the next waits until this one is ready."""
    from backend.services import start_order, vm_qemu, vm_view

    names = {str(v.get("id")): str(v.get("name") or v.get("id")) for v in vms}
    out: list[dict[str, Any]] = []
    for e in start_order.load():
        if e["kind"] == "vm" and str(e["name"]) in names:
            seconds = e.get("wait") == "seconds"
            out.append(
                {
                    "id": e["name"],
                    "name": names[str(e["name"])],
                    "then_wait_s": int(e.get("seconds") or 0) if seconds else 0,
                    "ready": not seconds,
                }
            )
    own = [v for v in vm_qemu.autostart_plan(vms, skip=start_order.vm_ids()) if vm_view.autostart_view(v)["on"]]
    for i, v in enumerate(own):
        nxt = own[i + 1] if i + 1 < len(own) else {}
        out.append(
            {
                "id": v["id"],
                "name": names.get(str(v["id"]), str(v["id"])),
                "then_wait_s": int(nxt.get("autostart_delay_s") or 0),
                "ready": False,
            }
        )
    return out


def _roles() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """The roles whose people may make machines, and those who may open a machine's screen."""
    from backend.users_db import list_roles

    makers, users = [], []
    for r in list_roles():
        scopes = r.get("scopes") or []
        named = {"id": str(r.get("id") or ""), "name": str(r.get("name") or "")}
        if any(has_scope(scopes, s) for s in MAKERS):
            makers.append(named)
        if any(has_scope(scopes, s) for s in USERS):
            users.append(named)
    return makers, users


def _advanced(tel_bridges: list[str]) -> dict[str, Any]:
    """Host facts for experts: the ports the NAS reaches its network through (never given to a
    machine), the network bridges and the PCI cards kept for machines."""
    from backend.services import vm_pci, vm_uplink

    try:
        uplinks = vm_uplink.uplink_ports()
    except (OSError, ValueError) as e:  # a missing `ip` or /sys says nothing: no port named
        logger.info("[VMs] The NAS's network ports were not read: %s", e)
        uplinks = []
    return {"uplinks": uplinks, "bridges": tel_bridges, "cards_kept": len(vm_pci.reserved_slots())}


def household_view() -> dict[str, Any]:
    import backend.api.vm_move as move_api
    from backend.services import vm_backup_plans, vm_host, vm_move, vm_net, vm_qemu

    settings = vm_household.read()
    vms = vm_qemu.load_vms()
    makers, users = _roles()
    nets = vm_net.networks()
    return {
        "settings": settings,
        "choices": {
            "shutdown_wait_s": list(vm_household.WAITS),
            "keyboard_layout": list(vm_household.KEYBOARDS),
            "host_threads": vm_host.host_threads(),
            "places": move_api.place_choices(),
        },
        "memory": _memory(settings),
        "home_network": any(n.get("kind") == "home" for n in nets),
        "places": {
            "machines": vm_move.disks_place(),
            "images": vm_host.iso_folder(),
            "old_copies": move_api.old_copies(vms),
        },
        "starts": _starts(vms),
        "makers": makers,
        "users": users,
        "plans": [{"id": p["id"], "name": p.get("name") or p["id"]} for p in vm_backup_plans.list_plans()],
        "advanced": _advanced(vm_host.scan_bridges(fallback=False)),
        **_containers(),
    }


def _containers() -> dict[str, Any]:
    """Whether light machines (LXC containers) can run here, and if not, why (lxc_probe)."""
    from backend.services import lxc_probe

    st = lxc_probe.status()
    out = {"containers_here": st["here"], "containers_edition": st["edition"], "containers_why": st["why"]}
    if st["edition"] == "companion":
        out["containers_checks"] = st["checks"]
    return out


@router.get("/household", dependencies=READ)
async def get_household():
    """The Virtual Machines Settings page: the household's settings and what the page shows."""
    return await asyncio.to_thread(household_view)


@router.put("/household", dependencies=[Depends(require_scope("system:config"))])
async def put_household(body: HouseholdBody):
    """Changes the household's settings for every machine (administrators only). A backup plan for
    new machines must exist. makers "adults" lets every adult make machines (backend/vm_makers.py);
    cpu_kept, screen_scale and keyboard_layout are Show advanced's. disks_place and images_place
    must be places the page offers (a pool here), or "" for where they always went."""
    changes = body.model_dump(exclude_none=True)
    import backend.api.vm_move as move_api

    for key, kind in (("disks_place", "machines"), ("images_place", "images")):
        if key in changes and not await asyncio.to_thread(move_api.offered, kind, changes[key]):
            raise ApiError(400, "Pick a place on a pool.", "vm_place_not_offered")
    if changes.get("containers") and not (await asyncio.to_thread(_containers))["containers_here"]:
        raise ApiError(409, "Light machines can't run here.", "lxc_unavailable")
    if changes.get("backup_plan"):
        from backend.services import vm_backup_plans

        if vm_backup_plans.get_plan(changes["backup_plan"]) is None:
            raise ApiError(404, "That backup plan is gone.", "vm_plan_gone")
    try:
        await asyncio.to_thread(vm_household.update, changes)
    except vm_household.Refused as e:
        raise ApiError(400, str(e), "vm_household_refused") from None
    if "makers" in changes:
        from backend import vm_makers

        vm_makers.forget()  # the next request of every adult reads the switch again
    return await asyncio.to_thread(household_view)


def for_new_machine(vm_id: str) -> list[str]:
    """What a new machine gets from the household: a place in the backup plan for new machines and
    automatic snapshots, when those are set. Returns what was done; one that fails is said in the
    log and left out (the machine is made all the same, and its own page can add it)."""
    s = vm_household.read()
    done = []
    if s["backup_plan"]:
        from backend.services import vm_backup_plans

        if vm_backup_plans.add_machine(s["backup_plan"], vm_id):
            done.append("backup_plan")
    if s["auto_snapshots"]:
        from backend.services import vm_snapshots

        try:
            snap = vm_household.SNAPSHOTS
            vm_snapshots.save_schedule(vm_id, enabled=True, cadence=snap["cadence"], keep=snap["keep"])
            done.append("auto_snapshots")
        except (OSError, ValueError) as e:
            logger.warning("[VMs] Automatic snapshots were not set for %s: %s", vm_id, e)
    return done
