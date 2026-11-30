"""Compatibility alias for core backend.drive_notes."""

import sys as _sys

import backend.drive_notes as _core
from backend.drive_notes import (
    MAX_DRIVES,
    NOTE_MAX,
    NOTES_FILE,
    SERIAL_RE,
    BadNotes,
    all_notes,
    clean_note,
    save,
    temp_limit_for,
    temp_limits_for_devs,
)

__all__ = [
    "BadNotes",
    "MAX_DRIVES",
    "NOTES_FILE",
    "NOTE_MAX",
    "SERIAL_RE",
    "all_notes",
    "clean_note",
    "save",
    "temp_limit_for",
    "temp_limits_for_devs",
]

_sys.modules[__name__] = _core
