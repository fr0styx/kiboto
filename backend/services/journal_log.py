"""The log of the page Services and logs (Kiboto OS): one look at the journal, as root.

What it shows is a list, not the whole journal: the services Kiboto is made of (host_services.py), what
systemd says about them, the kernel's own lines, and the units that have failed at that moment, unless they run
what people typed or scheduled. Of a service only its own lines count (`_PRINTS`, `_SENDS`): a shell of the
Terminal app runs inside Kiboto's service, and an app may write through Docker's. What other programs write,
sign-ins at the machine and commands typed with sudo are not in it. journalctl picks by that list, and
`_Look.shown` looks at each line again.

The host door (ADR 0006) runs `read_here` as its operation `machine.log_read`. It reads, and that
is all it can do: the command is fixed, and only the units from that list, the names systemd itself gives
for those that have failed, and three numbers are put into it. The name somebody asks for is only compared
with these. The word somebody searches for is never in a command either: it is compared here, with what is left of a line after its secrets are hidden
(logging_config.sanitize_string), so a search can't find a hidden password.

A look ends after 200 rows, about three seconds or half a megabyte, whichever comes first, and
says where the next one goes on. It never keeps more than 16 MB of the journal at a time: the root
service has no limit of its own, and anybody who can sign in may write a log full of long lines.
Problems come folded: the same message, its own numbers ignored, is one row with how often it came."""

from __future__ import annotations

import json
import mmap
import re
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import door, log_secrets, machine_key
from backend.logging_config import sanitize_string
from backend.services import host_services, journal_blocks

Run = Callable[[list[str]], tuple[int, Any, str]]  # journalctl's words as journal_blocks.Printed, or as text

# the services the page can show a log of: id -> the unit that writes it
UNITS: dict[str, str] = {part: meta["unit"] for part, meta in host_services.CORE_SERVICES.items()}
KERNEL = "kernel"  # Linux itself: no unit, its own way into the journal
# facility 0 is the kernel's alone: Linux gives another one to what a program writes into the kernel's log
_KERNELS = {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0"}
_AUDIT = "audit: type="  # audit records in the kernel's log: they hold the commands people typed
# these write down what somebody typed or who signed in, in whichever service they were started
_PEOPLES = {"sudo", "sudo-rs", "sudoedit", "doas", "pkexec", "su", "su-l", "runuser", "runuser-l", "login"}
# A service's own lines, by the name they stand under. What it prints comes with the name of its program in the unit
# file; what it hands to the log itself, with the name it gives there. Everything else in it is somebody else's:
# a program from the Terminal app, an app that logs through Docker, what is started over SSH.
_PRINTS: dict[str, set[str]] = {
    "kiboto": {"python"},
    "kiboto-door": {"python", "sh", "timeout"},
    "kiboto-screen": {"python"},
    "smbd": {"smbd", "is-configured", "update-apparmor-samba-profile"},
    "nmbd": {"nmbd", "is-configured"},
    "nfs-server": {"exportfs", "rpc.nfsd", "nfsdctl", "sh"},
    "docker": {"dockerd"},
    "kiboto-pools": {"python"},
    "zfs-zed": {"zed"},
    "smartmontools": {"smartd"},
    "kiboto-name": {"python"},
    "systemd-resolved": {"systemd-resolved"},
    "kiboto-firewall": {"python"},
    "ssh": {"sshd"},
    "systemd-timesyncd": {"systemd-timesyncd"},
    "unattended-upgrades": {"unattended-upgrade-shutdown"},
}
_SENDS: dict[str, set[str]] = {
    "smbd": {"smbd"},
    "nmbd": {"nmbd"},
    "nfs-server": {"exportfs", "rpc.nfsd", "nfsdctl"},
    "zfs-zed": {"zed"},
    "smartmontools": {"smartd"},
    "systemd-resolved": {"systemd-resolved"},
    "ssh": {"sshd", "sshd-session", "sshd-auth"},
    "systemd-timesyncd": {"systemd-timesyncd"},
    "unattended-upgrades": {"unattended-upgrade-shutdown", "unattended-upgrade"},
}
_BY_UNIT = {unit: part for part, unit in UNITS.items()}
# these write their own word for how serious a line is, and the journal has them all as "info"
_OWN_WORDS = ("kiboto.service", "kiboto-door.service", "kiboto-name.service", "kiboto-screen.service", "docker.service")
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.\\@-]{0,200}\.(?:service|socket|mount|swap|timer|path|target)")

