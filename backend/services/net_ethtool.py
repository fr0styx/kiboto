"""Read-only NIC hardware offload, ring buffer, and driver firmware inspector.

Combines `/sys/class/net` metadata with `ethtool -i`, `ethtool -k`, and `ethtool -g`
(falling back cleanly to sysfs-only data when `ethtool` is not installed) so NAS
administrators can diagnose 2.5G/10G SMB/NFS bottlenecks, RX ring drops, and offload
flags (TSO, GSO, GRO, RX/TX checksum) without modifying interface state.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.fsutil import resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

_SYS_NET = "/sys/class/net"
_IFACE_RE = re.compile(r"^[a-zA-Z0-9_.:-]{1,32}$")
_KEY_FEATURES = (
    "rx-checksumming",
    "tx-checksumming",
    "scatter-gather",
    "tcp-segmentation-offload",
    "generic-segmentation-offload",
    "generic-receive-offload",
    "large-receive-offload",
    "receive-hashing",
)


def _read_sys(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(256).strip()
    return ""


def parse_ethtool_driver(raw: str) -> dict[str, str]:
    """Parses `ethtool -i <iface>` output into driver/version/firmware/bus_info."""
    out = {"driver": "", "version": "", "firmware": "", "bus_info": ""}
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        name = k.strip().lower()
        val = v.strip()
        if name == "driver":
            out["driver"] = val
        elif name == "version":
            out["version"] = val
        elif name == "firmware-version":
            out["firmware"] = val
        elif name == "bus-info":
            out["bus_info"] = val
    return out


def parse_ethtool_features(raw: str) -> dict[str, str]:
    """Parses key offload flags from `ethtool -k <iface>` output."""
    features: dict[str, str] = {}
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        fname = k.strip().lower()
        if fname in _KEY_FEATURES:
            token = v.strip().split()[0].lower() if v.strip() else ""
            if token in ("on", "off"):
                features[fname] = token
    return features


def parse_ethtool_rings(raw: str) -> dict[str, int]:
    """Parses preset max and current RX/TX ring sizes from `ethtool -g <iface>`."""
    rings = {"rx_max": 0, "tx_max": 0, "rx_current": 0, "tx_current": 0}
    section = ""
    for line in (raw or "").splitlines():
        low = line.strip().lower()
        if low.startswith("pre-set maximums"):
            section = "max"
            continue
        if low.startswith("current hardware settings"):
            section = "cur"
            continue
        if not section or ":" not in line:
            continue
        k, _, v = line.partition(":")
        label = k.strip().lower()
        val_s = v.strip()
        if not val_s.isdigit():
            continue
        num = int(val_s)
        if label == "rx":
            rings["rx_max" if section == "max" else "rx_current"] = num
        elif label == "tx":
            rings["tx_max" if section == "max" else "tx_current"] = num
    return rings


def _run_ethtool(runner: Run, ethtool_bin: str, flag: str, iface: str) -> str:
    if not _IFACE_RE.match(iface):
        return ""
    try:
        _rc, out, _err = runner([ethtool_bin, flag, iface])
    except OSError:
        return ""
    return out or ""


def collect(sys_net: str = _SYS_NET, do: Run | None = None) -> dict[str, Any]:
    """Collects NIC driver/firmware, offload flags, and RX/TX ring buffers for host interfaces."""
    real_root = os.path.realpath(sys_net)
    if not os.path.isdir(real_root):
        return {"available": False, "ethtool_present": False, "interfaces": []}

    runner = do or machine_key.run
    ethtool_bin = shutil.which("ethtool") or ""
    interfaces: list[dict[str, Any]] = []
    with contextlib.suppress(OSError):
        names = sorted(os.listdir(real_root))
    if not locals().get("names"):
        names = []

    for iface in names:
        if iface == "lo" or not _IFACE_RE.match(iface):
            continue
        if iface.startswith(("veth", "docker", "br-", "virbr", "tailscale", "tun", "tap")):
            continue
        operstate = _read_sys(real_root, f"{iface}/operstate") or "unknown"
        speed_raw = _read_sys(real_root, f"{iface}/speed")
        speed_mbps = int(speed_raw) if speed_raw.isdigit() else 0
        mtu_raw = _read_sys(real_root, f"{iface}/mtu")
        mtu = int(mtu_raw) if mtu_raw.isdigit() else 0

        drv = (
            parse_ethtool_driver(_run_ethtool(runner, ethtool_bin, "-i", iface))
            if ethtool_bin
            else {"driver": "", "version": "", "firmware": "", "bus_info": ""}
        )
        if not drv["driver"]:
            drv_link = os.path.join(real_root, iface, "device", "driver")
            if os.path.islink(drv_link):
                with contextlib.suppress(OSError):
                    drv["driver"] = os.path.basename(os.readlink(drv_link))

        offloads = parse_ethtool_features(_run_ethtool(runner, ethtool_bin, "-k", iface)) if ethtool_bin else {}
        rings = (
            parse_ethtool_rings(_run_ethtool(runner, ethtool_bin, "-g", iface))
            if ethtool_bin
            else {"rx_max": 0, "tx_max": 0, "rx_current": 0, "tx_current": 0}
        )

        hint = ""
        if rings["rx_max"] > 0 and rings["rx_current"] > 0 and rings["rx_current"] * 4 <= rings["rx_max"]:
            hint = f"RX ring ({rings['rx_current']}) is below 25% of hardware max ({rings['rx_max']})."
        elif offloads.get("generic-receive-offload") == "off" and speed_mbps >= 2500:
            hint = "GRO is disabled on a multi-gigabit link; enabling GRO improves SMB/NFS throughput."

        interfaces.append(
            {
                "name": iface,
                "operstate": operstate,
                "speed_mbps": speed_mbps,
                "mtu": mtu,
                "driver": drv["driver"],
                "driver_version": drv["version"],
                "firmware": drv["firmware"],
                "bus_info": drv["bus_info"],
                "offloads": offloads,
                "rings": rings,
                "hint": hint,
            }
        )

    interfaces.sort(key=lambda row: (0 if row["operstate"] == "up" else 1, -int(row["speed_mbps"]), row["name"]))
    return {
        "available": True,
        "ethtool_present": bool(ethtool_bin),
        "interfaces": interfaces,
    }
