"""A uvicorn server that wakes once a second when idle, not ten times (hwidle-1).

uvicorn's own main loop sleeps 0.1 s between looks at should_exit, so each server (the web port,
the WebDAV front, HTTPS, the app gates, the peer listener) woke its thread 600 times a minute
with nobody connected. Here the loop looks once a second, which still refreshes the Date header
every second, and a stop wakes it at once: setting should_exit (a signal, or stop() from another
thread) sets the loop's event, so stopping takes no longer than before.
"""

import asyncio
import contextlib
from typing import Any

import uvicorn

TICK_S = 1.0  # uvicorn: 0.1 s; its once-a-second work (the Date header) runs every tick here


class QuietServer(uvicorn.Server):
    tick_s = TICK_S

    @property
    def should_exit(self) -> bool:
        return bool(self.__dict__.get("_quiet_exit", False))

    @should_exit.setter
    def should_exit(self, value: bool) -> None:
        self.__dict__["_quiet_exit"] = value
        wake: Any = self.__dict__.get("_quiet_wake")
        if value and wake is not None:
            loop, event = wake
            with contextlib.suppress(RuntimeError):  # the loop has closed: nothing waits on it
                loop.call_soon_threadsafe(event.set)

    async def main_loop(self) -> None:
        event = asyncio.Event()
        self.__dict__["_quiet_wake"] = (asyncio.get_running_loop(), event)
        try:
            counter = 0
            should_exit = await self.on_tick(counter)
            while not should_exit:
                counter = (counter + 10) % 864000  # each tick is a second: uvicorn's "counter % 10 == 0"
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(event.wait(), self.tick_s)
                should_exit = await self.on_tick(counter)
        finally:
            self.__dict__.pop("_quiet_wake", None)
