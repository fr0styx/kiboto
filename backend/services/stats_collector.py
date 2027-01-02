import concurrent.futures
import json
import logging
import os
import re
import sqlite3
import threading
import time
import traceback
from typing import Any, Optional

from backend.config import (
    CLIENT_PREFS_FILE,
    DB_PATH,
    ENABLE_FB,
    FAN_CPU_HOLD_SECS,
    FAN_DISK_HOLD_SECS,
    FAN_FAILSAFE_PWM,
    FAN_MAX_PWM,
    FAN_MIN_PWM,
    FAN_SPINUP_GRACE_SECS,
    FAN_STATE_FILE,
    FAN_ZERO_RPM_DEFAULT_NVME_CEILING,
    FAN_ZERO_RPM_DEFAULT_START_TEMP,
    FAN_ZERO_RPM_DEFAULT_STOP_TEMP,
    FAN_ZERO_RPM_STOP_DELAY,
    HDD_CRITICAL_TEMP,
    LED_STATE_FILE,
    NVME_CRITICAL_TEMP,
    get_server_hostname,
    is_using_default_password,
    logger,
)
from backend.db import log_metrics
from backend.fsutil import SETTINGS_RECHECK_SECS, read_json, read_json_cached
from backend.hardware.chassis import ChassisEngine, machine_names
from backend.hardware.cpu import read_cpu_temp, read_cpu_util
from backend.hardware.disks import kept_readings, poll_all_disks_smart, read_disk_temps_and_io
from backend.hardware.docker_stats import docker_state, read_docker_containers
from backend.hardware.fans import (
    apply_zone_pwm,
    calc_curve_pwm,
    curve_of,
    get_acoustic_sweep_status,
    get_hold_remaining,
    read_fans,
    set_fan_pwm,
)
from backend.hardware.host_telemetry import (
    get_cpu_telemetry,
    get_dmi_telemetry,
    get_gpu_telemetry,
    get_npu_telemetry,
    get_os_telemetry,
)
from backend.hardware.led import apply_led_state, find_led_port, send_led_packet
from backend.hardware.memory import read_mem
from backend.hardware.network import read_ip, read_network_rates
from backend.hardware.screen import (
    get_effective_brightness,
    is_in_time_window,
    set_screen_brightness,
)
from backend.hardware.storage import (
    get_current_layout,
    read_storage,
    read_uptime,
)
from backend.hardware.unraid import read_unraid_status
from backend.hardware.ups import last_reading as last_ups_reading
from backend.hardware.ups import read_ups_status
from backend.hardware.ups_state import power_state
from backend.ignored_errors import ignored
from backend.services import (
    alert_rules,
    app_logos,
    collector_pace,
    front_screen,
    listing_cache,
    memory_watch,
    monitor_levels,
)
from backend.services.broadcaster import broadcaster
from backend.services.copy_engine import check_media_slot_transitions, read_media_slots
from backend.services.fan_control import fan_settings as _fan_settings  # moved out (ARC-5)
from backend.services.fan_control import run_fan_control as _run_fan_control
from backend.services.fan_control import steering
from backend.services.notifications import COOLDOWN_S, NOTIFICATIONS_FILE, held_back, send_notification
from backend.services.rag_reindex_status import get_reindex_status as get_ai_reindex_status
from backend.services.stats_delta import StatsDeltaEncoder
from backend.state import Z_STATE, add_event, event_text, events_snapshot

logger = logging.getLogger("Kiboto")

_notify_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="zett_notify")


def _people_rev() -> int:
    """In the live stats as security.people_rev: People reloads its lists when it moves (SET-19)."""
    from backend.users_db import people_rev

    return people_rev()


def _text(name: str, **params) -> dict:
    """The message keys of alert.<name> with its values: the alert in the household's language and
    the activity-log entry in the reader's (NUX-3)."""
    return {"title_key": f"alert.{name}.title", "msg_key": f"alert.{name}.msg", "params": params}


def _async_notify(**kwargs):
    """Dispatches notifications on a worker thread so slow webhooks never stall PWM fan loop updates."""
    try:
        _notify_executor.submit(send_notification, **kwargs)
    except Exception as e:
        logger.warning("[NOTIFY] Failed to queue async notification: %s", e)


_delta_encoder = StatsDeltaEncoder(version=1)
_delta_encoder_v2 = StatsDeltaEncoder(version=2)

CPU_REARM_C = 5
CPU_HOLD_S = 60.0  # a level counts once it was held this long: a peak of a few seconds is no news
CPU_DIP_S = 10.0  # readings under the level for no longer than this do not end it (a processor that slows itself down)
CPU_LATE_S = 1.0  # a round comes a little late: the 10 s of a dip are measured with this much room
CPU_STEP_S = 30.0  # one reading proves this much of the time until the next at most: a late round is no hot minute
CPU_GAP_S = 60.0  # readings further apart than this (a paused box, a changed clock) prove nothing between them
# What was alerted and is still going on: a hot CPU or a stalled fan alerts once per occurrence, not on
# every stats tick (a CPU at its warning level could fill the 100-entry event log).
_alerted: dict = {"cpu": "", "fans": set()}
# The CPU over time: `at` the last reading; `runs` how long it was at "warn", at "crit" and "cool"
# (CPU_REARM_C under the level it was alerted at), as _run_of keeps it.
_cpu_held: dict = {"runs": {}, "at": 0.0}


def _forget_cpu_hold() -> None:
    _cpu_held.update(runs={}, at=0.0)


def tell_cpu_again() -> None:
    """What was told about the processor is forgotten: one that stays hot is due again."""
    _alerted["cpu"] = ""


def _run_of(name: str, on: bool, now: float, passed: float) -> dict:
    """How long the CPU has been at a level: {"held": seconds, "on": at it now, "off": since when not}.
    The time at the level counts up and the time under it counts down again, so a level held for more than
    half of the time adds up, and one that is only reached now and then never does; a dip longer than
    CPU_DIP_S ends it at once."""
    run = _cpu_held["runs"].setdefault(name, {"held": 0.0, "on": False, "off": now, "max": 0.0})
    if run["on"]:
        run["held"] += min(passed, CPU_STEP_S)
        if not on:
            run["off"] = now
    else:
        ended = now - run["off"] > CPU_DIP_S + CPU_LATE_S
        run["held"] = 0.0 if ended else max(0.0, run["held"] - passed)
    run["on"] = on
    return run


