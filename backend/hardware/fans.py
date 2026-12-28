import glob
import logging
import mmap
import os
import platform
import threading
import time
from typing import Any, Optional

from backend import settings as _settings
from backend.config import (
    FAN_DISK_HOLD_SECS,
    FAN_FAILSAFE_PWM,
    FAN_KICKSTART_PWM,
    FAN_KICKSTART_SECS,
    FAN_MAX_PWM,
    FAN_MIN_PWM,
    HOST_DEV,
    HOST_SYS,
    logger,
)
from backend.hardware import fan_board
from backend.hardware.cpu import _find_hwmon
from backend.ignored_errors import ignored
from backend.state import Z_STATE

logger = logging.getLogger("Kiboto")


_APPLIANCE_CACHE: dict[str, tuple[bool, float]] = {}
APPLIANCE_RECHECK_SECS = 300.0


def is_zettlab_appliance() -> bool:
    """Detects whether running host is a Zettlab or Aoostar NAS appliance.

    Asked several times a tick (fans, LEDs, layout); the answer is kept for five minutes (PERF-5).
    """
    force = _settings.current("force_zettlab_mmio")
    if force == "1":
        return True
    if force == "0":
        return False
    now = time.monotonic()
    hit = _APPLIANCE_CACHE.get("value")
    if hit is not None and now - hit[1] < APPLIANCE_RECHECK_SECS:
        return hit[0]
    value = _detect_zettlab_appliance()
    _APPLIANCE_CACHE["value"] = (value, now)
    return value


def _detect_zettlab_appliance() -> bool:
    try:
        from backend.hardware.storage import detect_chassis_model

        model = detect_chassis_model(allow_fallback=False)
        if model in ("d4", "d6u", "d8u"):
            return True
    except Exception:
        ignored("backend.hardware.fans.is_zettlab_appliance")
    try:
        from backend.hardware.unraid import read_unraid_status

        u_status = read_unraid_status()
        if u_status and u_status.get("available"):
            u_model = (u_status.get("model") or "").lower()
            if any(
                k in u_model
                for k in (
                    "zettlab",
                    "zettos",
                    "wy110",
                    "wy120",
                    "wy140",
                    "d4 ultra",
                    "d4u",
                    "d6 ultra",
                    "d6u",
                    "d8 ultra",
                    "d8u",
                )
            ):
                return True
    except Exception:
        ignored("backend.hardware.fans.is_zettlab_appliance")
    try:
        from backend.hardware.chassis import ChassisEngine
        from backend.hardware.storage import says_model

        vendor = ChassisEngine._read_dmi_sys_vendor().lower()
        product = ChassisEngine._read_dmi_product_name().lower()
        board = ChassisEngine._read_dmi_field("board_name").lower()
        dmi_str = f"{vendor} {product} {board}"
        # as words of their own: "ROMED8U-2T" and "X570D4U" are mainboards of someone else
        return says_model(dmi_str, False, "d4u", "d6u", "d8u") or any(
            k in dmi_str
            for k in (
                "zettlab",
                "zettos",
                "zettbox",
                "wy110",
                "wy120",
                "wy140",
                "d4 ultra",
                "d4 pro",
                "d6 ultra",
                "d6 pro",
                "d8 ultra",
                "aoostar",
            )
        )
    except Exception:
        return False


def is_zettlab_mmio_supported() -> bool:
    """Verifies whether the host hardware and CPU architecture support direct MMIO
    Embedded Controller register access at 0xFE0B0456.

    Strictly restricted to x86_64 WY120 / D8 Ultra / D6 Ultra platforms.
    Explicitly excluded on D4, ARM64, and generic hardware to prevent
    bus aborts, Machine Check Exceptions (MCEs), and system freezes.
    """
    force = _settings.current("force_zettlab_mmio")
    if force == "1":
        return True
    if force == "0":
        return False

    if not is_zettlab_appliance():
        return False

    # 1. Architecture safeguard: MMIO aperture 0xFE0B0456 is strictly x86 physical address space
    if platform.machine().lower() not in ("x86_64", "amd64"):
        return False

    # 2. Model safeguard: ONLY D8 Ultra and D6 Ultra (WY120 mainboard) have this EC aperture.
    # D4 uses standard hwmon / Super I/O and must NEVER access 0xFE0B0456.
    try:
        from backend.hardware.storage import detect_chassis_model

        model = detect_chassis_model(allow_fallback=False)
        if model in ("d8u", "d6u"):
            return True
        if model in ("d4", "generic", "diy"):
            return False
    except Exception:
        ignored("backend.hardware.fans.is_zettlab_mmio_supported")

    # 3. Unraid model check
    try:
        from backend.hardware.unraid import read_unraid_status

        u_status = read_unraid_status()
        if u_status and u_status.get("available"):
            u_model = (u_status.get("model") or "").lower()
            if any(k in u_model for k in ("d8u", "d8 ultra", "wy120", "d6 ultra", "d6u", "wy140")):
                return True
            if any(k in u_model for k in ("d4", "d4u", "d4 ultra")):
                return False
    except Exception:
        ignored("backend.hardware.fans.is_zettlab_mmio_supported")

    # 4. DMI / motherboard string check: must specifically match D8U, D6U, or WY120
    try:
        from backend.hardware.chassis import ChassisEngine

        board = ChassisEngine._read_dmi_field("board_name").lower()
        prod = ChassisEngine._read_dmi_product_name().lower()
        dmi_str = f"{board} {prod}"
        if any(k in dmi_str for k in ("d4", "d4u", "d4 ultra")):
            return False
        if any(k in dmi_str for k in ("wy120", "d8 ultra", "d8u", "d6 ultra", "d6u")):
            return True
    except Exception:
        ignored("backend.hardware.fans.is_zettlab_mmio_supported")

    return False


