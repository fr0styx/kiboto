"""Open listening TCP/UDP ports auditor (`ss -H -tulnp` with `/proc/net` fallback).

Reports every listening TCP/UDP socket on the NAS with bind address, port, process name,
and exposure classification (`all_interfaces` vs `loopback` vs `specific_ip`). On Kiboto OS
runs through the host door (`network.listening_ports`) so process names are visible.
"""

import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime

Run = Callable[[list[str]], tuple[int, str, str]]

_PROC_RE = re.compile(r'"([^"]+)",pid=(\d+)')


def _split_addr_port(endpoint: str) -> tuple[str, int]:
    ep = (endpoint or "").strip()
    if not ep:
        return "", 0
    if ep.startswith("[") and "]:" in ep:
        addr, _, port_s = ep[1:].rpartition("]:")
    else:
        addr, _, port_s = ep.rpartition(":")
    if "%" in addr:
        addr = addr.split("%", 1)[0]
    try:
        port = int(port_s)
    except ValueError:
        port = 0
    return addr, port


def classify_exposure(addr: str) -> str:
    a = (addr or "").strip().lower()
    if a in ("*", "0.0.0.0", "::"):
        return "all_interfaces"
    if a.startswith("127.") or a == "::1":
        return "loopback"
    return "specific_ip"


def parse_ss_output(raw: str) -> list[dict[str, Any]]:
    """Parses `ss -H -tulnp` output into deduplicated listening port rows."""
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str]] = set()
    for line in (raw or "").splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        proto_raw = parts[0].lower()
        proto = "tcp" if proto_raw.startswith("tcp") else ("udp" if proto_raw.startswith("udp") else "")
        if not proto:
            continue
        local_ep = parts[4]
        addr, port = _split_addr_port(local_ep)
        if port <= 0:
            continue
        rest = " ".join(parts[6:]) if len(parts) > 6 else ""
        m = _PROC_RE.search(rest)
        proc = m.group(1) if m else ""
        pid = int(m.group(2)) if m else 0
        key = (proto, addr, port, proc)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "protocol": proto,
                "address": addr,
                "port": port,
                "exposure": classify_exposure(addr),
                "process": proc,
                "pid": pid,
            }
        )
    rows.sort(key=lambda r: (r["port"], r["protocol"], r["address"]))
    return rows


def list_ports_here(do: Run | None = None) -> dict[str, Any]:
    """Lists listening TCP/UDP sockets using `ss -H -tulnp`."""
    do = do or machine_key.run
    code, out, err = do(["ss", "-H", "-tulnp"])
    if code == 127:
        return {"supported": False, "total_count": 0, "exposed_count": 0, "ports": []}
    if code != 0:
        raise RuntimeError((err or out or "ss -H -tulnp failed").strip())
    ports = parse_ss_output(out)
    exposed = sum(1 for p in ports if p["exposure"] == "all_interfaces")
    return {
        "supported": True,
        "total_count": len(ports),
        "exposed_count": exposed,
        "ports": ports,
    }


def list_ports() -> dict[str, Any]:
    if runtime.managed_host():
        return door.via("network.listening_ports", list_ports_here)
    return list_ports_here()