def _cpu_alert_due(cpu_temp, warn, crit, now: float, may_tell=lambda level: True) -> tuple[str, float]:
    """("crit" or "warn", the highest reading) when the CPU has now been at that level for CPU_HOLD_S
    (_run_of says how that is counted), once per occurrence; else ("", 0). What `may_tell` holds back (an
    alert like it was sent within the half hour) does not count as told: it is due again at the next
    reading, for as long as it is hot. It re-arms once the CPU was CPU_REARM_C under the level it was
    alerted at for as long. Only what is told hangs on this: the fans, the switch-off and the light bar go
    by the reading itself."""
    if cpu_temp is None:
        return "", 0.0
    if not 0 <= now - _cpu_held["at"] <= CPU_GAP_S:
        _forget_cpu_hold()
    passed = now - _cpu_held["at"] if _cpu_held["at"] else 0.0
    _cpu_held["at"] = now
    runs = {}
    for name, level in (("warn", warn), ("crit", crit)):
        run = runs[name] = _run_of(name, cpu_temp >= level, now, passed)
        if run["on"]:
            run["max"] = max(cpu_temp, run["max"]) if run["held"] else cpu_temp

    told = _alerted["cpu"]
    if told:
        cool = _run_of("cool", cpu_temp <= (crit if told == "crit" else warn) - CPU_REARM_C, now, passed)
        if cool["on"] and cool["held"] >= CPU_HOLD_S:
            told = _alerted["cpu"] = "warn" if told == "crit" and cpu_temp >= warn else ""
            _cpu_held["runs"].pop("cool")

    held = {name for name, run in runs.items() if run["on"] and run["held"] >= CPU_HOLD_S}
    # on its way to the critical level: that one decides, unless it does not get there in a while
    rising = (runs["crit"]["on"] or runs["crit"]["held"] > 0) and runs["warn"]["held"] < 3 * CPU_HOLD_S
    if "crit" in held and told != "crit":
        due = "crit"
    elif "warn" in held and not told and not rising:
        due = "warn"
    else:
        return "", 0.0
    if not may_tell(due):
        return "", 0.0
    _alerted["cpu"] = due
    _cpu_held["runs"].pop("cool", None)  # measured from the level told now
    return due, runs[due]["max"]


def _degrees(value) -> str:
    return f"{round(float(value), 1):g}"


CPU_ALERTS = {"crit": ("cpu_temp_crit", "critical"), "warn": ("cpu_temp_warn", "warning")}  # dedup key, level


def _tell_cpu(level: str, at: float, highest: float) -> None:
    """The hot processor, once: the entry in the event log and the alert are one call, so the same
    30 minutes between two alerts hold for both."""
    params = {"level": _degrees(at), "max": _degrees(highest)}
    text = {
        "title_key": f"alert.cpu_hot.{level}.title",
        "msg_key": f"alert.cpu_hot.{level}.msg_held",
        "params": params,
    }
    held = "It was at {level} °C or more for a minute; the highest was {max} °C.".format(**params)
    if level == "crit":
        _async_notify(
            title="The processor got hot",
            message=f"{held} Check the fans and the airflow.",
            level=CPU_ALERTS[level][1],
            event_type="temp",
            dedup_key=CPU_ALERTS[level][0],
            text=text,
        )
    else:
        _async_notify(
            title="The processor runs warm",
            message=held,
            level=CPU_ALERTS[level][1],
            event_type="temp",
            dedup_key=CPU_ALERTS[level][0],
            text=text,
        )


def _check_health(bad, cpu_temp, ctrl_cpu_fan, fans, has_crit, now, all_disks=None):
    """Fan stalls, CPU temperature and drive health: events and notifications."""
    # Evaluate hardware health, stalls, and thermal alerts (unconditionally)
    notif_cfg = read_json_cached(NOTIFICATIONS_FILE, {}, max_age=SETTINGS_RECHECK_SECS)
    if not isinstance(notif_cfg, dict):
        notif_cfg = {}
    cpu_crit_threshold = notif_cfg.get("cpu_temp_threshold", 85)
    cpu_warn_threshold = max(50, cpu_crit_threshold - 10)

    if not ctrl_cpu_fan:
        Z_STATE.known_active_fans.discard(2)

    stalled_fans = []
    for i in Z_STATE.known_active_fans:
        if i >= len(fans):
            continue
        if i == 2 and not ctrl_cpu_fan:
            continue
        rpm = fans[i]
        if rpm == 0:
            pwm_key = f"pwm{i + 1}"
            st = Z_STATE.fan_state_tracker.get(pwm_key, {})
            cmd_pwm = st.get("current", 67)
            last_spinup = st.get("last_spinup_time", 0.0)
            # Suppress stall alert if the fan is commanded to 0 RPM (passive Zero RPM mode)
            # OR if it is within the 6.0-second spinup grace window
            is_suppressed = (cmd_pwm == 0) or ((now - last_spinup) < FAN_SPINUP_GRACE_SECS)
            if not is_suppressed:
                stalled_fans.append(i)

    is_failing_fan = bool(stalled_fans)
    # No CPU temperature sensor (VMs, some boards): judge on the other signals only.
    temp_known = cpu_temp is not None
    is_crit = has_crit or (temp_known and cpu_temp >= cpu_crit_threshold) or is_failing_fan
    is_warn = (len(bad) > 0) or (temp_known and cpu_temp >= cpu_warn_threshold)

    new_stalls = set(stalled_fans) - _alerted["fans"]
    _alerted["fans"] = set(stalled_fans)  # a fan that spins again can alert again later
    if new_stalls:
        stalled_names = [f"pwm{idx + 1}" for idx in stalled_fans]
        add_event(
            "error",
            "Fan Stall Detected",
            f"One or more cooling fans have stalled (0 RPM): channels {stalled_names}.",
            details={
                "fans": fans,
                "stalled_channels": stalled_names,
                **_text("fan_stall", fans=", ".join(stalled_names)),
            },
        )
        _async_notify(
            title="Kiboto Alert: Fan Stall Detected",
            message=f"Cooling fan stall detected on channels {stalled_names}.",
            level="critical",
            event_type="fan",
            dedup_key="fan_stall_" + "_".join(stalled_names),  # a second fan is not held back by the first
            text=_text("fan_stall", fans=", ".join(stalled_names)),
            record=False,  # its entry is written above
            entry={"level": "error", "details": _text("fan_stall", fans=", ".join(stalled_names))},
        )

    # an administrator's own CPU levels in Monitor tell it instead, once (later-monitor)
    if monitor_levels.owns("cpu_temp"):
        _forget_cpu_hold()
        tell_cpu_again()  # when it is Kiboto's own again, or on again, a processor that is still hot is told
    else:
        wait = notif_cfg.get("cooldown_seconds", COOLDOWN_S)
        due, highest = _cpu_alert_due(
            cpu_temp,
            cpu_warn_threshold,
            cpu_crit_threshold,
            now,
            may_tell=lambda level: not held_back(*CPU_ALERTS[level], wait, now),
        )
        if due:
            _tell_cpu(due, cpu_crit_threshold if due == "crit" else cpu_warn_threshold, highest)

    # Drives: a temperature alert once per crossing; their condition is alerted by Drive Health
    # when its verdict changes (REL-7), not every half hour from here.
    try:
        from backend import drive_health
        from backend.hardware.disks import drive_serials_by_dev
        from backend.services import drive_alerts
        from backend.services.drive_notes import temp_limits_for_devs

        # the warning level set under Notifications is the one the verdict and the alerts use
        drive_health.set_hdd_warn(notif_cfg.get("hdd_temp_threshold"))
        serials = drive_serials_by_dev()
        if monitor_levels.owns("drive_temp"):  # Monitor's own drive levels tell it, or nobody (later-monitor)
            drive_alerts.forget_temperatures()
        else:
            drive_alerts.check_temperatures(
                all_disks or bad,
                notif_cfg.get("hdd_temp_threshold", 50),
                _async_notify,
                limits=temp_limits_for_devs(serials),
                serials=serials,
            )
    except Exception:
        logger.debug("stats_collector: drive temperature check failed", exc_info=True)
    return {"is_crit": is_crit, "is_warn": is_warn}


