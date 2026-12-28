"""Kiboto OS: puts the machine's own screen in place, or takes it away (root: the host door at each
start of Kiboto). kiboto-screen.service draws it as the user kiboto; its timer starts it at the
machine's start and its udev rule when a screen is plugged in.

Only on a machine installed from Kiboto's own image, and not where something else has the screen: a
desktop, or Kiboto's front panel (one picture device, one owner)."""

from __future__ import annotations

import os
from collections.abc import Callable

from backend import runtime
from backend.config import logger
from backend.services import boot_look, udev_rules

UNIT_DIR = "/etc/systemd/system"
RULES_DIR = "/etc/udev/rules.d"
UNIT, TIMER = "kiboto-screen.service", "kiboto-screen.timer"
RULE = "70-kiboto-screen.rules"
START = "kiboto-screen.sh"
DESKTOP = "display-manager.service"  # the link Debian makes for whichever sign-in screen a desktop brings
Run = Callable[[list[str]], object]


def for_this_machine() -> bool:
    from backend.hardware.screen import is_auxiliary_lcd_present

    if not runtime.managed_host() or not os.path.exists(boot_look.FROM_IMAGE):
        return False
    return not os.path.lexists(os.path.join(UNIT_DIR, DESKTOP)) and not is_auxiliary_lcd_present()


def _places() -> dict[str, str]:
    return {
        UNIT: os.path.join(UNIT_DIR, UNIT),
        TIMER: os.path.join(UNIT_DIR, TIMER),
        RULE: os.path.join(RULES_DIR, RULE),
    }


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def keep_current(rel: str, run: Run | None = None) -> str:
    """The release's files where they differ, and the screen started where it may be: "written", "kept",
    "removed" or "" (not a machine for it)."""
    run = run or udev_rules._run
    want = {name: _text(os.path.join(rel, "packaging", name)) for name in _places()}
    if not all(want.values()) or not for_this_machine():
        return "removed" if remove(run) else ""
    new = not os.path.lexists(_places()[TIMER])
    changed = [name for name, path in _places().items() if _text(path) != want[name]]
    for name in changed:
        _put(_places()[name], want[name])
    if changed:
        run(["systemctl", "daemon-reload"])
        run(["udevadm", "control", "--reload"])
        run(["systemctl", "reset-failed", UNIT])  # given up in an older version: this one may try again
        if new:  # turned off by the machine's administrator, it stays off
            run(["systemctl", "enable", "-q", TIMER])
        logger.info("[Door] the machine's own screen is in place: %s", ", ".join(changed))
    run(["/bin/sh", os.path.join(rel, "packaging", START), "door"])
    return "written" if changed else "kept"


def _put(path: str, text: str) -> None:
    part = path + ".new"
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(part, 0o644)
    os.replace(part, path)


def remove(run: Run | None = None) -> bool:
    """The screen gone and the login prompt back on the first console. False when it was not there."""
    run = run or udev_rules._run
    there = [p for p in _places().values() if os.path.lexists(p)]
    if not there:
        return False
    run(["systemctl", "disable", "-q", "--now", TIMER])
    run(["systemctl", "stop", UNIT])  # its unit brings the prompt back
    for path in there:
        os.unlink(path)
    run(["systemctl", "daemon-reload"])
    run(["udevadm", "control", "--reload"])
    logger.info("[Door] the machine's own screen was taken away; the login prompt is on the first console")
    return True
