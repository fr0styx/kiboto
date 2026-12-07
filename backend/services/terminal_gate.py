"""A terminal (or a single command) into an app that was allowed host powers: the Docker socket,
privileged mode, the host's processes or network, system folders. A shell there is a root shell on
the machine, so it is opened only after an administrator's password, checked the same way as for
allowing such an app (backend/api/elevation_auth). Other apps' terminals open as before.

The password is checked once, by POST .../terminal/permit, which hands out a permit for that one
app and that one person, used up by the WebSocket within PERMIT_SECONDS."""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any

PERMIT_SECONDS = 60

_lock = threading.Lock()
_permits: dict[str, tuple[str, str, float]] = {}  # permit -> (user id, container, until)


def host_powers(container_id: str) -> list[str]:
    """What in this container's own settings is the host's root or its whole network (the same
    list that needs an admin's password when such an app is made); [] when nothing is, or when
    the container can't be read (the terminal then fails on its own)."""
    from backend import docker_client, docker_proxy

    try:
        status, info = docker_client.request("GET", f"/containers/{container_id}/json", timeout=6.0)
    except docker_client.DockerUnavailable:
        return []
    if status != 200 or not isinstance(info, dict):
        return []
    body = {
        "Image": str((info.get("Config") or {}).get("Image") or ""),
        "HostConfig": info.get("HostConfig") or {},
    }
    return docker_proxy.password_reasons("/containers/create", body)


def issue(user_id: str, container_id: str) -> str:
    """A permit for one terminal into this container, for this person, for PERMIT_SECONDS."""
    permit = secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for key, (_u, _c, until) in list(_permits.items()):
            if until < now:
                _permits.pop(key, None)
        _permits[permit] = (str(user_id or ""), container_id, now + PERMIT_SECONDS)
    return permit


def take(permit: str, user_id: str, container_id: str) -> bool:
    """The permit, used up: True when it was this person's for this container and still live."""
    if not permit:
        return False
    with _lock:
        entry = _permits.pop(permit, None)
    if not entry:
        return False
    who, container, until = entry
    return who == str(user_id or "") and container == container_id and until >= time.time()


def clear() -> None:
    """Tests: no permits."""
    with _lock:
        _permits.clear()


def answer(app: str, reasons: list[str], principal: Any):
    """The 409 the page knows (the admin password dialog): a terminal into this app is a root shell."""
    from backend.errors import error_response, said
    from backend.services import elevation_password
    from backend.services.operator_mounts import is_admin

    listed = ", ".join(reasons)
    own = is_admin(principal)
    return error_response(
        409,
        f"A terminal into {app} is a root shell on this machine ({listed}). "
        "An administrator's password is needed to open it.",
        error=elevation_password.ERROR,
        text=said("terminal_needs_password", app=app, reasons=listed),
        reasons=reasons,
        app=app,
        code_needed=elevation_password.has_code(principal.user_id) if own and principal.user_id else False,
        admin_name_needed=not own,
    )
