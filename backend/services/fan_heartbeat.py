"""Compatibility re-export of core backend.fan_heartbeat (Batch 5.4 upward-import cleanup)."""

import sys as _sys

from backend import fan_heartbeat as _core
from backend.fan_heartbeat import BEAT_EVERY, beat, heartbeat_path, legacy_path

__all__ = ["BEAT_EVERY", "beat", "heartbeat_path", "legacy_path"]
_sys.modules[__name__] = _core
