"""Network diagnostics: per-NIC error/drop counters, DNS/PTR resolution check, and Ping/TCP probe.

Works across Companion (beside a NAS OS or plain Linux, including rootless containers) and
Kiboto OS. Reads live interface counters from sysfs (resolving `/sys/class/net/<iface>`
symlinks safely inside the sysfs root), resolves forward A/AAAA/CNAME and reverse PTR DNS
records, and runs bounded ICMP `ping` probes with an automatic TCP connect latency fallback
when ICMP is unavailable or unpermitted.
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
_ICMP_UNAVAIL_TOKENS = (
    "operation not permitted",
    "permission denied",
    "socket:",
    "cap_net_raw",
    "command not found",
    "not found",
)
_TCP_PROBE_PORTS = (443, 80, 53)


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


def _is_ip_literal(target: str) -> bool:
    try:
        ipaddress.ip_address(target)
        return True
    except ValueError:
        return False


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


def read_nameservers(resolv_path: str = "/etc/resolv.conf") -> list[str]:
    """Reads configured DNS nameserver IPs from `/etc/resolv.conf`."""
    servers: list[str] = []
    with contextlib.suppress(OSError):
        with open(resolv_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                if len(parts) >= 2 and parts[0].lower() == "nameserver":
                    ns = parts[1].strip()
                    if ns and ns not in servers:
                        servers.append(ns)
    return servers[:6]


def interface_counters(sys_roots: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """Reads link state, speed, MTU, MAC address, and RX/TX byte & error/drop counters from sysfs."""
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
            operstate = _read_text(os.path.join(iface_dir, "operstate")) or "unknown"
            speed = _read_int(os.path.join(iface_dir, "speed"), default=-1)
            raw_duplex = _read_text(os.path.join(iface_dir, "duplex")).lower()
            duplex = raw_duplex if raw_duplex in ("full", "half") else ""
            mac = _read_text(os.path.join(iface_dir, "address"))
            rx_err = _read_int(os.path.join(stats_dir, "rx_errors"))
            tx_err = _read_int(os.path.join(stats_dir, "tx_errors"))
            rx_drop = _read_int(os.path.join(stats_dir, "rx_dropped"))
            tx_drop = _read_int(os.path.join(stats_dir, "tx_dropped"))
            rows.append(
                {
                    "name": entry,
                    "operstate": operstate,
                    "link_up": operstate.lower() == "up",
                    "speed_mbps": speed if speed > 0 else None,
                    "duplex": duplex,
                    "mtu": _read_int(os.path.join(iface_dir, "mtu")),
                    "mac_address": mac if mac and mac != "00:00:00:00:00:00" else "",
                    "rx_bytes": _read_int(os.path.join(stats_dir, "rx_bytes")),
                    "tx_bytes": _read_int(os.path.join(stats_dir, "tx_bytes")),
                    "rx_errors": rx_err,
                    "tx_errors": tx_err,
                    "rx_dropped": rx_drop,
                    "tx_dropped": tx_drop,
                    "has_errors": (rx_err + tx_err + rx_drop + tx_drop) > 0,
                }
            )
        # Active/up links first, then warnings, then alphabetical
        rows.sort(key=lambda r: (0 if r["link_up"] else 1, 0 if r["has_errors"] else 1, r["name"]))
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
        "method": "icmp",
        "tcp_port": None,
        "reachable": returncode == 0 and rx > 0,
        "transmitted": tx,
        "received": rx,
        "loss_percent": loss,
        "min_ms": min_ms,
        "avg_ms": avg_ms,
        "max_ms": max_ms,
    }


def _tcp_connect_probe(target: str, count: int = 3) -> dict[str, Any]:
    """Fallback bounded TCP connect latency probe when ICMP `ping` is unavailable or unpermitted."""
    cnt = max(1, min(5, int(count)))
    chosen_port: int | None = None
    samples: list[float] = []

    for port in _TCP_PROBE_PORTS:
        t0 = time.monotonic()
        try:
            with socket.create_connection((target, port), timeout=1.5):
                samples.append(round((time.monotonic() - t0) * 1000, 2))
                chosen_port = port
                break
        except ConnectionRefusedError:
            # Host actively replied with TCP RST -> reachable!
            samples.append(round((time.monotonic() - t0) * 1000, 2))
            chosen_port = port
            break
        except OSError:
            continue

    if chosen_port is None:
        return {
            "target": target,
            "method": "tcp",
            "tcp_port": _TCP_PROBE_PORTS[0],
            "reachable": False,
            "transmitted": cnt,
            "received": 0,
            "loss_percent": 100.0,
            "min_ms": None,
            "avg_ms": None,
            "max_ms": None,
        }

    for _ in range(cnt - 1):
        t0 = time.monotonic()
        try:
            with socket.create_connection((target, chosen_port), timeout=1.5):
                samples.append(round((time.monotonic() - t0) * 1000, 2))
        except ConnectionRefusedError:
            samples.append(round((time.monotonic() - t0) * 1000, 2))
        except OSError:
            continue

    rx = len(samples)
    loss = round((cnt - rx) * 100.0 / cnt, 1)
    return {
        "target": target,
        "method": "tcp",
        "tcp_port": chosen_port,
        "reachable": rx > 0,
        "transmitted": cnt,
        "received": rx,
        "loss_percent": loss,
        "min_ms": min(samples) if samples else None,
        "avg_ms": round(sum(samples) / len(samples), 2) if samples else None,
        "max_ms": max(samples) if samples else None,
    }


def ping_host(
    target: str,
    count: int = 3,
    do: Run | None = None,
    tcp_probe: Callable[[str, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Runs a bounded ICMP ping probe (1..5 packets), falling back to TCP connect if ICMP is blocked."""
    clean = validate_target(target)
    cnt = max(1, min(5, int(count)))
    runner = do or machine_key.run
    code, out, err = runner(["ping", "-n", "-c", str(cnt), "-W", "2", "--", clean])
    combined_low = f"{out or ''} {err or ''}".lower()
    if code == 127 or (code != 0 and any(tok in combined_low for tok in _ICMP_UNAVAIL_TOKENS)):
        if tcp_probe is not None:
            return tcp_probe(clean, cnt)
        return _tcp_connect_probe(clean, cnt)
    return parse_ping_output(out or err, clean, code)


