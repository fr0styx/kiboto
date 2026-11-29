"""Read-only Linux network routing table (`ip -j route`) and ARP/NDP neighbor cache (`ip -j neigh`).

Works on both Kiboto Companion and Kiboto OS (no root required for reading kernel routing
and neighbor tables). Helps diagnose multi-NIC gateways, Docker bridge subnets, VLAN routes,
and reachable LAN devices on the local network.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from typing import Any

from backend import machine_key

Run = Callable[[list[str]], tuple[int, str, str]]


def parse_routes_json(raw: str, family: str = "ipv4") -> list[dict[str, Any]]:
    """Parses `ip -j route show` or `ip -j -6 route show` into normalized route rows."""
    text = (raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    routes: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        dst = str(entry.get("dst") or "").strip()
        if not dst:
            continue
        metric_val = entry.get("metric")
        metric = int(metric_val) if isinstance(metric_val, int) and not isinstance(metric_val, bool) else None
        flags = [str(f) for f in (entry.get("flags") or []) if isinstance(f, str)]
        routes.append(
            {
                "family": family,
                "destination": dst,
                "gateway": str(entry.get("gateway") or "").strip(),
                "interface": str(entry.get("dev") or "").strip(),
                "protocol": str(entry.get("protocol") or "").strip(),
                "scope": str(entry.get("scope") or "").strip(),
                "source": str(entry.get("prefsrc") or "").strip(),
                "metric": metric,
                "linkdown": "linkdown" in flags,
            }
        )
    routes.sort(
        key=lambda r: (0 if r["destination"] == "default" else 1, r["family"], r["metric"] or 0, r["destination"])
    )
    return routes


def parse_neighbors_json(raw: str) -> list[dict[str, Any]]:
    """Parses `ip -j neigh show` into normalized ARP/NDP LAN neighbor rows."""
    text = (raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    neighbors: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        ip_addr = str(entry.get("dst") or "").strip()
        if not ip_addr:
            continue
        raw_states = entry.get("state")
        states = [str(s) for s in raw_states if isinstance(s, str)] if isinstance(raw_states, list) else []
        state = states[0] if states else "UNKNOWN"
        neighbors.append(
            {
                "ip": ip_addr,
                "mac": str(entry.get("lladdr") or "").strip(),
                "interface": str(entry.get("dev") or "").strip(),
                "state": state,
                "family": "ipv6" if ":" in ip_addr else "ipv4",
            }
        )
    neighbors.sort(key=lambda n: (0 if n["state"] == "REACHABLE" else 1, n["family"], n["interface"], n["ip"]))
    return neighbors


def collect(do: Run | None = None) -> dict[str, Any]:
    """Collects IPv4/IPv6 routes and ARP/NDP LAN neighbors via `ip -j`."""
    if do is None and shutil.which("ip") is None:
        return {
            "available": False,
            "route_count": 0,
            "neighbor_count": 0,
            "reachable_count": 0,
            "routes": [],
            "neighbors": [],
        }

    runner = do or machine_key.run
    routes: list[dict[str, Any]] = []
    c4, out4, _ = runner(["ip", "-j", "route", "show"])
    if c4 == 0:
        routes.extend(parse_routes_json(out4, family="ipv4"))
    c6, out6, _ = runner(["ip", "-j", "-6", "route", "show"])
    if c6 == 0:
        routes.extend(parse_routes_json(out6, family="ipv6"))

    cn, outn, _ = runner(["ip", "-j", "neigh", "show"])
    neighbors = parse_neighbors_json(outn) if cn == 0 else []
    reachable = sum(1 for n in neighbors if n["state"] == "REACHABLE")

    return {
        "available": True,
        "route_count": len(routes),
        "neighbor_count": len(neighbors),
        "reachable_count": reachable,
        "routes": routes,
        "neighbors": neighbors,
    }
