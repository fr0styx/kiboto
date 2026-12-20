"""The household's settings for every virtual machine (the Virtual Machines Settings page).

One small file holds what used to have no home: how much memory the NAS keeps for itself, the
network a new machine gets, "don't start any machines" for maintenance, how long machines get to
shut down before the NAS turns them off, and what a new machine starts with (copy and paste, a
backup plan, automatic snapshots). Every default leaves things as they were before the page had
these settings: an automatic memory reserve, the private network, machines start as each is set,
120 seconds to shut down, and nothing added to a new machine.

Who may make machines is a switch of its own (makers: administrators, or adults too; backend/
vm_makers.py reads it at sign-in), so nobody's role changes. Show advanced adds the processor
threads kept for the NAS (0: automatic, machines may use every thread, as before), and the screen
scaling and keyboard layout NEW machines get; a machine made earlier keeps its own.

When the NAS shuts down, machines are shut down (the default) or, with shutdown_mode "save", saved
as they are and started where they were (vm_qemu.shut_down_all). disks_place and images_place are
where NEW machines' disks and new disc images go ("": where they always went); the machines made
before move only when a person moves them (vm_move).

"Light machines (containers)" (containers) offers LXC containers beside machines; off by default,
and only where they can run (lxc_probe: Kiboto OS, or a Companion set up for them).

Nothing here restarts the NAS or reads a pool: the file lives in Kiboto's data folder.
"""

from __future__ import annotations

import os
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, locked_json, read_json

PATH = os.path.join(DATA_DIR, "vm_household.json")
NETWORKS = ("private", "home")
MEMORY_MODES = ("auto", "fixed")
WAITS = (60, 120, 180, 300, 600)  # "Then turn off after": seconds a machine gets to shut down
MEMORY_GB = (1.0, 1024.0)
SNAPSHOTS = {"cadence": "daily", "keep": 3}  # what "Automatic snapshots" gives a new machine
MAKERS = ("admins", "adults")
SCALES = ("fit", "actual")
# "": the layout of the person's own language, as before; else the console's key maps (console-extras.js)
KEYBOARDS = ("", "en-us", "en-gb", "de", "de-ch", "fr", "es", "it", "nl", "pt", "sv")
CPU_KEPT = (0, 64)
SHUTDOWN_MODES = ("shutdown", "save")
DEFAULTS: dict[str, Any] = {
    "memory": "auto",
    "memory_gb": 0.0,
    "network": "private",
    "start_none": False,
    "shutdown_wait_s": 120,
    "clipboard": False,
    "backup_plan": "",
    "auto_snapshots": False,
    "makers": "admins",
    "cpu_kept": 0,
    "screen_scale": "fit",
    "keyboard_layout": "",
    "shutdown_mode": "shutdown",
    "disks_place": "",
    "images_place": "",
    "containers": False,  # light machines (LXC containers): offered only where lxc_probe says they can run
}
_CHOICES: dict[str, tuple[tuple[Any, ...], str]] = {
    "memory": (MEMORY_MODES, "Memory is automatic or a fixed amount."),
    "network": (NETWORKS, "New machines join the private network or the home network."),
    "makers": (MAKERS, "Machines are made by administrators, or by adults too."),
    "screen_scale": (SCALES, "New machines' screens fit the window or show at actual size."),
    "keyboard_layout": (KEYBOARDS, "Pick a keyboard layout the screen can type in."),
    "shutdown_mode": (SHUTDOWN_MODES, "Machines are shut down or saved as they are."),
}


class Refused(ValueError):
    """A value the page may not set; the message says why."""


def read() -> dict[str, Any]:
    """The settings, each one checked: a value that can't be used reads as its default."""
    raw = read_json(PATH, {})
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for key, value in raw.items():
        if key in DEFAULTS:
            try:
                out[key] = _checked(key, value)
            except Refused:
                continue
    return out


