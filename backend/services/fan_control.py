"""Fan control: the fan settings and one control step (zones, zero-RPM, storage interlocks
and the critical-temperature override). It runs inside the 2-second stats loop
(stats_collector) but lives here, apart from the telemetry and publishing code, because it is
safety logic (ARC-5). tests/test_arc5_fan_control_characterization.py pins its behaviour.
"""

import math
import time

from backend import drive_health
from backend.config import (
    FAN_CPU_HOLD_SECS,
    FAN_DISK_HOLD_SECS,
    FAN_FAILSAFE_PWM,
    FAN_MAX_PWM,
    FAN_MIN_PWM,
    FAN_STATE_FILE,
    FAN_ZERO_RPM_DEFAULT_NVME_CEILING,
    FAN_ZERO_RPM_DEFAULT_START_TEMP,
    FAN_ZERO_RPM_DEFAULT_STOP_TEMP,
    FAN_ZERO_RPM_STOP_DELAY,
    logger,
)
from backend.fsutil import SETTINGS_RECHECK_SECS, read_json_cached
from backend.hardware.fans import (
    CURVE_PROFILES,
    FLOOR_FULL_C,
    PRESET_CURVES,
    apply_zone_pwm,
    calc_curve_pwm,
    curve_of,
    floor_pwm,
    set_fan_pwm,
    usable_fan_settings,
)
from backend.hardware.unraid import read_unraid_status
from backend.ignored_errors import ignored
from backend.state import Z_STATE, add_event, event_text


def fan_settings():
    """The fan settings with their defaults."""
    fan_cfg = {
        "profile": "auto",
        "manual_pct": 60,
        "ctrl_cpu_fan": False,
        "temp_min": 37,
        "temp_max": 50,
        "zero_rpm_enabled": False,
        "zero_rpm_nvme_ceiling": FAN_ZERO_RPM_DEFAULT_NVME_CEILING,
        "zero_rpm_stop_temp": FAN_ZERO_RPM_DEFAULT_STOP_TEMP,
        "zero_rpm_start_temp": FAN_ZERO_RPM_DEFAULT_START_TEMP,
        "zero_rpm_stop_delay": FAN_ZERO_RPM_STOP_DELAY,
        "disk_hold_secs": FAN_DISK_HOLD_SECS,
        "cpu_hold_secs": FAN_CPU_HOLD_SECS,
    }
    fan_cfg = usable_fan_settings(read_json_cached(FAN_STATE_FILE, {}, max_age=SETTINGS_RECHECK_SECS), fan_cfg)

    profile = fan_cfg.get("profile", "auto")
    ctrl_cpu_fan = fan_cfg.get("ctrl_cpu_fan", False)
    temp_min = fan_cfg.get("temp_min", 37)
    temp_max = fan_cfg.get("temp_max", 50)
    zero_rpm_enabled = fan_cfg.get("zero_rpm_enabled", False)
    zero_rpm_nvme_ceiling = fan_cfg.get("zero_rpm_nvme_ceiling", FAN_ZERO_RPM_DEFAULT_NVME_CEILING)
    zero_rpm_stop_temp = fan_cfg.get("zero_rpm_stop_temp", FAN_ZERO_RPM_DEFAULT_STOP_TEMP)
    zero_rpm_start_temp = fan_cfg.get("zero_rpm_start_temp", FAN_ZERO_RPM_DEFAULT_START_TEMP)
    zero_rpm_stop_delay = int(fan_cfg.get("zero_rpm_stop_delay", FAN_ZERO_RPM_STOP_DELAY))
    disk_hold_secs = int(fan_cfg.get("disk_hold_secs", FAN_DISK_HOLD_SECS))
    cpu_hold_secs = int(fan_cfg.get("cpu_hold_secs", FAN_CPU_HOLD_SECS))
    return {
        "cpu_hold_secs": cpu_hold_secs,
        "ctrl_cpu_fan": ctrl_cpu_fan,
        "disk_hold_secs": disk_hold_secs,
        "fan_cfg": fan_cfg,
        "profile": profile,
        "temp_max": temp_max,
        "temp_min": temp_min,
        "zero_rpm_enabled": zero_rpm_enabled,
        "zero_rpm_nvme_ceiling": zero_rpm_nvme_ceiling,
        "zero_rpm_start_temp": zero_rpm_start_temp,
        "zero_rpm_stop_delay": zero_rpm_stop_delay,
        "zero_rpm_stop_temp": zero_rpm_stop_temp,
    }


