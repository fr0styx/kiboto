"""Scheduled power off and wake-up (audit A10). See backend/services/power_schedule.py."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.errors import ApiError
from backend.services import drive_sleep, night_restart, power_schedule

router = APIRouter(tags=["System"])


class PowerScheduleIn(BaseModel):
    enabled: bool = False
    off_at: str = Field("01:00", max_length=5)
    wake_at: str = Field("07:00", max_length=5)
    days: list[int] = [0, 1, 2, 3, 4, 5, 6]


@router.get("/system/power-schedule", dependencies=[Depends(require_scope("system:view"))])
def get_power_schedule() -> dict[str, Any]:
    return power_schedule.public_state()


@router.put("/system/power-schedule", dependencies=[Depends(require_scope("system:power"))])
def put_power_schedule(req: PowerScheduleIn) -> dict[str, Any]:
    try:
        return power_schedule.save(req.enabled, req.off_at, req.wake_at, req.days)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_settings", text=getattr(e, "text", None)) from e


class DriveSleepIn(BaseModel):
    minutes: int = Field(0, ge=0, le=600)


@router.get("/system/drive-sleep", dependencies=[Depends(require_scope("system:view"))])
def get_drive_sleep() -> dict[str, Any]:
    return drive_sleep.public_state()


@router.put("/system/drive-sleep", dependencies=[Depends(require_scope("system:power"))])
def put_drive_sleep(req: DriveSleepIn) -> dict[str, Any]:
    try:
        return drive_sleep.save(req.minutes)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_settings", text=getattr(e, "text", None)) from e


def _power_off() -> bool:
    """The same host shutdown as Settings: virtual machines first (saved when chosen), then the NAS."""
    from backend.api.system import machines_first, trigger_power_action

    machines_first(False, save=True)
    return trigger_power_action("shutdown")


async def power_schedule_loop(start_vm: Callable[[str], str] | None = None) -> None:
    """Once a minute; does nothing while the schedule is off and no restart at night is planned
    (night_restart, Kiboto OS). `start_vm` starts a virtual machine again that was shut down for one."""
    while True:
        await asyncio.sleep(power_schedule.sleep_seconds())
        await asyncio.to_thread(power_schedule.loop_once, _power_off)
        await asyncio.to_thread(night_restart.loop_once, start_vm)
