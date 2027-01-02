"""Which storage platform this host runs (StoragePlatformDetector).

Part of the storage abstraction layer (backend/hardware/pal); split out of pal_storage.py (ARC-5)."""

import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import time
from abc import ABC, abstractmethod
from enum import Enum, StrEnum
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend import runtime
from backend import settings as _settings
from backend.config import HOST_DEV, HOST_PROC, HOST_SYS, POOL_PATH, SETTINGS, logger
from backend.fsutil import atomic_write_json
from backend.hardware.pal import base as pal_base
from backend.hardware.pal.base import (
    PlatformType,
)
from backend.hardware.unraid import _find_emhttp_dir, read_unraid_status
from backend.ignored_errors import ignored

# The names a person may give in KIBOTO_PLATFORM, KIBOTO_OBSERVER_ADAPTER or KIBOTO_PAL_MODE
_NAMED = {
    **dict.fromkeys(("unraid",), PlatformType.UNRAID),
    **dict.fromkeys(("truenas", "scale"), PlatformType.TRUENAS),
    **dict.fromkeys(("proxmox", "pve"), PlatformType.PROXMOX),
    **dict.fromkeys(("fygoos", "fyde", "fydeos"), PlatformType.FYGOOS),
    **dict.fromkeys(("zettos", "zettlab", "zettlabs"), PlatformType.ZETTOS),
    **dict.fromkeys(("ugos", "ugreen"), PlatformType.UGOS),
    **dict.fromkeys(("generic_observer", "observer", "readonly", "telemetry"), PlatformType.GENERIC_OBSERVER),
    **dict.fromkeys(("generic", "generic_linux", "linux"), PlatformType.GENERIC_LINUX),  # "generic": the docs' name
}
_WARNED: set[str] = set()


def _warn_unknown(value: str) -> None:
    """A setting that names no adapter falls back to detection; say so once per value (#69)."""
    if value not in _WARNED:
        _WARNED.add(value)
        logger.warning(
            "The storage platform setting %r names no known adapter (auto, generic, fygoos, zettos, ugos,"
            " truenas, proxmox, unraid); detecting the platform instead",
            value,
        )


def _detect_from_env() -> PlatformType | None:
    """Checks explicit platform / observer settings before host probing."""
    obs_adapter = _settings.current("observer_adapter").lower()
    if obs_adapter == "auto":
        obs_adapter = ""
    pal_mode = _settings.current("pal_mode").lower()
    if pal_mode == "auto":
        pal_mode = ""
    env_platform = _settings.current("platform").lower() or obs_adapter or pal_mode
    if env_platform:
        if env_platform in _NAMED:
            return _NAMED[env_platform]
        _warn_unknown(env_platform)
    return None


def _zettos_mount(line: str) -> bool:
    """A system partition or the appliance's root overlay, never a path substring."""
    fields = line.split()
    if len(fields) < 4:
        return False
    source, target, fs, options = fields[:4]
    opts = options.split(",")
    if "bind" in opts or "rbind" in opts:
        return False
    # The host may mount the pool root or individual pools, with no /zettos bind in Companion.
    if target in ("/zettos", "/zettos/pool") or re.fullmatch(r"/zettos/pool/[^/]+", target):
        if fs == "zfs":
            return source != "none" and not source.startswith("/")
        return source.startswith("/dev/") and fs not in ("none", "tmpfs", "overlay")
    return (
        target == "/"
        and fs == "overlay"
        and any(opt == "upperdir=/zettlab" or opt.startswith("upperdir=/zettlab/") for opt in opts)
    )


def _has_zettos_mount() -> bool:
    # A short Docker bind creates even a missing /zettos. In the container's mount table
    # it can then look like a real partition. Even /host/proc/mounts normally points to
    # self/mounts, so read the host init process's namespace instead.
    proc = pal_base.HOST_PROC or "/proc"
    if not os.path.isdir(proc):
        proc = "/proc"
    if runtime.in_container() and os.path.realpath(proc) == "/proc":
        return False
    mounts = os.path.join(proc, "1/mounts")
    if not os.path.isfile(mounts):
        mounts = os.path.join(proc, "mounts")  # a separately supplied host table
        if os.path.islink(mounts) or not os.path.isfile(mounts):
            return False
    try:
        with open(mounts, encoding="utf-8", errors="replace") as f:
            return any(_zettos_mount(line) for line in f)
    except OSError:
        ignored("backend.hardware.pal_storage.StoragePlatformDetector.detect")
        return False


_ZETTOS_POOL_ROOTS = ("/zettos/pool", "/host/zettos/pool")


def _has_zettos_pools() -> bool:
    # Older installs bound /zettos even on plain Linux. When PID 1's mounts are
    # hidden, a distinct mount at the pool root is evidence even before it has children.
    for root in _ZETTOS_POOL_ROOTS:
        if not os.path.isdir(root):
            continue
        if os.path.ismount(root):
            return True
        try:
            with os.scandir(root) as pools:
                if any(pool.is_dir(follow_symlinks=False) for pool in pools):
                    return True
        except OSError:
            # The pool hierarchy exists but is inaccessible. Keep storage in observer mode.
            return True
    return False