NO_SERVICE = "no such service"
LEVELS = ("problems", "all")
MAX_ROWS, MAX_BYTES, MAX_MESSAGE, MAX_FIND = 200, 512 * 1024, 4000, 100
SECONDS = 3.0  # looking stops after this, with what was found so far
AT_LEAST = 1.0  # and lines that took longer to come are still looked at for this long
COMMAND_SECONDS = 20  # one command, on a disk that hardly answers
FIRST_CHUNK, CHUNK, CHUNK_BYTES = 1000, 20_000, 8_000_000
MAX_READ = 16_000_000  # bytes kept of what one command prints: it is ended there
CUT = 1000  # the "exit code" of a command that was ended there: the whole lines before that are good
MAX_SKIP = 1000  # entries of one and the same microsecond: more than a machine can write in it
EARLIER = 2_000_000  # two seconds before the time asked for are read too, and not shown
WARNING, ERROR, INFO = 4, 3, 6
SLOT = 600  # problems are counted per ten minutes, for the bars above the list
CONTEXT = journal_blocks.NEAR  # the oldest lines of a command are read again by the next: what is before them counts
_FIELDS = "MESSAGE,PRIORITY,_SYSTEMD_UNIT,UNIT,SYSLOG_IDENTIFIER,SYSLOG_FACILITY,_TRANSPORT,_PID,_COMM,CONTAINER_ID"
_WHO = "_SYSTEMD_UNIT,_TRANSPORT,_PID,_COMM"  # what the journal itself writes: always short

_LEVEL_WORD = re.compile(
    r"\blevel\W{1,4}((?i:warn|error|fatal|panic|crit))"  # Docker: level=warning; JSON: "level": "ERROR"
    r"| - (WARN|ERROR|CRITICAL)(?:ING)? - "  # Kiboto's own lines
    r"|\A(WARN|ERROR|CRITICAL)(?:ING)?:\s"
    r"|\A([A-Za-z_][\w.]{0,80}(?:Error|Exception)): "  # the last line of a Python traceback
)
_MESSAGE_AT, _TIME_AT = '"MESSAGE":"', '"__REALTIME_TIMESTAMP":"'
# What differs from one time to the next: times, counts, process numbers, addresses, long ids and the name of a
# container's network card. A short number that belongs to a word stays, it names a thing: nvme0n1, sd12, tank2; so
# does every number after "_" or after a letter with a hyphen: backup_1, dm-0.
# services-log.js has the same rule, and tests/fixtures/log_fold.json holds both to it.
_NUMBERS = re.compile(
    r"0x[0-9a-fA-F]+"
    r"|(?<![A-Za-z0-9_])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])[0-9a-f]{8,}(?![A-Za-z0-9_])"
    r"|(?<=veth)[0-9a-f]+"
    r"|(?<=[0-9]T)[0-9]+"
    r"|(?<![A-Za-z0-9_])(?<![A-Za-z]-)[0-9]+"
    r"|(?<=[A-Za-z])[0-9]{4,}"
)


def fold(who: str, message: str) -> tuple[str, str]:
    """What makes two problems the same: who wrote it and the words. `message` is what the page may show: by the
    whole one, two lines in one row would say that somebody guessed a password right."""
    return who, _NUMBERS.sub("#", message[:400])


