"""Compatibility alias for core backend.ip_block."""

import sys as _sys

import backend.ip_block as _core
from backend.ip_block import (
    APP_NETWORK_SECS,
    FAIL_BLOCK_S,
    FAIL_LIMIT,
    FAIL_WINDOW_S,
    RECHECK_S,
    STORE,
    block,
    is_blocked,
    list_blocks,
    on_block_change,
    record_auth_failure,
    unblock,
)

__all__ = [
    "APP_NETWORK_SECS",
    "FAIL_BLOCK_S",
    "FAIL_LIMIT",
    "FAIL_WINDOW_S",
    "RECHECK_S",
    "STORE",
    "block",
    "is_blocked",
    "list_blocks",
    "on_block_change",
    "record_auth_failure",
    "unblock",
]

_sys.modules[__name__] = _core
