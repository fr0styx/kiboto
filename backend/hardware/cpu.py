import glob
import os
import threading
import time
from typing import Any

from backend.config import HOST_PROC, HOST_SYS
from backend.ignored_errors import ignored
from backend.state import Z_STATE


def read_cpu_util():
    try:
        with open(os.path.join(HOST_PROC, "stat")) as f:
            parts = f.readline().split()[1:]
        vals = list(map(int, parts))
        idle = vals[3]
        total = sum(vals[:8]) if len(vals) >= 8 else sum(vals)
        d_idle = idle - Z_STATE.prev["idle"]
        d_total = total - Z_STATE.prev["total"]
        Z_STATE.prev["idle"], Z_STATE.prev["total"] = idle, total
        if d_total <= 0:
            return 0
        return round(100 * (1 - d_idle / d_total))
    except Exception:
        return 0


def kernel_cooled(h: str) -> bool:
    """The kernel's thermal governor drives this fan: its device is also a thermal cooling device
    (a pwm-fan with cooling-levels, as on the Zettlab D4). Writing its pwm would fight the kernel,
    which writes its own level back, so Kiboto only reads such a fan (#68)."""
    link = os.path.join(h, "device")
    if not os.path.exists(link):
        return False
    dev = os.path.realpath(link)
    for cd in glob.glob(os.path.join(HOST_SYS, "class/thermal/cooling_device*")):
        cd_link = os.path.join(cd, "device")
        if os.path.exists(cd_link) and os.path.realpath(cd_link) == dev:
            return True
    return False


def _find_hwmon():
    """The hwmon device whose fans Kiboto drives; None when there is none it may write."""
    if Z_STATE.cached_hwmon and os.path.exists(Z_STATE.cached_hwmon):
        return Z_STATE.cached_hwmon
    for h in sorted(glob.glob(os.path.join(HOST_SYS, "class/hwmon/hwmon*"))):
        try:
            with open(os.path.join(h, "name")) as f:
                n = f.read().strip()
        except Exception:
            continue
        if n in ("zettlab_d8_fans", "zettos_pwm_fan", "nct6775", "it87") and not kernel_cooled(h):
            Z_STATE.cached_hwmon = h
            return h
    for h in sorted(glob.glob(os.path.join(HOST_SYS, "class/hwmon/hwmon*"))):
        if glob.glob(os.path.join(h, "pwm*")) and not kernel_cooled(h):
            Z_STATE.cached_hwmon = h
            return h
    return None


def read_cpu_temp():
    if Z_STATE.cached_cpu_temp_path and os.path.exists(Z_STATE.cached_cpu_temp_path):
        try:
            val = int(open(Z_STATE.cached_cpu_temp_path).read().strip() or 0) / 1000  # noqa: SIM115
            if val > 0:
                return round(val)
        except Exception:
            Z_STATE.cached_cpu_temp_path = None

    # 1. Hardware Monitor Drivers (coretemp, k10temp, zenpower, cpu_thermal)
    for h in sorted(glob.glob(os.path.join(HOST_SYS, "class/hwmon/hwmon*"))):
        try:
            name = open(os.path.join(h, "name")).read().strip()  # noqa: SIM115
            if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
                for t in sorted(glob.glob(os.path.join(h, "temp*_input"))):
                    val = int(open(t).read().strip() or 0) / 1000  # noqa: SIM115
                    if val > 0:
                        Z_STATE.cached_cpu_temp_path = t
                        return round(val)
        except Exception:
            continue

    # 2. ACPI / Linux thermal zones (/sys/class/thermal/thermal_zone*)
    for base in (HOST_SYS, "/sys", "/host/sys"):
        if not base or not os.path.exists(base):
            continue
        for tz in sorted(glob.glob(os.path.join(base, "class/thermal/thermal_zone*"))):
            try:
                temp_file = os.path.join(tz, "temp")
                type_file = os.path.join(tz, "type")
                if os.path.exists(temp_file):
                    tz_type = open(type_file).read().strip().lower() if os.path.exists(type_file) else ""  # noqa: SIM115
                    if not tz_type or any(k in tz_type for k in ("acpi", "cpu", "x86_pkg", "soc", "package")):
                        val = int(open(temp_file).read().strip() or 0)  # noqa: SIM115
                        if val > 1000:
                            val /= 1000
                        if val > 0:
                            Z_STATE.cached_cpu_temp_path = temp_file
                            return round(val)
            except Exception:
                continue

    return None


# The processor's own limit (owner, 25 Nov 2026): its sensor chip says how hot it may run
# (coretemp's tempN_crit or tempN_max: 110 °C for a Core Ultra 5 125H, 100 °C for many others).
LIMIT_RECHECK_SECS = 3600
_limit = {"at": 0.0, "value": None}


def read_cpu_limit() -> float | None:
    """The highest temperature the processor reports it is made for, in °C, from the sensor chip
    that gives its temperature; None when it reports none, or something implausible (85-125 °C)."""
    now = time.time()
    if now - _limit["at"] < LIMIT_RECHECK_SECS:
        return _limit["value"]
    value = None
    if read_cpu_temp() is not None and Z_STATE.cached_cpu_temp_path:
        base = Z_STATE.cached_cpu_temp_path.rsplit("_input", 1)[0]
        for suffix in ("_crit", "_max"):
            try:
                with open(base + suffix) as f:
                    found = int(f.read().strip() or 0) / 1000
            except (OSError, ValueError):
                continue
            if 85 <= found <= 125:
                value = found
                break
    _limit.update(at=now, value=value)
    return value