def _check_alert_levels(data: dict) -> None:
    """An administrator's own alert levels in Monitor, against this tick's readings (later-monitor);
    the check itself runs every few seconds at most and only for readings that are switched on."""
    try:
        from backend.services import monitor_alerts

        monitor_alerts.check(data, send=_async_notify)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        logger.debug("stats_collector: alert levels check failed", exc_info=True)


# How the bar looks when something takes it over (the packets _update_leds sends), for the
# desktop's picture of it
_TAKEOVER_LOOKS = {
    "alert": {"mode": "flashing", "color": "ff0000", "speed": 90},
    "copying": {"mode": "flow", "color": "0064ff", "speed": 80},
    "copied": {"mode": "breathe", "color": "00ff00", "speed": 90},
    "copy_failed": {"mode": "flashing", "color": "ff0000", "speed": 90},
    "warning": {"mode": "breathe", "color": "ff7800", "speed": 85},
}


def lightbar_look(cfg: dict, why: str) -> dict:
    """What the light bar shows: the person's settings, or what an alert, a copy or the night put there."""
    if why == "night":
        return {"power": "off", "why": "night"}
    if why in _TAKEOVER_LOOKS:
        return {"power": "on", "brightness": 100, "color2": "000000", **_TAKEOVER_LOOKS[why], "why": why}
    keys = ("power", "mode", "color", "color2", "brightness", "speed")
    return {**{k: cfg[k] for k in keys if k in cfg}, "why": "settings"}


def _update_leds(is_crit, is_warn):
    """The light bar: alerts, copy progress and night mode."""
    # LED Lighting & Schedule (runs only if hardware present/configured)
    cfg = read_json_cached(LED_STATE_FILE, {}, max_age=SETTINGS_RECHECK_SECS)
    if not isinstance(cfg, dict):
        cfg = {}

    in_led_night = cfg.get("night_mode", False) and is_in_time_window(
        cfg.get("night_start", "23:00"), cfg.get("night_end", "07:00")
    )

    if cfg.get("reactive", True):
        if is_crit:
            Z_STATE.alert_active = True
            send_led_packet(5, 255, 0, 0, 0, 0, 0, speed=10)
        elif Z_STATE.copy_active:
            Z_STATE.alert_active = True
            if Z_STATE.copy_status == "copying":
                send_led_packet(2, 0, 100, 255, 0, 0, 0, speed=20)
            elif Z_STATE.copy_status == "success":
                send_led_packet(1, 0, 255, 0, 0, 0, 0, speed=10)
            elif Z_STATE.copy_status == "error":
                send_led_packet(5, 255, 0, 0, 0, 0, 0, speed=10)
        elif is_warn:
            Z_STATE.alert_active = True
            send_led_packet(1, 255, 120, 0, 0, 0, 0, speed=18)
        elif in_led_night:
            Z_STATE.alert_active = False
            send_led_packet(0, 0, 0, 0, 0, 0, 0, 0)
        elif Z_STATE.alert_active:
            Z_STATE.alert_active = False
            apply_led_state(cfg)
    elif in_led_night:
        send_led_packet(0, 0, 0, 0, 0, 0, 0, 0)

    why = "night" if in_led_night else "settings"
    if cfg.get("reactive", True):
        copy_why = {"copying": "copying", "success": "copied", "error": "copy_failed"}.get(Z_STATE.copy_status)
        if is_crit:
            why = "alert"
        elif Z_STATE.copy_active and copy_why:
            why = copy_why
        elif is_warn:
            why = "warning"
    Z_STATE.lightbar = lightbar_look(cfg, why)

    last_led_night = getattr(stats_collector_daemon, "_last_led_night", False)
    if last_led_night and not in_led_night:
        apply_led_state(cfg)
    stats_collector_daemon._last_led_night = in_led_night


def _pending_offers() -> dict:
    """A card waiting to be copied, and a USB disk offered for a backup or an import (FEAT-07)."""
    return {
        "pending_ingest": getattr(Z_STATE, "pending_ingest", None),
        "pending_usb": getattr(Z_STATE, "pending_usb", None),
    }


def _cpu_block(cpu_temp, cpu_telemetry: dict) -> dict:
    """The processor's readings, and where it counts as critical (its own limit less 15 °C)."""
    from backend.services.fan_control import cpu_critical_c

    return {
        "temp": cpu_temp,
        "util": read_cpu_util(),
        "model": cpu_telemetry.get("model", ""),
        "cores": cpu_telemetry.get("cores", 1),
        "governor": cpu_telemetry.get("governor", "performance"),
        "load_avg": cpu_telemetry.get("load_avg", [0.0, 0.0, 0.0]),
        "critical": round(cpu_critical_c()),
    }


