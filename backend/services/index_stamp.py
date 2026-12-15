"""A look at the index's files that tells whether anything was written to it since (A11-PERF).

Every commit to an SQLite database changes its file or its write-ahead log: their time, size or file
number. Views kept from the index (the Videos catalogue, the photos' look-alike hashes) compare two
looks instead of asking the index each time. A look is trusted only once its newest change is
SETTLED_S old: on Linux before 6.13 a file's time moves in steps of a few milliseconds, so a second
write in the same step could leave the time a look just read."""

from __future__ import annotations

import os

SETTLED_S = 2.0


def look(db_path: str) -> tuple | None:
    """(time, size, file number) of the database and of its write-ahead log (None: no log); None
    when the database is not there or can't be looked at."""
    out: list[tuple[int, int, int] | None] = []
    for name in (db_path, db_path + "-wal"):
        try:
            st = os.stat(name)
        except FileNotFoundError:
            out.append(None)
            continue
        except OSError:
            return None
        out.append((st.st_mtime_ns, st.st_size, st.st_ino))
    return tuple(out) if out[0] is not None else None


def settled(stamp: tuple | None, now: float) -> bool:
    """Whether no write can still land unseen in the time step `stamp` read (now: time.time())."""
    if stamp is None:
        return False
    newest = max(part[0] for part in stamp if part is not None) / 1e9
    return now - newest > SETTLED_S