_MAX_CORES = 128
_BREAKDOWN_LOCK = threading.Lock()
_PREV_BREAKDOWN: dict[str, tuple[int, int, int, int, int, int]] = {}


def _parse_cpu_stat_fields(parts: list[str]) -> tuple[int, int, int, int, int, int] | None:
    """Parse `/proc/stat` cpu line fields into (user, system, iowait, steal, idle, total) ticks."""
    if len(parts) < 5:
        return None
    try:
        vals = [int(p) for p in parts[:8]]
    except ValueError:
        return None
    while len(vals) < 8:
        vals.append(0)
    user_ticks = max(0, vals[0] + vals[1])
    system_ticks = max(0, vals[2] + vals[5] + vals[6])
    idle_ticks = max(0, vals[3])
    iowait_ticks = max(0, vals[4])
    steal_ticks = max(0, vals[7])
    total_ticks = user_ticks + system_ticks + idle_ticks + iowait_ticks + steal_ticks
    return (user_ticks, system_ticks, iowait_ticks, steal_ticks, idle_ticks, total_ticks)


def _pct_breakdown(
    cur: tuple[int, int, int, int, int, int],
    prev: tuple[int, int, int, int, int, int] | None,
) -> dict[str, float]:
    if prev is not None:
        du = max(0, cur[0] - prev[0])
        ds = max(0, cur[1] - prev[1])
        dw = max(0, cur[2] - prev[2])
        dst = max(0, cur[3] - prev[3])
        di = max(0, cur[4] - prev[4])
        dt = du + ds + dw + dst + di
    else:
        dt = 0
    if dt <= 0:
        du, ds, dw, dst, di, dt = cur
    if dt <= 0:
        return {
            "user_pct": 0.0,
            "system_pct": 0.0,
            "iowait_pct": 0.0,
            "steal_pct": 0.0,
            "idle_pct": 100.0,
            "util_pct": 0.0,
        }
    inv = 100.0 / float(dt)
    idle_pct = round(di * inv, 1)
    return {
        "user_pct": round(du * inv, 1),
        "system_pct": round(ds * inv, 1),
        "iowait_pct": round(dw * inv, 1),
        "steal_pct": round(dst * inv, 1),
        "idle_pct": idle_pct,
        "util_pct": round(max(0.0, min(100.0, 100.0 - idle_pct)), 1),
    }


def read_cpu_breakdown(proc_root: str | None = None) -> dict[str, Any]:
    """Zero-wake `/proc/stat` CPU breakdown (user, system, iowait, steal, idle) + per-core utilization."""
    stat_path = os.path.join(proc_root or HOST_PROC, "stat")
    try:
        with open(stat_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        ignored("backend.hardware.cpu.read_cpu_breakdown")
        return {
            "available": False,
            "user_pct": 0.0,
            "system_pct": 0.0,
            "iowait_pct": 0.0,
            "steal_pct": 0.0,
            "idle_pct": 100.0,
            "per_core": [],
        }

    agg_cur: tuple[int, int, int, int, int, int] | None = None
    core_rows: list[tuple[int, str, tuple[int, int, int, int, int, int]]] = []
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        label = parts[0]
        if label == "cpu":
            agg_cur = _parse_cpu_stat_fields(parts[1:])
        elif label.startswith("cpu") and label[3:].isdigit():
            if len(core_rows) >= _MAX_CORES:
                continue
            parsed = _parse_cpu_stat_fields(parts[1:])
            if parsed is not None:
                core_rows.append((int(label[3:]), label, parsed))

    if agg_cur is None:
        return {
            "available": False,
            "user_pct": 0.0,
            "system_pct": 0.0,
            "iowait_pct": 0.0,
            "steal_pct": 0.0,
            "idle_pct": 100.0,
            "per_core": [],
        }

    key_prefix = os.path.realpath(proc_root or HOST_PROC)
    per_core: list[dict[str, Any]] = []
    with _BREAKDOWN_LOCK:
        agg_key = f"{key_prefix}:cpu"
        agg_pct = _pct_breakdown(agg_cur, _PREV_BREAKDOWN.get(agg_key))
        _PREV_BREAKDOWN[agg_key] = agg_cur
        for core_idx, label, cur_vals in core_rows:
            ckey = f"{key_prefix}:{label}"
            pct = _pct_breakdown(cur_vals, _PREV_BREAKDOWN.get(ckey))
            _PREV_BREAKDOWN[ckey] = cur_vals
            per_core.append(
                {
                    "core": core_idx,
                    "util_pct": pct["util_pct"],
                    "user_pct": pct["user_pct"],
                    "system_pct": pct["system_pct"],
                    "iowait_pct": pct["iowait_pct"],
                }
            )

    return {
        "available": True,
        "user_pct": agg_pct["user_pct"],
        "system_pct": agg_pct["system_pct"],
        "iowait_pct": agg_pct["iowait_pct"],
        "steal_pct": agg_pct["steal_pct"],
        "idle_pct": agg_pct["idle_pct"],
        "per_core": per_core,
    }
