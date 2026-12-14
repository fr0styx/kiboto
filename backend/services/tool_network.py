"""How Kiboto reaches the helper containers it runs for itself (guacd for Remote desktop, clamd for
the malware scan). None publishes a port on the LAN.

- Kiboto in a container on a network of its own: the helper joins that network and is reached by
  its name.
- Kiboto in a container on Docker's default bridge (the Unraid template): the host's loopback is
  not Kiboto's loopback, so a port published on 127.0.0.1 never answers it. A small network,
  NETWORK, is made for Kiboto and its helpers; Kiboto joins it and reaches the helper by its
  address there (a container started on the default bridge keeps the host's resolver, so the name
  would not resolve).
- Kiboto as a process of the machine, or on the host's network: the helper's port is published on
  the host's 127.0.0.1 only.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from typing import Any

from backend.config import logger

NETWORK = "kiboto-tools"
DEFAULT_BRIDGE = ("", "default", "bridge")

Docker = Callable[..., tuple[int, Any]]


def _mode(me: dict[str, Any]) -> str:
    return str((me.get("HostConfig") or {}).get("NetworkMode") or "")


def on_default_bridge(me: dict[str, Any] | None) -> bool:
    """Kiboto runs in a container on Docker's default bridge."""
    return bool(me) and _mode(me or {}) in DEFAULT_BRIDGE


def network_for(me: dict[str, Any] | None) -> str:
    """The network a helper joins: Kiboto's own, NETWORK on the default bridge, "" for none (the
    helper's port is then published on the host's loopback)."""
    if not me:
        return ""
    mode = _mode(me)
    if mode in DEFAULT_BRIDGE:
        return NETWORK
    return "" if mode == "host" or mode.startswith("container:") else mode


def ensure_joined(me: dict[str, Any], docker: Docker) -> None:
    """On the default bridge: NETWORK exists and Kiboto's container is on it (both kept)."""
    if not on_default_bridge(me):
        return
    from backend import product

    code, _ = docker("GET", f"/networks/{NETWORK}")
    if code == 404:
        from backend.services.docker_range import with_range

        new = with_range({"Name": NETWORK, "Driver": "bridge", "Labels": product.managed_labels()}, docker)
        made, resp = docker("POST", "/networks/create", new)
        if made not in (200, 201, 409):
            raise RuntimeError(f"the network {NETWORK} could not be made: {resp}")
    nets = (me.get("NetworkSettings") or {}).get("Networks") or {}
    if NETWORK not in nets:
        joined, resp = docker("POST", f"/networks/{NETWORK}/connect", {"Container": me.get("Id")})
        if joined not in (200, 204):
            raise RuntimeError(f"Kiboto could not join the network {NETWORK}: {resp}")


def rejoin(me: dict[str, Any] | None, docker: Docker, what: str) -> bool:
    """At Kiboto's start, for a helper that is on: a new Kiboto container (an update on the Unraid
    template recreates it) is on Docker's default bridge only, while the helper stays on NETWORK,
    so Kiboto joins it again. False (and logged) when it could not."""
    if not me or not on_default_bridge(me):
        return True
    try:
        ensure_joined(me, docker)
        return True
    except RuntimeError as e:
        logger.warning("[Helpers] %s can't be reached from Kiboto after its start: %s", what, e)
        return False


def address(me: dict[str, Any] | None, container: str, port: int, docker: Docker) -> tuple[str, int]:
    """Where Kiboto dials the helper `container` on `port`."""
    net = network_for(me)
    if not net:
        return "127.0.0.1", port
    if net != NETWORK:
        return container, port
    code, info = docker("GET", f"/containers/{container}/json")
    nets = ((info or {}).get("NetworkSettings") or {}).get("Networks") or {} if code == 200 else {}
    ip = str((nets.get(NETWORK) or {}).get("IPAddress") or "")
    return (ip or container), port


def reachable(where: tuple[str, int], timeout: float = 1.5) -> bool:
    """Whether something answers a TCP connection there: "running" means Kiboto can use it."""
    try:
        with socket.create_connection(where, timeout=timeout):
            return True
    except OSError as e:
        logger.debug("[Helpers] %s:%s does not answer: %s", where[0], where[1], e)
        return False
