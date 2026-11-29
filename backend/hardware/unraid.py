"""
Kiboto - Unraid Telemetry Provider
Parses Unraid emhttp state (var.ini, mover.ini, disks.ini) for array status,
parity checks, mover progress, and storage subsystem health.
"""

import os
import time
from typing import Any

from backend import config
from backend.config import logger

_CACHED_UNRAID_STATUS: dict[str, Any] = {}
_LAST_UNRAID_POLL = 0.0
_CACHE_TTL = 1.5


def _find_emhttp_dir() -> str | None:
    custom = config.SETTINGS.unraid_emhttp_dir.strip()
    if custom:
        return custom if (os.path.isdir(custom) and os.path.exists(os.path.join(custom, "var.ini"))) else None
    candidates = [
        "/var/local/emhttp",
        "/host/var/local/emhttp",
    ]
    for c in candidates:
        if c and os.path.isdir(c) and os.path.exists(os.path.join(c, "var.ini")):
            return c
    return None


def _parse_ini_flat(filepath: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not os.path.isfile(filepath):
        return out
    try:
        with open(filepath, encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or line.startswith(";"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    k = key.strip()
                    v = val.strip().strip('"').strip("'")
                    out[k] = v
    except Exception as e:
        logger.debug(f"[Unraid] Error parsing {filepath}: {e}")
    return out


def _ini_int(data: dict[str, str], field: str, default: int = 0) -> int:
    val = data.get(field, "")
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _standalone_unraid_status() -> dict[str, Any]:
    return {
        "available": False,
        "state": "STANDALONE",
        "color": "grey-off",
        "is_healthy": True,
        "disks": {"total": 0, "disabled": 0, "invalid": 0, "missing": 0, "new": 0},
        "parity_check": {
            "active": False,
            "paused": False,
            "action": "",
            "progress_pct": 0,
            "errors": 0,
            "speed": 0,
        },
        "mover": {"active": False, "action": "", "total_files": 0, "remain_files": 0},
    }


def _parse_parity_check(var_data: dict[str, str], md_state: str) -> dict[str, Any]:
    resync_action = var_data.get("mdResyncAction", "")
    resync_pos = _ini_int(var_data, "mdResyncPos")
    resync_size = _ini_int(var_data, "mdResyncSize")
    resync_corr = _ini_int(var_data, "mdResyncCorr")
    md_resync = _ini_int(var_data, "mdResync")

    has_action = bool(resync_action and resync_action.strip() and resync_size > 0 and resync_pos < resync_size)
    if "mdResync" in var_data:
        resync_active = bool(md_state == "STARTED" and md_resync > 0 and has_action)
    else:
        resync_active = bool(md_state == "STARTED" and has_action)
    resync_paused = bool(md_state == "STARTED" and not resync_active and has_action and resync_pos > 0)
    resync_pct = round((resync_pos / resync_size) * 100, 1) if resync_size > 0 else 0.0
    show = resync_active or resync_paused
    return {
        "active": resync_active,
        "paused": resync_paused,
        "action": resync_action if show else "",
        "progress_pct": resync_pct if show else 0.0,
        "errors": _ini_int(var_data, "sbSyncErrs") if show else 0,
        "correcting": bool(resync_corr) if show else False,
        "speed": md_resync if resync_active else 0,
    }


def _parse_mover_status(var_data: dict[str, str], mover_data: dict[str, str]) -> dict[str, Any]:
    return {
        "active": var_data.get("shareMoverActive", "no").lower() == "yes",
        "action": mover_data.get("Action", ""),
        "total_files": _ini_int(mover_data, "TotalFilesToSecondary") + _ini_int(mover_data, "TotalFilesFromSecondary"),
        "remain_files": _ini_int(mover_data, "RemainFilesToSecondary")
        + _ini_int(mover_data, "RemainFilesFromSecondary"),
    }


def read_unraid_status(force: bool = False) -> dict[str, Any]:
    global _CACHED_UNRAID_STATUS, _LAST_UNRAID_POLL
    now = time.time()
    if not force and _CACHED_UNRAID_STATUS and (now - _LAST_UNRAID_POLL < _CACHE_TTL):
        return _CACHED_UNRAID_STATUS

    emhttp_dir = _find_emhttp_dir()
    if not emhttp_dir:
        fallback = _standalone_unraid_status()
        _CACHED_UNRAID_STATUS = fallback
        _LAST_UNRAID_POLL = now
        return fallback

    var_file = os.path.join(emhttp_dir, "var.ini")
    var_data = _parse_ini_flat(var_file)
    if not var_data or "mdState" not in var_data:
        time.sleep(0.05)
        var_data = _parse_ini_flat(var_file)
        if (not var_data or "mdState" not in var_data) and _CACHED_UNRAID_STATUS:
            return _CACHED_UNRAID_STATUS
    mover_data = _parse_ini_flat(os.path.join(emhttp_dir, "mover.ini"))

    md_state = var_data.get("mdState", "UNKNOWN")
    color = var_data.get("mdColor", "grey-off")
    res: dict[str, Any] = {
        "available": True,
        "version": var_data.get("version", ""),
        "server_name": var_data.get("NAME", ""),
        "model": var_data.get("SYS_MODEL", ""),
        "state": md_state,
        "fs_state": var_data.get("fsState", "UNKNOWN"),
        "color": color,
        "is_healthy": color.startswith("green"),
        "disks": {
            "total": _ini_int(var_data, "mdNumDisks"),
            "disabled": _ini_int(var_data, "mdNumDisabled"),
            "invalid": _ini_int(var_data, "mdNumInvalid"),
            "missing": _ini_int(var_data, "mdNumMissing"),
            "new": _ini_int(var_data, "mdNumErased"),
        },
        "parity_check": _parse_parity_check(var_data, md_state),
        "last_parity_check": {
            "errors": _ini_int(var_data, "sbSyncErrs"),
            "finished_at": _ini_int(var_data, "sbSynced2") or None,
            "exit": _ini_int(var_data, "sbSyncExit", -1),
        },
        "mover": _parse_mover_status(var_data, mover_data),
        "parity_devices": [dev for dev, info in get_unraid_disk_roles().items() if info.get("is_parity")],
    }

    _CACHED_UNRAID_STATUS = res
    _LAST_UNRAID_POLL = now
    return res


_CACHED_UNRAID_ROLES: dict[str, dict[str, Any]] = {}
_LAST_UNRAID_ROLES_POLL = 0.0
_ROLES_CACHE_TTL = 5.0


def read_spin_states() -> dict[str, bool] | None:
    """{device: spun down} from Unraid's own disks.ini, which emhttp keeps as it spins drives down
    and up: no drive is asked. None when this is not Unraid or the file can't be read."""
    emhttp_dir = _find_emhttp_dir()
    if not emhttp_dir:
        return None
    out: dict[str, bool] = {}
    device, spundown = "", False
    try:
        with open(os.path.join(emhttp_dir, "disks.ini"), encoding="utf-8", errors="replace") as f:
            for raw in [*f, "[end]"]:
                line = raw.strip()
                if line.startswith("[") and line.endswith("]"):
                    if device:
                        out[device] = spundown
                    device, spundown = "", False
                elif "=" in line:
                    key, val = (p.strip().strip('"') for p in line.split("=", 1))
                    if key == "device":
                        device = val
                    elif key == "spundown":
                        spundown = val == "1"
    except OSError:
        return None
    return out


def get_unraid_disk_roles(force: bool = False) -> dict[str, dict[str, Any]]:
    """
    Parses Unraid /var/local/emhttp/disks.ini to extract authoritative disk roles
    (e.g. Parity, Data, Cache, Boot) and parity labels.
    """
    global _CACHED_UNRAID_ROLES, _LAST_UNRAID_ROLES_POLL
    now = time.time()
    if not force and _CACHED_UNRAID_ROLES and (now - _LAST_UNRAID_ROLES_POLL < _ROLES_CACHE_TTL):
        return _CACHED_UNRAID_ROLES

    emhttp_dir = _find_emhttp_dir()
    if not emhttp_dir:
        return {}

    disks_file = os.path.join(emhttp_dir, "disks.ini")
    if not os.path.isfile(disks_file):
        return {}

    res: dict[str, dict[str, Any]] = {}
    cur_sec = None
    cur_data: dict[str, str] = {}
    try:
        with open(disks_file, encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if line.startswith("[") and line.endswith("]"):
                    if cur_sec and cur_data.get("device"):
                        dev = cur_data["device"].strip()
                        dtype = cur_data.get("type", "Data").strip()
                        is_parity = dtype.lower() == "parity" or cur_sec.lower().startswith("parity")
                        parity_lbl = "P2" if cur_sec.lower() == "parity2" else ("P" if is_parity else "")
                        res[dev] = {
                            "name": cur_sec,
                            "type": dtype,
                            "is_parity": is_parity,
                            "parity_label": parity_lbl,
                        }
                    cur_sec = line[1:-1].strip('"').strip("'")
                    cur_data = {}
                elif "=" in line:
                    key, val = line.split("=", 1)
                    cur_data[key.strip()] = val.strip().strip('"').strip("'")
            if cur_sec and cur_data.get("device"):
                dev = cur_data["device"].strip()
                dtype = cur_data.get("type", "Data").strip()
                is_parity = dtype.lower() == "parity" or cur_sec.lower().startswith("parity")
                parity_lbl = "P2" if cur_sec.lower() == "parity2" else ("P" if is_parity else "")
                res[dev] = {
                    "name": cur_sec,
                    "type": dtype,
                    "is_parity": is_parity,
                    "parity_label": parity_lbl,
                }
    except Exception as e:
        logger.debug(f"[Unraid] Error parsing disks.ini: {e}")

    _CACHED_UNRAID_ROLES = res
    _LAST_UNRAID_ROLES_POLL = now
    return res
