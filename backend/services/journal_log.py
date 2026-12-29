"""The system's log for the page Services and logs (Kiboto OS): one look at the journal, as root.

The host door (ADR 0006) runs `read_here` as its operation `machine.log_read`. It reads, and that
is all it can do: the command is fixed, and only a unit from the list below (or one systemd says
has failed at that moment) and three numbers are put into it. The word somebody searches for is
never in a command: it is compared here, with what is left of a line after its secrets are hidden
(logging_config.sanitize_string), so a search can't find a hidden password.

A look ends after 200 rows, about three seconds or half a megabyte, whichever comes first, and
says where the next one goes on. Problems come folded: the same message, its numbers ignored, is
one row with how often it came."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from backend import door, log_secrets, machine_key
from backend.logging_config import sanitize_string
from backend.services import host_services, journal_blocks

Run = Callable[[list[str]], tuple[int, str, str]]

# the services the page can show a log of: id -> the unit that writes it
UNITS: dict[str, str] = {part: meta["unit"] for part, meta in host_services.CORE_SERVICES.items()}
KERNEL = "kernel"  # Linux itself: no unit, its own way into the journal
_BY_UNIT = {unit: part for part, unit in UNITS.items()}
# these write their own word for how serious a line is, and the journal has them all as "info"
_OWN_WORDS = ("kiboto.service", "kiboto-door.service", "kiboto-name.service", "kiboto-screen.service", "docker.service")
# a unit's name as systemd takes it, without what journalctl reads as a pattern (* ? [ ])
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.\\@-]{0,200}\.(?:service|socket|mount|swap|timer|path|target|scope)")

NO_SERVICE = "no such service"
LEVELS = ("problems", "all")
MAX_ROWS, MAX_BYTES, MAX_MESSAGE, MAX_FIND = 200, 512 * 1024, 4000, 100
SECONDS = 3.0  # looking stops after this, with what was found so far
COMMAND_SECONDS = 20  # one command, on a disk that hardly answers
FIRST_CHUNK, CHUNK, CHUNK_BYTES = 1000, 20_000, 8_000_000
MAX_SKIP = 200_000
EARLIER = 2_000_000  # two seconds before the time asked for are read too, and not shown
WARNING, ERROR, INFO = 4, 3, 6
SLOT = 600  # problems are counted per ten minutes, for the bars above the list
CONTEXT = journal_blocks.NEAR  # the oldest lines of a command are read again by the next: what is before them counts
_FIELDS = "MESSAGE,PRIORITY,_SYSTEMD_UNIT,UNIT,SYSLOG_IDENTIFIER,_TRANSPORT,_PID"

_LEVEL_WORD = re.compile(
    r"\blevel\W{1,4}((?i:warn|error|fatal|panic|crit))"  # Docker: level=warning; JSON: "level": "ERROR"
    r"| - (WARN|ERROR|CRITICAL)(?:ING)? - "  # Kiboto's own lines
    r"|\A(WARN|ERROR|CRITICAL)(?:ING)?:\s"
    r"|\A([A-Za-z_][\w.]{0,80}(?:Error|Exception)): "  # the last line of a Python traceback
)
_MESSAGE_AT, _TIME_AT = '"MESSAGE":"', '"__REALTIME_TIMESTAMP":"'
_COLOURS = re.compile(r"\x1b\[[0-9;?]{0,20}[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]")
_NUMBERS = re.compile(r"0x[0-9a-fA-F]+|\b[0-9a-f]{8,}\b|\d+")


def fold(who: str, message: str) -> tuple[str, str]:
    """What makes two problems the same: who wrote it and the words, numbers ignored."""
    return who, _NUMBERS.sub("#", message[:400])


def how_serious(priority: int, unit: str, message: str) -> int:
    """A line's level (0 worst, 7 least). Kiboto's and Docker's own word counts where the journal has none."""
    if priority < INFO - 1 or unit not in _OWN_WORDS:
        return priority
    said = _LEVEL_WORD.search(message[:300])
    if not said:
        return priority
    return WARNING if (said[1] or said[2] or said[3] or "").lower() == "warn" else ERROR


def _message(raw: Any) -> str:
    """The text of an entry: bytes come as a list of numbers, a longer one than 4 kB not at all."""
    if isinstance(raw, list):
        raw = bytes(b for b in raw if isinstance(b, int) and 0 <= b < 256).decode("utf-8", "replace")
    if not isinstance(raw, str):
        return ""
    return _COLOURS.sub("", raw) if "\x1b" in raw or not raw.isprintable() else raw


