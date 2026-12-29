"""Times and sizes as the machine's own screen says them."""

from __future__ import annotations

import time

MONTHS = ("January", "February", "March", "April", "May", "June", "July")
MONTHS += ("August", "September", "October", "November", "December")


def date(at: float) -> str:
    d = time.localtime(at)
    return f"{d.tm_mday} {MONTHS[d.tm_mon - 1]} {d.tm_year}"


def day(at: float) -> str:
    """28 December."""
    d = time.localtime(at)
    return f"{d.tm_mday} {MONTHS[d.tm_mon - 1]}"


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def count(n: int) -> str:
    """A small number in a sentence: four minutes."""
    names = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    return names[n] if n < len(names) else str(n)


def when(at: float, now: float) -> str:
    """Today at 03:00, Yesterday at 03:00, 24 December at 03:00, 24 December 2025."""
    d, today, yesterday = time.localtime(at), time.localtime(now), time.localtime(now - 86400)
    clock = time.strftime("%H:%M", d)
    if d[:3] == today[:3]:
        return f"Today at {clock}"
    if d[:3] == yesterday[:3]:
        return f"Yesterday at {clock}"
    if d.tm_year == today.tm_year:
        return f"{d.tm_mday} {MONTHS[d.tm_mon - 1]} at {clock}"
    return date(at)


def running(seconds: float) -> str:
    """Running for 4 minutes, 3 hours, 12 days."""
    for unit, length in (("day", 86400), ("hour", 3600), ("minute", 60)):
        n = int(seconds // length)
        if n:
            return f"Running for {n} {unit}{'' if n == 1 else 's'}"
    return "Just started"


def _number(n: float) -> str:
    return f"{n:.0f}" if n >= 10 or abs(n - round(n)) < 0.05 else f"{n:.1f}"


def size(n: float) -> str:
    """A drive's size as it is sold: 8 TB, 1.9 TB, 480 GB."""
    return f"{_number(n / 1e12)} TB" if n >= 0.95e12 else f"{n / 1e9:.0f} GB"


def used(done: float, total: float) -> str:
    """3.1 of 16 TB used, 250 GB of 16 TB used, 120 of 480 GB used."""
    a, b = size(done), size(total)
    return f"{a[:-3] if a[-2:] == b[-2:] else a} of {b} used"
