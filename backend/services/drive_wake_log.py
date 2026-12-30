"""Passive zero-wake Drive Wake Log for Monitor (Wave 2).

Observes already-collected disk standby state transitions (`standby -> active`) without ever
polling or waking sleeping disks. When a sleeping spinning disk transitions to active, records
a lightweight event in a bounded ring buffer (last 100 events) persisted atomically under
DATA_DIR, along with a strictly passive, non-blocking snapshot of the most likely active I/O
cause from already-in-memory telemetry (never spawns subprocesses or stats share paths).
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, read_json
from backend.ignored_errors import ignored

MAX_EVENTS = 100
_SECONDS_24H = 86400.0
_LOG_FILENAME = "drive_wake_log.json"

_OWN_CONTAINERS = frozenset(
    {
        "kiboto",
        "kiboto-name",
        "kiboto-fan-watchdog",
        "kiboto-hw-runner",
        "kiboto-ovms",
        "kiboto-eg2",
        "kiboto-ollama",
    }
)

_LOCK = threading.RLock()
_LAST_STANDBY: dict[str, bool] = {}
_EVENTS: list[dict[str, Any]] = []
_LOADED_PATH: str | None = None
_SEQ = 0


def _log_path() -> str:
    return os.path.join(config.DATA_DIR, _LOG_FILENAME)


def _ensure_loaded_locked() -> None:
    global _LOADED_PATH, _EVENTS
    path = _log_path()
    if path == _LOADED_PATH:
        return
    _LOADED_PATH = path
    raw = read_json(path, default=None)
    if isinstance(raw, dict) and isinstance(raw.get("events"), list):
        cleaned = [e for e in raw["events"] if isinstance(e, dict) and e.get("dev") and e.get("ts") is not None]
        _EVENTS = cleaned[-MAX_EVENTS:]
    elif isinstance(raw, list):
        cleaned = [e for e in raw if isinstance(e, dict) and e.get("dev") and e.get("ts") is not None]
        _EVENTS = cleaned[-MAX_EVENTS:]
    else:
        _EVENTS = []


def _persist_locked() -> None:
    path = _log_path()
    try:
        atomic_write_json(path, {"version": 1, "events": _EVENTS[-MAX_EVENTS:]})
    except (OSError, ValueError, TypeError):
        ignored("backend.services.drive_wake_log.persist")


def reset_state() -> None:
    """Clears in-memory state (used by unit tests)."""
    global _LOADED_PATH, _SEQ
    with _LOCK:
        _LAST_STANDBY.clear()
        _EVENTS.clear()
        _LOADED_PATH = None
        _SEQ = 0


def _is_own_container(name: str) -> bool:
    low = name.strip().lower().lstrip("/")
    return not low or low in _OWN_CONTAINERS or low.startswith("kiboto-")


def _to_float(val: Any) -> float:
    try:
        return float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _iter_containers(stats: dict[str, Any]) -> list[dict[str, Any]]:
    docker_block = stats.get("docker")
    if isinstance(docker_block, list):
        return [c for c in docker_block if isinstance(c, dict)]
    if isinstance(docker_block, dict):
        items = docker_block.get("containers")
        if isinstance(items, list):
            return [c for c in items if isinstance(c, dict)]
    return []


def _infer_passive_cause(stats_snapshot: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """Returns `(cause_label, cause_kind, detail)` purely from in-memory telemetry.

    Zero subprocesses, zero `/mnt` stats, zero disk reads.
    """
    from backend.state import Z_STATE

    stats = stats_snapshot if isinstance(stats_snapshot, dict) else None
    if stats is None:
        with Z_STATE.lock:
            raw = Z_STATE.cached_stats
            stats = dict(raw) if isinstance(raw, dict) else {}

    # 1. Non-Kiboto running container with highest block I/O or active CPU
    best_io_name = ""
    best_io_val = 0.0
    best_cpu_name = ""
    best_cpu_val = 0.0
    for c in _iter_containers(stats):
        state = str(c.get("state") or c.get("status") or "").lower()
        if state and "running" not in state and state != "up":
            continue
        name = str(c.get("name") or c.get("names") or "").strip().lstrip("/")
        if _is_own_container(name):
            continue
        io_score = (
            _to_float(c.get("block_read"))
            + _to_float(c.get("block_write"))
            + _to_float(c.get("blk_read"))
            + _to_float(c.get("blk_write"))
            + _to_float(c.get("disk_read_bytes"))
            + _to_float(c.get("disk_write_bytes"))
        )
        if io_score > best_io_val:
            best_io_val = io_score
            best_io_name = name
        cpu = _to_float(c.get("cpu") if c.get("cpu") is not None else c.get("cpu_pct"))
        if cpu > best_cpu_val:
            best_cpu_val = cpu
            best_cpu_name = name

    if best_io_name and best_io_val > 0.0:
        return best_io_name, "container", "active_block_io"
    if best_cpu_name and best_cpu_val >= 1.5:
        return best_cpu_name, "container", f"cpu_{round(best_cpu_val, 1)}pct"

    # 2. Cached active SMB/WebDAV sessions if already present in memory
    smb = stats.get("smb")
    if isinstance(smb, dict):
        sessions = smb.get("sessions")
        if isinstance(sessions, list) and sessions:
            first = sessions[0] if isinstance(sessions[0], dict) else {}
            user = str(first.get("user") or first.get("username") or "").strip()
            detail = f"user:{user}" if user else f"{len(sessions)}_sessions"
            return "SMB file sharing", "smb", detail
        if _to_float(smb.get("active_sessions")) > 0:
            return "SMB file sharing", "smb", "active_session"

    # 3. Active AI sync flag in memory
    ai_block = stats.get("ai")
    if getattr(Z_STATE, "ai_sync_running", False) or (isinstance(ai_block, dict) and ai_block.get("sync_running")):
        return "AI file indexing", "ai_sync", "indexing"

    # 4. Fallback
    return "Unknown / OS flush", "unknown", ""


def _enrich_drive_meta(disk: dict[str, Any]) -> tuple[str, str, str]:
    """Extracts `(name, bay, model)` passively from the disk dict and cached SMART verdicts."""
    from backend.state import Z_STATE

    dev = str(disk.get("dev") or "").strip()
    name = str(disk.get("name") or dev).strip()
    bay = str(disk.get("bay") or disk.get("slot") or disk.get("role") or "").strip()
    model = str(disk.get("model") or "").strip()
    if not model and dev:
        with Z_STATE.smart.lock:
            verdict = Z_STATE.smart.verdicts.get(dev)
        if isinstance(verdict, dict):
            ident = verdict.get("identity")
            if isinstance(ident, dict) and ident.get("model"):
                model = str(ident["model"]).strip()
    return name, bay, model


def observe_disks(
    disks: list[dict[str, Any]],
    *,
    stats_snapshot: dict[str, Any] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Passively observes already-collected disk entries and logs `standby -> active` wakeups.

    Returns the list of newly recorded wake events (empty most cycles).
    """
    if not isinstance(disks, list) or not disks:
        return []
    ts = float(time.time() if now is None else now)
    recorded: list[dict[str, Any]] = []
    cached_cause: tuple[str, str, str] | None = None

    with _LOCK:
        _ensure_loaded_locked()
        for disk in disks:
            if not isinstance(disk, dict):
                continue
            dev = str(disk.get("dev") or "").strip()
            if not dev:
                continue
            if disk.get("is_nvme") or dev.startswith("nvme"):
                continue
            is_standby = bool(disk.get("standby"))
            prev = _LAST_STANDBY.get(dev)
            _LAST_STANDBY[dev] = is_standby
            if prev is True and not is_standby:
                if cached_cause is None:
                    cached_cause = _infer_passive_cause(stats_snapshot)
                cause_label, cause_kind, detail = cached_cause
                name, bay, model = _enrich_drive_meta(disk)
                global _SEQ
                _SEQ += 1
                event = {
                    "id": f"wake-{int(ts * 1000)}-{_SEQ}",
                    "ts": ts,
                    "dev": dev,
                    "name": name,
                    "bay": bay,
                    "model": model,
                    "cause": cause_label,
                    "cause_kind": cause_kind,
                    "detail": detail,
                }
                _EVENTS.append(event)
                recorded.append(event)

        if recorded:
            if len(_EVENTS) > MAX_EVENTS:
                del _EVENTS[:-MAX_EVENTS]
            _persist_locked()

    return recorded


