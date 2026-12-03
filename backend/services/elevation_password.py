"""Kiboto OS: a person's own app (a container they change, a Compose file they apply) that asks for
full control of the machine is allowed only with an admin's password (services/elevation_grants
in the root service checks it; ADR 0006). This is the web process's side: what in a request needs
the password, the answer that asks for it, and the grant asked of the root service for the exact requests
(the person's password is checked first by backend/api/elevation_auth: lockout, second step).

Kiboto's own GPU containers and the tier mover need no password; the host's network and NET_ADMIN
(a VPN, a DNS filter: Tailscale and NetBird too) ask for one once, at the install (decision 16), and
their unattended updates are told instead of made. On the Companion (Kiboto in a container) there
is no root service and nothing here applies."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from backend import door, runtime
from backend.config import logger

ERROR = "elevation_needs_password"


@dataclass(frozen=True)
class Reauth:
    """The person's own confirmation, held only while their request runs (never stored or logged)."""

    user_id: str
    password: str = field(repr=False)
    code: str = field(default="", repr=False)
    recovery: bool = False  # the code is a recovery code: used up once the change is made


class PasswordNeeded(Exception):
    """The request asks for full control of the machine and no admin's password came with it."""

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__(", ".join(reasons))


class PasswordRefused(PermissionError):
    """The root service did not take the password (wrong, or too many tries)."""


def enforced() -> bool:
    """Kiboto OS with its root service: elevated Docker requests need its tickets."""
    from backend.services import web_user

    return runtime.managed_host() and os.path.exists(web_user.ELEVATION_TICKET_MARK)


def needs(bodies: Iterable[dict[str, Any]]) -> list[str]:
    """What in these create requests needs an admin's password here (nothing on the Companion)."""
    if not enforced():
        return []
    from backend import docker_proxy

    out: list[str] = []
    for body in bodies:
        for reason in docker_proxy.password_reasons("/containers/create", body):
            if reason not in out:
                out.append(reason)
    return out


def digest(body: dict[str, Any]) -> str:
    """The digest of a create request as docker_client sends it (json.dumps of the same dict)."""
    return hashlib.sha256(json.dumps(body).encode("utf-8")).hexdigest()


def allow(bodies: Iterable[dict[str, Any]], reauth: Reauth | None) -> None:
    """Before anything is changed: the requests that need a password are allowed by the root
    service with this person's password, or PasswordNeeded (none given) / PermissionError (wrong)."""
    from backend import docker_proxy

    wanted = [b for b in bodies if enforced() and docker_proxy.password_reasons("/containers/create", b)]
    if not wanted:
        return
    if reauth is None:
        raise PasswordNeeded(needs(wanted))
    try:
        door.call(
            "docker.elevation_grant",
            user_id=reauth.user_id,
            password=reauth.password,
            code=reauth.code,
            digests=[digest(b) for b in wanted],
        )
    except door.DoorError as e:
        err = e.as_error()
        if isinstance(err, PermissionError):
            raise PasswordRefused(str(err)) from None
        raise err from None


def has_code(user_id: str) -> bool:
    """The account has a second sign-in step whose code is asked again (an authenticator app)."""
    from backend.users_db import get_user_mfa

    return bool((get_user_mfa(user_id) or {}).get("mfa_secret"))


def answer(app: str, reasons: list[str], user_id: str):
    """The 409 the page knows: the app asks for full control; an admin's password allows it."""
    from backend.errors import error_response, said

    listed = ", ".join(reasons)
    return error_response(
        409,
        f"{app} asks for full control of this machine ({listed}). An admin's password is needed to allow it.",
        error=ERROR,
        text=said("elevation_needs_password", app=app, reasons=listed),
        reasons=reasons,
        app=app,
        code_needed=has_code(user_id) if user_id else False,
    )


def used(reauth: Reauth | None) -> None:
    """After the change: a recovery code given is used up."""
    if reauth is None or not reauth.recovery:
        return
    from backend.users_db import consume_user_recovery_code

    try:
        consume_user_recovery_code(reauth.user_id, reauth.code)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):  # the change is made either way
        logger.warning("[Elevation] A recovery code could not be marked used", exc_info=True)
