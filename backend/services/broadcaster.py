"""Compatibility alias for core backend.broadcaster."""

import sys as _sys

import backend.broadcaster as _core
from backend.broadcaster import StatsBroadcaster, broadcaster

__all__ = ["StatsBroadcaster", "broadcaster"]

_sys.modules[__name__] = _core