def dns_lookup(
    target: str,
    resolver: Callable[..., Any] | None = None,
    reverse_resolver: Callable[[str], tuple[str, list[str], list[str]]] | None = None,
) -> dict[str, Any]:
    """Resolves forward A/AAAA/CNAME for hostnames or reverse PTR for IP literals."""
    clean = validate_target(target)
    nameservers = read_nameservers()
    t0 = time.monotonic()

    if _is_ip_literal(clean):
        rev_fn = reverse_resolver or socket.gethostbyaddr
        try:
            host, _aliases, _ips = rev_fn(clean)
            elapsed = round((time.monotonic() - t0) * 1000, 2)
            return {
                "target": clean,
                "record_type": "PTR",
                "resolved": bool(host),
                "ptr_hostname": str(host or ""),
                "canonical_name": str(host or ""),
                "addresses": [clean],
                "ipv4_addresses": [clean] if ":" not in clean else [],
                "ipv6_addresses": [clean] if ":" in clean else [],
                "nameservers": nameservers,
                "elapsed_ms": elapsed,
                "error": "",
            }
        except OSError as e:
            elapsed = round((time.monotonic() - t0) * 1000, 2)
            return {
                "target": clean,
                "record_type": "PTR",
                "resolved": False,
                "ptr_hostname": "",
                "canonical_name": "",
                "addresses": [clean],
                "ipv4_addresses": [clean] if ":" not in clean else [],
                "ipv6_addresses": [clean] if ":" in clean else [],
                "nameservers": nameservers,
                "elapsed_ms": elapsed,
                "error": str(e),
            }

    fn = resolver or socket.getaddrinfo
    try:
        try:
            infos = fn(clean, None, proto=socket.IPPROTO_TCP, flags=socket.AI_CANONNAME)
        except TypeError:
            infos = fn(clean, None, proto=socket.IPPROTO_TCP)
    except OSError as e:
        elapsed = round((time.monotonic() - t0) * 1000, 2)
        return {
            "target": clean,
            "record_type": "A/AAAA",
            "resolved": False,
            "ptr_hostname": "",
            "canonical_name": "",
            "addresses": [],
            "ipv4_addresses": [],
            "ipv6_addresses": [],
            "nameservers": nameservers,
            "elapsed_ms": elapsed,
            "error": str(e),
        }

    elapsed = round((time.monotonic() - t0) * 1000, 2)
    addrs: list[str] = []
    v4: list[str] = []
    v6: list[str] = []
    cname = ""
    for info in infos:
        if not cname and len(info) >= 4 and info[3]:
            cname = str(info[3])
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ip_s = str(sockaddr[0])
            if ip_s not in addrs:
                addrs.append(ip_s)
            if ":" in ip_s:
                if ip_s not in v6:
                    v6.append(ip_s)
            elif ip_s not in v4:
                v4.append(ip_s)
    return {
        "target": clean,
        "record_type": "A/AAAA",
        "resolved": bool(addrs),
        "ptr_hostname": "",
        "canonical_name": cname if cname and cname.lower() != clean.lower() else "",
        "addresses": addrs,
        "ipv4_addresses": v4,
        "ipv6_addresses": v6,
        "nameservers": nameservers,
        "elapsed_ms": elapsed,
        "error": "",
    }
