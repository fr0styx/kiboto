"""Videos' "Use the graphics chip" (Video settings, for administrators): whether conversions run on
the GPU, and turning it on, which first runs a 5-second test clip through it; "Scale on the graphics
chip" under it (off by default) resizes films made smaller on the GPU too. The work is in
backend/services/video_gpu.py; nothing here reads a video or wakes a drive.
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
    decode: bool  # conversions decode on the GPU (VA-API)
    encode: bool  # conversions encode on the GPU (Intel Quick Sync)
    scale: bool  # "Scale on the graphics chip": films made smaller are resized on the GPU (VA-API)
    scale10: bool  # 10-bit films too (their part of the test passed)
    scale_reason: str  # why resizing is off: failed, stopped; "" when on or never tried
    scale_detail: str  # the error behind it, in the driver's words
    scale_offered: bool = False  # whether this version offers resizing on the GPU at all (hidden since 2.1.6)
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
    """Turns the graphics chip off, or on after a 5-second test clip passes on it (decoding, converting
    or both). It stays off when the test fails, with the reason. 409 while a test runs, also for
    turning it off, which the test's end would undo. A test that takes longer than a minute answers
    with testing true and ends off."""
    try:
        if not body.on:
            return GpuState(**video_gpu.turn_off())
        state = await _tested()
    except video_gpu.Testing as e:
        raise ApiError(409, "A test of the graphics chip is running already.", "already_running") from e
    except TimeoutError:
        state = video_gpu.overview()  # the test goes on in its thread and ends "too slow"
    return GpuState(**state)


@router.put("/videos/gpu/scale", dependencies=[CONFIG])
async def gpu_scale_set(body: GpuIn) -> GpuState:
    """Turns "Scale on the graphics chip" off, or on after the test clip, made smaller on the GPU,
    passes (it stays off with the reason when it fails; 10-bit films only when their part passed).
    409 while a test runs, and while "Use the graphics chip" is off. A test that takes longer than a
    minute answers with testing true."""
    try:
        state = await asyncio.wait_for(asyncio.to_thread(video_gpu.set_scale, body.on), video_gpu.TEST_LIMIT_S + 5)
    except video_gpu.Testing as e:
        raise ApiError(409, "A test of the graphics chip is running already.", "already_running") from e
    except video_gpu.NotOn as e:
        raise ApiError(409, "Turn on the graphics chip first.", "gpu_off") from e
    except video_gpu.NotOffered as e:
        raise ApiError(
            409, "Resizing on the graphics chip is not available in this version.", "scale_not_offered"
        ) from e
    except TimeoutError:
        state = video_gpu.overview()  # the test goes on in its thread; resizing stays off until it passes
    return GpuState(**state)
