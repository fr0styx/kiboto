"""Compatibility alias for core backend.mfa_policy."""

import sys as _sys

import backend.mfa_policy as _core
from backend.mfa_policy import (
    CACHE_SECS,
    POLICY_FILE,
    SECOND_STEPS,
    account_needs_setup,
    forget,
    required_roles,
    set_required_roles,
    setup_pending,
)

__all__ = [
    "CACHE_SECS",
    "POLICY_FILE",
    "SECOND_STEPS",
    "account_needs_setup",
    "forget",
    "required_roles",
    "set_required_roles",
    "setup_pending",
]

_sys.modules[__name__] = _core
