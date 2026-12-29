"""What the page Services and logs shows (Settings, System, on Kiboto OS): how the services are, why one
stopped, and the log as a file. The log itself is read by the root service (journal_log.py)."""

from __future__ import annotations

import contextlib
import datetime
import itertools
import re
import threading
import time
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, Field

from backend.config import logger
from backend.services import firewall, host_services, journal_log, security_updates

SECOND = 1_000_000
DAY = 86400
WHY_LINES, WHY_AT_MOST = 3, 5  # the last lines of a service that stopped, and for how many services
WHY_SECONDS = 7  # for all reasons together: the page waits 15 seconds, and one look into the log takes up to 4
FILE_ROWS, FILE_BYTES = 50_000, 10_000_000
FILE_SECONDS = 300
BUSY_TRIES = 20
WELL_AFTER = 60  # seconds
_AGAIN = "Scheduled restart job"  # systemd's own words, always English

_VM_UNIT = re.compile(r"kiboto-vm-(.+?)(?:-tpm|-fs[0-9]+)?\.service")  # vm_unit.py, vm_virtiofs.py

# what helps, by the error's words: only where that is certain. The page says it (services-page.js)
_HELP = (
    ("port", re.compile(r"address (?:already|is already) in use|port is already allocated|EADDRINUSE", re.I)),
    ("full", re.compile(r"no space left on device|disk quota exceeded|ENOSPC", re.I)),
    ("pool", re.compile(r"cannot import '|no such pool available|pool .{1,80} (?:is missing|not found)", re.I)),
)


def _why(service: str, state: str, changed: int, now: float) -> dict[str, Any]:
    """The last lines that say why it stopped, since when it does, and what helps."""
    until = int(now * SECOND)
    since = until - DAY * SECOND
    if state == "failed" and changed:  # it failed once, maybe weeks ago: the minutes before that
        since, until = (changed - 300) * SECOND, (changed + 5) * SECOND
    rows = journal_log.read(service, "problems", max(0, since), until)["rows"]
    lines = [{"at": r["at"], "text": r["text"][:300]} for r in rows[:WHY_LINES]][::-1]
    told = " ".join(r["text"] for r in rows)
    help_with = next((name for name, words in _HELP if words.search(told)), "")
    begun = max(rows, key=lambda r: r["n"], default=None)
    return {
        "lines": lines,
        "help": help_with,
        "since": begun["first"] // SECOND if state == "stopping" and begun else changed,
    }


