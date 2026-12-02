"""Regression tests for Batch 1.1: Setup Wizard SEC-23 allowlist."""

from __future__ import annotations

from backend import auth


def test_password_change_allowlist_includes_setup_step1_readonly_routes():
    assert ("GET", "/api/system/identity") in auth._PASSWORD_CHANGE_ALLOWED
    assert ("GET", "/api/system/machine") in auth._PASSWORD_CHANGE_ALLOWED
    # Mutating routes remain strictly blocked while password change is pending
    assert ("PUT", "/api/system/identity") not in auth._PASSWORD_CHANGE_ALLOWED
    assert ("PUT", "/api/system/machine") not in auth._PASSWORD_CHANGE_ALLOWED
    assert ("POST", "/api/storage/pools") not in auth._PASSWORD_CHANGE_ALLOWED
