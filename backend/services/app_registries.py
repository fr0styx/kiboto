"""Sign-ins to image registries (App Center → Settings → Household): private images and Docker
Hub's pull limit. Written here and never read back: the password is sealed with the install's key
(secret_box) and handed only to Docker when it looks for or pulls new versions
(docker_updates.load_docker_host_credentials). Kept apart from app_center_settings so
docker_updates can read them without importing what imports it."""

from __future__ import annotations

import base64
import os
import re
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json

REGISTRIES_FILE = os.path.join(DATA_DIR, "app_registries.json")
MAX_REGISTRIES = 20
_REGISTRY = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,253})(:\d{1,5})?$")


def _registries_path() -> str:
    return REGISTRIES_FILE  # read at call time: tests point it elsewhere


def registries() -> list[dict[str, Any]]:
    """The registries signed in to: their address and user name, and that a password is saved.
    The password itself never leaves the server."""
    entries = _read_registries()
    return [
        {"registry": reg, "username": str(e.get("username") or ""), "saved": bool(e.get("password"))}
        for reg, e in sorted(entries.items())
    ]


def _read_registries() -> dict[str, dict[str, Any]]:
    data = read_json(_registries_path(), {})
    regs = data.get("registries") if isinstance(data, dict) else None
    return {str(k): v for k, v in regs.items() if isinstance(v, dict)} if isinstance(regs, dict) else {}


def clean_registry(value: str) -> str:
    reg = str(value or "").strip().lower()
    reg = re.sub(r"^https?://", "", reg).rstrip("/")
    if reg in ("index.docker.io", "registry-1.docker.io", "hub.docker.com"):
        reg = "docker.io"
    if not _REGISTRY.match(reg):
        raise ValueError("That is not a registry address (for example ghcr.io).")
    return reg


@json_locked(lambda *a, **k: _registries_path())
def save_registry(registry: str, username: str, password: str) -> list[dict[str, Any]]:
    """Saves a sign-in to a registry. An empty password keeps the one saved before."""
    from backend import secret_box

    reg = clean_registry(registry)
    user = str(username or "").strip()
    if not user or len(user) > 256 or len(password or "") > 4096:
        raise ValueError("A user name is needed.")
    entries = _read_registries()
    old = entries.get(reg) or {}
    sealed = secret_box.seal(password) if password else str(old.get("password") or "")
    if not sealed:
        raise ValueError("A password or access token is needed.")
    if reg not in entries and len(entries) >= MAX_REGISTRIES:
        raise ValueError("Too many registries.")
    entries[reg] = {"username": user, "password": sealed}
    atomic_write_json(_registries_path(), {"registries": entries})
    return registries()


@json_locked(lambda *a, **k: _registries_path())
def forget_registry(registry: str) -> bool:
    reg = clean_registry(registry)
    entries = _read_registries()
    if reg not in entries:
        return False
    entries.pop(reg)
    atomic_write_json(_registries_path(), {"registries": entries})
    return True


def docker_auths() -> dict[str, dict[str, str]]:
    """The saved sign-ins as Docker's config.json "auths" ({registry: {auth}}), for pulls."""
    from backend import secret_box

    out: dict[str, dict[str, str]] = {}
    for reg, e in _read_registries().items():
        try:
            password = secret_box.unseal(str(e.get("password") or ""))
        except secret_box.SecretBoxError:
            continue
        if not password:
            continue
        raw = f"{e.get('username') or ''}:{password}".encode()
        key = "https://index.docker.io/v1/" if reg == "docker.io" else reg
        out[key] = {"auth": base64.b64encode(raw).decode("ascii")}
    return out