def _stops_often(service: str, up_since: int, now: float) -> bool:
    """Whether systemd started it again and again in the last minutes, and it may stop again: one that has run
    for twice as long as between those stops, and for a minute, is well again."""
    until = int(now * SECOND)
    found = journal_log.read(service, "all", until - host_services.OFTEN_SECS * SECOND, until, 0, _AGAIN)
    at = [row["at"] // SECOND for row in found["rows"]]
    if len(at) < host_services.OFTEN:
        return False
    between = max(abs(a - b) for a, b in itertools.pairwise(at[: host_services.OFTEN]))
    return now - up_since <= max(WELL_AFTER, 2 * between)


def _switched_on(service: str) -> bool | None:
    """The switch of a part that systemd shows as running whether it does its work or not; None for all others."""
    if service == "kiboto-firewall":
        return firewall.state()["enabled"] is True
    if service == "unattended-upgrades":
        return security_updates.on()
    return None


@contextlib.contextmanager
def _or_without() -> Iterator[None]:
    """The list is worth more than one service's reason, and so are the reasons of the others."""
    try:
        yield
    except (OSError, RuntimeError, ValueError):
        logger.warning("[Services] why a service stopped could not be read")


def _name_the_machines(rows: list[dict[str, Any]]) -> None:
    """A virtual machine that crashed leaves its unit, and those of its helpers, failed: the page says which machine."""
    ids = {row["id"]: found[1] for row in rows if (found := _VM_UNIT.fullmatch(row["id"]))}
    if not ids:
        return
    from backend.services import vm_qemu

    names = {}
    try:
        names = {str(vm["id"]): str(vm.get("name") or "").strip() for vm in vm_qemu.load_vms()}
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as e:  # a damaged list: the ids
        logger.warning("[Services] the names of the machines could not be read: %s", type(e).__name__)
    for row in rows:
        if row["id"] in ids:
            row["machine"] = names.get(ids[row["id"]]) or ids[row["id"]]


def look(with_log: bool) -> dict[str, Any]:
    """How the services are. The lines of the log only for a person who may read the log."""
    seen = host_services.list_services()
    if not seen["managed"]:
        return seen
    now, until = time.time(), time.monotonic() + WHY_SECONDS
    for row in seen["services"]:
        on = _switched_on(row["id"])
        if on is not None:
            row["on"] = on
    for row in seen["services"]:
        if row["state"] == "often":
            row["state"] = "running"
            with _or_without():
                if time.monotonic() < until and _stops_often(row["id"], row["since"], now):
                    row["state"] = "stopping"
    if with_log:
        with _or_without():
            _name_the_machines(seen["others"])
    bad = [s for s in [*seen["services"], *seen["others"]] if s["state"] in ("failed", "stopping")]
    for row in [s for s in bad if not s.get("closed")][:WHY_AT_MOST] if with_log else []:
        if time.monotonic() >= until:  # the rest without a reason: each has its button to the log
            break
        with _or_without():
            row["why"] = _why(row["id"], row["state"], row.get("changed", 0), now)
    seen["failed_count"] = sum(1 for s in [*seen["services"], *seen["others"]] if s["state"] in ("failed", "stopping"))
    return seen


_FILES = threading.Lock()


class _ExportRow(BaseModel):
    """Only these fields of a journal entry belong in a text download."""

    at: int = Field(ge=0, le=253402214399 * SECOND)
    level: int
    who: str = Field(max_length=200)
    text: str
    n: int = Field(default=1, ge=1)
    first: int = Field(default=0, ge=0, le=253402214399 * SECOND)


class _ExportPage(BaseModel):
    rows: list[_ExportRow] = Field(max_length=journal_log.MAX_ROWS)
    ended: bool
    before: int = Field(ge=0, le=253402214399 * SECOND)
    skip: int = Field(ge=0)


def _read(**asked: Any) -> _ExportPage | None:
    """One look for a file. Only two looks run at once: all files together take one of them, look by look in
    turns, so the other is always there for the page."""
    for left in range(BUSY_TRIES, 0, -1):
        try:
            with _FILES:
                return _ExportPage.model_validate(journal_log.read(**asked), strict=True)
        except (OSError, RuntimeError, ValueError) as e:
            if isinstance(e, RuntimeError) and left > 1 and "try again later" in str(e):
                time.sleep(0.5)
                continue
            # This service's own journal can itself be exported. Keep raw errors
            # out of both the journal and the download.
            logger.warning("[Services] the log for a file could not be read")
            return None
    return None


def _clock(at: int, zone: datetime.tzinfo | None) -> str:
    return datetime.datetime.fromtimestamp(at / SECOND, zone).strftime("%Y-%m-%d %H:%M:%S")


_LEVEL = {0: "ERROR", 1: "ERROR", 2: "ERROR", 3: "ERROR", 4: "WARNING"}


def _line(row: _ExportRow, zone: datetime.tzinfo | None) -> str:
    text = row.text.replace("\n", "\n    ") or "(a line of more than 4,000 characters, left out)"
    often = f"  ({row.n} times, first {_clock(row.first, zone)})" if row.n > 1 else ""
    return f"{_clock(row.at, zone)}  {_LEVEL.get(row.level, 'note'):7}  {row.who}: {text}{often}\n"


def as_file(
    *, service: str, level: str, since: int, before: int, find: str, zone: datetime.tzinfo | None = None
) -> Iterator[str]:
    """The log as text, the newest first: at most 50,000 lines or 10 MB, and five minutes of looking. Problems are
    folded over the whole time, so they come at the end of looking; everything else as it is read. After each look
    something is given on, if only nothing: that is where the server notices that nobody waits any more."""
    asked = [
        f"{_clock(since, zone)} to {_clock(before, zone)}",
        service or "all parts Kiboto is made of, what has failed, and the kernel",
        level,
    ]
    head = [
        "Kiboto: log of its parts and the kernel",
        f"Times: this machine's own ({datetime.datetime.now(zone).astimezone().strftime('%Z, UTC%z')})",
        f"Shown: {', '.join(asked)}{f', lines with: {find}' if find else ''}",
        "Passwords and keys that Kiboto recognizes are replaced by [REDACTED].",
        "In it too: sign-ins over SSH, with the names that were tried.",
        "Not in it: what other programs wrote, sign-ins at the machine, commands typed with sudo.",
        "Names of people, addresses and file names are in it:",
        "read this file before you give it to someone.",
    ]
    yield "\n".join(head) + "\n\n"
    rows = size = 0
    kept: dict[tuple[str, str], _ExportRow] = {}
    skip, until, late = 0, time.monotonic() + FILE_SECONDS, ""
    while True:
        seen = _read(service=service, level=level, since=since, before=before, skip=skip, find=find)
        if seen is None:
            yield "\nThe rest could not be read.\n"
            break
        for row in seen.rows:
            if level == "problems":
                same = kept.get(key := journal_log.fold(row.who, row.text))
                if same:
                    same.n += row.n
                    same.first = min(same.first, row.first)
                elif len(kept) < FILE_ROWS:
                    kept[key] = row
                continue
            line = _line(row, zone)
            rows, size = rows + 1, size + len(line.encode())
            if rows > FILE_ROWS or size > FILE_BYTES:
                yield f"\nThe file ends here, at {FILE_ROWS:,} lines or 10 MB. There are older lines.\n"
                return
            yield line
        if seen.ended or (seen.before, seen.skip) == (before, skip):
            break
        before, skip = seen.before, seen.skip
        yield ""
        if time.monotonic() >= until:
            minutes = f"{FILE_SECONDS // 60} minutes of looking"
            late = f"\nThe file ends here, after {minutes}, at {_clock(before, zone)}. There may be older lines.\n"
            break
    for row in kept.values():
        line = _line(row, zone)
        size += len(line.encode())
        if size > FILE_BYTES:
            late = "\nThe file ends here, at 10 MB. There are more problems.\n"
            break
        yield line
    if late:
        yield late