def _checked(key: str, value: Any) -> Any:
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise Refused(f"{key} is on or off.")
        return value
    if key in _CHOICES:
        allowed, why = _CHOICES[key]
        if not isinstance(value, str) or value not in allowed:
            raise Refused(why)
        return value
    if key == "cpu_kept":
        if isinstance(value, bool) or not isinstance(value, int) or not CPU_KEPT[0] <= value <= CPU_KEPT[1]:
            raise Refused(f"The NAS keeps from {CPU_KEPT[0]} (automatic) to {CPU_KEPT[1]} processor threads.")
        return value
    if key == "memory_gb":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Refused("The memory the NAS keeps is a number of GB.")
        if not MEMORY_GB[0] <= float(value) <= MEMORY_GB[1]:
            raise Refused(f"The memory the NAS keeps is from {MEMORY_GB[0]:g} to {MEMORY_GB[1]:g} GB.")
        return round(float(value), 1)
    if key in ("disks_place", "images_place"):
        # a folder (the route offers only those on a pool here), or "" for where they always went
        ok = isinstance(value, str) and (value == "" or (value.startswith("/") and len(value) < 1024))
        if not ok or (value and (os.path.normpath(value) != value or "\x00" in value)):
            raise Refused("Pick a place for machines on a pool.")
        return value
    if key == "shutdown_wait_s":
        if value not in WAITS or isinstance(value, bool):
            raise Refused("Machines get 60, 120, 180, 300 or 600 seconds to shut down.")
        return int(value)
    # backup_plan: a plan's id, or "" for none
    if not isinstance(value, str) or (value and (len(value) != 12 or not value.isalnum())):
        raise Refused("Pick a backup plan, or none.")
    return value


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Keeps the changes given (unknown names are refused), and returns every setting."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise Refused(f"Unknown setting: {', '.join(unknown)}.")
    clean = {k: _checked(k, v) for k, v in changes.items()}
    if clean.get("memory") == "fixed" and not (clean.get("memory_gb") or read()["memory_gb"]):
        raise Refused("Say how much memory the NAS keeps.")
    with locked_json(PATH):
        stored = read_json(PATH, {})
        stored = stored if isinstance(stored, dict) else {}
        stored.update(clean)
        atomic_write_json(PATH, stored)
    return read()


def kept_gb(total_gb: float) -> float | None:
    """The memory the NAS keeps when it is a fixed amount (never all of it: 1 GB always stays for
    the machines' own overhead), or None for the automatic reserve."""
    s = read()
    if s["memory"] != "fixed" or not s["memory_gb"]:
        return None
    return round(max(MEMORY_GB[0], min(float(s["memory_gb"]), max(MEMORY_GB[0], total_gb - 1.0))), 2)


def wants_home() -> bool:
    """New machines join the home network unless the person chooses another."""
    return read()["network"] == "home"


def start_none() -> bool:
    """ "Don't start any machines": for maintenance, no machine starts with the NAS."""
    return bool(read()["start_none"])


def shutdown_wait() -> int:
    return int(read()["shutdown_wait_s"])


def cpu_kept() -> int:
    """Processor threads kept for the NAS (0: automatic, machines may use them all)."""
    return int(read()["cpu_kept"])


def machine_threads(host_threads: int) -> list[int]:
    """The threads a machine without its own choice runs on: every one after those the NAS keeps,
    or [] (no limit) when the NAS keeps none or would keep them all."""
    kept = cpu_kept()
    if kept <= 0 or kept >= host_threads:
        return []
    return list(range(kept, host_threads))


def saves_at_shutdown() -> bool:
    """Machines are saved as they are when the NAS shuts down (off by default)."""
    return read()["shutdown_mode"] == "save"


def for_new_screen() -> dict[str, str]:
    """What a new machine's screen starts with: its scaling, and its keyboard layout when one is set."""
    s = read()
    out = {"screen_scale": s["screen_scale"]}
    if s["keyboard_layout"]:
        out["keyboard_layout"] = s["keyboard_layout"]
    return out