CPU_CRITICAL_C = 80  # when the processor reports no limit of its own
CPU_LIMIT_MARGIN_C = 15  # otherwise critical this far under the limit it reports


def cpu_critical_c() -> float:
    """Where the processor counts as critical: 15 °C under the limit it reports, else 80 °C. A chip made
    for 105 or 110 °C passes 80 °C in every short burst of work: a fixed 80 °C sent all fans to full
    speed, with an alert, again and again on a machine that was merely busy."""
    from backend.hardware.cpu import read_cpu_limit

    limit = read_cpu_limit()
    return limit - CPU_LIMIT_MARGIN_C if limit else CPU_CRITICAL_C


CPU_SUSTAIN_SECS = 6  # critical only once it stays there this long: a burst of a second or two is no emergency
CPU_AT_ONCE_C = 10  # but this far above it (5 °C under the chip's own limit), at the first reading
# Hysteresis margin below the NVMe ceiling before fans may stop again, avoiding short start/stop cycling.
NVME_RELEASE_C = 8
# once forced to 100%, fans stay there until the CPU is this far under its critical temperature and every disk this far
# under its limit: a CPU hovering at 80 had flipped the override (and raised an alert) every few seconds
CPU_RELEASE_C = 5
DISK_RELEASE_C = 3
CRITICAL_ALERT_GAP_SECS = 900  # a return within 15 minutes of the last alert is logged, not alerted again


def _drive_curve_temp(temp, profile):
    """The temperature a drive zone's curve is read at: a few degrees lower at night when
    "Quieter at night" is on, in the modes that follow a curve (backend/services/quiet_night.py).
    The full-speed override, fan stop, the NVMe and processor fans keep the real temperatures."""
    if profile not in CURVE_PROFILES:
        return temp
    from backend.services import quiet_night

    return quiet_night.curve_temp(temp)


def _cpu_critical(cpu_temp, active) -> bool:
    """The processor at its critical temperature for CPU_SUSTAIN_SECS, or CPU_AT_ONCE_C above it (while
    the override already runs: until it is CPU_RELEASE_C under it). A lost reading cannot confirm that
    a hot processor cooled."""
    if cpu_temp is None:
        if active and Z_STATE.cpu_hot_since:
            return True
        Z_STATE.cpu_hot_since = 0.0
        return False
    critical = cpu_critical_c()
    if cpu_temp < critical - (CPU_RELEASE_C if active else 0):
        Z_STATE.cpu_hot_since = 0.0
        return False
    now = time.time()
    if not Z_STATE.cpu_hot_since:
        Z_STATE.cpu_hot_since = now
    return active or cpu_temp >= critical + CPU_AT_ONCE_C or now - Z_STATE.cpu_hot_since >= CPU_SUSTAIN_SECS


def nvme_too_warm(t_nvme, has_nvme: bool, ceiling) -> bool:
    """Whether the NVMe drives keep the fans from stopping: at the ceiling (or unreadable), and,
    once they made the fans start again, until they are NVME_RELEASE_C under it."""
    if not has_nvme:
        Z_STATE.nvme_fan_hold = False
        return False
    if t_nvme is None or t_nvme >= ceiling:
        Z_STATE.nvme_fan_hold = True
    elif t_nvme <= ceiling - NVME_RELEASE_C:
        Z_STATE.nvme_fan_hold = False
    return Z_STATE.nvme_fan_hold


