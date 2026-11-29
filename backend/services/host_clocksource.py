"""Read-only Linux kernel clocksource & hardening posture inspector.

Reads `/sys/devices/system/clocksource/clocksource0/{current_clocksource,available_clocksource}`
and kernel hardening sysctls (`randomize_va_space`, `kptr_restrict`, `dmesg_restrict`,
`unprivileged_bpf_disabled`, `yama/ptrace_scope`) directly without subprocesses or disk wake.
Flags slow fallback clocksources (`hpet`, `acpi_pm`) that degrade VM, database, and SMB
syscall latency.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 2048) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit).strip()
    return ""


def _read_int(root: str, rel: str) -> int | None:
    s = _read_text(root, rel, limit=64)
    return int(s) if s.isdigit() else None


def collect(proc_root: str = "/proc", sys_root: str = "/sys") -> dict[str, Any]:
    """Reads active/available kernel clocksources and core kernel hardening sysctls."""
    cur_cs = _read_text(sys_root, "devices/system/clocksource/clocksource0/current_clocksource")
    avail_raw = _read_text(sys_root, "devices/system/clocksource/clocksource0/available_clocksource")
    avail_cs = [tok for tok in avail_raw.split() if tok]

    aslr = _read_int(proc_root, "sys/kernel/randomize_va_space")
    kptr = _read_int(proc_root, "sys/kernel/kptr_restrict")
    dmesg = _read_int(proc_root, "sys/kernel/dmesg_restrict")
    bpf = _read_int(proc_root, "sys/kernel/unprivileged_bpf_disabled")
    ptrace = _read_int(proc_root, "sys/kernel/yama/ptrace_scope")

    if not cur_cs and aslr is None:
        return {
            "available": False,
            "current_clocksource": "",
            "available_clocksources": [],
            "aslr_level": None,
            "kptr_restrict": None,
            "dmesg_restrict": None,
            "unprivileged_bpf_disabled": None,
            "ptrace_scope": None,
            "status": "ok",
            "hint": "",
        }

    status = "ok"
    hint = ""
    if cur_cs in ("hpet", "acpi_pm", "jiffies") and "tsc" in avail_cs:
        status = "attention"
        hint = f"Kernel fell back from TSC to {cur_cs}; this increases syscall and VM timer overhead."
    elif aslr is not None and aslr < 2:
        status = "attention"
        hint = f"ASLR (kernel.randomize_va_space={aslr}) is below full randomization (2)."

    return {
        "available": True,
        "current_clocksource": cur_cs[:40],
        "available_clocksources": avail_cs[:16],
        "aslr_level": aslr,
        "kptr_restrict": kptr,
        "dmesg_restrict": dmesg,
        "unprivileged_bpf_disabled": bpf,
        "ptrace_scope": ptrace,
        "status": status,
        "hint": hint,
    }
