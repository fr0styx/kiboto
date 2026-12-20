"""Safer defaults for new installs, without changing what existing families rely on (B11, D1).

A new install starts with the safe defaults: nobody but the owner and admins can reach a share
until they are given it, and the Auditor role reads system status only. An install upgraded
from an earlier version keeps its behaviour: the settings it relied on implicitly are written
down explicitly once, and the Security Advisor offers a one-click fix for each of them.

Whether the install is new is decided once, from whether users.db existed before this start.
"""

from __future__ import annotations

import os
import time

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

MARKER = ".install-defaults-b11"
SAFE_AUDITOR_SCOPES = ["system:view", "hardware:read", "logs:read", "audit:read", "storage:read"]


def _marker() -> str:
    return os.path.join(config.DATA_DIR, MARKER)


def upgraded_at() -> float | None:
    """When an install from before B11 first started with it; None for a new install."""
    data = read_json(_marker(), {}) or {}
    return float(data.get("at") or 0) or None if data.get("existing") else None


def is_existing_install() -> bool:
    """True when this data folder came from a version before the B11 defaults."""
    data = read_json(_marker(), {}) or {}
    return bool(data.get("existing"))


def apply_once(existing_install: bool) -> bool:
    """Records whether this install is new or upgraded, once. For an upgraded install the share
    access it relied on (everyone may use every share) is written down explicitly, so the new
    safe default for a missing setting never applies to it. Returns True when it ran now."""
    path = _marker()
    if os.path.exists(path):
        return False
    if existing_install:
        from backend.services import share_access

        with locked_json(share_access._file()):
            cfg = read_json(share_access._file(), {}) or {}
            if "default_level" not in cfg:
                cfg["default_level"] = "write"  # what upgraded installs have always had
                atomic_write_json(share_access._file(), cfg)
        share_access.invalidate()
    atomic_write_json(path, {"existing": bool(existing_install), "at": time.time()})
    return True


def _keep_ai_search() -> None:
    """Kids and guests could use AI search before AI-26 split it from Ask Kib: keep it on."""
    from backend.services.rag_engine import RAG_CONFIG_PATH

    with locked_json(RAG_CONFIG_PATH):
        cfg = read_json(RAG_CONFIG_PATH, {}) or {}
        if "ai_search_role_access" not in cfg:
            cfg["ai_search_role_access"] = {"kid": True, "guest": True}
            atomic_write_json(RAG_CONFIG_PATH, cfg)


def _photos_add_no_folders() -> None:
    """Photo folders are added to Photos by themselves only on new installs: keep it off here."""
    from backend.services import photo_settings

    photo_settings.keep_auto_add_off()


def _photos_develop_raw() -> None:
    """RAW photos are developed on this NAS where RAW files were read already, off elsewhere."""
    from backend.services import photo_settings

    photo_settings.develop_follows_raw()


def _photos_jxl_off() -> None:
    """JPEG XL photos are read on new installs only: an earlier install keeps them off."""
    from backend.services import photo_settings

    photo_settings.keep_jxl_off()


# Steps added after the first B11 release, run once each: on an upgraded install they keep
# what it had; on a new install they only get recorded as done. "New" is the start that made
# users.db: every step is recorded then, so a step still missing on a later start means an install
# set up before the step existed, after B11 too (FM-4).
STEPS = {
    "ai_search": _keep_ai_search,
    "photos_auto_add": _photos_add_no_folders,
    "photos_develop_raw": _photos_develop_raw,
    "photos_jxl": _photos_jxl_off,
}


def apply_steps(existing_install: bool = False) -> list[str]:
    """Runs the steps this install has not had yet; returns their names. existing_install: users.db
    was there before this start."""
    path = _marker()
    with locked_json(path):
        data = read_json(path, {}) or {}
        if not data:
            return []
        done = list(data.get("steps") or [])
        ran = []
        for name, step in STEPS.items():
            if name in done:
                continue
            if data.get("existing") or existing_install:
                step()
            done.append(name)
            ran.append(name)
        if ran:
            atomic_write_json(path, {**data, "steps": done})
    return ran