UNREAD_HOT_SECS = 180  # a spinning drive this long without a temperature counts as hot (owner, 24 Nov 2026)


def _floor_temp(sata_disks, hottest, claim=True):
    """The temperature the safety floor is read at: the hottest spinning drive, or the floor's
    full-speed temperature while a spinning drive has had no reading for UNREAD_HOT_SECS (the wait
    also covers Kiboto's own start, before the first reading). One notification per drive, and only
    with `claim`, while Kiboto drives the fans: a test server or a container that only reads the
    host's drives would announce "disk fans at full speed" for fans it never set (FAN-TEST)."""
    now = time.time()
    since = Z_STATE.drive_unread_since
    unread = set()
    for d in sata_disks:
        t = d.get("temp")
        if not d.get("standby", False) and (t is None or t <= 0):
            unread.add(d.get("dev") or d.get("name") or "?")
    for dev in [k for k in since if k not in unread]:
        del since[dev]
        if dev in Z_STATE.drive_unread_alerted:
            Z_STATE.drive_unread_alerted.discard(dev)
            logger.info("[FANS] %s has a temperature reading again.", dev)
    hot = sorted(dev for dev in unread if now - since.setdefault(dev, now) >= UNREAD_HOT_SECS)
    new = [dev for dev in hot if dev not in Z_STATE.drive_unread_alerted] if claim else []
    if new:
        Z_STATE.drive_unread_alerted.update(new)
        names = ", ".join(new)
        logger.warning(
            "[FANS] %s spinning without a temperature reading for 3 minutes: disk fans at full speed.", names
        )
        add_event(
            "warning",
            "Drive temperature can't be read",
            f"{names}: spinning, but no temperature reading for 3 minutes. "
            "The disk fans run at full speed until a reading comes back.",
            event_text("drive_temp_unread", drives=names),
        )
    return FLOOR_FULL_C if hot else hottest


def _critical_override(cpu_temp, disks) -> bool:
    """Whether fans must run at 100%; alerts and logs when that starts and logs when it ends."""
    active = Z_STATE.critical_temp_active
    hot_disks = []
    for d in disks:
        t = d.get("temp")
        if t is not None and not d.get("standby", False):
            is_nvme = (
                d.get("is_nvme", False) or d.get("dev", "").startswith("nvme") or d.get("name", "").startswith("nv")
            )
            # the same "too hot" as Drive Health and the alerts, lower for a drive rated lower
            crit_thresh = drive_health.critical_for(str(d.get("dev") or ""), bool(is_nvme))
            if t >= crit_thresh - (DISK_RELEASE_C if active else 0):
                hot_disks.append((d, crit_thresh))
    cpu_critical = _cpu_critical(cpu_temp, active)
    critical = bool(hot_disks) or cpu_critical
    if critical and not active:
        reasons = []
        if hot_disks:
            reasons.append(
                ", ".join(
                    f"{d.get('name', d.get('dev', '?'))} ({d['temp']}°C >= {thresh}°C)" for d, thresh in hot_disks
                )
            )
        if cpu_critical:
            reasons.append(f"CPU ({cpu_temp}°C >= {round(cpu_critical_c())}°C)")
        names = "; ".join(reasons)
        now = time.time()
        if now - Z_STATE.critical_alert_at >= CRITICAL_ALERT_GAP_SECS:
            Z_STATE.critical_alert_at = now
            logger.warning("[FANS] Critical temperature detected: %s. Forcing fans to 100%%.", names)
            add_event(
                "error",
                "Critical Temperature Threshold Reached",
                f"{names}. Fans forced to 100%.",
                details={"cpu_temp": cpu_temp, "disks": [d.get("dev") for d, _ in hot_disks]},
            )
        else:
            logger.info("[FANS] Critical temperature again: %s. Fans at 100%% (alerted in the last 15 minutes).", names)
    elif not critical and active:
        logger.info("[FANS] Hardware temperatures back below critical threshold.")
    Z_STATE.critical_temp_active = critical
    return critical


