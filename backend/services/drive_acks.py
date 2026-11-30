"""Compatibility alias for core backend.drive_acks."""

import sys as _sys

import backend.drive_acks as _core
from backend.drive_acks import (
    ACKABLE,
    ACKS_FILE,
    MAX_PER_DRIVE,
    acknowledge,
    acks_for,
    all_acks,
    apply_acks,
    fingerprint,
    forget,
)

__all__ = [
    "ACKABLE",
    "ACKS_FILE",
    "MAX_PER_DRIVE",
    "acknowledge",
    "acks_for",
    "all_acks",
    "apply_acks",
    "fingerprint",
    "forget",
]

_sys.modules[__name__] = _core
