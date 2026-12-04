"""Golden files (tests/golden/) are recorded in the Linux test image, where the gate and CI run them.

On another system the recording comes out wrong: macOS has no /mnt or /boot, its temp folders live under
/private and the drive-sleep checks treat them as asleep, so a file-API recording made there differs in
hundreds of lines from what Linux answers."""

import sys

import pytest


def refuse_recording_off_linux() -> None:
    """Stops a KIBOTO_UPDATE_GOLDEN=1 run anywhere but Linux, before it writes anything."""
    if not sys.platform.startswith("linux"):
        pytest.fail(
            f"Golden files are recorded in the Linux test image (kiboto:test), not on {sys.platform}: "
            "paths, mounts and drive checks differ here and the recording would be wrong (AGENTS.md §4.3)."
        )