def _no_write(*_a, **_kw) -> bool:
    return False


def storage_at_work() -> bool:
    """A parity check, a mover run or a pool check is going on: the disk fans may not stop."""
    unraid_status = read_unraid_status()
    mover_active = bool(unraid_status.get("mover", {}).get("active", False))
    parity_active = bool(unraid_status.get("parity_check", {}).get("active", False))
    pal_busy = False
    try:
        from backend.hardware.pal_storage import get_storage_platform

        pal_adapter = get_storage_platform()
        if hasattr(pal_adapter, "is_storage_busy"):
            pal_busy = bool(pal_adapter.is_storage_busy())
    except Exception:
        ignored("backend.services.fan_control.storage_at_work")
    return mover_active or parity_active or pal_busy


def steering() -> tuple:
    """How the fans are told to run besides the temperatures: the fan settings, "Quieter at night",
    whether another part of Kiboto holds the fans, and, while a disk fan stands still, whether the
    storage started work. The collector does a round when any of it changes (hwidle-1)."""
    cfg = fan_settings()
    stopped = any((Z_STATE.fan_state_tracker.get(zone) or {}).get("current") == 0 for zone in ("pwm1", "pwm2"))
    return (
        cfg,
        _drive_curve_temp(40.0, cfg["profile"]),
        bool(Z_STATE.fans_locked),
        storage_at_work() if stopped else None,
    )


def _tracker(key: str, now: float) -> dict:
    """A drive zone's speed tracker, made on its first step."""
    return Z_STATE.fan_state_tracker.setdefault(
        key, {"current": 67, "last_up_time": 0.0, "kickstart_until": 0.0, "last_spinup_time": now, "standby_since": 0.0}
    )


