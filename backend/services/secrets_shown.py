"""An app's passwords on its page in App Center (owner 14 Dec, the Compose tab).

The Compose file, the .env and a container's environment always come with their secrets hidden
(dots). Only administrators and app managers (``containers:manage``) read the Compose file and the
.env at all. "Show passwords" asks for an administrator's password first, checked the same way as a
terminal into an app with host powers (backend/api/app_secrets.py, through elevation_auth.check_for):
an administrator types their own, an app manager an administrator's name and password. The values
are then sent for that one view only:

- the answer carries ``Cache-Control: no-store``, and nothing here keeps a copy;
- the values never go to a log: the security log records who saw which app's passwords, and who
  allowed it, never what they are.

A change saved from a form that showed dots (the container's Edit form) gets its hidden values back
by name here (``restore_env``), so the form never needs the real ones.
"""

from __future__ import annotations

from typing import Any

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
EVENT = "docker.secrets.shown"


def hide(details: dict[str, Any], compose: bool) -> dict[str, Any]:
    """A stack's details as the page gets them: the Compose file and the .env with their secrets
    hidden, and both left out for someone who may not read them (``compose`` False)."""
    from backend.services.docker_stacks import mask_compose_secrets, mask_env_secrets

    if not compose:
        details.pop("compose_yaml", None)
        details.pop("env_content", None)
        details["compose_hidden"] = True
    else:
        if details.get("env_content"):
            details["env_content"] = mask_env_secrets(details["env_content"])
        if details.get("compose_yaml"):
            details["compose_yaml"] = mask_compose_secrets(details["compose_yaml"])
    details["secrets_shown"] = False
    return details


def _mask_of(key: str, value: str) -> str:
    from backend.services.compose_synthesizer import is_secret_key, mask_inline_secrets, mask_secret_value

    return mask_secret_value(value) if is_secret_key(key) else mask_inline_secrets(value)


def restore_env(new_env: list[str] | None, old_env: list[str]) -> list[str] | None:
    """The environment a form sends, with each value that is still the dots it was shown put back
    from the container's own (by its name). ValueError when dots are left that can't be put back
    (a renamed or new variable), so nothing is changed."""
    if new_env is None:
        return None
    from backend.services.docker_stacks import MASK

    old: dict[str, str] = {}
    for item in old_env or []:
        k, _, v = str(item).partition("=")
        old[k] = v
    out: list[str] = []
    lost: list[str] = []
    for item in new_env:
        k, sep, v = str(item).partition("=")
        if sep and MASK in v:
            if k in old and _mask_of(k, old[k]) == v:
                out.append(f"{k}={old[k]}")
                continue
            lost.append(k)
        out.append(str(item))
    if lost:
        raise ValueError(
            f"{', '.join(lost[:8])} still holds hidden text (••••••••) that cannot be put back, because the "
            "variable is new or was renamed. Nothing was changed. Type its value."
        )
    return out
