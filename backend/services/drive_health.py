"""Compatibility alias for core backend.drive_health."""

import sys as _sys

import backend.drive_health as _core
from backend.drive_health import (
    BACKUP,
    COUNTERS,
    HOURS_PER_YEAR,
    IDENTITY_KEYS,
    LABELS,
    OLD_HDD_HOURS,
    ORDER,
    TEST_STALE_DAYS,
    TREND_DAYS,
    assess,
    attribute_rows,
    findings_for,
    from_history,
    growth,
    history_view,
    identity,
    life_outlook,
    read_smartctl,
    summarize,
    temp_limits,
    usual_limits,
)

__all__ = [
    "BACKUP",
    "COUNTERS",
    "HOURS_PER_YEAR",
    "IDENTITY_KEYS",
    "LABELS",
    "OLD_HDD_HOURS",
    "ORDER",
    "TEST_STALE_DAYS",
    "TREND_DAYS",
    "assess",
    "attribute_rows",
    "findings_for",
    "from_history",
    "growth",
    "history_view",
    "identity",
    "life_outlook",
    "read_smartctl",
    "summarize",
    "temp_limits",
    "usual_limits",
]

_sys.modules[__name__] = _core
