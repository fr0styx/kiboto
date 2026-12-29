"""Tells when an app needs a look, and when Docker stops answering.

The Apps page has shown an app that crashed, is caught restarting or whose health check fails
(docker_condition.NEEDS_LOOK) since SET-14, but only to someone who opened it; the Apps switch in
Notifications (notify_on_container) sent nothing. Here each app's condition is compared with the
last one told: an alert when it starts needing a look, an info when it works again (A11-QA-18).
What was told is kept in memory: after a restart an app still down is told once more. Docker itself not
answering twice in a row (about two minutes) is told once too, so an engine that did not come back
after an update or a crash is not found days later. Nothing here wakes a disk: Docker's own list.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.services.alert_choices import OFF, place_of
from backend.services.app_center_prefs import alert_on

_TOLD: dict[str, str] = {}  # app name -> the condition last told ("" = well)
_DOCKER = {"misses": 0, "told": False}
DOCKER_DOWN, DOCKER_BACK = "docker-down", "docker-back"  # one alert each, however long it lasts
_WORDS = {
    "crashed": "stopped by itself",
    "restarting": "keeps restarting",
    "unhealthy": "fails its health check",
    "dead": "could not be stopped or started",
}


def _send(send: Callable[..., Any] | None) -> Callable[..., Any]:
    if send is not None:
        return send
    from backend.services.notifications import send_notification

    return send_notification


def _off(kind: str) -> bool:
    from backend.services.notifications import CHOICE_ERRORS, alert_text

    try:
        return place_of(alert_text(kind)) == OFF
    except CHOICE_ERRORS:  # send_notification says so, and tells it
        return False


def tell_again(what: str) -> None:
    """An app that needs a look ("app_trouble"), or Docker not answering ("docker_down"), was only written in
    History, and is wanted in Needs you now: the next look tells it while it lasts."""
    from backend.services.notifications import forget_written

    if what == "docker_down":
        _DOCKER["told"] = False
        forget_written(DOCKER_DOWN)
    elif what == "app_trouble":
        for name in list(_TOLD):
            _TOLD[name] = ""
            forget_written(f"app_{name}_")


def look(
    rows: list[dict[str, Any]] | None = None,
    state: dict[str, Any] | None = None,
    send: Callable[..., Any] | None = None,
) -> list[str]:
    """One look at Docker's list. Returns the apps an alert went out for."""
    from backend.services.notifications import alert_text

    if rows is None or state is None:
        from backend.hardware import docker_stats

        rows = docker_stats.read_docker_containers(force=True) if rows is None else rows
        state = docker_stats.docker_state() if state is None else state
    told: list[str] = []
    if state.get("available") and not state.get("answering"):
        _DOCKER["misses"] += 1
        if _off("docker_down"):
            _DOCKER["told"] = False  # whoever turns it on again while Docker is still down is told
        elif _DOCKER["misses"] >= 2 and not _DOCKER["told"]:
            _DOCKER["told"] = True
            _send(send)(
                "Docker is not answering",
                "Apps may be down: Docker did not answer for two minutes. Restarting the machine usually brings it back.",
                level="critical",
                event_type="container",
                dedup_key=DOCKER_DOWN,
                text=alert_text("docker_down"),
            )
            told.append("docker")
        return told  # the list is an old one: nothing to say about the apps
    if _DOCKER["told"]:
        _send(send)(
            "Docker answers again",
            "Docker answers again.",
            level="info",
            event_type="container",
            dedup_key=DOCKER_BACK,
            text=alert_text("docker_back"),
        )
    _DOCKER.update(misses=0, told=False)
    if not alert_on("crash"):  # App Center → Settings → Tell the admins when
        _TOLD.clear()  # whoever turns it on again is told of the apps that still need a look
        return told
    present = set()
    for row in rows or []:
        name = str(row.get("name") or "")
        if not name:
            continue
        present.add(name)
        word = row.get("condition_word", row.get("condition"))  # the one word; `condition` is the full picture
        condition = str(word or "") if row.get("needs_look") and isinstance(word, str) else ""
        was = _TOLD.get(name, "")
        if condition == was:
            continue
        _TOLD[name] = condition
        if condition:
            what = _WORDS.get(condition, condition)
            _send(send)(
                f"{name} needs a look",
                f"The app {name} {what}. Its log is on the Apps page.",
                level="warning",
                event_type="container",
                dedup_key=f"app_{name}_{condition}",
                text=alert_text(f"app_{condition}", name=name),
            )
            told.append(name)
        elif was:  # told it needed a look: told it works again (A11-QA-18)
            _send(send)(
                f"{name} works again",
                f"The app {name} works again.",
                level="info",
                event_type="container",
                dedup_key=f"app_{name}_well",
                text=alert_text("app_well", name=name),
            )
            told.append(name)
    for gone in set(_TOLD) - present:
        del _TOLD[gone]  # removed apps are not told about
    return told
