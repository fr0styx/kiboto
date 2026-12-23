"""Read-only Linux kernel socket state & connection summary (`/proc/net/tcp*`, `/proc/net/sockstat*`).

Reads kernel `/proc/net` tables directly without spawning subprocesses or waking disks.
Surfaces ESTABLISHED, LISTEN, TIME_WAIT, CLOSE_WAIT, and SYN_RECV TCP connection counts
alongside UDP/RAW socket totals and alerts on connection leaks (high CLOSE_WAIT / TIME_WAIT).
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

_PROC_NET_ROOT = "/proc/net"

_TCP_STATE_MAP = {
    "01": "established",
    "02": "syn_sent",
    "03": "syn_recv",
    "04": "fin_wait1",
    "05": "fin_wait2",
    "06": "time_wait",
    "07": "close",
    "08": "close_wait",
    "09": "last_ack",
    "0A": "listen",
    "0B": "closing",
}


def _read_text(path: str) -> str:
    with contextlib.suppress(OSError):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    return ""


def parse_tcp_states(raw: str) -> dict[str, int]:
    """Counts TCP socket states from `/proc/net/tcp` or `/proc/net/tcp6`."""
    counts: dict[str, int] = {name: 0 for name in _TCP_STATE_MAP.values()}
    for idx, line in enumerate((raw or "").splitlines()):
        if idx == 0:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        state_hex = parts[3].upper()
        name = _TCP_STATE_MAP.get(state_hex)
        if name:
            counts[name] += 1
    return counts


def parse_sockstat(raw: str) -> dict[str, int]:
    """Extracts socket totals (`sockets_used`, `tcp_inuse`, `tcp_orphan`, `tcp_tw`, `udp_inuse`) from `/proc/net/sockstat`."""
    out = {
        "sockets_used": 0,
        "tcp_inuse": 0,
        "tcp_orphan": 0,
        "tcp_tw": 0,
        "udp_inuse": 0,
        "udp6_inuse": 0,
        "tcp6_inuse": 0,
    }
    for line in (raw or "").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        proto = parts[0].rstrip(":").upper()
        kv: dict[str, int] = {}
        for i in range(1, len(parts) - 1, 2):
            with contextlib.suppress(ValueError):
                kv[parts[i].lower()] = int(parts[i + 1])
        if proto == "SOCKETS":
            out["sockets_used"] = kv.get("used", 0)
        elif proto == "TCP":
            out["tcp_inuse"] = kv.get("inuse", 0)
            out["tcp_orphan"] = kv.get("orphan", 0)
            out["tcp_tw"] = kv.get("tw", 0)
        elif proto == "UDP":
            out["udp_inuse"] = kv.get("inuse", 0)
        elif proto == "TCP6":
            out["tcp6_inuse"] = kv.get("inuse", 0)
        elif proto == "UDP6":
            out["udp6_inuse"] = kv.get("inuse", 0)
    return out


def _default_proc_net_root() -> str:
    from backend.config import HOST_PROC

    for candidate in (
        os.path.join(HOST_PROC, "1", "net"),
        os.path.join(HOST_PROC, "net"),
        _PROC_NET_ROOT,
    ):
        if candidate and os.path.isdir(candidate):
            return candidate
    return _PROC_NET_ROOT


def collect(proc_net_root: str | None = None) -> dict[str, Any]:
    """Reads `/proc/net/sockstat*` and `/proc/net/tcp*` into a unified socket health summary."""
    root = _default_proc_net_root() if proc_net_root is None else proc_net_root
    if not os.path.isdir(root):
        return {
            "available": False,
            "sockets_used": 0,
            "tcp_total": 0,
            "udp_total": 0,
            "states": {},
            "status": "ok",
            "hint": "",
        }

    ss4 = parse_sockstat(_read_text(os.path.join(root, "sockstat")))
    ss6 = parse_sockstat(_read_text(os.path.join(root, "sockstat6")))
    st4 = parse_tcp_states(_read_text(os.path.join(root, "tcp")))
    st6 = parse_tcp_states(_read_text(os.path.join(root, "tcp6")))

    states = {k: int(st4.get(k, 0)) + int(st6.get(k, 0)) for k in _TCP_STATE_MAP.values()}
    tcp_total = sum(states.values())
    udp_total = int(ss4["udp_inuse"]) + int(ss6["udp6_inuse"])
    sockets_used = int(ss4["sockets_used"]) or (tcp_total + udp_total)

    status = "ok"
    hint = ""
    if states["close_wait"] >= 100:
        status = "attention"
        hint = "Elevated CLOSE_WAIT sockets may indicate a service leaking closed client connections."
    elif states["time_wait"] >= 2000:
        status = "attention"
        hint = "High TIME_WAIT socket count from rapid short-lived TCP connections."
    elif states["syn_recv"] >= 100:
        status = "attention"
        hint = "Elevated half-open SYN_RECV connections detected."

    return {
        "available": True,
        "sockets_used": sockets_used,
        "tcp_total": tcp_total,
        "udp_total": udp_total,
        "tcp_orphan": int(ss4["tcp_orphan"]),
        "states": states,
        "status": status,
        "hint": hint,
    }
