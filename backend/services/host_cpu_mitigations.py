"""Read-only Linux CPU microcode, SMT state, and hardware vulnerability mitigations inspector.

Reads `/sys/devices/system/cpu/vulnerabilities/*`, `/sys/devices/system/cpu/smt/control`,
and `/proc/cpuinfo` (microcode revision, cache size, model name) directly via sysfs/procfs
without subprocesses or disk wake so NAS admins can audit Spectre/Meltdown/MDS/Downfall/
Retbleed mitigations and BIOS microcode freshness.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(4096).strip()
    return ""


def classify_mitigation(status_text: str) -> str:
    """Classifies a Linux sysfs vulnerability string into `not_affected`, `mitigated`, or `vulnerable`."""
    low = (status_text or "").strip().lower()
    if low.startswith("not affected"):
        return "not_affected"
    if low.startswith("vulnerable"):
        return "vulnerable"
    if "mitigation" in low:
        return "mitigated"
    return "unknown"


def parse_cpuinfo_meta(raw: str) -> dict[str, str]:
    """Extracts CPU model name, microcode revision, and cache size from `/proc/cpuinfo`."""
    meta = {"model": "", "microcode": "", "cache_size": ""}
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        label = k.strip().lower()
        val = v.strip()
        if label == "model name" and not meta["model"]:
            meta["model"] = val[:120]
        elif label == "microcode" and not meta["microcode"]:
            meta["microcode"] = val[:40]
        elif label == "cache size" and not meta["cache_size"]:
            meta["cache_size"] = val[:40]
        if meta["model"] and meta["microcode"] and meta["cache_size"]:
            break
    return meta


def collect(proc_root: str = "/proc", sys_root: str = "/sys") -> dict[str, Any]:
    """Collects CPU microcode, SMT control state, and kernel vulnerability mitigation entries."""
    vuln_dir = os.path.join(os.path.realpath(sys_root), "devices", "system", "cpu", "vulnerabilities")
    meta = parse_cpuinfo_meta(_read_text(proc_root, "cpuinfo"))
    smt = _read_text(sys_root, "devices/system/cpu/smt/control")

    if not os.path.isdir(vuln_dir):
        return {
            "available": False,
            "model": meta["model"],
            "microcode": meta["microcode"],
            "cache_size": meta["cache_size"],
            "smt": smt,
            "vulnerable_count": 0,
            "mitigated_count": 0,
            "not_affected_count": 0,
            "vulnerabilities": [],
        }

    entries: list[dict[str, str]] = []
    vulnerable_count = 0
    mitigated_count = 0
    not_affected_count = 0
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(vuln_dir)):
            detail = _read_text(vuln_dir, name)
            if not detail:
                continue
            state = classify_mitigation(detail)
            if state == "vulnerable":
                vulnerable_count += 1
            elif state == "mitigated":
                mitigated_count += 1
            elif state == "not_affected":
                not_affected_count += 1
            entries.append({"name": name[:64], "state": state, "detail": detail[:220]})

    # Surface vulnerable entries first so admins notice them immediately
    order = {"vulnerable": 0, "unknown": 1, "mitigated": 2, "not_affected": 3}
    entries.sort(key=lambda e: (order.get(e["state"], 9), e["name"]))

    return {
        "available": True,
        "model": meta["model"],
        "microcode": meta["microcode"],
        "cache_size": meta["cache_size"],
        "smt": smt,
        "vulnerable_count": vulnerable_count,
        "mitigated_count": mitigated_count,
        "not_affected_count": not_affected_count,
        "vulnerabilities": entries,
    }
