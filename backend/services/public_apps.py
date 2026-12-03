"""Chosen apps on the internet through Tailscale Funnel (RES-6), never Kiboto's own page.

Since per-app access, an app this card puts on the internet goes behind Kiboto's sign-in: the card's
routes call backend/services/app_access_card.py, which sets the app's access to "public" (the gate
first, Funnel to the gate). What is left here is what the card offers (the running apps with a
published TCP port), the request that waits for the tailnet owner's steps, and the record of apps
an older version published straight onto Funnel, which are moved behind the sign-in once at the
first start after the update (app_access_card.move_older_once) and withdrawn when they are gone.

Funnel publishes at most three ports (443, 8443 and 10000) and shares its port settings with
`tailscale serve`: remote access serves Kiboto on 443 and share links use 8443, so an app gets
10000, or 443 when remote access doesn't use it. Refused: Kiboto itself (its container, its
sidecars, its web port). Apps that control the server (a Docker manager, a log viewer with shell, a
web terminal) carry their own warning.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any

from backend import legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import public_links, tailnet_ports

APP_PORTS = tailnet_ports.PUBLIC_APP_PORTS  # who owns which port: tailnet_ports
STATE_FILE = os.path.join(DATA_DIR, "public_apps.json")
PENDING_FILE = os.path.join(DATA_DIR, "public_apps_pending.json")  # one request waiting for the owner's steps
_CONTROL = re.compile(
    r"portainer|dockge|dockhand|dozzle|yacht|cockpit|webmin|ttyd|wetty|shellinabox|filebrowser|code-server|"
    r"guacamole|unraid|komodo|cosmos",
    re.I,
)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _docker(path: str) -> Any:
    from backend.services.container_mutator import docker_request

    try:
        code, body = docker_request("GET", path)
    except (OSError, RuntimeError):
        return None
    return body if code == 200 else None


def _own_port() -> int:
    from backend import settings

    return int(settings.current("port") or 8082)


def _is_kiboto(name: str, image: str) -> bool:
    n = name.lstrip("/").lower()
    return (
        legacy_names.is_app_container(n)
        or n.startswith(("kiboto", legacy_names.OLD_NAS_NAME))
        or "fr0styx/kiboto" in image
        or legacy_names.OLD_IMAGE_REPO in image
    )


def apps() -> list[dict[str, Any]]:
    """Running apps that publish a TCP port on the host, with whether each may go public."""
    own = _own_port()
    out = []
    for c in _docker("/containers/json") or []:
        name = ((c.get("Names") or ["/"])[0]).lstrip("/")
        image = str(c.get("Image") or "")
        ports = sorted(
            {
                int(p["PublicPort"])
                for p in c.get("Ports") or []
                if p.get("Type") == "tcp" and p.get("PublicPort") and p.get("IP") in (None, "", "0.0.0.0", "::")
            }
        )
        if not ports or _is_kiboto(name, image):
            continue
        out.append(
            {
                "name": name,
                "image": image,
                "ports": [p for p in ports if p != own],
                "controls_server": controls_server(name, image),
            }
        )
    return sorted((a for a in out if a["ports"]), key=lambda a: a["name"].lower())


def _state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return data if isinstance(data, dict) else {}


def recorded_ports() -> set[int]:
    """The Funnel ports Kiboto published an app on (its record)."""
    return {int(p) for p in _state() if str(p).isdigit()}


def records() -> dict[int, dict[str, Any]]:
    """What Kiboto published, by Funnel port: these apps are on the internet without Kiboto's
    sign-in in front (per-app access, backend/services/app_access.py, takes them off when set)."""
    return {int(p): e for p, e in _state().items() if str(p).isdigit() and isinstance(e, dict)}


def pending() -> dict[str, Any]:
    """The request that waits for the tailnet owner's steps ({} when none, or when too old)."""
    p = read_json(PENDING_FILE, {})
    if not isinstance(p, dict) or not p.get("name"):
        return {}
    if time.time() - float(p.get("since") or 0) > public_links.PENDING_SECONDS:
        return {}
    return p


def keep_pending(name: str, host_port: int, funnel_port: int, actor: str = "") -> None:
    atomic_write_json(
        PENDING_FILE,
        {"name": name, "host_port": host_port, "funnel_port": funnel_port, "actor": actor, "since": time.time()},
    )
    _audit("public_app.pending", f"{name}:{host_port} on :{funnel_port}", actor)


def clear_pending() -> None:
    atomic_write_json(PENDING_FILE, {})


def controls_server(name: str, image: str = "") -> bool:
    """An app that controls the server: whoever gets past the sign-in owns the box."""
    return bool(_CONTROL.search(f"{name} {image}"))


# ports whose app was not found at the last look: an app is withdrawn only when it is missing twice
# in a row, so an update that recreates the container in between does not take it off the internet
_MISSING: set[str] = set()


def withdraw_gone() -> list[str]:
    """Takes an app off the internet when it is gone, or no longer publishes the port (SET-02).

    The public address belongs to a host port, not to the app: after the app was removed or its
    port changed, the next app to use that port was on the internet without anyone choosing it.
    Called once a minute; costs nothing while no app is published. A stopped app keeps its address."""
    state = _state()
    if not state:
        _MISSING.clear()
        return []
    containers = _docker("/containers/json?all=1")
    if containers is None:
        return []  # Docker did not answer: not the moment to decide
    by_name = {((c.get("Names") or ["/"])[0]).lstrip("/"): c for c in containers}
    withdrawn = []
    for port, entry in sorted(state.items()):
        c = by_name.get(str(entry.get("name")))
        ports = {int(p["PublicPort"]) for p in (c or {}).get("Ports") or [] if p.get("PublicPort")}
        running = bool(c) and str(c.get("State") or "running") == "running"
        still_there = bool(c) and (not running or int(entry.get("host_port") or 0) in ports)
        if still_there:
            _MISSING.discard(port)
        elif port not in _MISSING:
            _MISSING.add(port)
        else:
            _MISSING.discard(port)
            try:
                unpublish(int(port), actor="")
            except KeyError:
                continue
            _audit("public_app.withdrawn", f"{entry.get('name')} gone from :{entry.get('host_port')}, off :{port}", "")
            logger.warning("[PublicApps] %s is gone: its address on :%s is off the internet", entry.get("name"), port)
            withdrawn.append(str(entry.get("name")))
    return withdrawn


def unpublish(funnel_port: int, actor: str = "") -> None:
    """Takes an app the older way published off the internet (KeyError when none is there)."""
    with locked_json(STATE_FILE):
        state = _state()
        entry = state.pop(str(funnel_port), None)
        if entry is None:
            raise KeyError("Nothing is published on that port.")
        public_links._ts(["funnel", f"--https={funnel_port}", "off"], timeout=15.0)
        atomic_write_json(STATE_FILE, state)
    _audit("public_app.unpublish", f"{entry['name']} off :{funnel_port}", actor)


def _audit(event: str, detail: str, actor: str) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details={"what": detail})
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[PublicApps] could not write the security log", exc_info=True)
