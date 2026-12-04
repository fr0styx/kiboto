"""A folder's contents replaced by renames only, with what it held kept (app restores, share rollbacks).

What is to take a folder's place is first made whole in a staging folder on the same filesystem.
Then each entry of the folder moves into a kept folder and each staged entry moves in: renames, no
copy, so a stop half-way is undone by renaming back, and nothing that was there is ever deleted.
The folder itself stays (a container's bind, a Samba share, an NFS export keep pointing at it)."""

from __future__ import annotations

import contextlib
import os
import time


def kept_folder(src: str, infix: str, inside: bool = False) -> str:
    """Where what `src` holds is kept: beside it on the same filesystem (named <src><infix><time>),
    else (or with `inside`) inside it, hidden (.kiboto<infix><time>). Made empty, 0700."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    parent = os.path.dirname(src.rstrip(os.sep))
    if not inside and os.stat(parent).st_dev == os.stat(src).st_dev:
        base = f"{src.rstrip(os.sep)}{infix}{stamp}"
    else:
        base = os.path.join(src, f".kiboto{infix}{stamp}")
    for n in range(100):
        cand = base if not n else f"{base}-{n}"
        try:
            os.mkdir(cand, 0o700)
        except FileExistsError:
            continue
        return cand
    raise FileExistsError("No free name for the copy of the folder as it was before.")


def swap_entries(
    stage: str,
    src: str,
    infix: str,
    skip: tuple[str, ...] = (),
    only: tuple[str, ...] | None = None,
    inside: bool = False,
) -> str:
    """What `src` holds (but the entries named in `skip`; with `only`, just those entries) moves
    into a kept folder (kept_folder, `inside` it when asked), then what is in `stage` takes its
    place. On a failure everything goes back. Returns the kept folder ("" when there was nothing
    to keep)."""
    passed = {os.path.basename(stage.rstrip(os.sep)), *skip}
    live = [e for e in os.listdir(src) if e not in passed and (only is None or e in only)]
    kept = kept_folder(src, infix, inside) if live else ""
    live = [e for e in live if os.path.join(src, e) != kept]
    moved: list[str] = []
    placed: list[str] = []
    try:
        for e in live:
            os.rename(os.path.join(src, e), os.path.join(kept, e))
            moved.append(e)
        for e in os.listdir(stage):
            os.rename(os.path.join(stage, e), os.path.join(src, e))
            placed.append(e)
    except OSError:
        for e in placed:
            with contextlib.suppress(OSError):
                os.rename(os.path.join(src, e), os.path.join(stage, e))
        for e in moved:
            with contextlib.suppress(OSError):
                os.rename(os.path.join(kept, e), os.path.join(src, e))
        with contextlib.suppress(OSError):
            if kept:
                os.rmdir(kept)  # only when empty again
        raise
    return kept