def _number(raw: Any, other: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return other


def _plain(line: str) -> str | None:
    """The message as it stands in a line of journalctl's JSON, where that needs no reading of the JSON: a
    text without an escape. A search looks at a million lines, and most of them hold nothing it wants."""
    start = line.find(_MESSAGE_AT)
    if start < 0:
        return None
    start += len(_MESSAGE_AT)
    said = line[start : line.find('"', start)]
    return None if "\\" in said else said


def _entry(line: str) -> dict[str, Any]:
    try:
        entry = json.loads(line)
    except ValueError:
        return {}
    return entry if isinstance(entry, dict) else {}


# The log of the whole machine: the core's lines, and programs that are not on the list, under "All parts".
# False leaves both out, here and on the page: "All parts" is then the listed services together.
WHOLE_LOG = True


def may_ask(service: str) -> bool:
    """Whether this could be a service here; whether one off the list has failed, only the root service asks."""
    if service == KERNEL:
        return WHOLE_LOG
    return service in UNITS or _UNIT_NAME.fullmatch(service) is not None


def _unit_of(service: str, do: Run) -> str:
    """The unit whose log is asked for: from the list, or one that has failed right now."""
    if service in UNITS:
        return UNITS[service]
    if not _UNIT_NAME.fullmatch(service):
        raise ValueError(NO_SERVICE)
    _code, out, _err = do(["systemctl", "show", "--property=ActiveState", "--value", "--", service])
    if out.strip() != "failed":
        raise ValueError(NO_SERVICE)
    return service


def _matches(unit: str, service: str, level: str) -> list[str]:
    """What journalctl picks by itself. For problems that is more than problems where a program
    writes its own word for them: how_serious() then looks at each line."""
    if service == KERNEL:
        only = ["_TRANSPORT=kernel"]
        return ["--priority=warning", *only] if level == "problems" else only
    if not unit and not WHOLE_LOG:
        return [f"--unit={u}" for u in UNITS.values()]
    if unit:
        only = [f"--unit={unit}"]
        return ["--priority=warning", *only] if level == "problems" and unit not in _OWN_WORDS else only
    if level == "all":
        return []
    serious = [f"PRIORITY={n}" for n in range(WARNING + 1)]
    return [*serious, "+", *[f"_SYSTEMD_UNIT={u}" for u in _OWN_WORDS]]


class _Look:
    """One look: what was found so far, and where the next one goes on."""

    def __init__(self, level: str, find: str, since: int, before: int, skip: int) -> None:
        self.folded, self.find = level == "problems", find.casefold()
        self.since, self.before, self.skip = since, before, skip
        self.rows: list[dict[str, Any]] = []
        self.slots: dict[int, int] = {}
        self.looked = self.size = 0
        self._row_of: dict[tuple[str, str], dict[str, Any]] = {}
        self._clean: dict[str, str] = {}

    def full(self) -> bool:
        return len(self.rows) >= MAX_ROWS or self.size > MAX_BYTES - 7 * MAX_MESSAGE

    def clean(self, message: str) -> str:
        """The message without its secrets: hidden first, cut to length after."""
        said = self._clean.get(message)
        if said is None:
            said = log_secrets.HIDDEN if journal_blocks.bare(message) else sanitize_string(message)[:MAX_MESSAGE]
            if len(self._clean) < 5000:
                self._clean[message] = said
        return said

    def look_at(self, line: str, hidden: bool) -> bool:
        """One line of journalctl's JSON; False when it is older than what was asked for. `hidden`: it is a
        piece of a secret that runs over several entries (journal_blocks.py)."""
        start = line.find(_TIME_AT) + len(_TIME_AT)
        at = _number(line[start : line.find('"', start)])
        if at < self.since:
            return False
        said = _plain(line) if self.find and not hidden else None
        if said is not None and not self.may_be(said):
            self.passed(at)
        else:
            self.take(_entry(line) | ({"MESSAGE": log_secrets.HIDDEN} if hidden else {}))
        return True

    def may_be(self, message: str) -> bool:
        """Whether the word may stand in it. A line that may hold a secret is cleaned whether the word is in
        it or not, so the time a look takes says nothing about the secret either."""
        return log_secrets.may_hold(message) or journal_blocks.bare(message) or self.find in message.casefold()

    def found(self, message: str) -> bool:
        """Whether the word stands in what the page may show."""
        if not self.may_be(message):
            return False
        return self.find in self.clean(message).casefold()

    def passed(self, at: int) -> None:
        """An entry was looked at. The next look starts at its time, past those of the same instant."""
        self.looked += 1
        if at < self.before:
            self.before, self.skip = at, 1
        else:  # the same instant, or a clock that was set back: always further, never round in a circle
            self.skip += 1

    def take(self, entry: dict[str, Any]) -> None:
        at = _number(entry.get("__REALTIME_TIMESTAMP"))
        self.passed(at)
        message = _message(entry.get("MESSAGE"))
        unit = str(entry.get("_SYSTEMD_UNIT") or "")
        if unit in ("", "init.scope"):  # systemd itself, about a unit; anyone else may write a UNIT of their own
            unit = str(entry.get("UNIT") or unit)
        if not self.folded and self.find and not self.found(message):  # most lines of a search end here
            return
        level = how_serious(_number(entry.get("PRIORITY"), INFO), unit, message)
        if self.folded and (level > WARNING or (self.find and not self.found(message))):
            return
        part = KERNEL if entry.get("_TRANSPORT") == KERNEL else _BY_UNIT.get(unit, "")
        who = part or unit or str(entry.get("SYSLOG_IDENTIFIER") or "")
        row = None
        if self.folded:
            key = fold(who, message)
            row = self._row_of.get(key)
            self.slots[at // 1_000_000 // SLOT] = self.slots.get(at // 1_000_000 // SLOT, 0) + 1
        if row is not None:
            row["n"] += 1
            row["first"] = min(row["first"], at)
            row["level"] = min(row["level"], level)
            return
        row = {"at": at, "level": level, "part": part, "who": self.clean(who)[:200], "text": self.clean(message)}
        if entry.get("MESSAGE") is None:
            row["long"] = True  # more than 4 kB: the journal's reader leaves it out
        if self.folded:
            row.update(n=1, first=at)
            self._row_of[fold(who, message)] = row
        self.rows.append(row)
        self.size += len(json.dumps(row))


def read_here(
    service: str, level: str, since: int, before: int, skip: int, find: str, do: Run | None = None
) -> dict[str, Any]:
    """Rows of the journal, the newest first, between two times (in millionths of a second)."""
    if level not in LEVELS:
        raise ValueError("level must be problems or all")
    if not 0 <= since <= before < 1 << 53:
        raise ValueError("since must not be after before")
    if not 0 <= skip <= MAX_SKIP:
        raise ValueError("skip is too large")
    if len(find) > MAX_FIND:
        raise ValueError("find is too long")
    do = do or _journal
    if service and not may_ask(service):
        raise ValueError(NO_SERVICE)
    unit = _unit_of(service, do) if service and service != KERNEL else ""
    picked = _matches(unit, service, level)
    look = _Look(level, find, since, before, skip)
    first = max(0, since - EARLIER)  # a line's secret may be known by the one before it
    started, count, ended = time.monotonic(), FIRST_CHUNK, False
    while True:
        began, passed = time.monotonic(), look.skip
        code, out, _err = do(
            [
                "journalctl",
                "--quiet",
                "--reverse",
                "--no-pager",
                "--output=json",
                f"--output-fields={_FIELDS}",
                f"--since=@{first // 1_000_000}.{first % 1_000_000:06d}",
                f"--until=@{look.before // 1_000_000}.{look.before % 1_000_000:06d}",
                f"--lines={count + passed}",
                *picked,
            ]
        )
        if code != 0:  # journalctl's own words can hold a path or a piece of a line: not passed on
            raise RuntimeError("The system log could not be read.")
        lines = out.removesuffix("\n").split("\n") if out else []  # not splitlines(): a message may hold U+2028
        ended = len(lines) < count + passed
        hidden = journal_blocks.pieces(out, lines)
        for n in range(passed, len(lines) if ended else len(lines) - CONTEXT):
            if not look.look_at(lines[n], n in hidden):
                ended = True
                break
            if look.full():
                ended = False
                break
        took, spent = time.monotonic() - began, time.monotonic() - started
        if ended or look.full() or spent >= SECONDS or look.skip > MAX_SKIP - CHUNK:
            break
        # the next command is as large as the time left allows, and never more than 8 MB of lines
        fits = int(count * (SECONDS - spent) / max(took, 0.001))
        each = max(1, len(out) // max(1, len(lines)))
        count = max(FIRST_CHUNK, min(CHUNK, fits, CHUNK_BYTES // each))
    return {
        "rows": look.rows,
        "ended": ended,
        "before": look.before,
        "skip": look.skip,
        "looked": look.looked,
        "slots": [[slot * SLOT, n] for slot, n in sorted(look.slots.items())],
    }


def _journal(cmd: list[str]) -> tuple[int, str, str]:
    return machine_key.run(cmd, timeout=COMMAND_SECONDS)


def read(
    service: str = "", level: str = "problems", since: int = 0, before: int = 0, skip: int = 0, find: str = ""
) -> dict[str, Any]:
    """The same, through the host door where it runs."""
    return door.via(
        "machine.log_read",
        read_here,
        service=service,
        level=level,
        since=since,
        before=before or int(time.time() * 1_000_000),
        skip=skip,
        find=find.strip(),
    )