def _fan_control_block(
    *,
    active_pwm1,
    active_pwm2,
    active_pwm3,
    cpu_hold_rem,
    cpu_hold_secs,
    cpu_temp,
    ctrl_cpu_fan,
    disk_hold_rem,
    disk_hold_secs,
    fan_cfg,
    nvme_over_ceiling,
    profile,
    storage_busy,
    t_nvme,
    t_zone1,
    t_zone2,
    temp_max,
    temp_min,
    z1_all_standby,
    z1_eligible,
    z1_rem,
    z2_all_standby,
    z2_eligible,
    z2_rem,
    zero_rpm_enabled,
    zero_rpm_nvme_ceiling,
    zero_rpm_start_temp,
    zero_rpm_stop_delay,
    zero_rpm_stop_temp,
) -> dict:
    """Fan control zone temperatures, PWM duties, standby grace timers, and curve points."""
    return {
        "driver_mode": getattr(Z_STATE, "fan_driver_mode", "none"),
        "zone1_temp": t_zone1,
        "zone1_pwm": active_pwm1,
        "zone2_temp": t_zone2,
        "zone2_pwm": active_pwm2,
        "nvme_temp": t_nvme,
        "cpu_temp": cpu_temp,
        "cpu_pwm": active_pwm3,
        "disk_hold_remaining": disk_hold_rem,
        "cpu_hold_remaining": cpu_hold_rem,
        "disk_hold_secs": disk_hold_secs,
        "cpu_hold_secs": cpu_hold_secs,
        "ctrl_cpu_fan": ctrl_cpu_fan,
        "profile": profile,
        "temp_min": temp_min,
        "temp_max": temp_max,
        "zero_rpm_enabled": zero_rpm_enabled,
        "zero_rpm_nvme_ceiling": zero_rpm_nvme_ceiling,
        "zero_rpm_stop_temp": zero_rpm_stop_temp,
        "zero_rpm_start_temp": zero_rpm_start_temp,
        "zero_rpm_stop_delay": zero_rpm_stop_delay,
        "zone1_standby": z1_all_standby,
        "zone2_standby": z2_all_standby,
        "zone1_eligible": z1_eligible,
        "zone2_eligible": z2_eligible,
        "zone1_standby_rem": z1_rem,
        "zone2_standby_rem": z2_rem,
        "zone1_zero_rpm": active_pwm1 == 0,
        "zone2_zero_rpm": active_pwm2 == 0,
        "storage_busy": storage_busy,
        "nvme_over_ceiling": nvme_over_ceiling,
        "curve_points": curve_of(profile, fan_cfg),
        "nvme_curve_points": fan_cfg.get("nvme_curve_points"),
        "cpu_curve_points": fan_cfg.get("cpu_curve_points"),
        "zone1_curve_points": fan_cfg.get("zone1_curve_points"),
        "zone2_curve_points": fan_cfg.get("zone2_curve_points"),
    }


IDLE_FULL_POLL_SECS = 30.0
_IDLE_POLL_STATE = {"last_full": 0.0}


