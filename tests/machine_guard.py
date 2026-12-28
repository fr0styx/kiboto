"""What the test setup refuses to run on the machine the tests run on (conftest._never_the_real_machine)."""

import os
import tempfile

POWER_COMMANDS = {"poweroff", "reboot", "halt", "shutdown", "powerdown", "kexec"}
SLEEPS = {"suspend", "hibernate"}


def powers_off(argv) -> bool:
    """Whether a command line would switch off or restart the machine it runs on."""
    import shlex

    try:
        parts = shlex.split(argv) if isinstance(argv, str) else [str(a) for a in argv]
    except (TypeError, ValueError):
        return False
    if not parts:
        return False
    name = os.path.basename(parts[0])
    if name in POWER_COMMANDS:
        # Bare names use PATH even when the checkout happens to be inside the temp directory.
        if not os.path.isabs(parts[0]):
            return True
        return not os.path.realpath(parts[0]).startswith(os.path.realpath(tempfile.gettempdir()) + os.sep)
    if name in ("systemctl", "loginctl", "busctl"):
        # the units that do the same: systemctl start poweroff.target, reboot.target…
        return any(p.removesuffix(".target").removesuffix(".service") in POWER_COMMANDS | SLEEPS for p in parts[1:])
    return False
