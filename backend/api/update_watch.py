"""The daily update check (Settings decision 5): once a day, unless turned off, ask whether a newer
Kiboto is ready for this server's channel, mark Settings and send one alert per new version."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth import require_scope
from backend.config import logger
from backend.services import update_watch

router = APIRouter(tags=["System"])
FIRST_WAIT_SECS = 300  # not in the busy first minutes after a start
LOOK_EVERY_SECS = 3600


class UpdateWatchIn(BaseModel):
    daily: bool | None = None
    # "beta", the channel before Preview, is still taken and kept as Preview
    channel: Literal["stable", "preview", "edge", "beta"] | None = None


def _said(st: dict[str, Any]) -> dict[str, Any]:
    return {
        "daily": st["daily"],
        "last_check": st["last_check"],
        "available": st["available"],
        "latest": st["latest"],
        "channel": update_watch.channel(),
    }


@router.get("/system/update-watch", dependencies=[Depends(require_scope("system:view"))])
def get_update_watch() -> dict[str, Any]:
    return _said(update_watch.state())


@router.put("/system/update-watch", dependencies=[Depends(require_scope("system:config"))])
def put_update_watch(req: UpdateWatchIn) -> dict[str, Any]:
    if req.channel is not None:
        try:
            update_watch.set_channel(req.channel)
        except ValueError as exc:  # Preview on a machine that installs only releases
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if req.daily is not None:
        update_watch.set_daily(req.daily)
    return _said(update_watch.state())


def _announce(version: str) -> None:
    from backend.services.notifications import send_notification

    send_notification(
        title="A Kiboto update is ready",
        message=f"Version {version} is ready to install. Open Settings → System → Updates.",
        level="info",
        event_type="update",
        dedup_key=f"kiboto-update-{version}",
        text={
            "title_key": "alert.update_ready.title",
            "msg_key": "alert.update_ready.msg",  # gitleaks:allow (a text key)
            "params": {"version": version},
        },
    )


async def check_once(now: float | None = None) -> str:
    """One check, recorded; returns the version announced now ("" for none)."""
    from backend.api.system import check_system_updates

    now = time.time() if now is None else now
    try:
        result = await check_system_updates(force=True, channel=update_watch.channel())
    except (OSError, ValueError, RuntimeError) as e:  # recorded, and tried again tomorrow
        logger.debug("[UpdateWatch] check failed: %s", e)
        result = {"error": str(e) or type(e).__name__}
        from backend.services import console_screen

        await asyncio.to_thread(console_screen.note_update_check, result)
    version = update_watch.record(result, now)
    if version:
        await asyncio.to_thread(_announce, version)
    held = [str(n) for n in result.get("held_by") or []] if result.get("update_available") else []
    if held:  # once for each held version (services/update_held)
        from backend.services import update_held

        latest = str(result.get("latest_version") or result.get("latest_tag") or "")
        await asyncio.to_thread(update_held.note, latest, held)
    return version


async def _updater_left_alone() -> None:
    """An update the updater left alone because a light machine ran: Kiboto kept running, so it is said
    here, at the next hourly look (services/update_held.from_updater). Never raises."""
    from backend.services import update_held

    try:
        await asyncio.to_thread(update_held.from_updater)
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[UpdateWatch] The updater's last result was not read: %s", e)


async def watch_loop() -> None:
    """Started with the app; looks once an hour whether a day has passed since the last check."""
    await asyncio.sleep(FIRST_WAIT_SECS)
    while True:
        await _updater_left_alone()
        if update_watch.due(time.time()):
            await check_once()
        await asyncio.sleep(LOOK_EVERY_SECS)
