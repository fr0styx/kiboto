"""OpenZFS pool command history (`zpool history`) and kernel event log (`zpool events`).

Read-only, on-demand inspection for any unlocked OpenZFS pool across Companion, plain Linux,
and Kiboto OS. Never polled on idle/page-load paths.
"""

import re
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_HIST_LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}\.\d{2}:\d{2}:\d{2})\s+(.+)$")
_EVENT_LINE_RE = re.compile(r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{4}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(.+)$")
_WARN_TOKENS = ("ereport.", "checksum", "io_failure", "vdev_remove", "vdev_check", "statechange", "fault", "degraded")


def parse_history(raw: str, limit: int = 80) -> list[dict[str, str]]:
    """Parses `zpool history <pool>` output newest-first, capped to `limit` entries."""
    cap = max(1, min(200, int(limit)))
    entries: list[dict[str, str]] = []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("History for "):
            continue
        m = _HIST_LINE_RE.match(stripped)
        if not m:
            continue
        entries.append({"timestamp": m.group(1), "command": m.group(2).strip()})
    entries.reverse()
    return entries[:cap]


def parse_events(raw: str, limit: int = 50) -> tuple[list[dict[str, str]], int]:
    """Parses `zpool events` output newest-first and counts warning/error kernel events."""
    cap = max(1, min(200, int(limit)))
    events: list[dict[str, str]] = []
    warn_count = 0
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("TIME ") or stripped.startswith("---"):
            continue
        m = _EVENT_LINE_RE.match(stripped)
        if m:
            ts, cls = m.group(1).strip(), m.group(2).strip()
        else:
            parts = stripped.split(None, 1)
            if len(parts) < 2:
                continue
            ts, cls = parts[0], parts[1].strip()
        low = cls.lower()
        sev = "warning" if any(tok in low for tok in _WARN_TOKENS) else "info"
        if sev == "warning":
            warn_count += 1
        events.append({"timestamp": ts, "event_class": cls, "severity": sev})
    events.reverse()
    return events[:cap], warn_count


def get_history_here(pool_id: str, limit: int = 80, do: Run | None = None) -> dict[str, Any]:
    """Reads recent `zpool history` commands and `zpool events` for an OpenZFS pool."""
    pool_rules.pool_id(pool_id)
    cap = max(1, min(200, int(limit)))
    do = do or machine_key.run

    code, hout, herr = do(["zpool", "history", pool_id])
    if code != 0:
        msg = (herr or hout or f"ZFS pool {pool_id} not found.").strip()
        if "no such pool" in msg.lower() or "cannot open" in msg.lower():
            raise LookupError(msg)
        raise RuntimeError(msg)

    commands = parse_history(hout, limit=cap)

    code2, eout, _ = do(["zpool", "events"])
    events, warn_count = parse_events(eout if code2 == 0 else "", limit=min(cap, 100))

    return {
        "pool_id": pool_id,
        "command_count": len(commands),
        "commands": commands,
        "event_count": len(events),
        "error_event_count": warn_count,
        "events": events,
    }


def get_history(pool_id: str, limit: int = 80) -> dict[str, Any]:
    """`zpool history` and `zpool events` need root: through the host door where it runs (ADR 0006)."""
    from backend import door

    try:
        return dict(door.via("storage.zfs_history", get_history_here, pool_id=pool_id, limit=int(limit)))
    except door.DoorError as e:
        if e.kind == "lookup":  # no such pool: a 404, as here
            raise LookupError(str(e)) from None
        raise