def _is_zettos_host() -> bool:
    """Checks release markers, host mounts, and kernel cmdline for ZettOS."""
    markers = ("zettos-release", "zettos/version", "zettos/storage.json", "zettos/pools.json", "zettos/shares.json")
    if any(os.path.isfile(os.path.join(root, marker)) for root in ("/etc", "/host/etc") for marker in markers):
        return True
    if _has_zettos_mount() or _has_zettos_pools():
        return True

    for cmd_file in (
        os.path.join(pal_base.HOST_PROC, "cmdline") if pal_base.HOST_PROC else None,
        "/proc/cmdline",
    ):
        if cmd_file and os.path.isfile(cmd_file):
            try:
                with open(cmd_file, encoding="utf-8", errors="replace") as f:
                    cmd_text = f.read().lower()
                    if "zettos" in cmd_text or "zettlab" in cmd_text:
                        return True
            except Exception:
                ignored("backend.hardware.pal_storage.StoragePlatformDetector.detect")
    return False


def _match_release_text(text: str, *, proxmox_token: str) -> PlatformType | None:
    """Maps lowercased /proc/version or /etc/os-release content to a platform."""
    if "unraid" in text:
        return PlatformType.UNRAID
    if "zettos" in text:
        return PlatformType.ZETTOS
    if "fygoos" in text or "fydeos" in text:
        return PlatformType.FYGOOS
    if "ugos" in text or "ugreen" in text:
        return PlatformType.UGOS
    if proxmox_token in text:
        return PlatformType.PROXMOX
    if "truenas" in text:
        return PlatformType.TRUENAS
    return None


def _detect_from_release_files() -> PlatformType | None:
    """Probes /proc/version and /etc/os-release for known NAS distributions."""
    proc_ver_path = os.path.join(pal_base.HOST_PROC, "version")
    if os.path.isfile(proc_ver_path):
        try:
            with open(proc_ver_path, encoding="utf-8", errors="replace") as f:
                hit = _match_release_text(f.read().lower(), proxmox_token="pve")
                if hit is not None:
                    return hit
        except Exception:
            ignored("backend.hardware.pal_storage.StoragePlatformDetector.detect")

    for p in ("/etc/os-release", "/host/etc/os-release"):
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    hit = _match_release_text(f.read().lower(), proxmox_token="proxmox")
                    if hit is not None:
                        return hit
            except Exception:
                ignored("backend.hardware.pal_storage.StoragePlatformDetector.detect")
    return None


class StoragePlatformDetector:
    """Detects the underlying NAS host OS and runtime environment."""

    @staticmethod
    def detect() -> PlatformType:
        env_hit = _detect_from_env()
        if env_hit is not None:
            return env_hit

        # 1. Unraid Detection
        if pal_base._find_emhttp_dir() is not None:
            return PlatformType.UNRAID
        if any(os.path.isfile(p) for p in ("/boot/config/ident.cfg", "/host/boot/config/ident.cfg")):
            return PlatformType.UNRAID

        # 2. ZettOS Detection
        if _is_zettos_host():
            return PlatformType.ZETTOS

        # 3. FygoOS Detection
        fygoos_candidates = (
            "/etc/fygoos-release",
            "/host/etc/fygoos-release",
            "/etc/fyde-release",
            "/host/etc/fyde-release",
            "/var/run/fygoos",
            "/host/var/run/fygoos",
        )
        if any(os.path.exists(p) for p in fygoos_candidates):
            return PlatformType.FYGOOS

        # 4. UGOS (UGREEN NAS OS) Detection
        ugos_candidates = (
            "/etc/ugos-release",
            "/host/etc/ugos-release",
            "/etc/ugreen",
            "/host/etc/ugreen",
        )
        if any(os.path.exists(p) for p in ugos_candidates):
            return PlatformType.UGOS

        # 5-6. Kernel /proc/version & /etc/os-release checks
        release_hit = _detect_from_release_files()
        if release_hit is not None:
            return release_hit

        # 7. Other Appliance NAS (Synology, QNAP, Asustor, CasaOS) or Observer Mode env
        other_nas_candidates = (
            "/etc/synoinfo.conf",
            "/host/etc/synoinfo.conf",
            "/etc/config/uLinux.conf",
            "/host/etc/config/uLinux.conf",
            "/etc/nas.conf",
            "/host/etc/nas.conf",
            "/etc/casaos",
            "/host/etc/casaos",
        )
        if any(os.path.exists(p) for p in other_nas_candidates):
            return PlatformType.GENERIC_OBSERVER

        if _settings.current("pal_mode").lower() in ("observer", "readonly", "telemetry"):
            return PlatformType.GENERIC_OBSERVER
        if SETTINGS.observer_mode:
            return PlatformType.GENERIC_OBSERVER

        return PlatformType.GENERIC_LINUX
