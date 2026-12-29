"""Kiboto OS: puts the machine's own screen in place, or takes it away (root: the host door at each
start of Kiboto). kiboto-screen.service draws it as a user of its own, kiboto-screen; its timer starts
it at the machine's start and its udev rule when a screen is plugged in.

The console it reads keys from is that user's while it runs, never the web process's.

With it comes Help and repair (help_program.py) on the sixth console: a unit the login manager starts by its
name, and its start script, which lies outside the versions so that it works where the one in use is broken.

Only on a machine installed from Kiboto's own image, and not where something else has the screen: a
desktop, or Kiboto's front panel (one picture device, one owner)."""

from __future__ import annotations

import os
from collections.abc import Callable

from backend import runtime
from backend.config import logger
from backend.fsutil import atomic_write_text
from backend.services import boot_look, udev_rules, web_user

UNIT_DIR = "/etc/systemd/system"
RULES_DIR = "/etc/udev/rules.d"
UNIT, TIMER = "kiboto-screen.service", "kiboto-screen.timer"
RULE = "70-kiboto-screen.rules"
HELP, HELP_START = "autovt@tty6.service", "kiboto-help.sh"
HELP_DIR = "/usr/lib/kiboto"  # the script is help.sh there: the unit names it
DOOR_DIR = "/var/lib/kiboto-door"  # root's own records; the unit can write in it but not make it
HELP_PROGRAM = "backend/services/help_program.py"
START = "kiboto-screen.sh"
DESKTOP = "display-manager.service"  # the link Debian makes for whichever sign-in screen a desktop brings
TTY = "/dev/tty1"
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
        HELP_START: os.path.join(HELP_DIR, "help.sh"),
        HELP: os.path.join(UNIT_DIR, HELP),
    }


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _masked(path: str) -> bool:
    """The machine's administrator turned this unit off for good (a link to /dev/null): it stays off."""
    return os.path.islink(path) and os.path.realpath(path) == os.devnull


def _take_console_back(run: Run) -> bool:
    """The first console goes back to root where it still is the web user's: the screen of an older version
    of Kiboto ran as that user, and systemd gives a console to who runs on it. That screen is stopped (its
    unit then puts the login prompt there, and what had the console open loses it); True when it was so."""
    uid = web_user._web_uid()
    try:
        if uid is None or os.stat(TTY).st_uid != uid:
            return False
        run(["systemctl", "stop", UNIT])
        if os.stat(TTY).st_uid == uid:
            os.chown(TTY, 0, -1)
    except OSError as e:
        logger.warning("[Door] the first console could not be looked at: %s", e)
        return False
    logger.warning("[Door] the machine's own screen runs as a user of its own now (%s)", web_user.SCREEN_USER)
    return True


def keep_current(rel: str, run: Run | None = None, user: Callable[[], str] | None = None) -> str:
    """The release's files where they differ, and the screen started where it may be: "written", "kept",
    "removed" or "" (not a machine for it, or its user could not be made: the login prompt stays)."""
    run = run or udev_rules._run
    want = {name: _text(os.path.join(rel, "packaging", name)) for name in _places()}
    if not all(want.values()) or not for_this_machine():
        return "removed" if remove(run) else ""
    why = (user or web_user.ensure_screen_user)()
    if why:
        logger.warning("[Door] no screen of the machine's own: %s", why)
        return "removed" if remove(run) else ""
    new = not os.path.lexists(_places()[TIMER])
    changed = [name for name, path in _places().items() if _text(path) != want[name] and not _masked(path)]
    os.makedirs(HELP_DIR, mode=0o755, exist_ok=True)
    os.makedirs(DOOR_DIR, mode=0o700, exist_ok=True)
    for name in changed:
        atomic_write_text(_places()[name], want[name], mode=0o644)
    if changed:
        run(["systemctl", "daemon-reload"])
        run(["udevadm", "control", "--reload"])
        run(["systemctl", "reset-failed", UNIT])  # given up in an older version: this one may try again
        if new:  # turned off by the machine's administrator, it stays off
            run(["systemctl", "enable", "-q", TIMER])
        logger.info("[Door] the machine's own screen is in place: %s", ", ".join(changed))
    _take_console_back(run)
    run(["/bin/sh", os.path.join(rel, "packaging", START), "door"])
    return "written" if changed else "kept"


def remove(run: Run | None = None) -> bool:
    """The screen gone and the login prompt back on the first console. False when it was not there."""
    run = run or udev_rules._run
    there = [p for p in _places().values() if os.path.lexists(p) and not _masked(p)]
    if not there:
        return False
    run(["systemctl", "disable", "-q", "--now", TIMER])
    run(["systemctl", "stop", HELP])
    run(["systemctl", "stop", UNIT])  # its unit brings the prompt back
    _take_console_back(run)
    for path in there:
        os.unlink(path)
    run(["systemctl", "daemon-reload"])
    run(["udevadm", "control", "--reload"])
    logger.info("[Door] the machine's own screen was taken away; the login prompt is on the first console")
    return True


def help_goes(rel: str, run: Callable[..., object]) -> bool:
    """The switch to a version (native_update, root): one without Help and repair does not know its files, so
    they go here, and the sixth console has its login prompt again. True when they were there."""
    ours = [_places()[HELP], _places()[HELP_START]]
    there = [p for p in ours if os.path.lexists(p) and not _masked(p)]
    if not there or os.path.exists(os.path.join(rel, HELP_PROGRAM)):
        return False
    run(["systemctl", "stop", HELP])
    for path in there:
        os.unlink(path)
    run(["systemctl", "daemon-reload"])
    logger.info("[Update] Help and repair was taken away: %s does not have it", os.path.basename(rel))
    return True
