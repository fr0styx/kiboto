"""Videos' "Use the graphics chip" (Video settings, for administrators): whether conversions run on
the GPU, and turning it on, which first runs a 5-second test clip through it (decoded, resized and
converted there, as films are). The work is in backend/services/video_gpu.py; nothing here reads a
video or wakes a drive. "Scale on the graphics chip" (PUT /videos/gpu/scale) was removed: films the
chip carries are resized there as part of "Use the graphics chip", and the route answers 410.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.auth import require_scope
from backend.errors import ApiError
from backend.services import video_gpu

router = APIRouter(tags=["Videos"])
CONFIG = Depends(require_scope("system:config"))


class GpuChip(BaseModel):
    present: bool  # a GPU is passed in (a render node in /dev/dri)
    drivers: list[str]  # the VA-API drivers installed ("iHD", "radeonsi", …)


class GpuState(BaseModel):
    on: bool
    decode: bool  # films the chip carries are decoded and resized on it (Intel Quick Sync)
    encode: bool  # conversions encode on the GPU (Intel Quick Sync)
    codecs: list[str] = []  # the codecs whose films stay on the chip the whole way ("h264", "hevc")
    reason: str  # why it is off: no_chip, failed, too_slow, crashed, stopped, forced_off; "" when on or never tried
    detail: str  # the error behind the reason, in the driver's words
    tested_at: float | None
    testing: bool
    chip: GpuChip
    forced_off: bool  # KIBOTO_VIDEO_HWENC=off


class GpuIn(BaseModel):
    on: bool


@router.get("/videos/gpu", dependencies=[CONFIG])
def gpu_state() -> GpuState:
    """Whether conversions use the graphics chip, what its last test found and whether one is passed in."""
    return GpuState(**video_gpu.overview())


async def _tested() -> dict:
    """The test in a worker thread; past its limit the page gets an answer and the test goes on."""
    return await asyncio.wait_for(asyncio.to_thread(video_gpu.turn_on), video_gpu.TEST_LIMIT_S + 5)


@router.put("/videos/gpu", dependencies=[CONFIG])
async def gpu_set(body: GpuIn) -> GpuState:
    """Turns the graphics chip off, or on after a 5-second test clip passes on it (as H.264 or HEVC:
    decoded, made smaller and converted there). It stays off when the test fails, with the reason.
    409 while a test runs, also for turning it off, which the test's end would undo. A test that
    takes longer than a minute answers with testing true and ends off."""
    try:
        if not body.on:
            return GpuState(**video_gpu.turn_off())
        state = await _tested()
    except video_gpu.Testing as e:
        raise ApiError(409, "A test of the graphics chip is running already.", "already_running") from e
    except TimeoutError:
        state = video_gpu.overview()  # the test goes on in its thread and ends "too slow"
    return GpuState(**state)


@router.put("/videos/gpu/scale", dependencies=[CONFIG], include_in_schema=False)
def gpu_scale_set() -> None:
    """Removed: films the graphics chip carries are resized there as part of "Use the graphics chip"."""
    raise ApiError(
        410, "Scale on the graphics chip was removed: Use the graphics chip resizes films there too.", "removed"
    )