def how_serious(priority: int, unit: str, message: str) -> int:
    """A line's level (0 worst, 7 least). Kiboto's and Docker's own word counts where the journal has none."""
    if priority < INFO - 1 or unit not in _OWN_WORDS:
        return priority
    said = _LEVEL_WORD.search(message[:300])
    if not said:
        return priority
    return WARNING if (said[1] or said[2] or said[3] or "").lower() == "warn" else ERROR


def _name(raw: Any) -> str:
    """A unit's or a program's name. Whoever writes to the log can give one of any length, or several."""
    return raw[:300] if isinstance(raw, str) else ""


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


def may_ask(service: str) -> bool:
    """Whether this could be a service here; whether one off the list has failed, only the root service asks."""
    if service in UNITS or service == KERNEL:
        return True
    return _UNIT_NAME.fullmatch(service) is not None and not host_services.is_peoples(service)


def _units_of(service: str, do: Run) -> list[str]:
    """The units whose log is asked for: from the list, and what systemd says has failed right now. `service` itself
    goes into no command."""
    if service == KERNEL:
        return []
    if service in UNITS:
        return [UNITS[service]]
    failed = [unit for unit in host_services.failed_with_a_log(do) if may_ask(unit)]
    if not service:
        return [*UNITS.values(), *failed]
    if service not in failed:
        raise ValueError(NO_SERVICE)
    return [unit for unit in failed if unit == service]


def _own(part: str, entry: dict[str, Any]) -> bool:
    """Whether a line from inside a listed service is the service's own."""
    name, program = _name(entry.get("SYSLOG_IDENTIFIER")), _name(entry.get("_COMM"))
    if part == "ssh" and program and program not in _SENDS["ssh"]:
        return False  # without systemd's sessions, what people start over SSH runs in its service
    if entry.get("_TRANSPORT") == "stdout":
        return name in _PRINTS[part]
    # the second: systemd, just before the program runs ("Failed at step EXEC"), under the end of the program's name
    return name in _SENDS.get(part, ()) or name in {f"({said[-8:]})" for said in _PRINTS[part]}


def _matches(units: list[str], kernel: bool, level: str, worst: int = WARNING) -> list[str]:
    """What journalctl picks by itself: these units' lines, systemd's about them, and the kernel's own. For problems
    that is more than problems where a program writes its own word for them: how_serious() then looks at each line."""
    serious = [f"PRIORITY={n}" for n in range(worst + 1)] if level == "problems" else []
    ways = []
    if units:
        ways.append([*serious, *[f"_SYSTEMD_UNIT={u}" for u in units]])
        ways.append([*serious, "_PID=1", *[f"UNIT={u}" for u in units]])
    if serious and (own := [u for u in units if u in _OWN_WORDS]):
        ways.append([f"_SYSTEMD_UNIT={u}" for u in own])
    if kernel:
        ways.append([*serious, *[f"{field}={value}" for field, value in _KERNELS.items()]])
    return [part for way in ways for part in ("+", *way)][1:]


