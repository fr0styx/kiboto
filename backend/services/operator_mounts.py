"""Folders an app may be given only with an administrator's password, when someone who is not an
administrator (the AppOperator role) gives them: another person's private folder (or the folder
holding everyone's), the virtual machines' disks, or a whole pool. Through such a mount an app
reads and changes what its maker can't open in Files. The apps' own folder and the folders the
person may write to in Files stay free, as does everything else an app could reach before, unless
they are or hold one of those (a writable share of a whole pool gives no one its homes or disks).

The check is the web process's, on the bind mounts of the exact containers a Compose file, an
edit or an install makes (and on the folders an install is given); an administrator's own
requests are never asked."""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

from backend import config, places


def is_admin(principal: Any) -> bool:
    """An administrator: an account whose password allows root work (admin_verifiers.is_admin)."""
    return bool(principal) and bool(getattr(principal, "has_scope", None)) and principal.has_scope("system:config")


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _vm_roots() -> list[str]:
    roots = {places.recorded("vms"), os.path.join(config.DATA_DIR, "vms")}
    roots.add(os.path.join(getattr(config, "POOL_PATH", "/mnt/user"), "domains"))  # Unraid's VM disks
    return sorted({os.path.realpath(r) for r in roots if r})


def _pool_roots() -> list[str]:
    return [os.path.realpath(getattr(config, "POOL_PATH", "/mnt/user"))]


def _whole_pool(real: str) -> bool:
    """/mnt itself, a drive or pool mounted right under it, or the main storage folder."""
    return real == "/mnt" or os.path.dirname(real) == "/mnt" or real in _pool_roots()


def path_reason(path: str, username: str) -> str:
    """Why a host folder given to an app needs an administrator's password ("" when it doesn't)."""
    if not path or not path.startswith("/"):
        return ""  # a named volume
    try:
        real = os.path.realpath(path)  # dockerd follows links: judged by where it really leads
    except (OSError, ValueError):
        real = os.path.normpath(path)
    from backend.services import apps_place

    if any(_inside(real, root) for root in apps_place.roots()):
        return ""
    # A folder the person may write to in Files is free only when it is none of the below: write on
    # a share of a pool's top answered "write" for every home and the machines' disks in it, so the
    # writable-folder exemption let them through before they were looked at (OS10-APPSVM-11)
    if _whole_pool(real):
        return f"the whole pool ({real})"
    if any(_inside(real, r) or _inside(r, real) for r in _vm_roots()):
        return f"the virtual machines' disks ({real})"
    owner = places.home_owner(real)
    if (owner is not None and owner != (username or "").lower()) or any(_inside(r, real) for r in places.homes_roots()):
        return f"another person's private folder ({real})"
    return ""


def bind_sources(body: dict[str, Any]) -> list[str]:
    """The host folders a container create request mounts."""
    hc = body.get("HostConfig") or {}
    out = [str(b).split(":", 1)[0] for b in hc.get("Binds") or [] if str(b).startswith("/")]
    for m in hc.get("Mounts") or []:
        if (
            isinstance(m, dict)
            and str(m.get("Type") or "bind") == "bind"
            and str(m.get("Source") or "").startswith("/")
        ):
            out.append(str(m["Source"]))
    return out


def reasons(principal: Any, bodies: Sequence[dict[str, Any]] = (), paths: Sequence[str] = ()) -> list[str]:
    """What in these requests (and folders) needs an administrator's password from this person."""
    if is_admin(principal):
        return []
    username = str(getattr(principal, "username", "") or "")
    found: list[str] = []
    wanted = [*paths, *(src for body in bodies for src in bind_sources(body))]
    for src in wanted:
        why = path_reason(str(src), username)
        if why and why not in found:
            found.append(why)
    return found


def refuse_encrypted(bodies: Sequence[dict[str, Any]] = (), paths: Sequence[str] = ()) -> None:
    """ComposeError (a plain 400) when a container would be given a folder inside an encrypted
    one: no app gets one, whoever asks, and no password allows it (encrypted_places)."""
    from backend import encrypted_places

    for src in [*paths, *(src for body in bodies for src in bind_sources(body))]:
        why = encrypted_places.refused_for_programs(str(src))
        if why:
            from backend.services.compose_apply import ComposeError

            raise ComposeError(why)


def admin_confirmed(reauth: Any) -> bool:
    """The confirmation is an administrator's own password (and code), checked already."""
    if reauth is None or not getattr(reauth, "user_id", ""):
        return False
    from backend.services import admin_verifiers
    from backend.users_db import get_user_by_id

    user = get_user_by_id(reauth.user_id)
    return bool(user) and user.get("status") == "active" and admin_verifiers.is_admin(user)


class AdminNeeded(Exception):
    """A folder in the request needs an administrator's password, and none came with it."""

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__(", ".join(reasons))


def require(principal: Any, reauth: Any, bodies: Sequence[dict[str, Any]] = (), paths: Sequence[str] = ()) -> None:
    """AdminNeeded unless nothing needs it or an administrator's password came with the request.
    A folder inside an encrypted one is refused first, for everyone (refuse_encrypted)."""
    refuse_encrypted(bodies, paths)
    found = reasons(principal, bodies, paths)
    if found and not admin_confirmed(reauth):
        raise AdminNeeded(found)


def answer(app: str, found: list[str]):
    """The 409 the page knows: the admin password dialog, asking for an administrator's name too."""
    from backend.errors import error_response, said
    from backend.services import elevation_password

    listed = ", ".join(found)
    return error_response(
        409,
        f"{app} would reach {listed}. An administrator's password is needed to allow it.",
        error=elevation_password.ERROR,
        text=said("operator_mounts_need_admin", app=app, reasons=listed),
        reasons=found,
        app=app,
        code_needed=False,
        admin_name_needed=True,
    )
