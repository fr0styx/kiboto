"""Notification settings › Alerts (notifui-3): which of Kiboto's alerts tell the household, when and where, and the
household's own alerts. The levels are the ones of Monitor › Alert levels (services/monitor_alerts.py)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.services import alert_counts, alert_page, monitor_alerts

router = APIRouter(
    prefix="/notifications/alerts",
    tags=["Notifications & Alerts"],
    dependencies=[Depends(require_scope("system:config"))],
)


class LevelPair(BaseModel):
    warn: float | None = None
    crit: float | None = None


class LevelsIn(LevelPair):
    minutes: int | None = Field(default=None, ge=1, le=monitor_alerts.MINUTES_MAX)


class AlertChange(BaseModel):
    """What is not sent stays as it is."""

    on: bool | None = None
    where: Literal["tell", "history"] | None = Field(default=None, description="Needs you (or news), or History only")
    send: bool | None = Field(default=None, description="Also to phones and by e-mail")
    levels: LevelsIn | None = Field(default=None, description="The household's own; null in it is no such level")
    drives: dict[str, LevelPair | None] | None = Field(default=None, max_length=monitor_alerts.MAX_DRIVES)
    kiboto: bool | None = Field(default=None, description="Back to Kiboto's own levels and minutes")


class OwnAlertIn(BaseModel):
    """An alert of the household's own; when one is changed, what is not sent stays as it is."""

    name: str | None = Field(default=None, max_length=monitor_alerts.NAME_MAX)
    on: bool | None = None
    reading: Literal["cpu_temp", "drive_temp", "cpu_load", "memory", "pool_full", "fan"] | None = None
    target: str | None = Field(default=None, max_length=128, description='One drive, pool or fan; "" for any')
    target_name: str | None = Field(default=None, max_length=128)
    below: bool | None = Field(default=None, description="Under the level, not over it")
    level: float | None = None
    minutes: int | None = Field(default=None, ge=0, le=monitor_alerts.MINUTES_MAX)
    where: Literal["tell", "history"] | None = None
    push: bool | None = None
    email: bool | None = Field(default=None, description="E-mail and the household's other services")


class WouldTellIn(LevelPair):
    reading: Literal["cpu_temp", "drive_temp", "cpu_load", "memory", "pool_full", "fan"]
    minutes: int = Field(ge=0, le=monitor_alerts.MINUTES_MAX)
    below: bool | None = None
    target: str = Field(default="", max_length=128)
    days: Literal[1, 7] = 1


class WouldTellOut(BaseModel):
    times: int | None = Field(description="How often, by the stored readings; null where they cannot say")


@router.get("")
def get_alerts() -> dict[str, Any]:
    """Kiboto's alerts with the household's choices, the ones that always tell, the household's own alerts, and
    how often each told somebody in the last 24 hours."""
    return alert_page.page()


@router.post("/would-tell", response_model=WouldTellOut)
def would_tell(req: WouldTellIn) -> WouldTellOut:
    """How often such levels would have told somebody, by the readings kept every five minutes."""
    target = req.target
    if target and req.reading == "drive_temp":
        target = alert_counts.drive_name(target)
        if not target:
            return WouldTellOut(times=None)
    times = alert_counts.would_tell(req.reading, req.warn, req.crit, req.minutes, req.days, req.below, target)
    return WouldTellOut(times=times)


@router.post("/own")
def make_own_alert(req: OwnAlertIn) -> dict[str, Any]:
    """Makes an own alert on one of the Monitor's readings."""
    return _kept(lambda: monitor_alerts.save_own("", req.model_dump()))


@router.put("/own/{own_id}")
def change_own_alert(own_id: str, req: OwnAlertIn) -> dict[str, Any]:
    return _kept(lambda: monitor_alerts.save_own(own_id, req.model_dump()))


@router.delete("/own/{own_id}")
def delete_own_alert(own_id: str) -> dict[str, Any]:
    return _kept(lambda: monitor_alerts.delete_own(own_id))


@router.put("/{alert_id}")
def change_alert(alert_id: str, req: AlertChange) -> dict[str, Any]:
    """Changes one of Kiboto's alerts. A failing drive, a pool that lost a copy, a strange sign-in, a power cut and
    the heat that switches Kiboto off cannot be turned off here."""
    body = req.model_dump(exclude_unset=True)
    return _kept(lambda: alert_page.change(alert_id, body))


def _kept(change: Any) -> dict[str, Any]:
    try:
        change()
    except (alert_page.ChoiceError, monitor_alerts.LevelError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return alert_page.page()