def _redact_event(ev: dict[str, Any], include_app_names: bool) -> dict[str, Any]:
    out = dict(ev)
    if not include_app_names and out.get("cause_kind") == "container":
        out["cause"] = "Background app"
        out["detail"] = ""
    return out


def get_wake_log(
    *,
    limit: int = 50,
    dev: str | None = None,
    include_app_names: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Returns recorded drive wakeup history and 24h summary without touching any disk."""
    ts_now = float(time.time() if now is None else now)
    cutoff_24h = ts_now - _SECONDS_24H
    dev_filter = str(dev or "").strip()

    with _LOCK:
        _ensure_loaded_locked()
        snapshot = list(_EVENTS)

    if dev_filter:
        snapshot = [e for e in snapshot if str(e.get("dev") or "") == dev_filter]

    redacted = [_redact_event(e, include_app_names) for e in snapshot]
    newest_first = list(reversed(redacted))
    capped = newest_first[: max(1, min(int(limit), MAX_EVENTS))]

    by_drive: Counter[str] = Counter()
    by_cause: Counter[str] = Counter()
    last_24h = 0
    for ev in redacted:
        ev_ts = _to_float(ev.get("ts"))
        if ev_ts >= cutoff_24h:
            last_24h += 1
            by_drive[str(ev.get("dev") or "")] += 1
            by_cause[str(ev.get("cause") or "Unknown / OS flush")] += 1

    return {
        "events": capped,
        "total": len(redacted),
        "max_events": MAX_EVENTS,
        "summary": {
            "last_24h": last_24h,
            "by_drive": dict(by_drive),
            "top_causes": [{"cause": c, "count": n} for c, n in by_cause.most_common(5)],
        },
    }
