"""Virtual and light machines around a restart at night (Kiboto OS): shut down cleanly before it, and
started again.

Never by force. "Restart now" turns a machine off that does not stop in its time; nobody is there at
night to see that, so here one that does not stop means no restart, and the ones that did are started
again. One that stops too late after all is started again too.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from backend import door
from backend.config import logger
from backend.services import lxc_machines, night_state, vm_household, vm_qemu

Machines = dict[str, list[dict[str, Any]]]  # {"vms": [{"id", "name"}], "light": [{"name", "autostart"}]}
FAILS = (OSError, ValueError, RuntimeError, LookupError)
AT_ONCE = 4  # as many light machines as the root service stops at the same time (host_door)
LOOK_EVERY = 5.0


def _vms() -> list[dict[str, Any]]:
    return [
        {"id": str(vm["id"]), "name": str(vm.get("name") or vm["id"])}
        for vm in vm_qemu._load_vms()
        if vm.get("id") and vm.get("state") in vm_qemu.ALIVE_STATES and vm_qemu._is_qemu_process_alive(vm["id"])
    ]


def _light() -> list[dict[str, Any]]:
    try:
        lxc_machines.usable()
    except lxc_machines.Unavailable as e:
        if e.why == "not_here":
            return []  # turned off, some may run all the same
    return [
        {"name": str(c["name"]), "autostart": bool(c.get("autostart")), "wait": int(c.get("stop_timeout") or 60)}
        for c in lxc_machines.containers()
        if c.get("state") == "running"
    ]


def running() -> Machines:
    """What runs now. Raises when the light machines could not be listed: they would be cut off unseen."""
    return {"vms": _vms(), "light": _light()}


def count(machines: Machines) -> int:
    return len(machines["vms"]) + len(machines["light"])


def saved(machines: Machines) -> bool:
    """Whether they are saved as they are instead of shut down (the machines' own setting; virtual ones only)."""
    return bool(machines["vms"]) and not machines["light"] and vm_household.saves_at_shutdown()


def _pause() -> None:
    time.sleep(LOOK_EVERY)


def _ask_light(machine: dict[str, Any]) -> None:
    """Asks one light machine to shut down and waits for its time. However it ends, the caller looks."""
    until = time.monotonic() + machine["wait"] + LOOK_EVERY
    try:
        lxc_machines.stop(machine["name"], False)
    except door.DoorLost:  # its own time is longer than the root service's answer may take
        while time.monotonic() < until and any(c["name"] == machine["name"] for c in _light()):
            _pause()
    except FAILS as e:
        logger.warning("[Night restart] %s did not shut down: %s", machine["name"], e)


def shut_down(machines: Machines) -> Machines:
    """Asks every machine to shut down and waits for each one's own time. Returns the ones still running;
    when a virtual one is, the light ones were not asked."""
    vm_qemu.shut_down_all(turn_off=False)
    left = {"vms": _vms(), "light": []}
    if left["vms"]:
        return left
    if machines["light"]:
        with ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="NightStop") as pool:
            list(pool.map(_ask_light, machines["light"]))
    return running()


def wait_of(machines: Machines) -> int:
    """How many seconds the first machine still running had."""
    return int(vm_household.shutdown_wait()) if machines["vms"] else int(machines["light"][0]["wait"])


def start_again(machines: Machines, start_vm: Callable[[str], str] | None) -> Machines:
    """Starts those that stopped. Returns the light ones that did not start: their storage may not be there
    yet, so the caller may try again. A virtual one that does not start says so itself (start_vm).
    Without start_vm the virtual ones are left to Kiboto's own start, which brings back what it stopped."""
    alive = {vm["id"] for vm in _vms()}
    for vm in machines["vms"]:
        if start_vm is not None and vm["id"] not in alive:
            start_vm(vm["id"])
    failed = []
    up = {c["name"] for c in _light()} if machines["light"] else set()
    for c in machines["light"]:
        if c["name"] in up:
            continue
        try:
            lxc_machines.start(c["name"])
        except FAILS as e:
            logger.warning("[Night restart] %s did not start again: %s", c["name"], e)
            failed.append(c)
    return {"vms": [], "light": failed}


def still_running(machines: Machines) -> Machines:
    """Those of `machines` that run now."""
    now = running()
    vms, light = {vm["id"] for vm in now["vms"]}, {c["name"] for c in now["light"]}
    return {
        "vms": [vm for vm in machines["vms"] if vm["id"] in vms],
        "light": [c for c in machines["light"] if c["name"] in light],
    }


def without(machines: Machines, others: Machines) -> Machines:
    ids, names = {vm["id"] for vm in others["vms"]}, {c["name"] for c in others["light"]}
    return {
        "vms": [vm for vm in machines["vms"] if vm["id"] not in ids],
        "light": [c for c in machines["light"] if c["name"] not in names],
    }


def in_a_persons_hands(*, vm: str = "", light: str = "") -> None:
    """Somebody used this machine's power buttons: how it ends is theirs now. Without this, a machine that
    ignored the night's request and was then turned off by hand was started again a minute later, and a
    virtual one once more at the next start of the NAS."""
    if vm and night_state.drop_late("vms", "id", vm):
        vm_qemu.save_fields(vm, {}, ("start_again",))
    if light:
        night_state.drop_late("light", "name", light)


def leave_running(machines: Machines) -> None:
    """Those that never stopped just run on: no longer "shutting down", and not to be started again."""
    for vm in machines["vms"]:
        vm_qemu.save_fields(vm["id"], {"state": "running"}, ("shutdown_asked_at", "start_again"))