def run_fan_control(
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
    write=True,
    fans_driven=True,
):
    """Zones, zero-RPM, storage interlocks and the critical-temperature override; sets the fans,
    unless `write` is off (a test server: it must never fight the machine's own Kiboto for them).
    `fans_driven`: Kiboto set them on the last step, so it may say what it does with them."""
    put = set_fan_pwm if write else _no_write
    # the drives in the bays; a USB drive is sd* too, but sits outside the case (a backup drive whose
    # bridge gives no temperature held the disk fans at full speed while it was plugged in)
    sata_disks = [
        d
        for d in disks
        if not d.get("usb") and not d.get("virtual") and (d.get("role") == "data" or d.get("dev", "").startswith("sd"))
    ]
    # Every zone follows the hottest drive (owner's choice, S28): one warm drive speeds up all the
    # disk fans, and the fans stop only when every drive sleeps. Before, each fan followed only the
    # bays next to it (by bay number, or half of the drives each).
    zone1_disks = zone2_disks = sata_disks

    # Standby state per zone
    if not sata_disks:
        # All-flash array (no mechanical SATA drives installed)
        # Zero RPM is permitted if NVMe is cold and storage is not busy
        z1_all_standby = True
        z2_all_standby = True
    else:
        z1_all_standby = bool(zone1_disks) and all(d.get("standby", False) for d in zone1_disks)
        # If zone2 has no disks installed (under-populated chassis), inherit zone1 standby
        z2_all_standby = (
            bool(zone2_disks) and all(d.get("standby", False) for d in zone2_disks) if zone2_disks else z1_all_standby
        )

    # Active temperatures per zone (sleeping disks' cached temps are ignored unless critical >= 55)
    active_z1 = [d["temp"] for d in zone1_disks if d.get("temp") is not None and not d.get("standby", False)]
    active_z2 = [d["temp"] for d in zone2_disks if d.get("temp") is not None and not d.get("standby", False)]

    t_zone1 = max(active_z1, default=30)
    t_zone2 = max(active_z2, default=30)
    floor = floor_pwm(_floor_temp(sata_disks, max(t_zone1, t_zone2), fans_driven))  # under every mode while one spins

    # NVMe Drives & Wind Tunnel Cooling Override
    nvme_disks = [d for d in disks if not d.get("usb") and (d.get("role") == "cache" or "nvme" in d.get("dev", ""))]
    active_nvme = [d["temp"] for d in nvme_disks if d.get("temp") is not None and not d.get("standby", False)]
    t_nvme = max(active_nvme, default=None)
    # If NVMe disks are installed, their temperature must be readable and below ceiling to allow Zero RPM
    nvme_over_ceiling = nvme_too_warm(t_nvme, bool(nvme_disks), zero_rpm_nvme_ceiling)

    # Universal Storage Subsystem Interlocks (Unraid Parity/Mover, Btrfs Scrub, ZFS Scrub)
    storage_busy = storage_at_work()

    # a preset mode's curve is the same for every zone; Custom may give a zone its own points
    preset = PRESET_CURVES.get(profile)
    curve_points = curve_of(profile, fan_cfg)
    zone1_curve = preset or fan_cfg.get("zone1_curve_points") or curve_points
    zone2_curve = preset or fan_cfg.get("zone2_curve_points") or curve_points
    nvme_curve = fan_cfg.get("nvme_curve_points")
    cpu_curve = fan_cfg.get("cpu_curve_points")

    raw_pwm1 = calc_curve_pwm(
        _drive_curve_temp(t_zone1, profile),
        min_pwm=FAN_MIN_PWM,
        max_pwm=FAN_MAX_PWM,
        temp_min=temp_min,
        temp_max=temp_max,
        curve_points=zone1_curve,
        allow_zero=zero_rpm_enabled,
        zone_key="zone1",
    )
    raw_pwm2 = calc_curve_pwm(
        _drive_curve_temp(t_zone2, profile),
        min_pwm=FAN_MIN_PWM,
        max_pwm=FAN_MAX_PWM,
        temp_min=temp_min,
        temp_max=temp_max,
        curve_points=zone2_curve,
        allow_zero=zero_rpm_enabled,
        zone_key="zone2",
    )

    if nvme_curve and t_nvme is not None:
        raw_nvme_pwm = calc_curve_pwm(
            t_nvme,
            min_pwm=FAN_MIN_PWM,
            max_pwm=FAN_MAX_PWM,
            temp_min=temp_min,
            temp_max=temp_max,
            curve_points=nvme_curve,
            allow_zero=False,
            zone_key="nvme",
        )
        raw_pwm1 = max(raw_pwm1, raw_nvme_pwm)
        raw_pwm2 = max(raw_pwm2, raw_nvme_pwm)
    elif t_nvme is not None and t_nvme >= 50:
        # Default NVMe thermal wind-tunnel ramp if no custom curve configured:
        # 50°C -> 95 PWM (~50%), 65°C -> 145 PWM (~80%), 75°C -> MAX_PWM (100%)
        ratio = min(1.0, max(0.0, (t_nvme - 50.0) / 25.0))
        default_nvme_pwm = int(95 + ratio * (FAN_MAX_PWM - 95))
        raw_pwm1 = max(raw_pwm1, default_nvme_pwm)
        raw_pwm2 = max(raw_pwm2, default_nvme_pwm)

    if cpu_temp is None or not math.isfinite(cpu_temp) or cpu_temp <= 0:
        cpu_temp = None
        raw_pwm3 = max(FAN_MIN_PWM, min(FAN_MAX_PWM, FAN_FAILSAFE_PWM))
    elif cpu_curve:
        raw_pwm3 = calc_curve_pwm(
            cpu_temp,
            min_pwm=FAN_MIN_PWM,
            max_pwm=FAN_MAX_PWM,
            temp_min=50,
            temp_max=85,
            curve_points=cpu_curve,
            allow_zero=False,
            zone_key="cpu",
        )
    elif cpu_temp >= CPU_CRITICAL_C:
        raw_pwm3 = FAN_MAX_PWM
    elif cpu_temp >= 70:
        raw_pwm3 = 145
    elif cpu_temp >= 55:
        raw_pwm3 = 115
    else:
        raw_pwm3 = 85

    # Safety override: a disk at its critical temperature or the CPU near its own limit forces fans to 100%
    critical_override = _critical_override(cpu_temp, disks)

    # Continuous Anti-Flutter Gating for Zero RPM
    now = time.time()
    # fans may stop while every drive sleeps in every mode that follows a curve (owner, 24 Nov 2026)
    zero_rpm_cfg_enabled = bool(zero_rpm_enabled and profile in CURVE_PROFILES)

    z1_eligible = bool(
        zero_rpm_cfg_enabled
        and not critical_override
        and not storage_busy
        and z1_all_standby
        and t_zone1 <= zero_rpm_stop_temp
        and not nvme_over_ceiling
    )

    z2_eligible = bool(
        zero_rpm_cfg_enabled
        and not critical_override
        and not storage_busy
        and z2_all_standby
        and t_zone2 <= zero_rpm_stop_temp
        and not nvme_over_ceiling
    )

    st1 = _tracker("pwm1", now)
    if z1_eligible:
        if st1.get("standby_since", 0.0) == 0.0:
            st1["standby_since"] = now
    else:
        st1["standby_since"] = 0.0

    st2 = _tracker("pwm2", now)
    if z2_eligible:
        if st2.get("standby_since", 0.0) == 0.0:
            st2["standby_since"] = now
    else:
        st2["standby_since"] = 0.0

    # Standby Cooldown & Anti-Flutter Delay Resolution
    # Dynamic fast-path: when drive bay is already at/below ambient equilibrium (<= 32°C),
    # cooldown delay is safely reduced to 15s to verify stable platter halt without noise linger.
    effective_delay_z1 = min(zero_rpm_stop_delay, 15) if t_zone1 <= 32 else zero_rpm_stop_delay
    effective_delay_z2 = min(zero_rpm_stop_delay, 15) if t_zone2 <= 32 else zero_rpm_stop_delay

    z1_zero_rpm_ready = bool(
        z1_eligible and st1.get("standby_since", 0.0) > 0.0 and (now - st1["standby_since"]) >= effective_delay_z1
    )
    z2_zero_rpm_ready = bool(
        z2_eligible and st2.get("standby_since", 0.0) > 0.0 and (now - st2["standby_since"]) >= effective_delay_z2
    )

    z1_rem = (
        max(0, int(effective_delay_z1 - (now - st1["standby_since"])))
        if (z1_eligible and st1.get("standby_since", 0.0) > 0 and not z1_zero_rpm_ready)
        else 0
    )
    z2_rem = (
        max(0, int(effective_delay_z2 - (now - st2["standby_since"])))
        if (z2_eligible and st2.get("standby_since", 0.0) > 0 and not z2_zero_rpm_ready)
        else 0
    )

    if critical_override:
        raw_pwm1 = raw_pwm2 = FAN_MAX_PWM
        active_pwm1 = apply_zone_pwm(1, FAN_MAX_PWM, hold_secs=disk_hold_secs, allow_zero=False)
        active_pwm2 = apply_zone_pwm(2, FAN_MAX_PWM, hold_secs=disk_hold_secs, allow_zero=False)
        custom_pwms = {"pwm1": active_pwm1, "pwm2": active_pwm2}
        if ctrl_cpu_fan:
            active_pwm3 = apply_zone_pwm(3, FAN_MAX_PWM, hold_secs=cpu_hold_secs, allow_zero=False)
            custom_pwms["pwm3"] = active_pwm3
        else:
            active_pwm3 = 0
        put("auto", custom_pwms=custom_pwms, ctrl_cpu_fan=ctrl_cpu_fan, zero_rpm_allowed=False)
    elif profile in CURVE_PROFILES:
        # Standby and Zero-RPM target and hold resolution:
        # 1. If zero-RPM ready -> drop to 0 PWM with 0s hold
        # 2. If eligible for zero-RPM (cooldown phase) -> ramp directly down to FAN_MIN_PWM without being held at peak PWM
        # 3. Else active spinning -> dynamic thermal curve with disk_hold_secs downward hysteresis hold
        if z1_zero_rpm_ready:
            target_pwm1 = 0
            z1_hold = 0
        elif z1_eligible:
            target_pwm1 = FAN_MIN_PWM
            z1_hold = 0
        else:
            target_pwm1 = max(FAN_MIN_PWM, raw_pwm1, floor)
            z1_hold = disk_hold_secs

        if z2_zero_rpm_ready:
            target_pwm2 = 0
            z2_hold = 0
        elif z2_eligible:
            target_pwm2 = FAN_MIN_PWM
            z2_hold = 0
        else:
            target_pwm2 = max(FAN_MIN_PWM, raw_pwm2, floor)
            z2_hold = disk_hold_secs

        allow_zero_z1 = z1_zero_rpm_ready
        allow_zero_z2 = z2_zero_rpm_ready

        active_pwm1 = apply_zone_pwm(1, target_pwm1, hold_secs=z1_hold, allow_zero=allow_zero_z1)
        active_pwm2 = apply_zone_pwm(2, target_pwm2, hold_secs=z2_hold, allow_zero=allow_zero_z2)

        custom_pwms = {"pwm1": active_pwm1, "pwm2": active_pwm2}

        if ctrl_cpu_fan:
            active_pwm3 = apply_zone_pwm(3, raw_pwm3, hold_secs=cpu_hold_secs, allow_zero=False)
            custom_pwms["pwm3"] = active_pwm3
        else:
            active_pwm3 = 0

        put(
            "auto",
            custom_pwms=custom_pwms,
            ctrl_cpu_fan=ctrl_cpu_fan,
            zero_rpm_allowed=(allow_zero_z1 or allow_zero_z2),
        )
    else:
        pct_map = {"quiet": 67, "balanced": 120, "performance": 155, "full": FAN_MAX_PWM}
        man_pwm = pct_map.get(profile, int((fan_cfg.get("manual_pct", 60) / 100.0) * FAN_MAX_PWM))
        man_pwm = max(FAN_MIN_PWM, floor, min(FAN_MAX_PWM, man_pwm))
        active_pwm1 = apply_zone_pwm(1, man_pwm, hold_secs=disk_hold_secs, allow_zero=False)
        active_pwm2 = apply_zone_pwm(2, man_pwm, hold_secs=disk_hold_secs, allow_zero=False)
        cpu_pwm = max(man_pwm, raw_pwm3) if cpu_temp is None else man_pwm
        active_pwm3 = apply_zone_pwm(3, cpu_pwm, hold_secs=cpu_hold_secs, allow_zero=False) if ctrl_cpu_fan else 0
        custom_pwms = {"pwm1": active_pwm1, "pwm2": active_pwm2}
        if ctrl_cpu_fan:
            custom_pwms["pwm3"] = active_pwm3
        put(
            profile,
            manual_pct=fan_cfg.get("manual_pct", 60),
            custom_pwms=custom_pwms,
            ctrl_cpu_fan=ctrl_cpu_fan,
            zero_rpm_allowed=False,
        )
    return {
        "active_pwm1": active_pwm1,
        "active_pwm2": active_pwm2,
        "active_pwm3": active_pwm3,
        "now": now,
        "nvme_over_ceiling": nvme_over_ceiling,
        "storage_busy": storage_busy,
        "t_nvme": t_nvme,
        "t_zone1": t_zone1,
        "t_zone2": t_zone2,
        "z1_all_standby": z1_all_standby,
        "z1_eligible": z1_eligible,
        "z1_rem": z1_rem,
        "z2_all_standby": z2_all_standby,
        "z2_eligible": z2_eligible,
        "z2_rem": z2_rem,
    }
