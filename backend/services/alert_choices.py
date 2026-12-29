"""What the household wants to hear of Kiboto's own alerts (Notification settings › Alerts, notifui-3).

Kiboto's alerts are the rows of ALERTS. For each one the administrators choose:

- the switch: off means nobody is told and nothing is written, except for `keeps` (a failed backup, a failed
  card copy, a stopped fan), which History always gets;
- "Show in Needs you" or "Only write in History". History only is a plain line there: not counted, no push,
  no e-mail. What is news anyway (a backup finished) is told as news or only written;
- whether it also goes to phones and by e-mail;
- for a reading (heat, load, memory, a pool, a fan's speed) the levels and the minutes. These are the
  Monitor's own levels (monitor_alerts.py): the page and Monitor › Alert levels show and change the same data.

One place each: levels, own alerts and the choices here in monitor_alerts.json (`readings`, `drives`, `own`,
`rules`); phones and e-mail for a whole kind stay the switches they were (notifications.json, `notify_on_…`,
which the older page and the API still write); the switch of the apps' alerts is App Center's
(app_center_prefs). A rule that is not there means: as Kiboto does it, so an update changes nothing.

ALWAYS are the alerts no rule can turn off or move to History for everybody, in line with the week a person
can silence one for at most (event_groups.week_at_most): a failing drive, a pool that lost a copy, a strange
sign-in, a power cut, and the heat at which Kiboto switches itself off. Whether they reach phones is still
the switch it was before; the page says so when one is off.

Nothing here is read by what protects the machine: the fans, switching off when too hot, the light bar and
the safe shutdown go by the readings themselves.

This module only says what the choices are, for whoever writes or sends an alert; it imports none of them.
The page and what changes a choice are in alert_page.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.services import monitor_levels

TELL, HISTORY, OFF = "tell", "history", "off"


@dataclass(frozen=True)
class Alert:
    """One row: `kinds` are the names of its texts (event_groups.kind_of, whole or up to a dot); `reading` the
    Monitor's reading behind it; `news` never needs a look; `switches` (all of them) send it to phones and by
    e-mail; `keeps` History has it even when it is off; `asked`: only told once an administrator turns it on;
    `app_choice`: its switch is this one in App Center."""

    id: str
    kinds: tuple[str, ...]
    reading: str = ""
    news: bool = False
    switches: tuple[str, ...] = ()
    keeps: bool = False
    asked: bool = False
    app_choice: str = ""


ALERTS: tuple[Alert, ...] = (
    Alert("cpu_temp", ("cpu_hot", "monlevel.cpu_temp"), "cpu_temp", switches=("notify_on_temp",)),
    Alert(
        "drive_temp",
        ("drive_temp", "monlevel.drive_temp"),
        "drive_temp",
        switches=("notify_on_smart", "notify_on_temp", "drive_alert_hot"),
    ),
    Alert("fan_stop", ("fan_stall",), switches=("notify_on_fan",), keeps=True),
    Alert(
        "app_trouble",
        ("app_crashed", "app_restarting", "app_unhealthy", "app_dead", "app_well"),
        switches=("notify_on_container",),
        app_choice="crash",
    ),
    Alert(
        "backup_ok",
        ("backup_ok", "offsite_ok", "cloud_sync_ok", "replication_ok", "vm_plan_ok", "sync_ok"),
        news=True,
        switches=("notify_on_backup",),
    ),
    Alert(
        "backup_failed",
        (
            "backup_failed",
            "backup_overdue",
            "offsite_failed",
            "cloud_sync_failed",
            "replication_failed",
            "vm_plan_failed",
            "vm_plan_test_failed",
            "sync_stopped",
        ),
        switches=("notify_on_backup",),
        keeps=True,
    ),
    Alert("pool_full", ("pool.pool_full", "monlevel.pool_full"), "pool_full"),
    Alert("docker_down", ("docker_down", "docker_back"), switches=("notify_on_container",)),
    Alert("copy_failed", ("copy_failed",), switches=("notify_on_copy",), keeps=True),
    Alert("copy_ok", ("copy_done", "copy_verified"), news=True, switches=("notify_on_copy",)),
    Alert(
        "app_updates",
        ("app_updates", "app_updates_database"),
        news=True,
        switches=("notify_on_container",),
        app_choice="updates",
    ),
    Alert("memory", ("monlevel.memory",), "memory", asked=True),
    Alert("cpu_load", ("monlevel.cpu_load",), "cpu_load", asked=True),
    Alert("fan_slow", ("monlevel.fan",), "fan", switches=("notify_on_fan",), asked=True),
)
BY_ID = {a.id: a for a in ALERTS}
_BY_KIND = {kind: a for a in ALERTS for kind in a.kinds}
# what always tells everybody it is for, and the switches (from before) that keep it from phones and e-mail
ALWAYS: dict[str, tuple[str, ...]] = {
    "drive_failing": ("notify_on_smart", "drive_alert_verdict", "drive_alert_check", "drive_alert_life"),
    "pool_trouble": (),
    "signin": (),
    "power_cut": ("notify_on_ups",),
    "too_hot": ("notify_on_temp",),
}
# as what each of them is sent: its kind and how serious it is
ALWAYS_SENT: dict[str, tuple[str, str]] = {
    "drive_failing": ("smart", "critical"),
    "pool_trouble": ("storage", "critical"),
    "signin": ("security", "warning"),
    "power_cut": ("ups", "critical"),
    "too_hot": ("temp", "critical"),
}
_BACK_TO_NORMAL = ("app_well", "docker_back", "pool.fixed")  # part of the alert before it, not another one


def alert_of(details: Any) -> Alert | None:
    """The row an entry or a message belongs to, by its text's name; None for every other alert."""
    from backend.event_groups import kind_of

    kind = kind_of(details)
    if kind == "pool.fixed":  # a pool that has room again belongs to the one that filled up
        params = details.get("params")
        full = isinstance(params, dict) and str(params.get("id") or "").endswith(":full")
        return BY_ID["pool_full"] if full else None
    while kind:
        if kind in _BY_KIND:
            return _BY_KIND[kind]
        kind = kind.rpartition(".")[0]
    return None


def is_told(details: Any) -> bool:
    """False for the note that something works again or is back to normal."""
    from backend.event_groups import kind_of

    title_key = str(details.get("title_key") or "") if isinstance(details, dict) else ""
    return kind_of(details) not in _BACK_TO_NORMAL and not title_key.endswith(".ok")


def rule_of(cfg: dict[str, Any], alert_id: str) -> dict[str, Any]:
    """What the household chose for one alert; {} is as Kiboto does it."""
    rule = monitor_levels.rules(cfg).get(alert_id)
    return rule if isinstance(rule, dict) else {}


def place_of(details: Any) -> str:
    """Where the household wants an entry: TELL (as Kiboto does it), HISTORY, or OFF (nowhere)."""
    alert = alert_of(details)  # first: an entry about a damaged file must not read that file again
    if alert is None:
        return TELL
    rule = rule_of(monitor_levels.saved(), alert.id)
    if rule.get("off"):
        return HISTORY if alert.keeps else OFF
    return HISTORY if rule.get("history") else TELL


def may_send(details: Any) -> bool:
    """Whether an alert that is told also goes to phones and by e-mail, as far as its own rule says (the
    switches for a whole kind are asked by send_notification)."""
    alert = alert_of(details)
    return alert is None or rule_of(monitor_levels.saved(), alert.id).get("send") is not False