class ZettlabMmioFanController:
    """Direct Memory-Mapped I/O (MMIO) hardware fan controller for Zettlab & Aoostar NAS appliances.

    Accesses physical Embedded Controller (EC) register aperture at 0xFE0B0456 via /dev/mem
    without requiring any out-of-tree Linux kernel modules (e.g. zettlab_d8_fans.ko).

    Immune to Linux kernel updates (Unraid 7.3.3, 7.4.x, TrueNAS, Ubuntu, Proxmox).
    """

    PHYS_BASE_ADDR = 0xFE0B0456
    PAGE_SIZE = 4096

    # Register offsets relative to PHYS_BASE_ADDR
    OFF_FAN1_RPM = 0  # 16-bit big-endian tachometer (Disks Zone 1: Bays 1-4)
    OFF_FAN1_PWM = 2  # 8-bit PWM (0..183)
    OFF_FAN2_RPM = 3  # 16-bit big-endian tachometer (Disks Zone 2: Bays 5-8)
    OFF_FAN2_PWM = 5  # 8-bit PWM (0..183)
    OFF_FAN3_RPM = 6  # 16-bit big-endian tachometer (CPU Fan)
    OFF_FAN3_PWM = 8  # 8-bit PWM (0 = firmware auto, 58..183 = manual)

    def __init__(self, dev_mem_path: str | None = None):
        self._dev_path = dev_mem_path
        self._fd: int | None = None
        self._mm: mmap.mmap | None = None
        self._lock = threading.Lock()
        self._failed_previously = False
        self._last_failed_time = 0.0
        self._logged_perm_warning = False

        self._base_page = self.PHYS_BASE_ADDR & ~(self.PAGE_SIZE - 1)
        self._page_offset = self.PHYS_BASE_ADDR - self._base_page

    def _get_candidate_paths(self) -> list[str]:
        if self._dev_path:
            return [self._dev_path]
        return [
            "/dev/mem",
            os.path.join(HOST_DEV, "mem"),
            "/host/dev/mem",
        ]

    def _ensure_mapped(self) -> bool:
        with self._lock:
            if self._mm is not None:
                return True
            if not is_zettlab_mmio_supported():
                return False
            now = time.time()
            if getattr(self, "_last_failed_time", 0.0) and (now - self._last_failed_time < 30.0):
                return False

            for cand in self._get_candidate_paths():
                if not cand or not os.path.exists(cand):
                    continue
                fd = None
                try:
                    fd = os.open(cand, os.O_RDWR | os.O_SYNC)
                    mm = mmap.mmap(
                        fd,
                        self.PAGE_SIZE,
                        mmap.MAP_SHARED,
                        mmap.PROT_READ | mmap.PROT_WRITE,
                        offset=self._base_page,
                    )
                    # Verify probe read
                    _ = mm[self._page_offset]
                    self._fd = fd
                    self._mm = mm
                    logger.info(
                        f"[FANS-MMIO] Successfully memory-mapped hardware fan controller at 0x{self.PHYS_BASE_ADDR:X} via {cand}"
                    )
                    return True
                except PermissionError as pe:
                    if not getattr(self, "_logged_perm_warning", False):
                        self._logged_perm_warning = True
                        logger.warning(
                            "[FANS-MMIO] Permission denied opening %s: %s. Docker container lacks cgroup access to /dev/mem. Add --device-cgroup-rule='c 1:1 rwm' --device-cgroup-rule='c 1:* rwm' to container Extra Parameters in Unraid and ensure SYS_RAWIO capability is granted.",
                            cand,
                            pe,
                        )
                        try:
                            from backend.state import add_event, event_text

                            add_event(
                                "warning",
                                "MMIO Fan Control Permission Denied",
                                "Docker container lacks cgroup permission to access /dev/mem. "
                                "Please add --device-cgroup-rule='c 1:1 rwm' to your container's Extra Parameters in Unraid.",
                                event_text("fan_mmio_denied", rule="--device-cgroup-rule='c 1:1 rwm'"),
                            )
                        except Exception:
                            ignored("backend.hardware.fans.ZettlabMmioFanController._ensure_mapped")
                    if fd is not None:
                        try:
                            os.close(fd)
                        except Exception:
                            ignored("backend.hardware.fans.ZettlabMmioFanController._ensure_mapped")
                except Exception as e:
                    logger.debug(f"[FANS-MMIO] Failed mapping {cand}: {e}")
                    if fd is not None:
                        try:
                            os.close(fd)
                        except Exception:
                            ignored("backend.hardware.fans.ZettlabMmioFanController._ensure_mapped")

            self._last_failed_time = now
            return False

    def is_available(self) -> bool:
        from backend.hardware import hw_client

        if hw_client.available():  # SEC-24: the helper holds /dev/mem
            return True
        if not is_zettlab_mmio_supported():
            return False
        return self._ensure_mapped()

    def read_fans(self) -> list[int]:
        from backend.hardware import hw_client

        if hw_client.available():
            try:
                return [int(x) for x in hw_client.call("fans").get("rpm") or []]
            except hw_client.HelperError as e:
                logger.warning("[FANS] The hardware helper didn't read the fans: %s", e)
                hw_client.forget()
                return []
        if not self._ensure_mapped():
            return []
        with self._lock:
            mm = self._mm
            if mm is None:
                return []
            try:
                base = self._page_offset
                rpm1 = (mm[base + self.OFF_FAN1_RPM] << 8) | mm[base + self.OFF_FAN1_RPM + 1]
                rpm2 = (mm[base + self.OFF_FAN2_RPM] << 8) | mm[base + self.OFF_FAN2_RPM + 1]
                rpm3 = (mm[base + self.OFF_FAN3_RPM] << 8) | mm[base + self.OFF_FAN3_RPM + 1]
                return [rpm1, rpm2, rpm3]
            except Exception as e:
                logger.warning(f"[FANS-MMIO] Error reading RPM registers: {e}")
                return []

    def write_pwm(self, channel: int, pwm_val: int) -> bool:
        from backend.hardware import hw_client

        if hw_client.available():
            try:
                hw_client.call("pwm", channel=int(channel), value=max(0, min(FAN_MAX_PWM, int(pwm_val))))
                return True
            except hw_client.HelperError as e:
                logger.warning("[FANS] The hardware helper didn't set fan %s: %s", channel, e)
                hw_client.forget()
                return False
        from backend import door

        try:  # the controller's registers are root's: through the host door where it runs (ADR 0006)
            return bool(door.via("fans.ec_pwm", self._write_mmio, channel=int(channel), pwm_val=int(pwm_val)))
        except (RuntimeError, ValueError) as e:
            logger.warning("[FANS] Fan %s was not set: %s", channel, e)
            return False

    def _write_mmio(self, channel: int, pwm_val: int) -> bool:
        if not self._ensure_mapped():
            return False
        with self._lock:
            mm = self._mm
            if mm is None:
                return False
            try:
                base = self._page_offset
                clamped = max(0, min(FAN_MAX_PWM, int(pwm_val)))
                if channel == 1:
                    mm[base + self.OFF_FAN1_PWM] = clamped
                elif channel == 2:
                    mm[base + self.OFF_FAN2_PWM] = clamped
                elif channel == 3:
                    mm[base + self.OFF_FAN3_PWM] = clamped
                else:
                    return False
                return True
            except Exception as e:
                logger.warning(f"[FANS-MMIO] Error writing PWM channel {channel} val {pwm_val}: {e}")
                return False

    def close(self):
        with self._lock:
            if self._mm is not None:
                try:
                    self._mm.close()
                except Exception:
                    ignored("backend.hardware.fans.ZettlabMmioFanController.close")
                self._mm = None
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except Exception:
                    ignored("backend.hardware.fans.ZettlabMmioFanController.close")
                self._fd = None
            self._failed_previously = False

    def read_raw_registers(self) -> dict[str, Any] | None:
        """Reads raw 16-byte EC register aperture at 0xFE0B0456 and decodes registers safely."""
        try:
            if not self._ensure_mapped():
                return None
            with self._lock:
                mm = self._mm
                if mm is None:
                    return None
                base = self._page_offset
                raw_bytes = bytes(mm[base : base + 16])
                rpm1 = (raw_bytes[0] << 8) | raw_bytes[1]
                pwm1 = raw_bytes[2]
                rpm2 = (raw_bytes[3] << 8) | raw_bytes[4]
                pwm2 = raw_bytes[5]
                rpm3 = (raw_bytes[6] << 8) | raw_bytes[7]
                pwm3 = raw_bytes[8]
                return {
                    "phys_addr": f"0x{self.PHYS_BASE_ADDR:08X}",
                    "raw_hex": raw_bytes.hex(),
                    "decoded": {
                        "fan1_rpm": rpm1 if rpm1 < 6000 else 0,
                        "fan1_pwm": pwm1,
                        "fan2_rpm": rpm2 if rpm2 < 6000 else 0,
                        "fan2_pwm": pwm2,
                        "fan3_rpm": rpm3 if rpm3 < 6000 else 0,
                        "fan3_pwm": pwm3,
                    },
                }
        except (PermissionError, FileNotFoundError, OSError):
            return None
        except Exception as e:
            logger.debug(f"[FANS-MMIO] Error reading raw registers: {e}")
            return None


