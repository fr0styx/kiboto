"""A clean restart of a virtual machine, the way a person restarts a computer.

With the guest tools running inside, the system is asked to reboot itself (guest-shutdown, mode
reboot): it closes its programs, the machine's process keeps running, and the guest tools answer
again once it is back. Without them, or when the system does not take that request within
AGENT_WAIT seconds, its power button is pressed (ACPI): the system shuts down, the process ends, and
Kiboto starts the machine again through the usual start. Either way Kiboto waits RESTART_GRACE
seconds (vm_store) at most; after that the page offers "Force restart" (the reset button), and
nothing here ends the machine by itself.

The wait runs as a task of the web process and is kept in vm_store.RESTARTING (memory only). Any
other power action (Force restart, Turn off now, Shut down, Start) ends the wait: the task checks its
token before each step, so it never starts a machine someone has turned off meanwhile.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.config import logger
from backend.services import vm_guest, vm_qemu, vm_store

AGENT_WAIT = 20.0  # seconds the guest tools get to go away after the reboot request
POLL = 2.0
_TASKS: dict[str, asyncio.Task[str]] = {}  # vm_id -> its running wait (kept so it is not collected)


def agent_answers(vm_id: str) -> bool:
    """True when the guest tools inside answer right now."""
    return "return" in vm_guest.qga_command(vm_id, "guest-ping", 1.0)


def ask_agent_reboot(vm_id: str) -> bool:
    """Asks the system inside to reboot itself. The guest tools send no answer when they take it,
    so only "no guest tools at all" counts as refused."""
    res = vm_guest.qga_command(vm_id, "guest-shutdown", 2.0, {"mode": "reboot"})
    return "socket not found" not in str(res.get("error") or "")


def current(vm_id: str, token: str) -> bool:
    """True while this restart is still the one asked for (no other power action came since)."""
    return (vm_store.RESTARTING.get(vm_id) or {}).get("token") == token


def end(vm_id: str) -> None:
    """Ends any wait for the machine (another power action came, or the restart finished)."""
    vm_store.RESTARTING.pop(vm_id, None)
    task = _TASKS.pop(vm_id, None)
    if task is not None and not task.done() and task is not _this_task():
        task.cancel()


def _this_task() -> asyncio.Task[Any] | None:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


def _mark(vm_id: str, token: str, **fields: Any) -> None:
    wait = vm_store.RESTARTING.get(vm_id)
    if wait and wait.get("token") == token:
        wait.update(fields)


async def _agent_way(vm_id: str, token: str, deadline: float, sleep, clock) -> str:
    """ "back" once the guest tools went away and answered again, "late" at the deadline, "power"
    when they never went away (the request was not taken): the power button is tried then."""
    if not await asyncio.to_thread(ask_agent_reboot, vm_id):
        return "power"
    went = False
    gone_by = clock() + AGENT_WAIT
    while clock() < deadline:
        await sleep(POLL)
        if not current(vm_id, token):
            return "gone"
        up = await asyncio.to_thread(agent_answers, vm_id)
        if not up:
            went = True
        elif went:
            return "back"
        elif clock() >= gone_by:
            return "power"
    return "late"


async def _power_way(vm_id: str, token: str, deadline: float, start: Callable[[], Awaitable[Any]], sleep, clock) -> str:
    """Presses the power button, waits for the process to end, and starts the machine again."""
    vm_store._STOP_ASKED.add(vm_id)  # its end is asked for, not "stopped by itself"
    if not await asyncio.to_thread(vm_qemu.ask_to_shut_down, vm_id):
        return "late"
    while await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id):
        if clock() >= deadline:
            return "late"
        await sleep(1.0)
        if not current(vm_id, token):
            return "gone"
    await asyncio.to_thread(vm_qemu._forget_process, vm_id)
    if not current(vm_id, token):
        return "gone"
    await start()
    return "back"


async def run(
    vm_id: str,
    token: str,
    how: str,
    start: Callable[[], Awaitable[Any]],
    *,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    grace: float | None = None,
) -> str:
    """One clean restart: "back", "late" (the page offers Force restart), "gone" (another power
    action ended the wait) or "failed" (the machine went off and did not start again)."""
    deadline = clock() + (vm_store.RESTART_GRACE if grace is None else grace)
    result = "power"
    try:
        if how == "agent":
            result = await _agent_way(vm_id, token, deadline, sleep, clock)
            if result == "power" and current(vm_id, token):
                _mark(vm_id, token, how="power_button")
        if result == "power":
            result = await _power_way(vm_id, token, deadline, start, sleep, clock)
    except (StarletteHTTPException, OSError, RuntimeError, ValueError) as e:
        # the start after the power button was refused: the start recorded why (the machine's error)
        logger.warning("[VM-%s] The clean restart did not bring the machine back: %s", vm_id, e)
        result = "failed"
    if result == "late":
        _mark(vm_id, token, late=True)
    elif current(vm_id, token):
        vm_store.RESTARTING.pop(vm_id, None)
        _TASKS.pop(vm_id, None)
    return result


def begin(vm_id: str, agent: bool, start: Callable[[], Awaitable[Any]], now: float | None = None) -> dict[str, Any]:
    """Starts a clean restart in the background (a second press while one runs changes nothing);
    the wait as vm_view.restart_view shows it."""
    wait = vm_store.RESTARTING.get(vm_id)
    if wait and not wait.get("late"):
        return wait
    end(vm_id)
    token = uuid.uuid4().hex
    how = "agent" if agent else "power_button"
    wait = {"token": token, "how": how, "asked_at": time.time() if now is None else now, "late": False}
    vm_store.RESTARTING[vm_id] = wait
    _TASKS[vm_id] = asyncio.get_running_loop().create_task(run(vm_id, token, how, start))
    return wait
