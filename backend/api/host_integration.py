"""Companion's Settings page reads completed checks only. Never refresh a probe here."""

import re
import time
from typing import Any

from fastapi import APIRouter, Depends

from backend import runtime
from backend.auth import require_scope
from backend.hardware import pal_storage, ups_state
from backend.services import power_summary, ups_watchdog, vm_host
from backend.state import Z_STATE

router = APIRouter(tags=["System"])
# A quiet machine may reuse a Docker reading for 30 seconds. A stopped collector
# must never leave a permanent green indication on the page.
FRESH_SECONDS = 60


def _recent(at: float, now: float, limit: float = FRESH_SECONDS) -> bool:
    return at > 0 and 0 <= now - at < limit


def _version(platform: str, stats: dict[str, Any]) -> str | None:
    # The distro can come from the image's own os-release. Never present it as
    # the host's release without a matching appliance name.
    unraid = stats.get("unraid") or {}
    if platform == "unraid" and unraid.get("available") is True:
        version = str(unraid.get("version") or "")
        if re.fullmatch(r"\d+(?:\.\d+){1,3}(?:-(?:beta|rc)\.?\d+)?", version):
            return version
    distro = str((stats.get("system") or {}).get("distro") or "")
    if platform in {"unraid", "truenas", "proxmox", "fygoos", "zettos", "ugos"}:
        match = re.match(rf"{platform}(?: OS| SCALE| VE| Pro)?[ -]+(\d+(?:\.\d+){{0,3}})(?:\s|$)", distro, re.I)
        if match:
            return match[1]
    return None


def _docker(state: dict[str, Any], now: float) -> str:
    if state.get("available") is False:
        return "missing"
    if state.get("answering") is False or state.get("stale"):
        if re.search(r"\[Errno (?:1|13)\]|^HTTP 403$", str(state.get("error") or "")):
            return "denied"
        return "offline"
    if state.get("available") is True and state.get("answering") is True and _recent(state.get("as_of") or 0, now):
        return "connected"
    return "unknown"


def _vm(now: float) -> str:
    # The VM page checks KVM by opening a device. Only reuse its unexpired answer.
    cache = vm_host._kvm_status_cache.copy()
    if not _recent(cache["ts"], now, vm_host._KVM_CACHE_TTL_SECS):
        return "unknown"
    vm = cache["val"] or {}
    if vm.get("device_writable") is True:
        return "connected"
    if vm.get("cgroup_restricted") or str(vm.get("probe_error")).startswith("PermissionError:"):
        return "denied"
    return "missing" if vm.get("device_writable") is False else "unknown"


def _monitoring(ups: dict[str, Any]) -> str:
    if ups.get("protocol") == "disabled":
        return "off"
    if ups.get("permission_error"):
        return "denied"
    if ups.get("unreadable") or ups.get("unreachable"):
        return "offline"
    if ups.get("available") is True:
        return "reading" if ups_state.power_state(ups.get("status")) != ups_state.UNKNOWN else "unknown"
    return "missing" if ups.get("available") is False else "unknown"


def _shutdown(platform: str, now: float) -> str:
    # An owner's name alone is only a policy. Power must have checked the path
    # successfully for this adapter, and the result must still be fresh.
    cache = power_summary._path_cache.copy()
    if platform == "unknown" or not _recent(cache["at"], now, power_summary.PATH_FRESH_SECS):
        return "unknown"
    path = cache["value"] or {}
    expected = platform if platform in ups_watchdog.HOST_OWNED else "kiboto"
    if path.get("by") != expected:
        return "unknown"
    if path.get("ok") is True:
        return expected
    return "failed" if path.get("ok") is False else "unknown"


@router.get("/system/host-integration", dependencies=[Depends(require_scope("system:config"))])
def host_integration() -> dict[str, Any]:
    """Companion host adapter and last successful telemetry check, without paths or device identifiers."""
    edition = runtime.edition()
    if edition != "companion":
        return {"edition": edition}

    with Z_STATE.lock:
        stats = Z_STATE.cached_stats or {}
        at = Z_STATE.cached_stats_at
    now = time.time()
    mono = time.monotonic()
    fresh = bool(stats) and _recent(at, now)
    # Calling get_storage_platform() or get_capabilities() here could start
    # detection or inspect a mount. Only report the cached adapter's remit.
    adapter = pal_storage._CACHED_ADAPTER
    platform = adapter.get_platform_type().value if adapter else "unknown"
    storage = "unknown"
    if isinstance(adapter, pal_storage.GenericLinuxStorageAdapter):
        storage = "kiboto"
    elif isinstance(adapter, (pal_storage.ObserverStorageAdapter, pal_storage.UnraidStorageAdapter)):
        storage = "host"

    drives = stats.get("disks")
    devices = "unknown"
    if fresh and isinstance(drives, list):
        devices = "detected" if any(d.get("dev") for d in drives if isinstance(d, dict)) else "missing"
    monitoring = _monitoring(stats.get("ups") or {}) if fresh else "unknown"
    return {
        "edition": edition,
        "platform": platform,
        "version": _version(platform, stats),
        "storage": storage,
        "docker": _docker(stats.get("docker_state") or {}, now) if fresh else "unknown",
        "vm": _vm(mono),
        "devices": devices,
        "ups": monitoring,
        "shutdown": _shutdown(platform, mono) if monitoring == "reading" else "unknown",
        "checked_at": at if stats and 0 < at <= now else None,
        "stale": bool(stats) and not fresh,
    }
