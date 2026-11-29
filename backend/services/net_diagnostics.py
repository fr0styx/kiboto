"""Network diagnostics: per-NIC error/drop counters, DNS resolution check, and ICMP ping.

Works across Companion (beside a NAS OS or plain Linux) and Kiboto OS. Reads live
interface counters from sysfs (resolving `/sys/class/net/<iface>` symlinks safely inside
the sysfs root), resolves DNS via `socket.getaddrinfo`, and runs bounded `ping` probes
against strictly validated IP/hostname targets.
"""

import contextlib
import ipaddress
import os
import re
import socket
import time
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.config import HOST_SYS
from backend.fsutil import resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

_HOST_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_RTT_RE = re.compile(r"min/avg/max(?:/mdev)?\s*=\s*([0-9.]+)/([0-9.]+)/([0-9.]+)")
_LOSS_RE = re.compile(r"(\d+(?:\.\d+)?)%\s+packet loss")
_TXRX_RE = re.compile(r"(\d+)\s+packets transmitted,\s+(\d+)\s+received")


def validate_target(raw: str) -> str:
    """Validates a hostname or IPv4/IPv6 address for ping or DNS diagnostics."""
    tok = str(raw or "").strip()
    if not tok or len(tok) > 253 or tok.startswith("-"):
        raise ValueError("Enter a valid hostname or IP address.")
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(tok)
        return tok
    if not _HOST_RE.fullmatch(tok):
        raise ValueError("Enter a valid hostname or IP address.")
    return tok


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_int(path: str, default: int = 0) -> int:
    raw = _read_text(path)
    try:
        return int(raw)
    except ValueError:
        return default


def interface_counters(sys_roots: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """Reads link state, speed, MTU, and RX/TX byte & error/drop counters from sysfs."""
    roots = sys_roots or (HOST_SYS, "/sys")
    for base in roots:
        sys_root = os.path.realpath(base)
        net_root = os.path.join(sys_root, "class", "net")
        try:
            entries = sorted(os.listdir(net_root))
        except OSError:
            continue
        rows: list[dict[str, Any]] = []
        for entry in entries:
            if entry == "lo" or entry.startswith(("veth", "docker", "br-")):
                continue
            iface_dir = resolve_within(os.path.join(net_root, entry), sys_root)
            if (
                not iface_dir
                or not iface_dir.startswith(sys_root.rstrip(os.sep) + os.sep)
                or not os.path.isdir(iface_dir)
            ):
                continue
            stats_dir = os.path.join(iface_dir, "statistics")
            speed = _read_int(os.path.join(iface_dir, "speed"), default=-1)
            rx_err = _read_int(os.path.join(stats_dir, "rx_errors"))
            tx_err = _read_int(os.path.join(stats_dir, "tx_errors"))
            rx_drop = _read_int(os.path.join(stats_dir, "rx_dropped"))
            tx_drop = _read_int(os.path.join(stats_dir, "tx_dropped"))
            rows.append(
                {
                    "name": entry,
                    "operstate": _read_text(os.path.join(iface_dir, "operstate")) or "unknown",
                    "speed_mbps": speed if speed > 0 else None,
                    "duplex": _read_text(os.path.join(iface_dir, "duplex")),
                    "mtu": _read_int(os.path.join(iface_dir, "mtu")),
                    "rx_bytes": _read_int(os.path.join(stats_dir, "rx_bytes")),
                    "tx_bytes": _read_int(os.path.join(stats_dir, "tx_bytes")),
                    "rx_errors": rx_err,
                    "tx_errors": tx_err,
                    "rx_dropped": rx_drop,
                    "tx_dropped": tx_drop,
                    "has_errors": (rx_err + tx_err + rx_drop + tx_drop) > 0,
                }
            )
        return rows
    return []


def parse_ping_output(raw: str, target: str, returncode: int) -> dict[str, Any]:
    """Parses Linux iputils `ping` output into structured latency & packet-loss metrics."""
    tx = 0
    rx = 0
    m_tx = _TXRX_RE.search(raw or "")
    if m_tx:
        tx, rx = int(m_tx.group(1)), int(m_tx.group(2))
    loss = 100.0 if returncode != 0 and rx == 0 else 0.0
    m_loss = _LOSS_RE.search(raw or "")
    if m_loss:
        loss = float(m_loss.group(1))
    min_ms = avg_ms = max_ms = None
    m_rtt = _RTT_RE.search(raw or "")
    if m_rtt:
        min_ms = round(float(m_rtt.group(1)), 2)
        avg_ms = round(float(m_rtt.group(2)), 2)
        max_ms = round(float(m_rtt.group(3)), 2)
    return {
        "target": target,
        "reachable": returncode == 0 and rx > 0,
        "transmitted": tx,
        "received": rx,
        "loss_percent": loss,
        "min_ms": min_ms,
        "avg_ms": avg_ms,
        "max_ms": max_ms,
    }


def ping_host(target: str, count: int = 3, do: Run | None = None) -> dict[str, Any]:
    """Runs a bounded ICMP ping probe (1..5 packets, 2 s per-packet timeout)."""
    clean = validate_target(target)
    cnt = max(1, min(5, int(count)))
    do = do or machine_key.run
    code, out, err = do(["ping", "-n", "-c", str(cnt), "-W", "2", "--", clean])
    if code == 127:
        raise RuntimeError("ping tool is not available on this host.")
    return parse_ping_output(out or err, clean, code)


def dns_lookup(target: str, resolver: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Resolves a hostname to IPv4/IPv6 addresses and measures lookup latency."""
    clean = validate_target(target)
    fn = resolver or socket.getaddrinfo
    t0 = time.monotonic()
    try:
        infos = fn(clean, None, proto=socket.IPPROTO_TCP)
    except OSError as e:
        elapsed = round((time.monotonic() - t0) * 1000, 2)
        return {
            "target": clean,
            "resolved": False,
            "addresses": [],
            "elapsed_ms": elapsed,
            "error": str(e),
        }
    elapsed = round((time.monotonic() - t0) * 1000, 2)
    addrs: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0] and sockaddr[0] not in addrs:
            addrs.append(str(sockaddr[0]))
    return {
        "target": clean,
        "resolved": bool(addrs),
        "addresses": addrs,
        "elapsed_ms": elapsed,
        "error": "",
    }