class _Look:
    """One look: what was found so far, and where the next one goes on."""

    def __init__(
        self, units: list[str], kernel: bool, level: str, find: str, since: int, before: int, skip: int, worst: int
    ) -> None:
        self.units, self.kernel = frozenset(units), kernel
        self.folded, self.find = level == "problems", find.casefold()
        self.since, self.before, self.skip, self.worst = since, before, skip, worst
        self.rows: list[dict[str, Any]] = []
        self.slots: dict[int, int] = {}
        self.looked = self.size = self._kept = 0
        self._row_of: dict[tuple[str, str], dict[str, Any]] = {}
        self._clean: dict[str, str] = {}

    def full(self) -> bool:
        return len(self.rows) >= MAX_ROWS or self.size > MAX_BYTES - 7 * MAX_MESSAGE

    def clean(self, message: str) -> str:
        """The message without its secrets: hidden first, cut to length after."""
        said = self._clean.get(message)
        if said is None:
            hide = journal_blocks.bare(message.strip())
            said = log_secrets.HIDDEN if hide else sanitize_string(message)[:MAX_MESSAGE]
            self._kept += len(message)
            if self._kept < MAX_BYTES:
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
        hidden = log_secrets.may_hold(message) or journal_blocks.bare(message.strip())
        return hidden or self.find in message.casefold()

    def found(self, message: str) -> bool:
        """Whether the word stands in what the page may show."""
        if not self.may_be(message):
            return False
        return self.find in self.clean(message).casefold()

    def passed(self, at: int) -> None:
        """An entry was looked at. The next look starts at its time, past those of the same instant. A later one
        (the clock was set back) is not counted: journalctl does not print it again when asked up to `before`."""
        self.looked += 1
        if at < self.before:
            self.before, self.skip = at, 1
        elif at == self.before:
            self.skip += 1
        if self.skip > MAX_SKIP:
            self.further()

    def further(self) -> None:
        """Past the whole instant: always further, never round in a circle."""
        self.before, self.skip = self.before - 1, 0

    def shown(self, entry: dict[str, Any], unit: str, message: str) -> bool:
        """Whether the line is of what was asked for: journalctl picked it, and what it can't tell apart is here."""
        way, programs = entry.get("_TRANSPORT"), {_name(entry.get(n)) for n in ("_COMM", "SYSLOG_IDENTIFIER")}
        if way == "audit" or programs & _PEOPLES or entry.get("CONTAINER_ID"):  # the last: an app's own output
            return False
        if "MESSAGE" not in entry:  # only passed as a line that is left out (read_here)
            return True
        if way == KERNEL:
            return self.kernel and entry.get("SYSLOG_FACILITY") == "0" and not message.lstrip().startswith(_AUDIT)
        if unit not in self.units:
            return False
        return entry.get("_PID") == "1" or unit not in _BY_UNIT or _own(_BY_UNIT[unit], entry)

    def take(self, entry: dict[str, Any]) -> None:
        at = _number(entry.get("__REALTIME_TIMESTAMP"))
        self.passed(at)
        message = journal_blocks.text_of(entry.get("MESSAGE"))
        unit = _name(entry.get("_SYSTEMD_UNIT"))
        if entry.get("_PID") == "1":  # systemd itself, about a unit; anyone else may write a UNIT of their own
            unit = _name(entry.get("UNIT")) or unit
        if not self.shown(entry, unit, message):
            return
        if not self.folded and self.find and not self.found(message):  # most lines of a search end here
            return
        level = how_serious(_number(entry.get("PRIORITY"), INFO), unit, message)
        if self.folded and (level > self.worst or (self.find and not self.found(message))):
            return
        part = KERNEL if entry.get("_TRANSPORT") == KERNEL else _BY_UNIT.get(unit, "")
        who = part or unit or _name(entry.get("SYSLOG_IDENTIFIER"))
        text, row, key = self.clean(message), None, ("", "")
        if self.folded:
            key = fold(who, text)
            row = self._row_of.get(key)
            self.slots[at // 1_000_000 // SLOT] = self.slots.get(at // 1_000_000 // SLOT, 0) + 1
        if row is not None:
            row["n"] += 1
            row["first"] = min(row["first"], at)
            row["level"] = min(row["level"], level)
            return
        row = {"at": at, "level": level, "part": part, "who": self.clean(who)[:200], "text": text}
        if entry.get("MESSAGE") is None:
            row["long"] = True  # more than 4 kB: the journal's reader leaves it out
        if self.folded:
            row.update(n=1, first=at)
            self._row_of[key] = row
        self.rows.append(row)
        self.size += len(json.dumps(row))


def read_here(
    service: str,
    level: str,
    since: int,
    before: int,
    skip: int,
    find: str,
    do: Run | None = None,
    worst: int = WARNING,
    this_start: bool = False,
) -> dict[str, Any]:
    """Rows of the journal, the newest first, between two times (in millionths of a second). The last two are for
    the root service itself (host_failed_units.py), its operation has no such arguments: problems from which level
    on, and only since the machine started."""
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
    units = _units_of(service, do)
    kernel = service in ("", KERNEL)
    picked = _matches(units, kernel, level, worst)
    look = _Look(units, kernel, level, find, since, before, skip, worst)
    first = max(0, since - EARLIER)  # a line's secret may be known by the one before it

    def lines_of(count: int, fields: str) -> tuple[journal_blocks.Printed, bool]:
        """What journalctl prints, and whether it was ended before it was through."""
        code, out, _err = do(
            [
                "journalctl",
                "--quiet",
                "--reverse",
                "--no-pager",
                "--output=json",
                f"--output-fields={fields}",
                f"--since=@{first // 1_000_000}.{first % 1_000_000:06d}",
                f"--until=@{look.before // 1_000_000}.{look.before % 1_000_000:06d}",
                f"--lines={count}",
                *(["--boot"] if this_start else []),
                *picked,
            ]
        )
        if code not in (0, CUT):  # journalctl's own words can hold a path or a piece of a line: not passed on
            raise RuntimeError("The log could not be read.")
        if isinstance(out, str):
            out = journal_blocks.Printed(raw := out.encode(), len(raw))
        return out, code == CUT

    started, count, ended = time.monotonic(), FIRST_CHUNK, False
    while True:
        began, passed, was = time.monotonic(), look.skip, (look.before, look.skip)
        lines, cut = lines_of(count + passed, _FIELDS)
        ended = not cut and len(lines) < count + passed
        last = len(lines) if ended else len(lines) - CONTEXT
        if cut and last <= passed:  # entries so large that hardly one came: passed as lines that are left out
            lines.close()
            lines, _cut = lines_of(passed + CONTEXT, _WHO)
            ended, last = len(lines) < passed + CONTEXT, len(lines)
        hidden = journal_blocks.pieces(lines)
        until = max(started + SECONDS, time.monotonic() + AT_LEAST)
        for n in range(passed, last):
            if not look.look_at(lines[n], n in hidden):
                ended = True
                break
            if look.full() or time.monotonic() >= until:
                ended = False
                break
        each = max(1, lines.size // max(1, len(lines)))
        lines.close()
        if not ended and (look.before, look.skip) == was:
            look.further()
        if look.before < since:
            look.before, look.skip, ended = since, 0, True
        took, spent = time.monotonic() - began, time.monotonic() - started
        if ended or look.full() or spent >= SECONDS:
            break
        # the next command is as large as the time left allows, and never more than 8 MB of lines
        fits = int(count * (SECONDS - spent) / max(took, 0.001))
        count = max(FIRST_CHUNK, min(CHUNK, fits, CHUNK_BYTES // each))
    return {
        "rows": look.rows,
        "ended": ended,
        "before": look.before,
        "skip": look.skip,
        "looked": look.looked,
        "slots": [[slot * SLOT, n] for slot, n in sorted(look.slots.items())],
    }


def _journal(cmd: list[str]) -> tuple[int, Any, str]:
    """Runs journalctl and keeps the first 16 MB of what it prints, in whole lines: it is ended there. The memory is
    asked for and given back by itself, so the root service is not larger after a look than before it."""
    if cmd[0] != "journalctl":
        return machine_key.run(cmd, timeout=COMMAND_SECONDS)
    try:
        proc = subprocess.Popen(  # noqa: S603  a fixed program; read_here checked what goes into it
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0
        )
    except OSError:
        return 127, "", ""
    late = threading.Timer(COMMAND_SECONDS, proc.kill)
    late.start()
    kept, size = mmap.mmap(-1, MAX_READ), 0
    try:
        with proc, memoryview(kept) as room:
            while size < MAX_READ and (got := proc.stdout.readinto(room[size:])):  # type: ignore[union-attr]
                size += got
            cut = size == MAX_READ
            if cut:
                proc.kill()
    finally:
        late.cancel()
    if cut:
        size = kept.rfind(b"\n", 0, size) + 1
    return CUT if cut else proc.returncode, journal_blocks.Printed(kept, size), ""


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
