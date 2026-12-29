"""The page Notification settings › Alerts, and what an administrator changes there (notifui-3).

What the choices are and where they are kept: alert_choices.py, which the alerts themselves go by. This module
is above everything it shows (the levels, the switches, App Center's, the counts), and only the API uses it.
"""

from __future__ import annotations

from typing import Any

from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import (
    alert_counts,
    app_center_prefs,
    app_watch,
    drive_alerts,
    monitor_alerts,
    monitor_levels,
    notifications,
    pool_alerts,
    stats_collector,
)
from backend.services.alert_choices import ALERTS, ALWAYS, ALWAYS_SENT, BY_ID, HISTORY, TELL, Alert, rule_of


class ChoiceError(ValueError):
    """A choice that can't be kept; the message says why."""


def _switched_on(cfg: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return all(cfg.get(k, True) for k in keys)


def _is_on(alert: Alert, saved: dict[str, Any], app_alerts: dict[str, bool]) -> bool:
    if alert.asked:
        return bool(monitor_levels.reading_of(saved, alert.reading).get("on"))
    if alert.app_choice and not app_alerts.get(alert.app_choice, True):
        return False
    return not rule_of(saved, alert.id).get("off")


def page() -> dict[str, Any]:
    """Everything Notification settings › Alerts draws."""
    saved = monitor_levels.saved()
    cfg = notifications.load_notification_config()
    app_alerts = app_center_prefs.read()["alerts"]
    levels = monitor_alerts.page()
    by_reading = {r["id"]: r for r in levels["readings"]}
    told = alert_counts.told()
    rows = []
    for a in ALERTS:
        rule = rule_of(saved, a.id)
        send = _switched_on(cfg, a.switches) and rule.get("send") is not False
        history = bool(rule.get("history")) or (a.news and not send)
        row: dict[str, Any] = {
            "id": a.id,
            "on": _is_on(a, saved, app_alerts),
            "where": HISTORY if history else TELL,
            "news": a.news,
            "keeps": a.keeps,
            "send": send,
            # all drive alerts off in Drive Health is not this row's to turn on
            "send_held": "drives" if "notify_on_smart" in a.switches and not cfg.get("notify_on_smart", True) else "",
            "told": told["alerts"].get(a.id, 0),
            "reading": a.reading,
        }
        if a.reading:
            r = by_reading[a.reading]
            stored = monitor_levels.reading_of(saved, a.reading)
            own = bool({"warn", "crit", "minutes"} & set(stored)) if a.asked else bool(stored.get("on"))
            row["kiboto"] = {**r["kiboto"], "minutes": monitor_alerts.KIBOTO_MINUTES[a.reading]}
            row["levels"] = {**({k: r[k] for k in ("warn", "crit", "minutes")} if own else row["kiboto"]), "own": own}
        rows.append(row)
    return {
        "alerts": rows,
        # who can be told at all: said on the page while the household's e-mail and services are off
        "sending": notifications.who_is_told(cfg),
        # `reaches`: whether somebody gets it at all, whatever its switch says; who is not said
        "always": [
            {
                "id": k,
                "send": _switched_on(cfg, keys),
                "reaches": any(notifications.who_gets(cfg, *ALWAYS_SENT[k]).values()),
            }
            for k, keys in ALWAYS.items()
        ],
        "own": [{**o, "told": told["own"].get(o["id"], 0)} for o in monitor_alerts.own_page(saved)],
        "drives": levels["drives"],
        "specs": {k: {"id": k, **v} for k, v in monitor_alerts.SPEC.items()},
        "targets": monitor_alerts.targets(levels["drives"]),
        "minutes_max": monitor_alerts.MINUTES_MAX,
        "own_max": monitor_alerts.OWN_MAX,
        "name_max": monitor_alerts.NAME_MAX,
    }


# --- changing it -------------------------------------------------------------------------------
def _set_rule(alert_id: str, **changes: bool | None) -> None:
    """Keeps only what differs from Kiboto's own: a rule with nothing in it goes."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = read_json(path, {}) or {}
        cur = cur if isinstance(cur, dict) else {}
        rules = dict(monitor_levels.rules(cur))
        rule = {**rule_of(cur, alert_id), **changes}
        rule = {k: v for k, v in rule.items() if v is not None}
        if rule:
            rules[alert_id] = rule
        else:
            rules.pop(alert_id, None)
        cur.pop("rules", None)
        atomic_write_json(path, {**cur, "rules": rules} if rules else cur)


def set_send(alert_id: str, on: bool) -> None:
    """An alert to phones and by e-mail, or not. Off is this alert's own. On turns the switch for its kind on
    where that was off, and the kind's other alerts, which it kept quiet, stay as they were."""
    alert = BY_ID.get(alert_id)
    keys = alert.switches if alert else ALWAYS[alert_id]
    if alert:
        _set_rule(alert_id, send=None if on else False)
    if not on:
        return
    cfg = notifications.load_notification_config()
    off = [k for k in keys if not cfg.get(k, True)]
    if alert and "notify_on_smart" in off:
        raise ChoiceError("All drive alerts are off in Drive Health's settings")
    if not off:
        return
    for other in ALERTS:
        if other.id != alert_id and set(off) & set(other.switches) and not _switched_on(cfg, other.switches):
            _set_rule(other.id, send=False)
    notifications.turn_on(off)


def _switch(alert: Alert, on: bool) -> None:
    if alert.asked:
        monitor_alerts.set_levels(alert.reading, on=on)
    elif alert.app_choice:
        app_center_prefs.save({"alerts": {alert.app_choice: on}})
    else:
        _set_rule(alert.id, off=None if on else True)


def _tell_again(reading: str) -> None:
    """From History only back to Needs you. Each check tells a level once: one that was only written, and still
    stands, was told nobody, so it is due again."""
    if not reading:
        return
    monitor_alerts.tell_again(reading)
    if reading == "cpu_temp":
        stats_collector.tell_cpu_again()
        notifications.forget_written("cpu_temp_")
    elif reading == "drive_temp":
        drive_alerts.forget_temperatures()
        notifications.forget_written("drive_temp_")
    elif reading == "pool_full":
        pool_alerts.tell_full_again()


def change(alert_id: str, body: dict[str, Any]) -> None:
    """One row's change: {on, where, send, levels: {warn, crit, minutes}, drives: {id: {warn, crit}}, kiboto}."""
    alert = BY_ID.get(alert_id)
    if alert is None:
        if alert_id not in ALWAYS:
            raise ChoiceError("There is no such alert")
        if {k for k, v in body.items() if v is not None} != {"send"} or body["send"] is not True:
            raise ChoiceError("This alert always tells you. Each person can silence it for themselves, for a week")
        set_send(alert_id, True)
        return
    if (body.get("levels") or body.get("drives") or body.get("kiboto")) and not alert.reading:
        raise ChoiceError("This alert has no level")
    if body.get("drives") and alert.reading != "drive_temp":
        raise ChoiceError("Only the drives' heat has a level for each drive")
    if body.get("kiboto"):
        monitor_alerts.forget_levels(alert.reading)
    elif body.get("levels") or body.get("drives"):
        monitor_alerts.set_levels(alert.reading, body.get("levels"), body.get("drives"), own=not alert.asked)
    if body.get("where") is not None:
        history = body["where"] == HISTORY
        if alert.keeps and history:
            raise ChoiceError("Turn this alert off instead: it stays in History")
        was = bool(rule_of(monitor_levels.saved(), alert_id).get("history"))
        _set_rule(alert_id, history=True if history else None)
        if was and not history:
            _tell_again(alert.reading)
            app_watch.tell_again(alert_id)
        if alert.news and not history:
            set_send(alert_id, True)
    if body.get("send") is not None:
        set_send(alert_id, bool(body["send"]))
    if body.get("on") is not None:
        _switch(alert, bool(body["on"]))