def _with_icons(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each app with its icon (app_logos: the catalog's table is read once a minute, not per tick); an
    icon that can't be worked out never stops the tick, the apps show their letters."""
    try:
        return app_logos.annotate(rows)
    except Exception:  # noqa: BLE001 - the live view goes on without icons
        ignored("stats_collector.app_icons")
        return rows


def _collect_ui_telemetry() -> tuple[dict[str, Any], bool, dict[str, Any], dict[str, Any]]:
    """Gather dashboard-only telemetry, reusing cached values for 30 s when 0 clients and LCD inactive."""
    hw_features = ChassisEngine.detect_hardware_features()
    lcd_active = bool(hw_features.get("has_lcd")) and not getattr(Z_STATE, "lcd_blanked", False)
    now_mono = time.monotonic()
    prev = Z_STATE.cached_stats if isinstance(Z_STATE.cached_stats, dict) else {}
    idle_reuse = (
        broadcaster.get_subscriber_count() == 0
        and not lcd_active
        and bool(prev)
        and (now_mono - _IDLE_POLL_STATE["last_full"]) < IDLE_FULL_POLL_SECS
    )
    if not idle_reuse:
        _IDLE_POLL_STATE["last_full"] = now_mono
    vals = {
        "events": prev.get("events", []) if idle_reuse else events_snapshot(),
        "docker": prev.get("docker", []) if idle_reuse else _with_icons(read_docker_containers()),
        "cpu": get_cpu_telemetry(),
        "dmi": prev.get("motherboard") if idle_reuse and prev.get("motherboard") else get_dmi_telemetry(),
        "os": prev.get("system") if idle_reuse and prev.get("system") else get_os_telemetry(),
        "gpu": dict(prev.get("gpu") or {}) if idle_reuse and prev.get("gpu") else get_gpu_telemetry(),
        "npu": dict(prev.get("npu") or {}) if idle_reuse and prev.get("npu") else get_npu_telemetry(),
    }
    return hw_features, idle_reuse, prev, vals


def _build_payload(
    active_pwm1,
    active_pwm2,
    active_pwm3,
    cpu_hold_secs,
    cpu_temp,
    ctrl_cpu_fan,
    disk_hold_secs,
    disks,
    fan_cfg,
    fans,
    net,
    nvme_over_ceiling,
    profile,
    status,
    storage_busy,
    t_nvme,
    t_zone1,
    t_zone2,
    temp_max,
    temp_min,
    z1_all_standby,
    z1_eligible,
    z1_rem,
    z2_all_standby,
    z2_eligible,
    z2_rem,
    zero_rpm_enabled,
    zero_rpm_nvme_ceiling,
    zero_rpm_start_temp,
    zero_rpm_stop_delay,
    zero_rpm_stop_temp,
):
    """Everything the dashboard shows, in one dictionary."""
    disk_hold_rem = max(get_hold_remaining("pwm1", disk_hold_secs), get_hold_remaining("pwm2", disk_hold_secs))
    cpu_hold_rem = get_hold_remaining("pwm3", cpu_hold_secs)

    hw_features, idle_reuse, prev, _ui = _collect_ui_telemetry()
    events_list, docker_list = _ui["events"], _ui["docker"]
    cpu_telemetry, dmi_telemetry, os_telemetry = _ui["cpu"], _ui["dmi"], _ui["os"]
    gpu_telemetry, npu_telemetry = _ui["gpu"], _ui["npu"]

    ai_active = getattr(Z_STATE, "ai_active", False)
    ai_accel = getattr(Z_STATE, "ai_accelerator", "")
    ai_model = getattr(Z_STATE, "ai_model", "")

    # Which accelerator the AI is using; the load figures stay as measured.
    if ai_active:
        if ai_accel == "gpu":
            gpu_telemetry["inference_active"] = True
        elif ai_accel == "npu":
            npu_telemetry["inference_active"] = True

    data = {
        "name": get_server_hostname(),
        "status": status,
        "ip": read_ip(),
        "storage": prev.get("storage") if idle_reuse and prev.get("storage") is not None else read_storage(),
        "cpu": _cpu_block(cpu_temp, cpu_telemetry),
        "system": os_telemetry,
        "motherboard": dmi_telemetry,
        "gpu": gpu_telemetry,
        "npu": npu_telemetry,
        "ai_active": ai_active,
        "ai_accelerator": ai_accel,
        "ai_model": ai_model,
        "reindex_status": prev.get("reindex_status")
        if idle_reuse and prev.get("reindex_status") is not None
        else get_ai_reindex_status(),
        "mem": read_mem(),
        "fans": fans,
        "copy_state": {
            "active": Z_STATE.copy_active,
            "status": Z_STATE.copy_status,
            "progress": Z_STATE.copy.snapshot(),  # a copy: the copy thread keeps changing it (ARC-9)
            **_pending_offers(),
        },
        "media_slots": (lambda s: (check_media_slot_transitions(s), s)[1])(read_media_slots()),
        "fan_control": _fan_control_block(
            active_pwm1=active_pwm1,
            active_pwm2=active_pwm2,
            active_pwm3=active_pwm3,
            cpu_hold_rem=cpu_hold_rem,
            cpu_hold_secs=cpu_hold_secs,
            cpu_temp=cpu_temp,
            ctrl_cpu_fan=ctrl_cpu_fan,
            disk_hold_rem=disk_hold_rem,
            disk_hold_secs=disk_hold_secs,
            fan_cfg=fan_cfg,
            nvme_over_ceiling=nvme_over_ceiling,
            profile=profile,
            storage_busy=storage_busy,
            t_nvme=t_nvme,
            t_zone1=t_zone1,
            t_zone2=t_zone2,
            temp_max=temp_max,
            temp_min=temp_min,
            z1_all_standby=z1_all_standby,
            z1_eligible=z1_eligible,
            z1_rem=z1_rem,
            z2_all_standby=z2_all_standby,
            z2_eligible=z2_eligible,
            z2_rem=z2_rem,
            zero_rpm_enabled=zero_rpm_enabled,
            zero_rpm_nvme_ceiling=zero_rpm_nvme_ceiling,
            zero_rpm_start_temp=zero_rpm_start_temp,
            zero_rpm_stop_delay=zero_rpm_stop_delay,
            zero_rpm_stop_temp=zero_rpm_stop_temp,
        ),
        "net": net,
        "uptime": read_uptime(),
        "disks": disks,
        "drive_bays": drive_bays(),
        **machine_names(),  # chassis, chassis_label, chassis_known
        "layout": get_current_layout(),
        "copy_status": Z_STATE.copy_status,
        "events": events_list,
        "security": {"is_default_password": is_using_default_password(), "people_rev": _people_rev()},
        "unraid": read_unraid_status(),
        "docker": docker_list,
        "ups": (ups_stat := read_ups_status()),
        "lcd": front_screen.lcd_stats(),
        # "Same as Appearance" arrives as the colours it stands for (front_screen.screen_prefs)
        "client_preferences": front_screen.screen_prefs(
            Z_STATE.client_preferences
            if Z_STATE.client_preferences is not None
            else read_json_cached(CLIENT_PREFS_FILE, default={}, max_age=SETTINGS_RECHECK_SECS)
        ),
        "hardware": hw_features,
        "peripherals": {
            "fb_active": hw_features["has_lcd"],
            "led_port": find_led_port(),
            "led_ready": hw_features["has_mcu"],
            "has_custom_hardware": hw_features["has_custom_hardware"],
            "fan_count": len([f for f in fans if f > 0]) if fans else 0,
            "fans_online": bool(fans and (any(f > 0 for f in fans) or (active_pwm1 == 0 and active_pwm2 == 0))),
        },
    }
    return {"data": data}


def _note_energy(ups: Any) -> None:
    """The UPS's power reading of this round goes to the electricity totals (Power page)."""
    from backend.services import energy_use

    energy_use.note(ups.get("power_watts") if isinstance(ups, dict) else None)


_alert_slots = threading.BoundedSemaphore(16)


def _queue_alert(alert):
    # A stalled channel cannot occupy the collector, nor queue unlimited old alerts.
    if not _alert_slots.acquire(blocking=False):
        logger.warning("[NOTIFY] Alert delivery busy, retained in Activity")
        return
    try:
        delivery = _notify_executor.submit(send_notification, alert)
    except RuntimeError as exc:
        _alert_slots.release()
        logger.warning("[NOTIFY] Could not queue system alert: %s", exc)
        return
    delivery.add_done_callback(_alert_delivered)


def _alert_delivered(delivery):
    _alert_slots.release()
    if not delivery.cancelled() and delivery.exception():
        logger.warning("[NOTIFY] System alert delivery failed: %s", delivery.exception())


def evaluate_system_alerts(unraid, ups):
    alert_rules.evaluate_system_alerts(unraid, ups, send=_queue_alert)


def _publish(data, disks, fans, net, now):
    data["docker_state"] = docker_state()  # whether the list of apps can be trusted (SET-14)
    """Alerts, the UPS watchdog, the cached copy, the SSE broadcast and the 5-minute metrics log."""
    data["lightbar"] = getattr(Z_STATE, "lightbar", None)  # what the light bar shows now, for its picture
    # A real cut cancels any drill before the alert rules see this sample.
    try:
        from backend.services.ups_watchdog import check_ups_power_watchdog

        check_ups_power_watchdog(data["ups"], now)
    except Exception as ue:
        logger.debug(f"[UPS Watchdog] Evaluation error: {ue}")
    evaluate_system_alerts(data["unraid"], data["ups"])
    _note_energy(data["ups"])

    with Z_STATE.lock:
        Z_STATE.cached_stats = data
        Z_STATE.cached_stats_at = time.time()
    try:
        from backend.services import drive_wake_log

        drive_wake_log.observe_disks(disks, stats_snapshot=data, now=now)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        from backend.ignored_errors import ignored

        ignored("backend.services.stats_collector.drive_wake_log")
    if not getattr(Z_STATE, "lcd_blanked", False):
        Z_STATE.lcd_wake.set()  # the built-in LCD renderer redraws with the new numbers

    # Send only what changed; clients merge it into their copy (see stats_delta.py). With nobody
    # listening there is nothing to compare against: the next listener starts from a full
    # snapshot, so the encoder starts over too (PERF-20)
    if broadcaster.get_subscriber_count():
        has_v1 = broadcaster.has_subscribers(1)
        has_v2 = broadcaster.has_subscribers(2)
        v1_delta = _delta_encoder.encode(data) if has_v1 else None
        if not has_v1:
            _delta_encoder.reset()
        v2_delta = _delta_encoder_v2.encode(data) if has_v2 else None
        if not has_v2:
            _delta_encoder_v2.reset()
        if has_v1 and not has_v2:
            if v1_delta:
                broadcaster.broadcast(v1_delta, full_data=data)
            else:
                broadcaster.update_snapshot(data)
        elif v1_delta or v2_delta:
            broadcaster.broadcast_versioned(v1_data=v1_delta, v2_data=v2_delta, full_data=data)
        else:
            broadcaster.update_snapshot(data)
    else:
        _delta_encoder.reset()
        _delta_encoder_v2.reset()
        broadcaster.broadcast(data, full_data=data)

    now_ts = int(time.time())
    listing_cache.expire()
    memory_watch.sample(now_ts)
    _sample_machines()
    if not hasattr(stats_collector_daemon, "last_log"):
        stats_collector_daemon.last_log = 0
    if now_ts - stats_collector_daemon.last_log >= 300:
        stats_collector_daemon.last_log = now_ts
        try:
            disk_rates = getattr(Z_STATE, "disk_throughput", {})
            log_metrics(
                now_ts,
                data["cpu"].get("temp", 0),
                data["cpu"].get("util", 0),
                data["mem"].get("pct", 0),
                disks,
                fans,
                net_rx_bytes_sec=net.get("rx_bytes_sec", 0.0) if isinstance(net, dict) else 0.0,
                net_tx_bytes_sec=net.get("tx_bytes_sec", 0.0) if isinstance(net, dict) else 0.0,
                disk_read_bytes_sec=disk_rates.get("read_bytes_sec", 0.0) if isinstance(disk_rates, dict) else 0.0,
                disk_write_bytes_sec=disk_rates.get("write_bytes_sec", 0.0) if isinstance(disk_rates, dict) else 0.0,
            )
        except Exception as db_e:
            logger.info(f"[Kiboto] DB Log Error: {db_e}")


def _sample_machines() -> None:
    """The running virtual machines' load for their pages' 1 h / 24 h / 7 days graphs (vm_stats reads
    /proc and /sys only, at most every 10 seconds)."""
    try:
        from backend.services import vm_stats

        vm_stats.sample_running()
    except (OSError, ValueError, TypeError) as e:
        logger.debug("[VMs] Usage sample skipped: %s", e)


def fans_ours() -> bool:
    """Whether this Kiboto may set the fans: never a test server (TESTING=1), which on a real
    machine would fight that machine's own Kiboto for them (FAN-TEST); it reads them only."""
    from backend import settings

    if settings.test_mode():
        logger.info("[FANS] Test mode: the fans are read, never set.")
        return False
    return True


def _drives_said(disks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool, str]:
    """The drives with a warning, whether one is critical, and the front screen's words for it."""
    bad = [d for d in disks if d.get("health") in ("warn", "crit")]
    has_crit = any(d.get("health") == "crit" for d in disks)
    if has_crit:
        return bad, has_crit, f"{len(bad)} ALERT"
    return bad, has_crit, f"{len(bad)} WARN" if bad else f"{len(disks)} OK"


def stats_collector_daemon():
    from backend.services.fan_heartbeat import beat
    from backend.services.supervisor import beat as supervisor_beat

    write_fans = fans_ours()
    pace = collector_pace.Pace()
    woke, wakes = False, Z_STATE.ui_wake.count
    look_failed = False
    while not Z_STATE.shutting_down:
        Z_STATE.collector_heartbeat = time.time()
        supervisor_beat("StatsCollector")
        beat(released=bool(getattr(Z_STATE, "fans_released", False)))  # for the host fan watchdog
        look = collector_pace.Look(woke=True) if look_failed else None
        try:
            # a wake-up counts also when another loop that waits on the same event cleared it first
            look = look or _take_look(woke or Z_STATE.ui_wake.count != wakes, write_fans)
            if not pace.why_full(look):  # steady and nobody watching: this look was enough (hwidle-1)
                front_screen.tick()  # its pages keep turning on time
                woke = _wait_a_look()
                continue
            wakes = Z_STATE.ui_wake.count
            disks = read_disk_temps_and_io()
            net = read_network_rates()

            # the front screen's page: held for a warning or the night, else turned when due (front_screen.py)
            front_screen.tick()

            bad, has_crit, status = _drives_said(disks)

            cpu_temp = read_cpu_temp()
            fans = read_fans()

            _r = _fan_settings()
            cpu_hold_secs = _r["cpu_hold_secs"]
            ctrl_cpu_fan = _r["ctrl_cpu_fan"]
            disk_hold_secs = _r["disk_hold_secs"]
            fan_cfg = _r["fan_cfg"]
            profile = _r["profile"]
            temp_max = _r["temp_max"]
            temp_min = _r["temp_min"]
            zero_rpm_enabled = _r["zero_rpm_enabled"]
            zero_rpm_nvme_ceiling = _r["zero_rpm_nvme_ceiling"]
            zero_rpm_start_temp = _r["zero_rpm_start_temp"]
            zero_rpm_stop_delay = _r["zero_rpm_stop_delay"]
            zero_rpm_stop_temp = _r["zero_rpm_stop_temp"]

            _r = _run_fan_control(
                cpu_hold_secs,
                cpu_temp,
                ctrl_cpu_fan,
                disk_hold_secs,
                disks,
                fan_cfg,
                profile,
                temp_max,
                temp_min,
                zero_rpm_enabled,
                zero_rpm_nvme_ceiling,
                zero_rpm_stop_delay,
                zero_rpm_stop_temp,
                write=write_fans,
                fans_driven=Z_STATE.fan_driver_mode in ("hwmon", "mmio"),  # not "host": only read here
            )
            active_pwm1 = _r["active_pwm1"]
            active_pwm2 = _r["active_pwm2"]
            active_pwm3 = _r["active_pwm3"]
            now = _r["now"]
            nvme_over_ceiling = _r["nvme_over_ceiling"]
            storage_busy = _r["storage_busy"]
            t_nvme = _r["t_nvme"]
            t_zone1 = _r["t_zone1"]
            t_zone2 = _r["t_zone2"]
            z1_all_standby = _r["z1_all_standby"]
            z1_eligible = _r["z1_eligible"]
            z1_rem = _r["z1_rem"]
            z2_all_standby = _r["z2_all_standby"]
            z2_eligible = _r["z2_eligible"]
            z2_rem = _r["z2_rem"]

            # switch off when too hot, if turned on (backend/services/heat_guard.py); the fans are not touched
            try:
                from backend.services import heat_guard

                heat_guard.check(disks)
            except (OSError, ValueError, TypeError, KeyError):
                ignored("stats_collector.heat_guard")

            # Screen Backlight Management
            target_bl = get_effective_brightness()
            set_screen_brightness(target_bl, cached=True)  # written when it changes (PERF-5)

            _r = _check_health(bad, cpu_temp, ctrl_cpu_fan, fans, has_crit, now, disks)
            is_crit = _r["is_crit"]
            is_warn = _r["is_warn"]

            _update_leds(is_crit, is_warn)

            _r = _build_payload(
                active_pwm1,
                active_pwm2,
                active_pwm3,
                cpu_hold_secs,
                cpu_temp,
                ctrl_cpu_fan,
                disk_hold_secs,
                disks,
                fan_cfg,
                fans,
                net,
                nvme_over_ceiling,
                profile,
                status,
                storage_busy,
                t_nvme,
                t_zone1,
                t_zone2,
                temp_max,
                temp_min,
                z1_all_standby,
                z1_eligible,
                z1_rem,
                z2_all_standby,
                z2_eligible,
                z2_rem,
                zero_rpm_enabled,
                zero_rpm_nvme_ceiling,
                zero_rpm_start_temp,
                zero_rpm_stop_delay,
                zero_rpm_stop_temp,
            )
            data = _r["data"]

            _publish(data, disks, fans, net, now)
            _check_alert_levels(data)
            pace.full_done(look, cpu_temp, disks, hurry=_hurry(data.get("ups")))

        except Exception as e:
            if look is None:  # the look itself failed: a full round now, whatever it was, never "steady"
                ignored("stats_collector.look")
                look_failed = True
                continue
            logger.error(f"CRASH in stats collector: {e}")
            traceback.print_exc()

        look_failed = False
        woke = _wait_a_look()


def _wait_a_look() -> bool:
    """Sleeps until the next look, or until something asks for a round (ui_wake)."""
    if Z_STATE.ui_wake.wait(collector_pace.LOOK_S):
        Z_STATE.ui_wake.clear()
        return True
    return False


def _hurry(ups: Any = None) -> bool:
    return collector_pace.urgent(Z_STATE, ups, calibrating=bool(get_acoustic_sweep_status().get("running")))


def _cards() -> tuple | None:
    """What is in the card slots, on a box with a card reader: a card put in is offered as soon as before."""
    known = (Z_STATE.cached_stats or {}).get("media_slots") or {}
    if not any((s or {}).get("dev") for s in known.values()):
        return None
    return tuple(sorted((name, s.get("size")) for name, s in read_media_slots().items()))


_DISK_BLOCK_RE = re.compile(r"^(sd[a-z]+|nvme\d+n\d+|vd[a-z]+|mmcblk\d+)$")
_LAST_BLOCK_SIG: tuple | None = None


def _physical_block_names(sig: tuple) -> set[str]:
    names = sig[0] if sig else ()
    return {
        n
        for n in names
        if _DISK_BLOCK_RE.match(n) and not n.startswith(("mmcblk0boot", "mmcblk0rpmb", "mmcblk1boot", "mmcblk1rpmb"))
    }


def detect_disk_hotplug() -> dict[str, Any] | None:
    """Zero-wake block-device hotplug detector: compares /sys/block + /dev/disk/by-id listings.
    On change, clears HAL & bay caches and broadcasts a disks_changed SSE event immediately."""
    global _LAST_BLOCK_SIG
    from backend.hardware.hal import DiskDiscoveryHAL

    sig = DiskDiscoveryHAL.block_signature()
    prev = _LAST_BLOCK_SIG
    _LAST_BLOCK_SIG = sig
    if prev is None or sig == prev:
        return None
    DiskDiscoveryHAL.clear_cache()
    _BAYS["at"] = -BAYS_SECS
    old_devs = _physical_block_names(prev)
    new_devs = _physical_block_names(sig)
    added = sorted(new_devs - old_devs)
    removed = sorted(old_devs - new_devs)
    old_by_id = set(prev[1]) if len(prev) > 1 else set()
    new_by_id = set(sig[1]) if len(sig) > 1 else set()
    if not added and not removed and old_by_id == new_by_id:
        return None
    event = {"added": added, "removed": removed, "timestamp": time.time()}
    broadcaster.broadcast_event("disks_changed", event)
    Z_STATE.ui_wake.set()
    return event


def _take_look(woke: bool, write_fans: bool) -> collector_pace.Look:
    """What a look sees: the processor's temperature, the drive poller's kept readings (no drive is
    read) and what else a round answers to, all from memory or a small sysfs file."""
    hotplug_ev = detect_disk_hotplug()
    if hotplug_ev is not None:
        woke = True
    ups = last_ups_reading()
    if ups.get("available"):
        ups = read_ups_status()  # kept for 10 s: a power cut is noticed as soon as before
    with Z_STATE.lock:
        newest = Z_STATE.event_log[0] if Z_STATE.event_log else {}
    return collector_pace.Look(
        cpu=read_cpu_temp(),
        drives=kept_readings(),
        driven=write_fans and Z_STATE.fan_driver_mode in ("hwmon", "mmio"),
        woke=woke,
        watched=collector_pace.watched(Z_STATE, broadcaster.get_subscriber_count()),
        urgent=_hurry(ups),
        signals=(
            steering(),
            get_effective_brightness(),  # the front screen goes dark, dims and comes back on time
            (newest.get("id"), newest.get("last_ts")),  # a warning shows on the front screen
            (bool(ups.get("available")), power_state(ups.get("status"))),
            _cards(),
        ),
    )


BAYS_SECS = 60.0
_BAYS: dict[str, Any] = {"at": -BAYS_SECS, "value": None}


def drive_bays(now: float | None = None) -> dict[str, Any] | None:
    """Which disk is in which bay of the chassis, and the M.2 drives, as the chassis page maps them
    (its own number of bays, a person's mapping first): {"bays": [dev or None, ...], "m2": [dev, ...]}.
    Read at most once a minute. The front screen numbered the plain list of disks as bays, so USB
    sticks and NVMe drives took SATA bays, and a four-bay D4 showed six (#71)."""
    now = time.monotonic() if now is None else now
    if now - _BAYS["at"] < BAYS_SECS:
        return _BAYS["value"]
    _BAYS["at"] = now
    try:
        status = ChassisEngine.get_chassis_status()
    except (OSError, ValueError, RuntimeError, KeyError):
        logger.debug("drive bays could not be read", exc_info=True)
        return _BAYS["value"]
    bays = [((b.get("disk") or {}).get("dev") or None) for b in status.get("bays") or []]
    m2 = [str((n.get("disk") or {}).get("dev") or "") for n in status.get("nvme_slots") or []]
    _BAYS["value"] = {"bays": bays, "m2": [d for d in m2 if d]} if bays else None
    return _BAYS["value"]


def collect():
    collector_pace.note_asked()  # a reader keeps the numbers moving every 2 s (hwidle-1)
    with Z_STATE.lock:
        data = (
            dict(Z_STATE.cached_stats)
            if Z_STATE.cached_stats
            else {
                "name": get_server_hostname(),
                "status": "-- OK",
                "ip": read_ip(),
                "storage": {"used": "0GB", "total": "0GB", "pct": 0, "engine": "Btrfs / OpenZFS"},
                "cpu": {
                    "temp": 0,
                    "util": 0,
                    "model": "x86_64",
                    "cores": 1,
                    "governor": "performance",
                    "load_avg": [0.0, 0.0, 0.0],
                },
                "system": {
                    "distro": "Linux",
                    "kernel": "Linux",
                    "uptime_str": "0s",
                    "uptime_sec": 0.0,
                    "hostname": get_server_hostname(),
                },
                "motherboard": {"vendor": "Zettlab", "board": "Standard PC", "bios_version": "N/A", "bios_date": ""},
                "gpu": {"present": False, "vendor": "Generic", "model": "None", "codecs": [], "ready": False},
                "npu": {"present": False, "vendor": "None", "model": "None", "frameworks": [], "ready": False},
                "mem": {"used_gb": 0, "total_gb": 0, "pct": 0},
                "fans": [],
                "copy_state": {"active": False, "status": "idle", "progress": {}},
                "net": {"tx": "0 B/s", "rx": "0 B/s", "iface": "bond0"},
                "uptime": "0s",
                "disks": [],
                "unraid": read_unraid_status(),
                "lcd": front_screen.lcd_stats(),
            }
        )
        data["events"] = events_snapshot()
        data["security"] = {"is_default_password": is_using_default_password(), "people_rev": _people_rev()}
        if "lcd" not in data:
            data["lcd"] = front_screen.lcd_stats()
        if "unraid" not in data:
            data["unraid"] = read_unraid_status()
    return data


SMART_POLL_TICK_SECS = 10.0
# Drive Health verdicts for the Overview, the desktop and the front screen; they replaced the
# separate failure estimate from sector trends and its alert
DRIVE_VERDICTS_EVERY_SECS = 1800.0


def smart_poller_daemon():
    """
    Dedicated worker thread: decouples slow smartctl disk inspection and
    UPS polling from the high-frequency 2s fan PWM loop.
    """
    logger.info("[SMART/UPS Poller] Background telemetry poller thread started.")
    try:
        poll_all_disks_smart(force=True)
        read_ups_status(force=True)
    except Exception as e:
        logger.debug(f"[SMART/UPS Poller] Initial scan error: {e}")

    last_verdicts = None
    last_pack = time.monotonic()
    while not Z_STATE.shutting_down:
        try:
            # one 10 s sleep, not twenty 0.5 s slices (PERF-5); per-disk SMART intervals and the
            # UPS cache decide what is actually read
            from backend.services.supervisor import beat as supervisor_beat

            supervisor_beat("SmartPoller")
            time.sleep(SMART_POLL_TICK_SECS)
            if Z_STATE.shutting_down:
                break
            poll_all_disks_smart()
            read_ups_status()
            if time.monotonic() - last_pack >= 60:  # the AI pack stops when nothing used it (AI-40)
                last_pack = time.monotonic()
                try:
                    from backend.services import ai_pack
                    from backend.services.rag_engine import get_rag_engine

                    engine = get_rag_engine()
                    ai_pack.idle_tick(engine.get_config(), indexing=bool(getattr(engine, "_is_indexing", False)))
                except Exception:
                    logger.debug("[SMART/UPS Poller] AI pack idle check failed", exc_info=True)
            if last_verdicts is None or time.monotonic() - last_verdicts >= DRIVE_VERDICTS_EVERY_SECS:
                last_verdicts = time.monotonic()
                try:
                    from backend.hardware import drive_signals
                    from backend.hardware.disks import refresh_drive_verdicts

                    drive_signals.refresh()  # the kernel log and request counters, for all drives
                    refresh_drive_verdicts()  # never wakes a sleeping drive
                except Exception as dv_e:
                    logger.debug(f"[SMART Poller] drive verdicts threw: {dv_e}")
            try:
                from backend.hardware.disks import check_active_smart_tests

                check_active_smart_tests()
            except Exception as st_e:
                logger.debug(f"[SMART Poller] check_active_smart_tests threw: {st_e}")
            try:
                from backend import settings as _settings
                from backend.services.health_signal import maybe_send

                if not _settings.test_mode():
                    maybe_send()  # anonymous weekly report; reads its file at most hourly
            except Exception as hs_e:
                logger.debug(f"[SMART Poller] health signal threw: {hs_e}")
        except Exception as e:
            logger.error(f"[SMART/UPS Poller] Polling cycle error: {e}")
