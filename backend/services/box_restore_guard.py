"""Hold one machine-wide restore reservation across asynchronous job handover."""

import contextlib
from collections.abc import Callable, Iterator
from functools import wraps
from typing import Any


@contextlib.contextmanager
def recovery_step() -> Iterator[Callable[..., Any]]:
    """Keep the settings restore reservation through a whole file or app job.

    The flag and the folders are machine-wide, even for jobs from different
    repositories. A worker takes over the reservation before launch. Inline
    steps and failed launches release it here instead.
    """
    from backend.services import backup_engine, offsite_backup

    try:
        release = backup_engine.claim_restore()
    except backup_engine.RestoreBusy:
        raise offsite_backup.BusyError("Wait for recovery to finish or apply the staged settings.") from None
    cleanup = contextlib.ExitStack()
    cleanup.callback(release)
    handed_off = False

    def worker(fn: Callable[..., Any]) -> Callable[..., Any]:
        nonlocal handed_off
        handed_off = True

        @wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            with cleanup:
                return fn(*args, **kwargs)

        return run

    launched = False
    try:
        yield worker
        launched = handed_off
    finally:
        if not launched:
            cleanup.close()
