"""Container-bridge addresses and per-address counters (OS9-SECURITY-7).

Behind a tunnel app in a container every internet visitor reaches Kiboto from that container's
bridge address, and the apps on that bridge use the same kind of address. Blocking such an address,
or locking it out, would lock out every visitor at once, so a bridge address is never blocked and
never keys a per-address lockout; each account's own lockout still holds.

The one tunnel Kiboto installs itself (the catalog's Cloudflare Tunnel) names its visitor in a
header. That header is believed only when the connection comes from that container: from anything
else it is a header the visitor wrote."""

from __future__ import annotations

import asyncio
import ipaddress
import threading
import time
from collections.abc import Callable
from typing import Any

CACHE_S = 60.0
TUNNEL_IMAGE = "cloudflare/cloudflared"
VISITOR_HEADER = "cf-connecting-ip"
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": -1e9, "nets": (), "tunnels": frozenset()}
_refresh_state: dict[str, Any] = {"running": False, "gen": 0}
_networks: list[Callable[[], Any]] = [tuple]  # until the app passes in ssrf_guard.container_networks


def read_networks_with(reader: Callable[[], Any]) -> None:
    """Where the bridges' subnets come from (the app wires in ssrf_guard.container_networks)."""
    _networks[0] = reader


def _image_repo(image: str) -> str:
    """`docker.io/cloudflare/cloudflared:2024.1@sha256:…` -> `cloudflare/cloudflared`."""
    repo = image.split("@", 1)[0]
    if ":" in repo.rsplit("/", 1)[-1]:
        repo = repo.rsplit(":", 1)[0]
    return repo.removeprefix("docker.io/").lower()


def _tunnel_addresses() -> frozenset[str]:
    from backend import docker_client

    try:
        status, rows = docker_client.request("GET", "/containers/json")
    except (docker_client.DockerUnavailable, OSError, ValueError):
        return frozenset()
    found: set[str] = set()
    for c in rows if status == 200 and isinstance(rows, list) else []:
        if not isinstance(c, dict) or _image_repo(str(c.get("Image") or "")) != TUNNEL_IMAGE:
            continue
        nets = (c.get("NetworkSettings") or {}).get("Networks") or {}
        for cfg in nets.values() if isinstance(nets, dict) else []:
            if isinstance(cfg, dict) and cfg.get("IPAddress"):
                found.add(str(cfg["IPAddress"]))
    return frozenset(found)


def _in_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _refresh_now(gen: int) -> dict[str, Any]:
    nets, tunnels = tuple(_networks[0]()), _tunnel_addresses()
    with _lock:
        if _refresh_state["gen"] == gen:
            _cache.update(at=time.monotonic(), nets=nets, tunnels=tunnels)
        return dict(_cache)


def _schedule_refresh(gen: int) -> None:
    """Single-flight background refresh so callers on the asyncio event loop never block on Docker."""
    with _lock:
        if _refresh_state["running"]:
            return
        _refresh_state["running"] = True

    def _worker() -> None:
        try:
            _refresh_now(gen)
        finally:
            with _lock:
                _refresh_state["running"] = False

    threading.Thread(target=_worker, daemon=True, name="BridgePeersRefresh").start()


def _state() -> dict[str, Any]:
    """The bridges' subnets and the tunnel containers' addresses, read at most every CACHE_S.

    Returns the cached snapshot immediately (SWR) and refreshes in a background daemon thread
    with a single-flight lock whenever stale or when called on an active asyncio event loop.
    """
    now = time.monotonic()
    with _lock:
        at = float(_cache["at"])
        if now - at < CACHE_S:
            return dict(_cache)
        snap = dict(_cache)
        gen = int(_refresh_state["gen"])
        warm = at > -1e8
    if warm or _in_event_loop():
        _schedule_refresh(gen)
        return snap
    return _refresh_now(gen)


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(str(value or "").strip().split("%")[0])
    except ValueError:
        return None


def on_bridge(ip: str) -> bool:
    """`ip` is on one of this machine's container or VM bridges (never a public or loopback one)."""
    addr = _address(ip)
    if addr is None or addr.is_global or addr.is_loopback:
        return False
    return any(addr.version == n.version and addr in n for n in _state()["nets"])


def tunnel_visitor(peer: str, headers: Any) -> str:
    """The visitor the catalog's tunnel container names, when `peer` (the address that connected)
    is that container; "" otherwise."""
    value = str(headers.get(VISITOR_HEADER) or "")
    if not value or not peer or str(peer) not in _state()["tunnels"]:
        return ""
    addr = _address(value)
    return str(addr) if addr is not None else ""


def _reset_for_tests() -> None:
    with _lock:
        _refresh_state["gen"] = int(_refresh_state["gen"]) + 1
        _refresh_state["running"] = False
        _cache.update(at=-1e9, nets=(), tunnels=frozenset())
