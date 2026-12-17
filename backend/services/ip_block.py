"""Compatibility alias for core backend.ip_block."""

import sys as _sys

import backend.ip_block as _core
from backend.ip_block import (
    APP_NETWORK_SECS,
    FAIL_BLOCK_S,
    FAIL_LIMIT,
    FAIL_WINDOW_S,
    MAX_ALLOWLIST,
    POLICY_STORE,
    RECHECK_S,
    STORE,
    IpPolicyError,
    add_allowlist,
    block,
    get_policy,
    is_blocked,
    list_allowlist,
    list_blocks,
    normalize_cidr,
    on_block_change,
    record_auth_failure,
    remove_allowlist,
    unblock,
    update_policy,
)

__all__ = [
    "APP_NETWORK_SECS",
    "FAIL_BLOCK_S",
    "FAIL_LIMIT",
    "FAIL_WINDOW_S",
    "IpPolicyError",
    "MAX_ALLOWLIST",
    "POLICY_STORE",
    "RECHECK_S",
    "STORE",
    "add_allowlist",
    "block",
    "get_policy",
    "is_blocked",
    "list_allowlist",
    "list_blocks",
    "normalize_cidr",
    "on_block_change",
    "record_auth_failure",
    "remove_allowlist",
    "unblock",
    "update_policy",
]

_sys.modules[__name__] = _core
