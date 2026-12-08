"""What `findmnt -M <folder>` said about one folder, read the same way everywhere.

findmnt prints one line per mount it finds on the folder, and a folder can list the same mount
twice: in Kiboto's own mount namespace (ProtectSystem=strict with /mnt and /media writable) a pool
or disk mounted after Kiboto started shows once for each copy of /mnt, so the answer was two equal
lines. Read as one value, a pool in use did not match its own id and showed as missing with a
critical alert. Only the line for the mount on top counts (findmnt lists it last): that is what a
path in the folder reaches, and equal copies of one mount give the same line."""

from __future__ import annotations


def top(out: str) -> str:
    """The line for the mount on top of the folder, stripped ("" when findmnt printed none)."""
    rows = [line.strip() for line in (out or "").splitlines()]
    return rows[-1] if rows else ""