_mmio_controller: ZettlabMmioFanController | None = None


def get_mmio_fan_controller() -> ZettlabMmioFanController | None:
    global _mmio_controller
    if _mmio_controller is None:
        _mmio_controller = ZettlabMmioFanController()
    return _mmio_controller


def get_detailed_fan_telemetry() -> dict[str, Any]:
    """Generates an enriched snapshot of fan controllers, hold timers, and Zero RPM state."""
    from backend.config import FAN_DISK_HOLD_SECS, FAN_STATE_FILE
    from backend.fsutil import read_json
    from backend.state import Z_STATE

    cfg = read_json(FAN_STATE_FILE, {})
    driver_mode = getattr(Z_STATE, "fan_driver_mode", "none")
    mmio_ctrl = get_mmio_fan_controller()
    mmio_regs = None
    if (
        mmio_ctrl
        and is_zettlab_mmio_supported()
        and (driver_mode == "mmio" or _settings.current("force_zettlab_mmio") == "1")
    ):
        try:
            mmio_regs = mmio_ctrl.read_raw_registers()
        except Exception as e:
            logger.debug(f"[Diagnostics] MMIO register read skipped: {e}")

    zones_telemetry = {}
    now = time.time()
    tracker = getattr(Z_STATE, "fan_state_tracker", {}) or {}
    for pwm_key in ("pwm1", "pwm2", "pwm3"):
        state = tracker.get(pwm_key, {})
        last_up = state.get("last_up_time", 0.0)
        kickstart_until = state.get("kickstart_until", 0.0)
        hold_rem = max(0, int(FAN_DISK_HOLD_SECS - (now - last_up))) if last_up > 0 else 0
        kickstart_active = now < kickstart_until
        zones_telemetry[pwm_key] = {
            "target_pwm": state.get("current", 0),
            "hold_seconds_remaining": hold_rem,
            "kickstart_active": kickstart_active,
            "kickstart_seconds_remaining": max(0, round(kickstart_until - now, 1)) if kickstart_active else 0,
            "standby_since": state.get("standby_since", 0.0),
        }

    return {
        "active_driver_mode": driver_mode,
        "is_appliance": is_zettlab_appliance(),
        "mmio_supported": is_zettlab_mmio_supported(),
        "fans_released": getattr(Z_STATE, "fans_released", False),
        "thermal_watchdog_engaged": getattr(Z_STATE, "thermal_watchdog_engaged", False),
        "critical_temp_active": getattr(Z_STATE, "critical_temp_active", False),
        "known_active_fan_indices": sorted(list(getattr(Z_STATE, "known_active_fans", set()))),
        "zones": zones_telemetry,
        "mmio_registers": mmio_regs,
        "fan_config": cfg,
    }


