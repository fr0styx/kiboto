"""The root service ("host door", ADR 0006) watched on Kiboto OS (D3). The web process has no root
there, so while the door is down every pool, share, network and power action fails. Two missed
pings in a row (a few minutes apart, so a restart of the door is not an alert) send one alert;
an answer again after that sends one "back" note."""

from __future__ import annotations

from typing import Any

from backend.config import logger

EVERY_SECS = 300
_STATE: dict[str, Any] = {"at": 0.0, "missed": 0, "told": False}


def _watched() -> bool:
    from backend import runtime

    return runtime.without_root()


def check(now: float, answers=None, send=None) -> str:
    """One look, at most every EVERY_SECS: "" (nothing to say), "down" or "back" when told."""
    if now - _STATE["at"] < EVERY_SECS or not _watched():
        return ""
    _STATE["at"] = now
    from backend import door
    from backend.services.notifications import alert_text, send_notification

    ok = (answers or door.answers)()
    send = send or send_notification
    if ok:
        _STATE["missed"] = 0
        if not _STATE["told"]:
            return ""
        _STATE["told"] = False
        send(
            title="Kiboto's root service is running again",
            message="Pools, shares, network and power settings can be changed again.",
            level="info",
            event_type="system",
            dedup_key="root-service-back",
            text=alert_text("root_service_back"),
        )
        return "back"
    _STATE["missed"] += 1
    if _STATE["missed"] < 2 or _STATE["told"]:
        return ""
    _STATE["told"] = True
    logger.error("[Door] The root service has not answered for %s minutes", EVERY_SECS // 60 * 2)
    send(
        title="Kiboto's root service is not running",
        message=(
            "Changes to pools, shares, network and power can't be made until it runs again. "
            "Restart the machine; if it stays, the diagnostics file under About says why."
        ),
        level="critical",
        event_type="system",
        dedup_key="root-service-down",
        text=alert_text("root_service_down"),
    )
    return "down"
