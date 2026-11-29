"""CPU frequency scaling governor & energy-performance power profile control.

Reads live CPU frequency driver, scaling governor, energy performance preference (EPP),
and current/min/max MHz from sysfs on any Linux host. On Kiboto OS (`runtime.managed_host()`),
applies `powersave`, `balanced`, or `performance` profiles immediately across all CPU cores
and persists across reboots via `/etc/tmpfiles.d/kiboto-power-profile.conf` through the host door.
"""

import os
from typing import Any

from backend import door, runtime
from backend.config import HOST_SYS
from backend.fsutil import atomic_write_text, resolve_within

TMPFILES_DIR = "/etc/tmpfiles.d"
TMPFILES_NAME = "kiboto-power-profile.conf"
PROFILES = ("powersave", "balanced", "performance")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_khz_to_mhz(path: str) -> int | None:
    raw = _read_text(path)
    if raw.isdigit():
        return round(int(raw) / 1000)
    return None


def _cpu_dirs(sys_root: str) -> list[str]:
    base = os.path.realpath(os.path.join(sys_root, "devices", "system", "cpu"))
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []
    out: list[str] = []
    for entry in entries:
        if not entry.startswith("cpu") or not entry[3:].isdigit():
            continue
        cpufreq = resolve_within(os.path.join(base, entry, "cpufreq"), base)
        if cpufreq and cpufreq.startswith(base.rstrip(os.sep) + os.sep) and os.path.isdir(cpufreq):
            out.append(cpufreq)
    return out


def _find_cpufreq_dirs(sys_roots: tuple[str, ...] | None = None) -> tuple[str, list[str]]:
    roots = sys_roots or (HOST_SYS, "/sys")
    for root in roots:
        dirs = _cpu_dirs(root)
        if dirs:
            return root, dirs
    return "", []


def classify_profile(governor: str, epp: str) -> str:
    """Maps active kernel governor + EPP string to `powersave`, `balanced`, or `performance`."""
    gov = (governor or "").strip().lower()
    pref = (epp or "").strip().lower()
    if gov == "performance":
        return "performance"
    if gov in ("schedutil", "ondemand", "conservative"):
        return "balanced"
    if gov == "powersave":
        if pref in ("power", "balance_power"):
            return "powersave"
        if pref in ("balance_performance", "default"):
            return "balanced"
        if pref == "performance":
            return "performance"
        return "powersave"
    return "balanced"


def target_for_profile(profile: str, avail_govs: list[str], avail_epps: list[str]) -> tuple[str, str]:
    """Resolves a Kiboto power profile to concrete `(governor, epp)` kernel values."""
    prof = str(profile or "").strip().lower()
    if prof not in PROFILES:
        raise ValueError(f"Power profile must be one of: {', '.join(PROFILES)}.")
    if not avail_govs:
        raise RuntimeError("CPU frequency scaling is not supported on this host.")

    if prof == "performance":
        gov = "performance" if "performance" in avail_govs else avail_govs[0]
        epp = "performance" if "performance" in avail_epps else ""
        return gov, epp

    if prof == "powersave":
        gov = "powersave" if "powersave" in avail_govs else avail_govs[0]
        epp = next((p for p in ("power", "balance_power") if p in avail_epps), "")
        return gov, epp

    # balanced
    for candidate in ("schedutil", "ondemand", "conservative"):
        if candidate in avail_govs:
            return candidate, ""
    gov = "powersave" if "powersave" in avail_govs else avail_govs[0]
    epp = next((p for p in ("balance_performance", "default") if p in avail_epps), "")
    return gov, epp


def status_here(sys_roots: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Reads live CPU frequency scaling driver, governor, EPP, and frequencies."""
    _, dirs = _find_cpufreq_dirs(sys_roots)
    if not dirs:
        return {
            "supported": False,
            "editable": False,
            "driver": "",
            "profile": "",
            "governor": "",
            "available_governors": [],
            "epp": "",
            "available_epps": [],
            "cur_mhz": None,
            "min_mhz": None,
            "max_mhz": None,
            "core_count": 0,
        }

    first = dirs[0]
    driver = _read_text(os.path.join(first, "scaling_driver"))
    governor = _read_text(os.path.join(first, "scaling_governor"))
    avail_govs = _read_text(os.path.join(first, "scaling_available_governors")).split()
    epp = _read_text(os.path.join(first, "energy_performance_preference"))
    avail_epps = _read_text(os.path.join(first, "energy_performance_available_preferences")).split()

    freqs = [f for d in dirs if (f := _read_khz_to_mhz(os.path.join(d, "scaling_cur_freq"))) is not None]
    cur_mhz = round(sum(freqs) / len(freqs)) if freqs else None
    min_mhz = _read_khz_to_mhz(os.path.join(first, "cpuinfo_min_freq"))
    max_mhz = _read_khz_to_mhz(os.path.join(first, "cpuinfo_max_freq"))

    return {
        "supported": True,
        "editable": bool(runtime.managed_host()),
        "driver": driver,
        "profile": classify_profile(governor, epp),
        "governor": governor,
        "available_governors": avail_govs,
        "epp": epp,
        "available_epps": avail_epps,
        "cur_mhz": cur_mhz,
        "min_mhz": min_mhz,
        "max_mhz": max_mhz,
        "core_count": len(dirs),
    }


def set_profile_here(
    profile: str,
    sys_roots: tuple[str, ...] | None = None,
    tmpfiles_dir: str = TMPFILES_DIR,
) -> dict[str, Any]:
    """Applies a CPU power profile across all cores and persists it via systemd-tmpfiles."""
    cur = status_here(sys_roots)
    if not cur["supported"]:
        raise RuntimeError("CPU frequency scaling is not available on this host.")
    gov, epp = target_for_profile(profile, cur["available_governors"], cur["available_epps"])

    _, dirs = _find_cpufreq_dirs(sys_roots)
    for d in dirs:
        gov_file = os.path.join(d, "scaling_governor")
        try:
            with open(gov_file, "w", encoding="utf-8") as f:
                f.write(gov + "\n")
        except OSError as e:
            raise RuntimeError(f"Could not write CPU governor: {e}") from e
        if epp:
            epp_file = os.path.join(d, "energy_performance_preference")
            if os.path.exists(epp_file):
                try:
                    with open(epp_file, "w", encoding="utf-8") as f:
                        f.write(epp + "\n")
                except OSError as e:
                    raise RuntimeError(f"Could not write energy performance preference: {e}") from e

    os.makedirs(tmpfiles_dir, mode=0o755, exist_ok=True)
    base = os.path.realpath(tmpfiles_dir)
    conf_path = resolve_within(os.path.join(base, TMPFILES_NAME), base)
    if not conf_path or not conf_path.startswith(base.rstrip(os.sep) + os.sep):
        raise ValueError("Invalid tmpfiles configuration path.")

    lines = [
        "# Written by Kiboto. Persists CPU power profile across reboots.",
        f"w /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor - - - - {gov}",
    ]
    if epp:
        lines.append(f"w /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference - - - - {epp}")
    atomic_write_text(conf_path, "\n".join(lines) + "\n", mode=0o644)

    return status_here(sys_roots)


def status() -> dict[str, Any]:
    return status_here()


def set_profile(profile: str) -> dict[str, Any]:
    prof = str(profile or "").strip().lower()
    if prof not in PROFILES:
        raise ValueError(f"Power profile must be one of: {', '.join(PROFILES)}.")
    return door.via("host.set_power_profile", set_profile_here, profile=prof)
