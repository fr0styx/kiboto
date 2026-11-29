"""Read-only Linux NIC bonding, Linux bridge & 802.1Q VLAN health inspector.

Reads `/proc/net/bonding/*`, `/sys/class/net/*/bridge`, and `/proc/net/vlan/config`
directly without subprocesses or disk wake so NAS administrators can verify LACP/802.3ad
or Active-Backup bond slave health, link failure counts, STP bridge states, and VLAN tags.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 32768) -> str:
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


def parse_bonding_file(name: str, raw: str) -> dict[str, Any]:
    """Parses a `/proc/net/bonding/<bond>` file into mode, status, and per-slave health."""
    mode = ""
    mii_status = ""
    active_slave = ""
    slaves: list[dict[str, Any]] = []
    cur_slave: dict[str, Any] | None = None

    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        label = k.strip().lower()
        val = v.strip()
        if label == "bonding mode":
            mode = val[:80]
        elif label == "currently active slave":
            active_slave = val[:40]
        elif label == "slave interface":
            if cur_slave is not None:
                slaves.append(cur_slave)
            cur_slave = {"name": val[:40], "mii_status": "", "speed": "", "link_failures": 0}
        elif label == "mii status":
            if cur_slave is not None:
                cur_slave["mii_status"] = val[:24]
            elif not mii_status:
                mii_status = val[:24]
        elif label == "speed" and cur_slave is not None:
            cur_slave["speed"] = val[:32]
        elif label == "link failure count" and cur_slave is not None:
            if val.isdigit():
                cur_slave["link_failures"] = int(val)

    if cur_slave is not None:
        slaves.append(cur_slave)

    degraded = mii_status.lower() != "up" or any(s["mii_status"].lower() != "up" for s in slaves)
    return {
        "name": name[:32],
        "mode": mode,
        "mii_status": mii_status or "unknown",
        "active_slave": active_slave,
        "degraded": degraded,
        "slaves": slaves,
    }


def parse_vlan_config(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/net/vlan/config` into active 802.1Q VLAN interface rows."""
    vlans: list[dict[str, Any]] = []
    for line in (raw or "").splitlines():
        if "|" not in line or line.lower().startswith("vlan dev"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        vlans.append({"interface": parts[0][:32], "vid": int(parts[1]), "parent": parts[2][:32]})
    return vlans[:64]


def _scan_bridges(sys_net: str) -> list[dict[str, Any]]:
    real_root = os.path.realpath(sys_net)
    if not os.path.isdir(real_root):
        return []
    bridges: list[dict[str, Any]] = []
    try:
        names = sorted(os.listdir(real_root))
    except OSError:
        names = []
    for iface in names:
        br_dir = os.path.join(real_root, iface, "bridge")
        if not os.path.isdir(br_dir):
            continue
        stp_raw = _read_text(real_root, f"{iface}/bridge/stp_state", limit=32)
        brif_dir = os.path.join(real_root, iface, "brif")
        ports: list[str] = []
        if os.path.isdir(brif_dir):
            with contextlib.suppress(OSError):
                ports = sorted(os.listdir(brif_dir))[:32]
        bridges.append({"name": iface[:32], "stp_enabled": stp_raw == "1", "ports": ports})
    return bridges[:32]


def collect(proc_root: str = "/proc", sys_net: str = "/sys/class/net") -> dict[str, Any]:
    """Reads Linux bonding, bridge, and 802.1Q VLAN telemetry without subprocesses."""
    bond_dir = os.path.join(os.path.realpath(proc_root), "net", "bonding")
    bonds: list[dict[str, Any]] = []
    if os.path.isdir(bond_dir):
        with contextlib.suppress(OSError):
            for bname in sorted(os.listdir(bond_dir)):
                raw = _read_text(bond_dir, bname)
                if raw:
                    bonds.append(parse_bonding_file(bname, raw))

    vlans = parse_vlan_config(_read_text(proc_root, "net/vlan/config"))
    bridges = _scan_bridges(sys_net)
    if not bonds and not vlans and not bridges and not os.path.isdir(os.path.realpath(sys_net)):
        return {"available": False, "degraded_bonds": 0, "bonds": [], "bridges": [], "vlans": []}

    return {
        "available": True,
        "degraded_bonds": sum(1 for b in bonds if b["degraded"]),
        "bonds": bonds,
        "bridges": bridges,
        "vlans": vlans,
    }
