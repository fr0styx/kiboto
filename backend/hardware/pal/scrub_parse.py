"""Reading the result of the last scrub from what ZFS and btrfs print (B12a, REL-11).
No disk is read: zpool status and btrfs's saved scrub status only."""

from __future__ import annotations

import re
import time
from typing import Any

_ZPOOL_ERRORS = re.compile(r"with (\d+) errors? on (.+)$")


# how long a finished scan took, as `zpool status` says it: "in 05:12:33", "in 1 days 02:03:04" (newer)
# or "in 5h12m" (older ZFS)
_TOOK = re.compile(r"\bin (?:(\d+) days? )?(\d+):(\d\d):(\d\d)\b")
_TOOK_OLD = re.compile(r"\bin (\d+)h(\d+)m\b")
_RESILVERED = re.compile(r"resilvered (\d+(?:\.\d+)?)([BKMGTPE]?)\b")
_UNITS = "BKMGTPE"


def took_secs(line: str) -> int | None:
    """Seconds a finished scrub or resilver took, from its scan line; None when it does not say."""
    m = _TOOK.search(line)
    if m:
        days = int(m.group(1) or 0)
        return ((days * 24 + int(m.group(2))) * 60 + int(m.group(3))) * 60 + int(m.group(4))
    m = _TOOK_OLD.search(line)
    return (int(m.group(1)) * 60 + int(m.group(2))) * 60 if m else None


def parse_zpool_last_rebuild(text: str) -> dict[str, Any] | None:
    """The pool's last finished rebuild when `zpool status` shows one on its scan line ("resilvered
    1.21T in 06:10:44 with 0 errors on ..."): {bytes, took_s, finished_at}. None for anything else
    (a scrub, one that runs, none). ZFS counts in powers of 1024."""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("scan:"):
            continue
        size, took, end = _RESILVERED.search(line), took_secs(line), _ZPOOL_ERRORS.search(line)
        if "in progress" in line or not (size and took and end):
            return None
        try:
            at = time.mktime(time.strptime(end.group(2).strip(), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            return None
        amount = float(size.group(1)) * 1024 ** _UNITS.index(size.group(2) or "B")
        return {"bytes": int(amount), "took_s": took, "finished_at": at}
    return None


_DONE = re.compile(r"(\d+(?:\.\d+)?)% done")
_TO_GO = re.compile(r"(\d+ days? )?(\d+):(\d\d):(\d\d) to go")


def scan_progress(block: str) -> dict[str, Any]:
    """How far a running scrub or resilver is, from the lines under `scan:`: its percent, and the
    seconds ZFS expects it still needs (None while it cannot say)."""
    done = _DONE.search(block)
    left = _TO_GO.search(block)
    seconds = None
    if left:
        days = int(left.group(1).split()[0]) if left.group(1) else 0
        seconds = ((days * 24 + int(left.group(2))) * 60 + int(left.group(3))) * 60 + int(left.group(4))
    return {"percent": float(done.group(1)) if done else None, "seconds_left": seconds}


def parse_zpool_scan(text: str) -> dict[str, Any] | None:
    """The scan line of `zpool status`: the last scrub's errors and when it ended; for a scrub
    that runs, how far it is (the lines under the scan line)."""
    lines = (text or "").splitlines()
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line.startswith("scan:"):
            continue
        if "none requested" in line:
            return {"state": "never", "errors": 0, "finished_at": None}
        if "in progress" in line or "scrub paused" in line:
            block = [line]
            for more in lines[i + 1 :]:
                if (
                    not more.strip()
                    or not more.startswith(("\t", " "))
                    or more.strip().endswith(":")
                    or ":" in more.split()[0]
                ):
                    break
                block.append(more.strip())
            kind = "resilver" if "resilver" in line else "scrub"
            return {
                "state": "paused" if "scrub paused" in line else "running",
                "kind": kind,
                "errors": 0,
                "finished_at": None,
                **scan_progress(" ".join(block)),
            }
        if "scrub canceled" in line:
            return {"state": "canceled", "errors": 0, "finished_at": None}
        m = _ZPOOL_ERRORS.search(line)
        if m and "scrub" in line:
            try:
                at = time.mktime(time.strptime(m.group(2).strip(), "%a %b %d %H:%M:%S %Y"))
            except ValueError:
                at = None
            return {"state": "finished", "errors": int(m.group(1)), "finished_at": at, "took_s": took_secs(line)}
    return None


MAX_DAMAGED_LISTED = 100


def parse_zpool_damaged(text: str) -> dict[str, Any]:
    """The files `zpool status -v` names after "Permanent errors have been detected": up to
    MAX_DAMAGED_LISTED of them, how many in all, and how many damaged things have no file name
    (metadata, objects ZFS can only give a number for), the first of those as ZFS says them."""
    files: list[str] = []
    unnamed: list[str] = []
    count = other = 0
    listing = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("errors:"):
            listing = "Permanent errors" in line
            continue
        if not listing or not line:
            continue
        if "<" in line and ">" in line:  # <metadata>:<0x1a>, tank/vm:<0x8>
            other += 1
            if len(unnamed) < MAX_DAMAGED_LISTED:
                unnamed.append(line)
            continue
        count += 1
        if len(files) < MAX_DAMAGED_LISTED:
            files.append(line)
    return {"files": files, "count": count, "other": other, "unnamed": unnamed}


_BTRFS_COUNTS = ("read_errors", "csum_errors", "verify_errors", "super_errors", "uncorrectable_errors")
_BTRFS_READ = ("data_bytes_scrubbed", "tree_bytes_scrubbed")


def parse_btrfs_scrub(text: str) -> dict[str, Any] | None:
    """`btrfs scrub status -R`: the error counters of the last scrub."""
    text = text or ""
    if "no stats available" in text:
        return {"state": "never", "errors": 0, "finished_at": None}
    status = re.search(r"^\s*Status:\s*(\w+)", text, re.M)
    if not status:
        return None
    errors = sum(int(m.group(1)) for k in _BTRFS_COUNTS for m in re.finditer(rf"\b{k}:\s*(\d+)", text))
    started = re.search(r"^\s*Scrub started:\s*(.+)$", text, re.M)
    at = None
    if started:
        try:
            at = time.mktime(time.strptime(started.group(1).strip(), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            at = None
    state = status.group(1).lower()
    started_at = at
    # The start of an interrupted check is not proof of a completed scrub.
    duration = re.search(r"^\s*Duration:\s*(\d+):([0-5]\d):([0-5]\d)\s*$", text, re.M)
    if state != "finished":
        at = None
    elif at is not None and duration:
        hours, minutes, seconds = map(int, duration.groups())
        at += (hours * 60 + minutes) * 60 + seconds
    out: dict[str, Any] = {"state": state, "errors": errors, "finished_at": at}
    if at is not None and duration:  # how long it took and what it read (the replace guide's swap time)
        hours, minutes, seconds = map(int, duration.groups())
        out["took_s"] = (hours * 60 + minutes) * 60 + seconds
        read = sum(int(m.group(1)) for k in _BTRFS_READ for m in re.finditer(rf"\b{k}:\s*(\d+)", text))
        out["bytes"] = read or None
    if started_at is not None:
        out["started_at"] = started_at
    if state == "running":  # "Bytes scrubbed: 12.34GiB (45.67%)" in btrfs-progs 6.x
        done = re.search(r"scrubbed:.*?\((\d+(?:\.\d+)?)%\)", text)
        out["percent"] = float(done.group(1)) if done else None
    return out