def clamp_fan_pwm(val: int, allow_zero: bool = False) -> int:
    """Enforce physical PWM bounds and strict binary cutoff for Zero RPM.

    If allow_zero is True and val <= 0:
        Returns 0 (fan stopped).
    Otherwise:
        Clamps val to [FAN_MIN_PWM, FAN_MAX_PWM] (58..183).
    Values between 1 and 57 are strictly forbidden to prevent motor stall currents,
    locked-rotor heating, and coil whine.
    """
    try:
        ival = int(val)
    except (TypeError, ValueError):
        ival = FAN_MIN_PWM

    if allow_zero and ival <= 0:
        return 0
    return max(FAN_MIN_PWM, min(FAN_MAX_PWM, ival))


FAN_HOST_ENV = "KIBOTO_EXTERNAL_FAN_CONTROL"


def host_runs_fans(hw: str | None = None) -> bool:
    """The machine runs its fans itself, so Kiboto only reads their speed and never writes a fan:
    set with KIBOTO_EXTERNAL_FAN_CONTROL=1, or seen when the fan device is on a read-only file
    system (the host's /sys mounted read-only). A host service drove a D4's fans and Kiboto, finding
    them read-only, still tried every two seconds (#71)."""
    if os.environ.get(FAN_HOST_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if not hw:
        return False
    try:
        return bool(os.statvfs(hw).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def known_board(hw: str | None) -> bool:
    """A fan device Kiboto drives as its own (STORAGE-4): a Zettlab fan driver, or any fan device of
    a Zettlab or Aoostar machine. On any other PC Kiboto only reads the fans until an administrator
    turns fan control on and maps them (fan_board.py)."""
    return fan_board.known_driver(hw) or is_zettlab_appliance()


def _hwmon_mode(hw: str) -> str:
    if host_runs_fans(hw):
        return "host"
    return "bios" if fan_board.driven(known_board(hw)) == set() else "hwmon"


def _same_kind(hw: str) -> list[str]:
    """Other fan devices of the same driver as `hw`, in order: a D4 has two pwm-fan devices with a
    fan each, and only the first was read (#71)."""
    try:
        with open(os.path.join(hw, "name")) as f:
            kind = f.read().strip()
    except OSError:
        return []
    out = []
    for h in sorted(glob.glob(os.path.join(os.path.dirname(hw), "hwmon*"))):
        if h == hw or not glob.glob(os.path.join(h, "fan*_input")):
            continue
        try:
            with open(os.path.join(h, "name")) as f:
                if f.read().strip() == kind:
                    out.append(h)
        except OSError:
            continue
    return out


def read_fans():
    hw = _find_hwmon()
    fans = []
    if hw:
        Z_STATE.fan_driver_mode = _hwmon_mode(hw)
        for dev in [hw, *_same_kind(hw)]:
            for f in sorted(glob.glob(os.path.join(dev, "fan*_input"))):
                try:
                    with open(f) as fp:
                        rpm = int(fp.read().strip() or 0)
                    fans.append(rpm)
                except (OSError, ValueError):
                    fans.append(0)  # a missing reading keeps its place
    else:
        mmio = get_mmio_fan_controller()
        if mmio and mmio.is_available():
            Z_STATE.fan_driver_mode = "mmio"
            fans = mmio.read_fans()
        else:
            Z_STATE.fan_driver_mode = "none"
            for h in sorted(glob.glob(os.path.join(HOST_SYS, "class/hwmon/hwmon*"))):
                for f in sorted(glob.glob(os.path.join(h, "fan*_input"))):
                    try:
                        with open(f) as fp:
                            rpm = int(fp.read().strip() or 0)
                        if rpm > 0:
                            fans.append(rpm)
                    except Exception:
                        ignored("backend.hardware.fans.read_fans")
    # Sanitize fan readings (e.g. spurious 8000 RPM or 65535 spikes from I2C bugs)
    for i in range(len(fans)):
        if fans[i] >= 6000:
            fans[i] = 0

    global _fan_presence_counter
    if "_fan_presence_counter" not in globals():
        _fan_presence_counter = {}

    for idx, rpm in enumerate(fans):
        if rpm > 300:
            _fan_presence_counter[idx] = _fan_presence_counter.get(idx, 0) + 1
            if _fan_presence_counter[idx] >= 3:
                Z_STATE.known_active_fans.add(idx)
        else:
            if idx not in Z_STATE.known_active_fans:
                _fan_presence_counter[idx] = 0
    return fans


def cleanup_stale_fan_trackers(active_keys=None):
    """Evict stale pwm_key entries from Z_STATE.fan_state_tracker."""
    if active_keys is None:
        hw = _find_hwmon()
        if hw:
            active_keys = {os.path.basename(p) for p in glob.glob(os.path.join(hw, "pwm[1-9]"))}
        elif is_zettlab_mmio_supported():
            active_keys = {"pwm1", "pwm2", "pwm3"}
        else:
            active_keys = set()
    if active_keys:
        stale = [k for k in list(Z_STATE.fan_state_tracker.keys()) if k not in active_keys]
        for k in stale:
            Z_STATE.fan_state_tracker.pop(k, None)


def usable_fan_settings(saved, defaults: dict) -> dict:
    """The stored fan settings over their defaults, leaving out what the fan loop cannot use: an
    empty value, or one of another kind than its default (text where a number belongs).

    One such value, saved through the API, made the two-second loop fail on every pass: no fan
    writes, no live values, no alerts, no power-cut handling (SET-08)."""
    cfg = dict(defaults)
    if not isinstance(saved, dict):
        return cfg
    for key, value in saved.items():
        if value is None:
            continue
        default = defaults.get(key)
        if isinstance(default, bool):
            if isinstance(value, int) and not isinstance(value, bool) and value in (0, 1):
                value = bool(value)  # a switch saved as 0 or 1 is still that switch
            if not isinstance(value, bool):
                continue
        elif isinstance(default, (int, float)):
            if isinstance(value, str):  # a number saved as text is still that number
                try:
                    number = float(value)
                except ValueError:
                    continue
                value = int(number) if number.is_integer() else number
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
        elif isinstance(default, str) and not isinstance(value, str):
            continue
        cfg[key] = value
    return cfg


# The fan modes as curves: Balanced is
# the owner's own curve, Quiet the same 4 °C later, Performance 4 °C earlier. (°C, % of full speed);
# while a drive spins the fans never go below their lowest running speed, whatever a point says.
PRESET_CURVES = {
    "quiet": [[34, 0], [40, 32], [46, 60], [51, 84], [55, 100], [60, 100]],
    "balanced": [[30, 0], [36, 32], [42, 60], [47, 84], [53, 100], [60, 100]],
    "performance": [[26, 0], [32, 32], [38, 60], [43, 84], [49, 100], [60, 100]],
}
# the modes that follow a curve ("auto" is Custom: the person's own points); full and manual are fixed
CURVE_PROFILES = ("auto", *PRESET_CURVES)

# The safety floor (owner, 24 Nov 2026): while any hard drive spins, the disk fans never run slower
# than this, whatever the mode, the person's own curve or the fixed speed says: the lowest running
# speed up to FLOOR_START_C, rising to full speed at FLOOR_FULL_C, under the 55 °C limit. The fans may
# still stop while every drive sleeps (Zero RPM); the floor is read at spinning drives only.
FLOOR_START_C = 45
FLOOR_FULL_C = 52


def floor_pwm(temp) -> int:
    """The lowest disk-fan PWM at the hottest spinning drive's temperature."""
    if temp is None or temp <= FLOOR_START_C:
        return FAN_MIN_PWM
    if temp >= FLOOR_FULL_C:
        return FAN_MAX_PWM
    ratio = (temp - FLOOR_START_C) / float(FLOOR_FULL_C - FLOOR_START_C)
    return int(FAN_MIN_PWM + ratio * (FAN_MAX_PWM - FAN_MIN_PWM))


def curve_of(profile, fan_cfg):
    """The curve a mode follows: its preset, else the person's own points (Custom); None for none."""
    return PRESET_CURVES.get(profile) or (fan_cfg or {}).get("curve_points")


def sanitize_curve_points(points):
    """Normalize user curve points to a safe, monotonic, bounded curve.

    - temps clamped to 0..100 °C, percentages to 0..100
    - sorted by temperature, duplicate temperatures collapsed
    - fan % made non-decreasing (a hotter point can never be slower)
    Returns None when fewer than 2 valid points remain.
    """
    if not points:
        return None
    cleaned = {}
    for pt in points:
        try:
            t, p = int(pt[0]), int(pt[1])
        except (TypeError, ValueError, IndexError):
            continue
        t = max(0, min(100, t))
        p = max(0, min(100, p))
        cleaned[t] = max(p, cleaned.get(t, 0))
    if len(cleaned) < 2:
        return None
    out, running = [], 0
    for t in sorted(cleaned):
        running = max(running, cleaned[t])
        out.append([t, running])
    return out


def calc_curve_pwm(
    temp,
    min_pwm=FAN_MIN_PWM,
    max_pwm=FAN_MAX_PWM,
    temp_min=37,
    temp_max=50,
    curve_points=None,
    allow_zero=False,
    zone_key=None,
):
    if temp is None or temp <= 0:
        # Thermal failsafe: missing, disconnected, or unreadable sensor data
        # must never stall or stop cooling fans. Default to failsafe PWM.
        return FAN_FAILSAFE_PWM

    effective_min = 0 if allow_zero else min_pwm

    # Inviolable hardware thermal watchdog with hysteresis
    WATCHDOG_CEILING_TEMP = 80
    WATCHDOG_RELEASE_TEMP = 74

    if not hasattr(Z_STATE, "zone_watchdog_engaged") or not isinstance(Z_STATE.zone_watchdog_engaged, dict):
        Z_STATE.zone_watchdog_engaged = {}

    engaged = (
        Z_STATE.zone_watchdog_engaged.get(zone_key, False)
        if zone_key
        else getattr(Z_STATE, "thermal_watchdog_engaged", False)
    )

    if temp >= WATCHDOG_CEILING_TEMP or (engaged and temp > WATCHDOG_RELEASE_TEMP):
        if zone_key:
            Z_STATE.zone_watchdog_engaged[zone_key] = True
        Z_STATE.thermal_watchdog_engaged = True
        return max_pwm
    else:
        if zone_key:
            Z_STATE.zone_watchdog_engaged[zone_key] = False
            Z_STATE.thermal_watchdog_engaged = any(Z_STATE.zone_watchdog_engaged.values())
        else:
            Z_STATE.thermal_watchdog_engaged = False

    pts = sanitize_curve_points(curve_points)
    if pts:
        if temp <= pts[0][0]:
            pct = pts[0][1]
        elif temp >= pts[-1][0]:
            pct = pts[-1][1]
        else:
            pct = pts[0][1]
            for i in range(len(pts) - 1):
                t1, p1 = pts[i]
                t2, p2 = pts[i + 1]
                if t1 <= temp <= t2:
                    span = max(1, t2 - t1)
                    ratio = (temp - t1) / float(span)
                    pct = p1 + ratio * (p2 - p1)
                    break
        val = int((pct / 100.0) * max_pwm)
        return clamp_fan_pwm(val, allow_zero=allow_zero)

    if temp >= temp_max:
        return max_pwm
    if temp <= temp_min:
        return effective_min
    span = max(1, temp_max - temp_min)
    ratio = (temp - temp_min) / float(span)
    val = int(min_pwm + ratio * (max_pwm - min_pwm))
    return clamp_fan_pwm(val, allow_zero=allow_zero)


def apply_zone_pwm(pwm_index, target_pwm, hold_secs=FAN_DISK_HOLD_SECS, allow_zero=False):
    now = time.time()
    pwm_key = f"pwm{pwm_index}"
    # CPU fan (pwm3) is strictly forbidden from entering Zero RPM
    if pwm_key == "pwm3":
        allow_zero = False

    # Emergency thermal clamp: if hardware is critical, force max PWM immediately
    if getattr(Z_STATE, "critical_temp_active", False) or getattr(Z_STATE, "thermal_watchdog_engaged", False):
        target_pwm = FAN_MAX_PWM

    if pwm_key not in Z_STATE.fan_state_tracker:
        Z_STATE.fan_state_tracker[pwm_key] = {
            "current": 67,
            "last_up_time": 0.0,
            "kickstart_until": 0.0,
            "last_spinup_time": now,
            "standby_since": 0.0,
        }
    state = Z_STATE.fan_state_tracker[pwm_key]
    current = state.get("current", 67)
    clamped_target = clamp_fan_pwm(target_pwm, allow_zero=allow_zero)

    # 1. Non-blocking Kickstart from 0 RPM to Active Speed
    # A start pulse can only boost cooling. A hotter target wins on the first
    # tick and starts its normal downward hold immediately.
    kickstart_pwm = clamp_fan_pwm(FAN_KICKSTART_PWM)
    if current == 0 and clamped_target > 0:
        state["kickstart_until"] = now + FAN_KICKSTART_SECS if clamped_target < kickstart_pwm else 0.0
        state["last_spinup_time"] = now
        state["current"] = clamped_target
        state["last_up_time"] = now
        return max(clamped_target, kickstart_pwm)

    # If kickstart window is currently active, deliver kickstart pulse unless the target reaches the pulse speed
    if now < state.get("kickstart_until", 0.0):
        if clamped_target >= kickstart_pwm:
            state["kickstart_until"] = 0.0
            state["current"] = clamped_target
            state["last_up_time"] = now
            return clamped_target
        # Keep the highest requested speed through the pulse. A rise below
        # the pulse speed still starts a fresh hold against a brief dip.
        if clamped_target > current:
            state["current"] = clamped_target
            state["last_up_time"] = now
        return kickstart_pwm

    # 2. Upward ramp: instantaneous
    if clamped_target > current:
        state["current"] = clamped_target
        state["last_up_time"] = now
        return clamped_target

    # 3. Downward ramp: apply hysteresis hold
    elif clamped_target < current:
        if (now - state.get("last_up_time", 0.0)) >= hold_secs:
            state["current"] = clamped_target
            return clamped_target
        else:
            return current

    return current


def get_hold_remaining(pwm_key, hold_secs=FAN_DISK_HOLD_SECS):
    state = Z_STATE.fan_state_tracker.get(pwm_key, {})
    last_up = state.get("last_up_time", 0.0)
    rem = hold_secs - (time.time() - last_up)
    return max(0, int(rem))


def _write_sysfs(path, value):
    """A fan's speed or mode in its hwmon file; through the host door where it runs (ADR 0006)."""
    from backend import door

    try:
        return bool(door.via("fans.sysfs", _write_sysfs_here, path=str(path), value=int(value)))
    except (RuntimeError, ValueError) as e:  # the door refused or failed it
        logger.warning("[FANS] %s was not written to %s: %s", value, path, e)
        return False


def _write_sysfs_here(path, value):
    try:
        with open(path, "w") as f:
            f.write(f"{value}\n")
        return True
    except OSError as e:
        logger.warning(f"[FANS] Failed writing {value} to {path}: {e}")
        return False


def set_fan_pwm(profile, manual_pct=60, custom_pwms=None, ctrl_cpu_fan=False, zero_rpm_allowed=False):
    if Z_STATE.fans_locked:
        return False
    hw = _find_hwmon()
    if host_runs_fans(hw):
        Z_STATE.fan_driver_mode = "host"
        return False
    if hw:
        return _set_hwmon(hw, profile, manual_pct, custom_pwms, ctrl_cpu_fan, zero_rpm_allowed)

    # Fallback to direct Userspace MMIO on supported appliances
    mmio = get_mmio_fan_controller()
    if not mmio or not mmio.is_available():
        Z_STATE.fan_driver_mode = "none"
        return False

    Z_STATE.fan_driver_mode = "mmio"
    cleanup_stale_fan_trackers({"pwm1", "pwm2", "pwm3"})

    if custom_pwms:
        target1 = custom_pwms.get("pwm1", 67)
        target2 = custom_pwms.get("pwm2", 67)
        target3 = custom_pwms.get("pwm3", 85)
    else:
        pct_map = {"quiet": 67, "balanced": 120, "performance": 155, "full": FAN_MAX_PWM}
        raw = pct_map.get(profile, int((manual_pct / 100.0) * FAN_MAX_PWM))
        target1 = target2 = target3 = raw

    # CPU fan: hand back to firmware (offset 8 = 0) when not controlling it.
    if not ctrl_cpu_fan:
        pwm3_val = 0
    else:
        pwm3_val = clamp_fan_pwm(target3, allow_zero=False)

    pwm1_val = clamp_fan_pwm(target1, allow_zero=zero_rpm_allowed)
    pwm2_val = clamp_fan_pwm(target2, allow_zero=zero_rpm_allowed)

    ok1 = mmio.write_pwm(1, pwm1_val)
    ok2 = mmio.write_pwm(2, pwm2_val)
    ok3 = mmio.write_pwm(3, pwm3_val)

    if ok1 or ok2 or ok3:
        if Z_STATE.fans_released:
            logger.info("[FANS] Software fan control resumed via MMIO.")
        Z_STATE.fans_released = False
        return True
    return False


def _hwmon_targets(available_pwms, profile, manual_pct, custom_pwms, ctrl_cpu_fan, driven):
    """{pwm file: speed} for the channels Kiboto drives. On a known board (`driven` None) pwm1 and
    pwm2 are the drive zones and pwm3 the CPU fan; on another PC only the mapped channels, each at
    the drive curve's speed (the faster zone), and pwm3 is no special fan there."""
    pct_map = {"quiet": 67, "balanced": 120, "performance": 155, "full": FAN_MAX_PWM}
    raw = pct_map.get(profile, int((manual_pct / 100.0) * FAN_MAX_PWM))
    if driven is not None:
        drives = max(custom_pwms.get("pwm1", 67), custom_pwms.get("pwm2", 67)) if custom_pwms else raw
        return {p: drives for p in available_pwms if os.path.basename(p) in driven}
    return {
        p: (custom_pwms.get(os.path.basename(p), 67) if custom_pwms else raw)
        for p in available_pwms
        if not (os.path.basename(p) == "pwm3" and not ctrl_cpu_fan)
    }


def _set_hwmon(hw, profile, manual_pct, custom_pwms, ctrl_cpu_fan, zero_rpm_allowed):
    driven = fan_board.driven(known_board(hw))
    fan_board.hand_back(hw, driven, _write_sysfs)  # fans no longer driven get the board's settings back
    if driven == set():
        Z_STATE.fan_driver_mode = "bios"  # another PC, control off: Kiboto only reads its fans
        return False
    Z_STATE.fan_driver_mode = "hwmon"
    applied = 0
    available_pwms = sorted(glob.glob(os.path.join(hw, "pwm[1-9]")))
    cleanup_stale_fan_trackers({os.path.basename(p) for p in available_pwms})
    targets = _hwmon_targets(available_pwms, profile, manual_pct, custom_pwms, ctrl_cpu_fan, driven)

    # CPU fan of a known board: hand back to firmware when we are not controlling it.
    pwm3_enable_file = os.path.join(hw, "pwm3_enable")
    if driven is None and not ctrl_cpu_fan and _read_sysfs(pwm3_enable_file) not in (None, "2"):
        _write_sysfs(pwm3_enable_file, 2)

    for path, val in targets.items():
        key = os.path.basename(path)
        allow_zero_channel = zero_rpm_allowed and driven is None and (key in ("pwm1", "pwm2"))
        val = clamp_fan_pwm(val, allow_zero=allow_zero_channel)
        if driven is not None:  # another PC: the board's mode and speed, put back when control ends
            fan_board.remember(hw, key)
        # Claim manual mode for channels we drive (pwm3 may have been handed to
        # firmware). On this driver pwm1/2_enable are read-only and always 1.
        enable_file = f"{path}_enable"
        if _read_sysfs(enable_file) not in (None, "1") and _is_writable(enable_file):
            _write_sysfs(enable_file, 1)
        if os.path.exists(path) and _write_sysfs(path, val):
            applied += 1

    if applied:
        if Z_STATE.fans_released:
            logger.info("[FANS] Software fan control resumed.")
        Z_STATE.fans_released = False
    return applied > 0


def _read_sysfs(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _is_writable(path):
    """sysfs enforces mode bits even for root, so check them directly."""
    try:
        return bool(os.stat(path).st_mode & 0o222)
    except OSError:
        return False


def _tell_watchdog_released():
    """A clean release: the host fan watchdog has nothing to do."""
    try:
        from backend.fan_heartbeat import beat

        beat(released=True, force=True)
    except Exception:
        logger.debug("fan heartbeat: release not written", exc_info=True)


def failsafe_release_fans(reason="shutdown", lock=False):
    """Put every fan channel in a safe state.

    - Channels that support firmware/EC automatic control (writable
      pwmN_enable, e.g. the CPU fan) are handed back to it (enable = 2).
    - Channels without a firmware mode (the ZettLab disk fans: pwm1/2_enable
      are read-only) are pinned at FAN_FAILSAFE_PWM, which the driver keeps
      after the container exits.
    Safe to call repeatedly. With lock=True (shutdown) software control is
    not reclaimed afterwards.
    """
    if lock:
        Z_STATE.fans_locked = True
    hw = _find_hwmon()
    if host_runs_fans(hw):
        return False  # the machine's own fan service keeps them safe
    if hw:
        # every fan Kiboto took over gets the board's own mode and speed back (STORAGE-4)
        handed = set(fan_board.hand_back(hw, set(), _write_sysfs))
        if not known_board(hw):  # another PC: Kiboto wrote no other fan
            Z_STATE.fans_released = True
            _tell_watchdog_released()
            return bool(handed)
        failsafe = max(FAN_MIN_PWM, min(FAN_MAX_PWM, FAN_FAILSAFE_PWM))
        logger.warning("[FANS] Failsafe engaged (%s): disk fans -> PWM %s, CPU fan -> firmware auto.", reason, failsafe)
        for path in sorted(glob.glob(os.path.join(hw, "pwm[1-9]"))):
            enable_file = f"{path}_enable"
            if _is_writable(enable_file):
                if os.path.basename(path) not in handed and _read_sysfs(enable_file) != "2":
                    _write_sysfs(enable_file, 2)
            else:  # no firmware mode (the Zettlab disk fans): pinned at a safe speed, as before
                _write_sysfs(path, failsafe)
        Z_STATE.fans_released = True
        _tell_watchdog_released()
        return True

    mmio = get_mmio_fan_controller()
    if mmio and mmio.is_available():
        failsafe = max(FAN_MIN_PWM, min(FAN_MAX_PWM, FAN_FAILSAFE_PWM))
        logger.warning(
            "[FANS] Failsafe engaged (%s) via MMIO: disk fans -> PWM %s, CPU fan -> firmware auto.", reason, failsafe
        )
        mmio.write_pwm(1, failsafe)
        mmio.write_pwm(2, failsafe)
        mmio.write_pwm(3, 0)
        Z_STATE.fans_released = True
        _tell_watchdog_released()
        return True

    return False


# ---- Automated Acoustic Fan Curve Calibration Sweep ----

_calibration_lock = threading.Lock()
_calibration_stop_event = threading.Event()
_calibration_thread: threading.Thread | None = None
_calibration_state: dict[str, Any] = {
    "running": False,
    "current_pwm": 0,
    "progress_pct": 0,
    "step": 0,
    "total_steps": 0,
    "results": [],
    "completed_at": None,
    "error": None,
}


def get_acoustic_sweep_status() -> dict[str, Any]:
    """Returns the current state and results of the acoustic fan sweep calibration."""
    with _calibration_lock:
        return dict(_calibration_state)


def stop_acoustic_sweep() -> dict[str, Any]:
    """Stops the ongoing acoustic fan calibration sweep and restores automatic fan control."""
    global _calibration_thread
    _calibration_stop_event.set()
    with _calibration_lock:
        was_running = _calibration_state["running"]
        _calibration_state["running"] = False
    if was_running:
        try:
            set_fan_pwm("auto")
        except Exception:
            ignored("backend.hardware.fans.stop_acoustic_sweep")
        Z_STATE.ui_wake.set()  # the fan loop sets the right speed now, not on its next steady round
    return {"success": True, "message": "Acoustic sweep stopped"}


def _run_acoustic_sweep_worker(step_duration: float, pwm_step: int, pwms: list[int] | None = None):
    global _calibration_state
    # Generate PWM steps from FAN_MIN_PWM (58) to FAN_MAX_PWM (183)
    if pwms is None:
        pwms = list(range(FAN_MIN_PWM, FAN_MAX_PWM, max(1, pwm_step)))
        if not pwms or pwms[-1] != FAN_MAX_PWM:
            pwms.append(FAN_MAX_PWM)

    with _calibration_lock:
        # start_acoustic_sweep cleared the stop before this began: a Stop pressed since then (before
        # this thread ran) ends the sweep here, with no fan written (Stop gave them back to auto)
        if _calibration_stop_event.is_set():
            return
        _calibration_state["running"] = True
        _calibration_state["step"] = 0
        _calibration_state["total_steps"] = len(pwms)
        _calibration_state["progress_pct"] = 0
        _calibration_state["results"] = []
        _calibration_state["error"] = None
        _calibration_state["completed_at"] = None

    results = []
    try:
        for idx, pwm in enumerate(pwms):
            if _calibration_stop_event.is_set():
                break

            with _calibration_lock:
                _calibration_state["current_pwm"] = pwm
                _calibration_state["step"] = idx + 1
                _calibration_state["progress_pct"] = int(round((idx / len(pwms)) * 100))

            # Command chassis disk fans to test PWM while keeping CPU fan safe
            pct_val = max(10, min(100, int(round((pwm / FAN_MAX_PWM) * 100))))
            custom_pwms = {"pwm1": pwm, "pwm2": pwm, 1: pwm, 2: pwm}
            try:
                set_fan_pwm("manual", manual_pct=pct_val, custom_pwms=custom_pwms)
            except Exception as e:
                logger.warning(f"[Acoustic Sweep] Could not apply PWM {pwm}: {e}")

            # Wait for stabilization (sampled across step_duration)
            sample_interval = min(1.0, max(0.02, step_duration / 5.0))
            deadline = time.time() + step_duration
            rpm_samples: list[list[int]] = []

            while time.time() < deadline:
                if _calibration_stop_event.is_set():
                    break
                time.sleep(sample_interval)
                sample_rpms = read_fans()
                if sample_rpms:
                    rpm_samples.append(sample_rpms)

            if _calibration_stop_event.is_set():
                break

            # Calculate stability metrics across samples
            latest_rpms = rpm_samples[-1] if rpm_samples else read_fans()
            primary_readings = [s[0] for s in rpm_samples if s] if rpm_samples else [0]
            avg_rpm = int(round(sum(primary_readings) / len(primary_readings))) if primary_readings else 0
            rpm_jitter = max(primary_readings) - min(primary_readings) if primary_readings else 0

            # Resonance detection: elevated jitter at operational RPM
            resonance_detected = rpm_jitter > 120 and avg_rpm > 500

            step_res = {
                "pwm": pwm,
                "pct": pct_val,
                "rpms": latest_rpms,
                "rpm_avg": avg_rpm,
                "rpm_jitter": rpm_jitter,
                "resonance_detected": resonance_detected,
                "stability_score": max(0, min(100, 100 - int(rpm_jitter / 2))),
            }
            results.append(step_res)
            with _calibration_lock:
                _calibration_state["results"] = list(results)

    except Exception as exc:
        logger.error(f"[Acoustic Sweep] Calibration sweep error: {exc}")
        with _calibration_lock:
            _calibration_state["error"] = str(exc)
    finally:
        # Restore automatic fan control
        try:
            set_fan_pwm("auto")
        except Exception:
            ignored("backend.hardware.fans._run_acoustic_sweep_worker")
        Z_STATE.ui_wake.set()  # the fan loop sets the right speed now, not on its next steady round
        with _calibration_lock:
            _calibration_state["running"] = False
            if not _calibration_stop_event.is_set():
                _calibration_state["progress_pct"] = 100
                _calibration_state["completed_at"] = int(time.time())


def start_acoustic_sweep(
    step_duration: float = 5.0, pwm_step: int = 25, run_in_background: bool = True
) -> dict[str, Any]:
    """
    Initiates an automated acoustic fan calibration sweep from FAN_MIN_PWM to FAN_MAX_PWM.
    """
    global _calibration_thread
    _calibration_stop_event.clear()

    # Pre-calculate PWM steps
    pwms = list(range(FAN_MIN_PWM, FAN_MAX_PWM, max(1, pwm_step)))
    if not pwms or pwms[-1] != FAN_MAX_PWM:
        pwms.append(FAN_MAX_PWM)

    with _calibration_lock:
        if _calibration_state["running"]:
            return {"success": False, "error": "Calibration sweep is already running"}
        _calibration_state["running"] = True
        _calibration_state["step"] = 1
        _calibration_state["total_steps"] = len(pwms)
        _calibration_state["progress_pct"] = 0
        _calibration_state["current_pwm"] = FAN_MIN_PWM
        _calibration_state["results"] = []
        _calibration_state["error"] = None
        _calibration_state["completed_at"] = None

    if run_in_background:
        _calibration_thread = threading.Thread(
            target=_run_acoustic_sweep_worker,
            args=(step_duration, pwm_step, pwms),
            daemon=True,
            name="AcousticFanSweepThread",
        )
        _calibration_thread.start()
        return {
            "success": True,
            "message": "Acoustic calibration sweep started",
            "step_duration": step_duration,
            "pwm_step": pwm_step,
            "status": get_acoustic_sweep_status(),
        }
    else:
        _run_acoustic_sweep_worker(step_duration, pwm_step, pwms)
        return get_acoustic_sweep_status()
