"""The log of Services and logs: what the root service reads, refuses, hides and how long it looks."""

import collections
import json
import logging
import os
import pathlib
import re
import sys
import threading
import time

import pytest

from backend import door, helper_access, journal_level, log_secrets, logging_config
from backend.logging_config import sanitize_string
from backend.services import firewall, host_door, host_services, journal_log, security_updates, services_page
from tests.test_oslogs1_mask import HIDDEN, JWT

S = 1_000_000
NOW = 1_767_000_000 * S
EVERYTHING = {"service": "", "level": "all", "since": 0, "before": NOW, "skip": 0, "find": ""}


# the name a listed service's program has in its unit file: what it prints comes with that
PRINTS = {"kiboto-door": "python", "kiboto-name": "python", "kiboto": "python", "docker": "dockerd", "ssh": "sshd"}


def entry(at, text, unit="smbd.service", priority=6, **more):
    own = PRINTS.get((unit or "").removesuffix(".service")) or ("smbd" if unit == "smbd.service" else None)
    as_it_comes = {"_TRANSPORT": "stdout", "SYSLOG_IDENTIFIER": own} if own else {}
    line = {"__REALTIME_TIMESTAMP": str(at), "MESSAGE": text, "_SYSTEMD_UNIT": unit, "PRIORITY": str(priority)}
    return {**line, **as_it_comes, **more}


def picked(cmd):
    """What journalctl is asked to pick by itself: its ways, each a field with the values it may have."""
    ways = [{}]
    for part in cmd[1:]:
        if part == "+":
            ways.append({})
        elif not part.startswith("-"):
            field, value = part.split("=", 1)
            ways[-1].setdefault(field, set()).add(value)
    return ways


class Journal:
    """journalctl as it answers: newest first, from --until back to --since, --lines at most. With `all_of_it` it
    gives every line, whatever was asked for: the root service looks at each one again."""

    def __init__(self, *entries, failed=(), all_of_it=False, transient=()):
        self.entries, self.failed, self.asked, self.all_of_it = list(entries), failed, [], all_of_it
        self.transient = transient

    def __call__(self, cmd):
        self.asked.append(cmd)
        if cmd[:2] == ["systemctl", "list-units"]:
            units = {"cups.service": "active", **dict.fromkeys(self.failed, "failed")}
            return 0, json.dumps([{"unit": u, "active": a, "sub": "x", "description": u} for u, a in units.items()]), ""
        if cmd[0] == "systemctl":
            made = {True: "yes", False: "no"}
            names = cmd[cmd.index("--") + 1 :]
            said = [f"Id={u}\nTransient={made[u in self.transient]}\nLoadState=loaded" for u in names]
            return 0, "\n\n".join(said), ""
        given = dict(a.lstrip("-").split("=", 1) for a in cmd[1:] if a.startswith("--") and "=" in a)
        since, until = (int(given[k][1:].replace(".", "")) for k in ("since", "until"))
        rows = [e for e in self.entries if since <= int(e["__REALTIME_TIMESTAMP"]) <= until]
        if not self.all_of_it:
            rows = [e for e in rows if any(all(e.get(f) in v for f, v in way.items()) for way in picked(cmd))]
        printed = [json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in rows[: int(given["lines"])]]
        return 0, "\n".join(printed), ""


def look(journal, **asked):
    return journal_log.read_here(**{**EVERYTHING, **asked}, do=journal)


def through_the_door(**asked):
    return host_door.handle({"op": "machine.log_read", "args": {**EVERYTHING, **asked}}, 0)


@pytest.fixture
def record(monkeypatch, tmp_path):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "audit.log"))
    return tmp_path / "audit.log"


@pytest.mark.parametrize(
    "asked",
    [
        {"service": "libvirtd"},
        {"service": "cron.service"},  # runs, has not failed
        {"service": "*"},
        {"service": "ssh*.service"},
        {"service": "--file=/etc/shadow"},
        {"service": "/var/log/auth.log"},
        {"service": "../../x.service"},
        {"service": "smbd.service --all"},
        {"service": "x" * 300},
        {"level": "debug"},
        {"level": ""},
        {"since": -1},
        {"since": NOW + 1},
        {"before": 1 << 60},
        {"since": "0"},
        {"skip": -1},
        {"skip": 1001},
        {"skip": 10**9},
        {"skip": True},
        {"find": "x" * 101},
        {"find": "a\x00b"},
        {"find": ["a"]},
        {"file": "/etc/shadow"},
    ],
)
def test_what_the_root_service_refuses(asked, monkeypatch, record):
    journal = Journal()
    monkeypatch.setattr(journal_log, "_journal", journal)
    assert through_the_door(**asked)["ok"] is False
    assert not [cmd for cmd in journal.asked if cmd[0] == "journalctl"]


def test_the_command_is_fixed_and_the_word_is_never_in_it():
    word = "$(reboot); `x` --file=/etc/shadow .* 'a' \"b\""
    journal = Journal(entry(NOW - 5, f"said {word} once"), entry(NOW - 6, "said nothing"))
    got = look(journal, service="smbd", find=word)
    assert [r["text"] for r in got["rows"]] == [f"said {word} once"]
    allowed = {"quiet", "reverse", "no-pager", "output", "output-fields", "since", "until", "lines"}
    with pytest.raises(ValueError, match="no such service"):
        look(journal, service="reboot-shadow.service")  # a name that is well formed goes into no command either
    for cmd in (cmd for cmd in journal.asked if cmd[0] == "journalctl" or "reboot-shadow" in str(cmd)):
        assert cmd[0] == "journalctl"
        assert picked(cmd) == [{"_SYSTEMD_UNIT": {"smbd.service"}}, {"_PID": {"1"}, "UNIT": {"smbd.service"}}]
        assert {part.lstrip("-").split("=")[0] for part in cmd[1:] if part.startswith("-")} <= allowed
        assert not any("reboot" in part or "shadow" in part for part in cmd)


KERNEL = {"unit": None, "_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "kernel"}
SUDO = "sam : TTY=tty1 ; PWD=/home/sam ; USER=root ; COMMAND=/usr/bin/zebra one"
# what the journal of such a machine has beside the services, with the fields as journald writes them
NOT_SHOWN = {
    "sudo at the machine": {"unit": "session-3.scope", "_COMM": "sudo", "SYSLOG_IDENTIFIER": "sudo"},
    "sudo in a listed service": {"unit": "kiboto.service", "_COMM": "sudo", "SYSLOG_IDENTIFIER": "sudo"},
    "sudo that was gone already": {"unit": "docker.service", "SYSLOG_IDENTIFIER": "sudo"},
    "sudo over SSH without sessions": {"unit": "ssh.service", "_COMM": "sudo", "SYSLOG_IDENTIFIER": "sudo"},
    "a program over SSH without sessions": {"unit": "ssh.service", "_COMM": "backup", "SYSLOG_IDENTIFIER": "x"},
    "a program over SSH with a name like SSH's": {"unit": "ssh.service", "_COMM": "sshd-x"},
    "a program over SSH that calls itself sshd": {
        **{"unit": "ssh.service", "_TRANSPORT": "syslog"},
        **{"_COMM": "logger", "SYSLOG_IDENTIFIER": "sshd"},
    },
    "sudoedit": {"unit": "docker.service", "_COMM": "sudoedit"},
    "sudo under another file name": {"unit": "cups.service", "_COMM": "s", "SYSLOG_IDENTIFIER": "sudo"},
    "logger in the Terminal app": {
        **{"unit": "kiboto.service", "_TRANSPORT": "syslog"},
        **{"_COMM": "logger", "SYSLOG_IDENTIFIER": "sam"},
    },
    "crontab in the Terminal app": {
        **{"unit": "kiboto.service", "_TRANSPORT": "syslog"},
        **{"_COMM": "crontab", "SYSLOG_IDENTIFIER": "crontab"},
    },
    "a Python program in the Terminal app": {
        **{"unit": "kiboto.service", "_TRANSPORT": "journal"},
        **{"_COMM": "python", "SYSLOG_IDENTIFIER": "python"},
    },
    "systemd-cat in the Terminal app": {"unit": "kiboto.service", "_COMM": "cat", "SYSLOG_IDENTIFIER": "cat"},
    "a file somebody opened in a shared folder": {
        **{"unit": "smbd.service", "_TRANSPORT": "syslog"},
        **{"_COMM": "smbd[192.0.2.7]", "SYSLOG_IDENTIFIER": "smbd_audit"},
    },
    "su": {"unit": "kiboto-door.service", "_COMM": "su", "SYSLOG_IDENTIFIER": "su"},
    "cron": {"unit": "cron.service", "_COMM": "cron", "SYSLOG_IDENTIFIER": "CRON"},
    "a sign-in": {"unit": "session-3.scope", "_COMM": "login", "SYSLOG_IDENTIFIER": "login"},
    "a sign-in, as logind says it": {"unit": "systemd-logind.service", "_COMM": "systemd-logind"},
    "a session, as systemd says it": {"unit": "init.scope", "_PID": "1", "UNIT": "session-3.scope"},
    "a person's own service": {"unit": "user@1000.service", "_COMM": "zebra"},
    "somebody who says to be systemd": {"unit": "session-3.scope", "_PID": "77", "UNIT": "smbd.service"},
    "a program without a unit": {"unit": None, "SYSLOG_IDENTIFIER": "kernel"},
    "an audit record": {"unit": None, "_TRANSPORT": "audit", "SYSLOG_IDENTIFIER": "audit"},
    "an audit record of a service": {"unit": "ssh.service", "_TRANSPORT": "audit", "SYSLOG_IDENTIFIER": "sshd"},
    "a program in the kernel's log": {**KERNEL, "SYSLOG_FACILITY": "1"},
    "an app, through Docker": {"unit": "docker.service", "_COMM": "dockerd", "CONTAINER_ID": "0a1b2c3d4e5f"},
    "an app, through Docker's syslog": {
        **{"unit": "docker.service", "_TRANSPORT": "syslog"},
        **{"_COMM": "dockerd", "SYSLOG_IDENTIFIER": "0a1b2c3d4e5f"},
    },
    "a session that has failed": {"unit": "session-9.scope"},
    "a job of cron, which has failed": {"unit": "cron.service", "_COMM": "zebra"},
    "a command by systemd-run that failed": {"unit": "run-p1-i2.service", "_COMM": "zebra"},
    "a command by systemd-run under a name": {"unit": "backup.service", "_COMM": "zebra"},
    "systemd about such a command": {"unit": "init.scope", "_PID": "1", "UNIT": "backup.service"},
}


FAILED = ("cups.service", "backup.service", "cron.service", "run-p1-i2.service", "session-9.scope")


@pytest.mark.parametrize("all_of_it", [False, True])
@pytest.mark.parametrize("kind", [*NOT_SHOWN, "an audit record in the kernel's log"])
def test_what_is_not_on_the_list_is_nowhere(kind, all_of_it, os_machine):
    """Not in the list, not found by a search, not counted in the bars and not in the file."""
    text = f"audit: type=1123 audit(1767000000.1:7): pid=9 msg='{SUDO}'" if kind not in NOT_SHOWN else SUDO
    line = entry(NOW - 5, text, priority=3, **NOT_SHOWN.get(kind, KERNEL))
    ours = entry(NOW - 9, "zebra crossing", priority=3)
    state = {"failed": FAILED, "transient": ("backup.service",), "all_of_it": all_of_it}
    journal = Journal(line, ours, **state)
    for level in ("all", "problems"):
        for find in ("", "zebra", "COMMAND"):
            seen = look(journal, level=level, find=find)
            assert [r["text"] for r in seen["rows"]] == ([] if find == "COMMAND" else ["zebra crossing"])
            assert sum(n for _slot, n in seen["slots"]) == (len(seen["rows"]) if level == "problems" else 0)
        for service in ("smbd", "kernel", "ssh", "kiboto", "docker", "cups.service"):
            assert not [r for r in look(journal, level=level, service=service)["rows"] if "COMMAND" in r["text"]]
        os_machine(line, ours, **state)
        file = "".join(services_page.as_file(level=level, **FILE))
        assert "zebra crossing" in file and "COMMAND" not in file


SSHD = {"_TRANSPORT": "syslog", "_COMM": "sshd-session", "SYSLOG_IDENTIFIER": "sshd-session"}


def test_every_listed_service_says_what_its_own_lines_look_like():
    assert set(journal_log._PRINTS) == set(host_services.CORE_SERVICES) >= set(journal_log._SENDS)
    for part, meta in host_services.CORE_SERVICES.items():
        for name in journal_log._PRINTS[part]:
            line = entry(NOW, "zebra", unit=meta["unit"], _TRANSPORT="stdout", SYSLOG_IDENTIFIER=name)
            assert [r["part"] for r in look(Journal(line))["rows"]] == [part]
        for name in journal_log._SENDS.get(part, ()):
            line = entry(NOW, "zebra", unit=meta["unit"], _TRANSPORT="syslog", SYSLOG_IDENTIFIER=name)
            assert [r["part"] for r in look(Journal(line))["rows"]] == [part]
        # any other program in it, however it writes
        for way in ("stdout", "syslog", "journal"):
            line = entry(NOW, "zebra", unit=meta["unit"], _TRANSPORT=way, SYSLOG_IDENTIFIER="backup")
            assert look(Journal(line))["rows"] == []


@pytest.mark.parametrize("name", ["kiboto", "kiboto-door", "kiboto-pools", "kiboto-firewall", "kiboto-screen"])
def test_the_names_are_those_of_the_programs_in_the_unit_files(name):
    text = (pathlib.Path(__file__).parents[1] / "packaging" / f"{name}.service").read_text("utf-8")
    started = re.findall(r"^Exec(?:Start|StartPre|StartPost|StopPost|Stop|Reload)=[-+@:!|]*(\S+)", text, re.M)
    assert started and {os.path.basename(program) for program in started} == journal_log._PRINTS[name]


def test_what_systemd_says_when_a_program_does_not_start_is_shown():
    """It comes from the process that was to become the program, under the end of the program's name."""
    text = "smbd.service: Failed at step EXEC spawning /usr/sbin/smbd: No such file or directory"
    says = {"_TRANSPORT": "journal", "_COMM": "(smbd)", "SYSLOG_IDENTIFIER": "(smbd)"}
    assert [r["text"] for r in look(Journal(entry(NOW, text, **says)))["rows"]] == [text]


def test_all_parts_holds_what_has_failed():
    """In the list, the search, the bars and the file; and the root service finds out itself what has failed."""
    lines = [entry(NOW - 1, "no printer", unit="cups.service", priority=3), entry(NOW - 2, "zebra", priority=3)]
    journal = Journal(*lines, failed=("cups.service",))
    seen = look(journal, level="problems")
    assert [(r["who"], r["text"]) for r in seen["rows"]] == [("cups.service", "no printer"), ("smbd", "zebra")]
    assert sum(n for _slot, n in seen["slots"]) == 2
    assert [r["text"] for r in look(journal, find="printer")["rows"]] == ["no printer"]
    journal.failed = ()
    assert [r["text"] for r in look(journal)["rows"]] == ["zebra"]


def test_all_parts_are_there_when_systemd_does_not_answer():
    class Silent(Journal):
        def __call__(self, cmd):
            return super().__call__(cmd) if cmd[0] == "journalctl" else (1, "", "Failed to connect to bus")

    assert [r["text"] for r in look(Silent(entry(NOW, "zebra")))["rows"]] == ["zebra"]


def test_every_way_into_the_list_is_shown():
    entries = [
        entry(NOW - 1, "Accepted publickey", unit="ssh.service", **SSHD),
        entry(NOW - 2, "Main process exited", unit="init.scope", _PID="1", UNIT="docker.service"),
        entry(NOW - 3, "I/O error, dev sda", **KERNEL),
        entry(NOW - 4, "opened", unit="smbd.service", _COMM="smbd"),
    ]
    rows = look(Journal(*entries))["rows"]
    assert [r["part"] for r in rows] == ["ssh", "docker", "kernel", "smbd"]
    for row, one in zip(rows, entries, strict=True):
        assert look(Journal(*entries), service=row["part"])["rows"] == [row] and row["text"] == one["MESSAGE"]


def test_the_root_service_picks_the_list_when_no_name_is_given(monkeypatch, record):
    journal = Journal()
    monkeypatch.setattr(journal_log, "_journal", journal)
    assert through_the_door(service="", level="all")["ok"] and through_the_door(service="", level="problems")["ok"]
    listed = {meta["unit"] for meta in host_services.CORE_SERVICES.values()}
    everything, problems = (cmd for cmd in journal.asked if cmd[0] == "journalctl")
    own, about, kernel = picked(everything)
    assert own == {"_SYSTEMD_UNIT": listed} and about == {"_PID": {"1"}, "UNIT": listed}
    assert kernel == {"_TRANSPORT": {"kernel"}, "SYSLOG_FACILITY": {"0"}}
    for way in picked(problems):
        assert way.get("PRIORITY") == set("01234") or way == {"_SYSTEMD_UNIT": set(journal_log._OWN_WORDS)}


PEOPLES = [
    *("session-3.scope", "user@1000.service", "user-1000.slice", "init.scope", "run-p1-i2.service", "run-r9.scope"),
    *("cron.service", "crond.service", "atd.service", "anacron.service", "anacron.timer", "getty@tty1.service"),
    *("serial-getty@ttyS0.service", "container-getty@1.service", "console-getty.service", "autovt@tty6.service"),
    *("ssh@0-192.0.2.1:22-192.0.2.7:50122.service", "sshd@1.service", "debug-shell.service", "rescue.service"),
    *("cronie.service", "fcron.service", "incron.service", "dropbear.service", "dropbear@1.service"),
    *("xrdp-sesman.service", "polkit.service", "auditd.service", "tmux@sam.service"),
]


@pytest.mark.parametrize("name", PEOPLES)
def test_what_a_person_runs_is_no_part_even_when_it_failed(name):
    journal = Journal(entry(NOW - 5, SUDO, unit=name), failed=(name,), all_of_it=True)
    with pytest.raises(ValueError, match="no such service"):
        look(journal, service=name)
    assert look(journal)["rows"] == [] and not [cmd for cmd in journal.asked if cmd[0] == "journalctl" and name in cmd]


@pytest.mark.parametrize(
    "name", ["kiboto-pools.service", "cups.service", "at-spi.service", "sshguard.service", "srv.mount"]
)
def test_other_units_are_not_taken_for_a_persons(name):
    assert not host_services.is_peoples(name)


def test_a_command_under_a_name_of_its_own_is_a_persons_too():
    """`systemd-run --unit=backup`, and Kiboto's own unit for a kept terminal session: made while the machine runs."""
    journal = Journal(entry(NOW - 5, SUDO, unit="backup.service"), failed=("backup.service",))
    assert look(journal, service="backup.service")["rows"]
    journal.transient = ("backup.service",)
    with pytest.raises(ValueError, match="no such service"):
        look(journal, service="backup.service")
    assert look(journal)["rows"] == []


def test_a_failed_unit_shows_its_own_lines_without_what_was_typed():
    lines = [entry(NOW - 1, "it broke", unit="cups.service"), entry(NOW - 2, SUDO, unit="cups.service", _COMM="sudo")]
    rows = look(Journal(*lines, failed=("cups.service",)), service="cups.service")["rows"]
    assert [r["text"] for r in rows] == ["it broke"]


def test_a_unit_that_has_failed_may_be_asked_for_and_only_then():
    journal = Journal(entry(NOW - 5, "it broke", unit="cups.service"), failed=("cups.service",))
    assert look(journal, service="cups.service")["rows"][0]["who"] == "cups.service"
    journal.failed = ()
    with pytest.raises(ValueError, match="no such service"):
        look(journal, service="cups.service")


@pytest.mark.parametrize(("line", "secret"), HIDDEN)
def test_a_secret_is_neither_shown_nor_found(line, secret):
    journal = Journal(entry(NOW - 5, line % secret))
    row = look(journal)["rows"][0]
    for part in secret.split():
        assert part not in json.dumps(row)
        assert look(journal, find=part)["rows"] == []
        half = part[: max(4, len(part) // 2)]
        assert half in sanitize_string(line % secret) or look(journal, find=half)["rows"] == []


@pytest.mark.parametrize(("line", "secret"), HIDDEN)
def test_the_quick_look_misses_no_line_with_a_secret(line, secret):
    assert log_secrets.may_hold(line % secret)


def test_a_line_that_may_hold_a_secret_takes_the_same_work_whether_the_word_is_in_it(monkeypatch):
    cleaned = []
    monkeypatch.setattr(journal_log, "sanitize_string", lambda text: cleaned.append(text) or sanitize_string(text))
    journal = Journal(entry(NOW - 5, '{"password": "Hunter2 is-long"}'))
    for word in ("Hunter2", "Hunter3"):
        cleaned.clear()
        look(journal, find=word)
        assert len(cleaned) == 1


def test_the_word_and_the_lines_are_not_in_the_root_services_record(monkeypatch, record):
    monkeypatch.setattr(journal_log, "_journal", Journal(entry(NOW - 5, "zebra here")))
    assert through_the_door(find="zebra")["result"]["rows"]
    monkeypatch.setattr(journal_log, "_journal", lambda _cmd: (1, "", "zebra: password=Hunter2"))
    failed = through_the_door(find="zebra")
    assert failed["ok"] is False and "zebra" not in failed["error"] and "Hunter2" not in failed["error"]
    written = record.read_text()
    assert written.count("machine.log_read") == 2 and "zebra" not in written


def test_two_looks_at_once_and_no_third(record):
    op = host_door.OPERATIONS["machine.log_read"]
    assert op.at_once == 2 and op.gate.acquire(blocking=False) and op.gate.acquire(blocking=False)
    try:
        assert "try again later" in through_the_door()["error"]
    finally:
        op.gate.release()
        op.gate.release()


def test_the_old_way_to_read_a_log_as_root_is_gone():
    assert "host.service_logs" not in host_door.OPERATIONS


def test_going_on_from_an_answer_loses_and_doubles_nothing(monkeypatch):
    monkeypatch.setattr(journal_log, "FIRST_CHUNK", 130)
    entries = [entry(NOW - i // 450 * S, f"line {i}") for i in range(1700)]  # 450 at one instant
    journal, got, before, skip = Journal(*entries), [], NOW, 0
    for _ in range(50):
        seen = look(journal, before=before, skip=skip)
        assert len(seen["rows"]) <= 200
        got += [r["text"] for r in seen["rows"]]
        before, skip = seen["before"], seen["skip"]
        if seen["ended"]:
            break
    assert got == [e["MESSAGE"] for e in entries]


def test_a_clock_that_was_set_back_does_not_hold_the_look_forever():
    entries = [entry(NOW - 5, "a"), entry(NOW - 1, "b"), entry(NOW - 9, "c")]
    seen = look(Journal(*entries))
    assert seen["ended"] and len(seen["rows"]) == 3 and seen["before"] == NOW - 9


def test_the_page_goes_on_past_more_entries_of_one_instant_than_it_counts():
    entries = [entry(NOW - 5, f"line {i}") for i in range(1500)] + [entry(NOW - 9, "older")]
    journal, got, before, skip = Journal(*entries), [], NOW, 0
    for _ in range(20):
        seen = look(journal, before=before, skip=skip)
        got += [r["text"] for r in seen["rows"]]
        before, skip = seen["before"], seen["skip"]
        assert skip <= journal_log.MAX_SKIP
        if seen["ended"]:
            break
    assert seen["ended"] and got[:1000] == [f"line {i}" for i in range(1000)] and got[-1] == "older"
    assert len(got) == len(set(got))


def _program(tmp_path, monkeypatch, body):
    """A journalctl of its own, first in the path."""
    tool = tmp_path / "journalctl"
    tool.write_text(f"#!{sys.executable}\nimport json, sys, time\n{body}")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)


ROW = """
NOW = __NOW__
def row(n, size, **more):
    e = {"__REALTIME_TIMESTAMP": str(NOW - n * 1000000), "_SYSTEMD_UNIT": "smbd.service", "PRIORITY": "6"}
    e |= {"_TRANSPORT": "stdout", "SYSLOG_IDENTIFIER": "smbd"}
    return json.dumps({**e, "MESSAGE": f"line {n} " + "x " * size, **more}, separators=(",", ":"))
given = dict(a.lstrip("-").split("=", 1) for a in sys.argv[1:] if "=" in a)
until, count = int(given["until"][1:].replace(".", "")), int(given["lines"])
first = (NOW - until + 999999) // 1000000
""".replace("__NOW__", str(NOW))


def test_what_a_command_prints_is_read_up_to_a_size_and_no_line_is_lost(tmp_path, monkeypatch):
    """A log without an end, of long lines: what comes is cut in the middle of one."""
    _program(tmp_path, monkeypatch, ROW + "while True:\n    print(row(first, 1900)); first += 1\n")
    monkeypatch.setattr(journal_log, "MAX_READ", 1_000_000)
    code, out, _err = journal_log._journal(["journalctl", f"--until=@{NOW // S}.000000", "--lines=5"])
    assert code == journal_log.CUT and 990_000 < out.size <= 1_000_000 and out[len(out) - 1].endswith('"}')
    before, skip, got = NOW, 0, []
    for _ in range(3):
        seen = journal_log.read_here(**{**EVERYTHING, "before": before, "skip": skip})
        assert seen["rows"] and not seen["ended"]
        got += [int(r["text"].split()[1]) for r in seen["rows"]]
        before, skip = seen["before"], seen["skip"]
    assert got == list(range(len(got))) and len(got) > 300


def test_entries_too_large_to_read_are_passed_as_lines_left_out(tmp_path, monkeypatch):
    """Whoever writes to the journal may give an entry a thousand messages, each as long as they like."""
    body = """
for n in range(first, min(400, first + count)):
    if "MESSAGE" not in given["output-fields"]:
        print(json.dumps({"__REALTIME_TIMESTAMP": str(NOW - n * 1000000)}, separators=(",", ":")))
    else:
        print(row(n, 1, MESSAGE=["y" * 4000] * 100) if 100 <= n < 230 else row(n, 1))
"""
    _program(tmp_path, monkeypatch, ROW + body)
    monkeypatch.setattr(journal_log, "MAX_READ", 1_000_000)
    before, skip, got = NOW, 0, []
    for _ in range(30):
        seen = journal_log.read_here(**{**EVERYTHING, "before": before, "skip": skip})
        got += [(NOW - r["at"]) // S for r in seen["rows"]]
        before, skip = seen["before"], seen["skip"]
        if seen["ended"]:
            break
    assert seen["ended"] and got == list(range(400))


def test_a_command_that_hangs_is_ended(tmp_path, monkeypatch):
    _program(tmp_path, monkeypatch, "time.sleep(60)")
    monkeypatch.setattr(journal_log, "COMMAND_SECONDS", 0.5)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="could not be read"):
        journal_log.read_here(**EVERYTHING)
    assert time.monotonic() - began < 10


def test_lines_that_take_long_end_the_look_too(monkeypatch):
    """Not only between two commands: the lines of one can take minutes."""
    clock = [0.0]
    monkeypatch.setattr(journal_log.time, "monotonic", lambda: clock[0])
    real = journal_log._Look.look_at

    def slowly(self, *args):
        clock[0] += 0.5
        return real(self, *args)

    monkeypatch.setattr(journal_log._Look, "look_at", slowly)
    entries = [entry(NOW - i * S, f"line {i}") for i in range(20)]
    journal, got, before, skip = Journal(*entries), [], NOW, 0
    for _ in range(9):
        seen = look(journal, before=before, skip=skip)
        assert seen["looked"] <= 6
        got += [r["text"] for r in seen["rows"]]
        before, skip = seen["before"], seen["skip"]
        if seen["ended"]:
            break
    assert seen["ended"] and got == [e["MESSAGE"] for e in entries]


def test_a_look_ends_after_three_seconds_and_says_how_far_it_came(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(journal_log.time, "monotonic", lambda: clock[0])

    class Slow(Journal):
        def __call__(self, cmd):
            clock[0] += 1.1 if cmd[0] == "journalctl" else 0
            return super().__call__(cmd)

    journal = Slow(*[entry(NOW - i * S, "nothing of note") for i in range(9000)])
    seen = look(journal, find="zebra")
    assert (
        [cmd[0] for cmd in journal.asked[-3:]] == ["journalctl"] * 3 and seen["ended"] is False and seen["rows"] == []
    )
    assert seen["looked"] == 1000 + 1727 + 1000 or seen["looked"] >= 3000
    assert seen["before"] == NOW - (seen["looked"] - 1) * S


def test_an_answer_stays_under_its_size():
    seen = look(Journal(*[entry(NOW - i, "\u00e4" * 5000 + str(i)) for i in range(300)]))
    assert len(json.dumps(seen)) <= journal_log.MAX_BYTES < door.MAX_REPLY
    assert seen["ended"] is False and all(len(r["text"]) == journal_log.MAX_MESSAGE for r in seen["rows"])


def test_the_same_problem_is_one_row_with_how_often_and_since_when():
    entries = [entry(NOW - i * 700 * S, f"port {i} taken", priority=3) for i in range(24)]
    entries.insert(3, entry(NOW - 3 * 700 * S, "all is well"))
    seen = look(Journal(*entries), level="problems")
    (row,) = seen["rows"]
    assert (row["n"], row["at"], row["first"], row["text"]) == (24, NOW, NOW - 23 * 700 * S, "port 0 taken")
    assert sum(n for _slot, n in seen["slots"]) == 24 and len(seen["slots"]) > 20
    assert all(slot % 600 == 0 for slot, _n in seen["slots"])


def test_a_row_does_not_say_that_a_guess_was_right():
    """Two lines that differ only in what is hidden are one row, whether the second guessed it or not."""
    for guess in ("Hunter2xyz", "Hunter3xyz", "another"):
        lines = [
            entry(NOW - 5, "bad password=Hunter2xyz", priority=3),
            entry(NOW - 4, f"bad password={guess}", priority=3),
        ]
        assert [r["n"] for r in look(Journal(*lines), level="problems")["rows"]] == [2]


def test_numbers_are_ignored_and_names_with_a_number_are_not():
    told = json.loads((pathlib.Path(__file__).parent / "fixtures" / "log_fold.json").read_text("utf-8"))["groups"]
    keys = [{journal_log.fold("x", line) for line in group} for group in told]
    assert all(len(key) == 1 for key in keys)
    assert len(set.union(*keys)) == len(told)


@pytest.mark.parametrize(
    ("unit", "text", "level"),
    [
        ("docker.service", 'time="2026-12-28T10:00:00Z" level=error msg="no"', 3),
        ("docker.service", 'time="2026-12-28T10:00:00Z" level=warning msg="hm"', 4),
        ("docker.service", 'time="2026-12-28T10:00:00Z" level=info msg="error is a word here"', 6),
        ("kiboto.service", "2026-12-28 10:00:00,1 - Kiboto - WARNING - hm", 4),
        ("kiboto.service", '{"timestamp": "x", "level": "ERROR", "message": "no"}', 3),
        ("kiboto.service", "ERROR:    Exception in ASGI application", 3),
        ("kiboto-name.service", "OSError: [Errno 98] Address already in use", 3),
        ("kiboto.service", "2026-12-28 10:00:00,1 - Kiboto - INFO - ERROR: is a word here", 6),
        ("smbd.service", "ERROR: only the journal's own level counts here", 6),
    ],
)
def test_lines_that_say_themselves_how_serious_they_are(unit, text, level):
    assert journal_log.how_serious(6, unit, text) == level
    assert bool(look(Journal(entry(NOW, text, unit=unit)), level="problems")["rows"]) is (level <= 4)


def test_bytes_colours_and_very_long_lines():
    coloured = list(b"at \x1b[31mpass\x1b[0mword=Hunter2\x1b[0m \xc3\xa4")
    rows = look(Journal(entry(NOW, coloured), entry(NOW - 1, None)))["rows"]
    assert rows[0]["text"] == "at password=[REDACTED] \u00e4"
    assert rows[1]["long"] is True and rows[1]["text"] == ""


def test_who_wrote_it():
    rows = look(
        Journal(
            entry(NOW, "Started", unit="init.scope", _PID="1", UNIT="smbd.service"),
            entry(NOW - 1, "not me", unit="docker.service", UNIT="kiboto.service"),
            entry(NOW - 2, "usb", **KERNEL),
        )
    )["rows"]
    want = [("smbd", "smbd"), ("docker", "docker"), ("kernel", "kernel")]
    assert [(r["part"], r["who"]) for r in rows] == want


# ---- the page


@pytest.fixture
def os_machine(monkeypatch):
    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: True)

    def journal(*entries, **more):
        j = Journal(*entries, **more)
        monkeypatch.setattr(journal_log.door, "via", lambda _op, here, **args: here(**args, do=j))
        return j

    return journal


def test_the_log_over_the_api(client, auth_headers, os_machine):
    os_machine(entry(NOW - 5, "it broke", priority=3), entry(NOW - 6, f"session {JWT} refused"))
    seen = client.get(f"/api/system/machine/log?level=all&before={NOW}", headers=auth_headers).json()
    assert [r["text"] for r in seen["rows"]] == ["it broke", "session [REDACTED] refused"]
    for bad in ("service=nope", "service=cron.service"):
        assert client.get(f"/api/system/machine/log?{bad}", headers=auth_headers).status_code == 404
        assert bad.endswith("cron.service") or (
            client.get(f"/api/system/machine/log/file?{bad}", headers=auth_headers).status_code == 404
        )
    for bad in ("level=x", "since=-1", "skip=999999999", f"find={'x' * 101}", f"since={NOW}&before=5"):
        assert client.get(f"/api/system/machine/log?{bad}", headers=auth_headers).status_code in (400, 422)
    assert client.get(f"/api/system/machine/log/file?since={NOW}&before=5", headers=auth_headers).status_code == 400


def test_the_log_is_not_for_an_api_token(client, os_machine, monkeypatch):
    from backend.users_db import create_scoped_api_token, get_user_by_username

    os_machine(entry(NOW, "x"))
    raw, _meta = create_scoped_api_token(get_user_by_username("admin")["id"], "a script", scopes=["*"])
    client.cookies.clear()
    token = {"Authorization": f"Bearer {raw}"}
    for path in ("/api/system/machine/log", "/api/system/machine/log/file"):
        said = client.get(path, headers=token)
        assert said.status_code == 403 and said.json()["error"] == "session_required"
    # how the services are, it may still read, without the lines that say why one stopped
    told = []
    monkeypatch.setattr(services_page, "look", lambda with_log: told.append(with_log) or {"managed": True})
    assert client.get("/api/system/machine/services", headers=token).status_code == 200 and told == [False]


@pytest.mark.parametrize("path", ["services", "services/smbd/restart", "log", "log/file"])
def test_a_helper_has_neither_the_services_nor_the_log(path):
    method = "POST" if path.endswith("restart") else "GET"
    assert helper_access.refusal(method, f"/api/system/machine/{path}")
    assert helper_access.refusal(method, f"/api/v1/system/machine/{path}")


def test_a_busy_or_broken_log_is_said_without_its_words(client, auth_headers, os_machine, monkeypatch):
    os_machine()

    def fails(why):
        def read(*_a, **_k):
            raise RuntimeError(why)

        monkeypatch.setattr(journal_log, "read", read)
        return client.get("/api/system/machine/log", headers=auth_headers)

    assert fails("machine.log_read is running as often as it may at once: try again later").status_code == 429
    broken = fails("zebra")
    assert broken.status_code == 502 and "zebra" not in broken.text


def test_nothing_of_it_where_the_host_is_not_kibotos(client, auth_headers, monkeypatch):
    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: False)
    for path in ("/api/system/machine/log", "/api/system/machine/log/file"):
        assert client.get(path, headers=auth_headers).status_code == 409


def test_the_file_says_what_is_hidden_and_has_every_line_once(client, auth_headers, os_machine):
    os_machine(*[entry(NOW - i * S, f"line {i} password=Hunter2") for i in range(450)])
    got = client.get(f"/api/system/machine/log/file?level=all&before={NOW}", headers=auth_headers)
    assert got.headers["content-disposition"].startswith('attachment; filename="kiboto-log-')
    head, body = got.text.split("\n\n", 1)
    assert "are replaced by [REDACTED]" in head and "Names of people, addresses and file names" in head
    lines = body.splitlines()
    assert len(lines) == 450 and "Hunter2" not in got.text
    assert all(f"smbd: line {i} password=[REDACTED]" in line for i, line in enumerate(lines))


FILE = {"service": "", "since": 0, "before": NOW, "find": ""}


def test_the_file_folds_problems_over_all_looks(os_machine, monkeypatch):
    monkeypatch.setattr(journal_log, "MAX_ROWS", 1)
    os_machine(*[entry(NOW - i * S, f"disk {'abc'[i % 3]} broke", priority=3) for i in range(9)])
    text = "".join(services_page.as_file(level="problems", **FILE))
    rows = text.split("\n\n", 1)[1].splitlines()
    assert len(rows) == 3 and all("(3 times, first " in r for r in rows)


def test_the_file_ends_at_its_size(os_machine, monkeypatch):
    os_machine(*[entry(NOW - i * S, "x" * 100) for i in range(900)])
    monkeypatch.setattr(services_page, "FILE_ROWS", 500)
    text = "".join(services_page.as_file(level="all", **FILE))
    assert text.count("x" * 100) == 500 and "There are older lines" in text


def test_a_file_nobody_waits_for_is_not_made_to_its_end(os_machine, monkeypatch):
    """The server only notices between two pieces that nobody is there: a look that finds nothing gives one too."""
    looks = []

    def read(**asked):
        looks.append(1)
        return {"rows": [], "ended": False, "before": NOW - len(looks), "skip": 1}

    monkeypatch.setattr(journal_log, "read", read)
    made = services_page.as_file(level="problems", **FILE)
    next(made)
    for n in range(1, 4):
        assert next(made) == "" and len(looks) == n
    made.close()
    assert len(looks) == 3


@pytest.mark.parametrize("level", ["problems", "all"])
def test_a_file_that_takes_too_long_ends_and_says_so(os_machine, monkeypatch, level):
    clock = [0.0]

    def read(**asked):
        clock[0] += 70
        row = {"at": asked["before"], "level": 3, "who": "x", "text": "it broke", "n": 1, "first": asked["before"]}
        return {"rows": [row], "ended": False, "before": asked["before"] - S, "skip": 1}

    monkeypatch.setattr(journal_log, "read", read)
    monkeypatch.setattr(services_page.time, "monotonic", lambda: clock[0])
    text = "".join(services_page.as_file(level=level, **FILE))
    assert text.count("it broke") == (1 if level == "problems" else 5)
    assert "The file ends here, after 5 minutes of looking" in text.splitlines()[-1]


def test_a_busy_root_service_is_asked_again_for_the_file(os_machine, monkeypatch):
    os_machine(entry(NOW, "hello"))
    real, tries = journal_log.read, []

    def read(**asked):
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("busy: try again later")
        return real(**asked)

    def broken(**_asked):
        raise RuntimeError("zebra")

    monkeypatch.setattr(journal_log, "read", read)
    monkeypatch.setattr(services_page.time, "sleep", lambda _s: None)
    assert "hello" in "".join(services_page.as_file(level="all", **FILE))
    monkeypatch.setattr(journal_log, "read", broken)
    text = "".join(services_page.as_file(level="all", **FILE))
    assert "The rest could not be read" in text and "zebra" not in text


def test_files_saved_at_once_leave_a_place_free_for_the_page(os_machine, monkeypatch):
    """The root service reads for two at once: two files together take one of the places, in turns."""
    os_machine(*[entry(NOW - i * S, f"line {i}") for i in range(30)])
    monkeypatch.setattr(journal_log, "MAX_ROWS", 3)
    real, running, most, count = journal_log.read, [], [], threading.Lock()

    def read(**asked):
        with count:
            running.append(1)
            most.append(len(running))
        time.sleep(0.005)
        try:
            return real(**asked)
        finally:
            with count:
                running.pop()

    monkeypatch.setattr(journal_log, "read", read)
    files = []
    makers = [
        threading.Thread(target=lambda: files.append("".join(services_page.as_file(level="all", **FILE))))
        for _ in range(3)
    ]
    for maker in makers:
        maker.start()
    for maker in makers:
        maker.join(30)
    assert len(files) == 3 and all("line 0" in text and "line 29" in text for text in files)
    assert max(most) == 1


def _services(monkeypatch, *states):
    rows = [{"id": i, "state": s, "since": 0, "changed": 5, "restarts": 0} for i, s in states]
    seen = {"managed": True, "services": rows, "others": [], "others_running": 0, "failed_count": 0}
    monkeypatch.setattr(host_services, "list_services", lambda: seen)
    monkeypatch.setattr(services_page.host_services, "list_services", lambda: seen)


def test_a_part_that_is_switched_off_says_so_though_it_runs(monkeypatch):
    for on in (True, False):
        _services(monkeypatch, ("kiboto-firewall", "running"), ("unattended-upgrades", "running"), ("smbd", "running"))
        monkeypatch.setattr(firewall, "state", lambda on=on: {"enabled": on})
        monkeypatch.setattr(security_updates, "on", lambda on=on: on)
        rows = {r["id"]: r for r in services_page.look(False)["services"]}
        assert rows["kiboto-firewall"]["on"] is on and rows["unattended-upgrades"]["on"] is on
        assert "on" not in rows["smbd"]


def test_all_reasons_together_have_one_time(monkeypatch):
    """The page waits fifteen seconds: with five parts stopped, looking for each reason could take longer."""
    clock, asked = [0.0], []

    def read(service, *_a):
        clock[0] += 4
        asked.append(service)
        return {"rows": []}

    _services(monkeypatch, *((name, "failed") for name in ("smbd", "nmbd", "docker", "ssh", "zfs-zed")))
    monkeypatch.setattr(journal_log, "read", read)
    monkeypatch.setattr(services_page.time, "monotonic", lambda: clock[0])
    seen = services_page.look(True)
    assert clock[0] <= 11 and asked == ["smbd", "nmbd"]
    assert ["why" in r for r in seen["services"]] == [True, True, False, False, False] and seen["failed_count"] == 5


# ---- Kiboto's own lines


def test_kibotos_own_lines_carry_their_level_into_the_journal(monkeypatch):
    root = logging.Logger("root")
    here, other = logging.StreamHandler(sys.stderr), logging.StreamHandler(sys.stdout)
    for handler in (here, other):
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(handler)
    monkeypatch.setattr(journal_level, "to_journal", lambda: False)
    journal_level.mark_lines(root)
    line = logging.LogRecord("x", logging.ERROR, "f", 1, "broke\nin two", None, None)
    assert here.format(line) == "ERROR broke\nin two"
    monkeypatch.setattr(journal_level, "to_journal", lambda: True)
    journal_level.mark_lines(root)
    journal_level.mark_lines(root)  # once is enough
    assert here.format(line) == "<3>ERROR broke\n<6>in two"
    assert other.format(line) == "ERROR broke\nin two"
    line.levelno = logging.INFO
    assert here.format(line).startswith("<6>")


def test_the_mark_reaches_nobody_who_reads_kibotos_log_elsewhere(monkeypatch, tmp_path):
    """The diagnostics file reads the lines kept in memory, and the log file is a file: neither has the mark."""
    root = logging.Logger("x")
    kept, file = logging_config.RingBufferHandler(), logging.FileHandler(tmp_path / "kiboto.log")
    screen = logging.StreamHandler(sys.stderr)
    for handler in (kept, file, screen):
        root.addHandler(handler)
    monkeypatch.setattr(logging_config, "LOG_RING_BUFFER", collections.deque(maxlen=5))
    monkeypatch.setattr(journal_level, "to_journal", lambda: True)
    journal_level.mark_lines(root)
    assert isinstance(screen.formatter, journal_level.JournalFormatter)
    root.removeHandler(screen)
    root.error("disk went away")
    assert "disk went away" in logging_config.get_recent_logs(5)[0]
    for text in (*logging_config.get_recent_logs(5), (tmp_path / "kiboto.log").read_text()):
        assert "disk went away" in text and "<" not in text


def test_a_traceback_is_an_error_in_its_first_and_last_line():
    try:
        raise OSError(98, "Address already in use")
    except OSError:
        line = logging.LogRecord("x", logging.WARNING, "f", 1, "did not start", None, sys.exc_info())
    lines = journal_level.JournalFormatter(logging.Formatter("%(message)s")).format(line).splitlines()
    assert lines[0] == "<4>did not start" and lines[-1] == "<4>OSError: [Errno 98] Address already in use"
    assert all(text.startswith("<6>") for text in lines[1:-1])


def test_it_knows_whether_it_writes_to_the_journal(monkeypatch, tmp_path):
    monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    assert journal_level.to_journal() is False
    with open(tmp_path / "log", "w") as f:
        monkeypatch.setattr(sys, "stderr", f)
        here = os.fstat(f.fileno())
        monkeypatch.setenv("JOURNAL_STREAM", f"{here.st_dev}:{here.st_ino}")
        assert journal_level.to_journal() is True


# made up: the letters of a key, and its last line, which is shorter
BODY = [f"MIIEvQ{n:02d}IBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7Hunter2abc" for n in range(26)]
TAIL = "q9Hunter2Zx=="
KEY = ["-----BEGIN PRIVATE KEY-----", *BODY, TAIL, "-----END PRIVATE KEY-----"]


def _printed(lines, start=NOW - 100 * S, pid="7", **more):
    """What a program prints: every line an entry of its own, the newest first; another program in between."""
    mine = [entry(start + n * 10, line, _PID=pid, **more) for n, line in enumerate(lines)]
    other = [entry(start + n * 10 + 5, f"other says {n}", unit="docker.service", _PID="8") for n in range(len(lines))]
    return sorted([*mine, *other], key=lambda e: -int(e["__REALTIME_TIMESTAMP"]))


def test_a_key_printed_line_by_line_is_hidden_wherever_a_page_begins_or_ends():
    entries = _printed(["starting", *KEY, "ready"])
    journal = Journal(*entries)
    whole = look(journal)
    said = json.dumps(whole)
    assert "Hunter2" not in said and "MIIE" not in said
    assert "ready" in said and "starting" in said and "other says 3" in said
    for one in entries:
        at = int(one["__REALTIME_TIMESTAMP"])
        for asked in ({"before": at}, {"since": at}, {"since": at, "before": at}, {"since": at, "find": "Hunter2"}):
            got = look(journal, **asked)
            told = [r for r in got["rows"] if "Hunter2" in r["text"]]
            # its last line alone, asked for by its very instant, says nothing about what it is a piece of
            assert not told or (asked.get("since") == asked.get("before") == at and told[0]["text"] == TAIL), asked


def test_a_key_that_was_cut_off_is_hidden_too():
    two = [*KEY[:-1], KEY[-1] + KEY[0], *BODY[:5]]  # one file behind the other, with no line break between them
    for lines in (KEY[:9], KEY[9:], BODY[3:9], two):
        assert "Hunter2" not in json.dumps(look(Journal(*_printed(["starting", *lines, "it goes on"]))))


def _as_printed(text):
    """journalctl gives a message with a sign that can't be printed as its bytes."""
    return text if all(c.isprintable() or c in "\n\t" for c in text) else list(text.encode())


LOOKS = ["{}", "\x1b[1m{}\x1b[0m", "\x1b[38;5;214m{}\x1b(B\x1b[m", "{}\r", "  {} ", "\t{}\t"]


@pytest.mark.parametrize("look_of", LOOKS)
@pytest.mark.parametrize(
    "name",
    [
        '"password":',
        "'token':",
        "passphrase:",
        "DB_PASSWORD=",
        '"client_secret" :',
        "Initial password: ",
        "pin password:\t",
    ],
)
def test_a_value_on_the_line_below_its_name_is_hidden(name, look_of, os_machine):
    printed = [_as_printed(look_of.format(line)) for line in ("{", name, '"Hunter2 is-long"', "}", "ready")]
    entries = _printed(printed)
    journal = Journal(*entries)
    said = json.dumps(look(journal))
    assert "Hunter2" not in said and "ready" in said and "is-long" not in said
    for word in ("Hu", "Hunter2", "is-long"):
        assert not [r for r in look(journal, find=word)["rows"] if "other says" not in r["text"]]
    value = int(entries[4]["__REALTIME_TIMESTAMP"])
    assert "Hunter2" not in json.dumps(look(journal, since=value))  # its name is older than what was asked for
    os_machine(*entries)
    text = "".join(services_page.as_file(level="all", **FILE))
    assert "Hunter2" not in text and "ready" in text


@pytest.mark.parametrize("look_of", LOOKS)
def test_a_key_in_colour_or_with_other_line_ends_is_hidden(look_of, os_machine):
    entries = _printed([_as_printed(look_of.format(line)) for line in ["starting", *KEY, "ready"]])
    journal = Journal(*entries)
    os_machine(*entries)
    for said in (json.dumps(look(journal)), "".join(services_page.as_file(level="all", **FILE))):
        assert "Hunter2" not in said and "PRIVATE KEY" not in said and "starting" in said and "ready" in said
    assert look(journal, find="Hunter2")["rows"] == look(journal, find="PRIVATE KEY")["rows"] == []


def test_a_value_is_hidden_when_its_name_only_comes_with_the_next_command():
    """A search reads the log in several commands: the value can be the last line of one, its name the first of the next."""
    first = journal_log.FIRST_CHUNK
    for newer in (first - 2, first - 1, first):
        noise = [entry(NOW - n * 10, f"line {n}", _PID="7") for n in range(1, first * 2)]
        at = int(noise[newer - 1]["__REALTIME_TIMESTAMP"])
        value, name = entry(at - 1, '"Hunter2 is-long"', _PID="7"), entry(at - 2, '"password":', _PID="7")
        journal = Journal(*noise[:newer], value, name, *noise[newer:])
        assert look(journal, find="Hunter2")["rows"] == [] and len(journal.asked) > 1


def test_a_made_up_beginning_hides_neither_itself_nor_what_happened_after_it():
    """SSH writes down the name a stranger tries: "-----BEGIN A PRIVATE KEY-----" is one, too."""
    name = "Invalid user -----{} A PRIVATE KEY----- from 198.51.100.7"
    plain = [name.format("BEGIN"), "Accepted password for sam from 192.0.2.7", name.format("END"), "it goes on"]
    rows = look(Journal(*_printed([plain[0], plain[1], plain[2], *KEY, plain[3]], unit="ssh.service", _COMM="sshd")))[
        "rows"
    ]
    said = "\n".join(r["text"] for r in rows)
    assert "Accepted password for sam" in said and "it goes on" in said and "Hunter2" not in said
    assert said.count("Invalid user") == 2 == said.count("from 198.51.100.7")


@pytest.mark.parametrize(
    "message", ["the key -----BEGIN PRIVATE KEY-----MIIEHunter2", f"{TAIL}-----END PRIVATE KEY----- ok"]
)
def test_a_piece_of_a_key_beside_its_marker_is_hidden(message):
    assert "Hunter2" not in json.dumps(look(Journal(entry(NOW - 5, message))))


def test_what_only_looks_like_it_stays_readable():
    plain = ["Traceback (most recent call last):", "value one", "0" * 64, "a" * 40, "listening on:", "port 80"]
    rows = look(Journal(*_printed(plain)))["rows"]
    assert set(plain) <= {r["text"] for r in rows}


def test_a_message_of_several_lines_is_hidden_as_a_whole():
    text = "\n".join(["loaded", *KEY, '{"password":', '  "Hunter2 is-long"}', "done"])
    row = look(Journal(entry(NOW - 5, text)))["rows"][0]
    assert "Hunter2" not in row["text"] and row["text"].startswith("loaded") and row["text"].endswith("done")


def test_a_search_finds_the_same_as_reading_every_line():
    texts = [
        "plain zebra",
        'with "zebra" quoted',
        "Zebra\tand tab",
        "back\\slash zebra",
        "nothing",
        "\u2028 zebra",
        "ZÈBRE",
    ]
    journal = Journal(*[entry(NOW - n, t) for n, t in enumerate(texts, 1)])
    every = look(journal)["rows"]
    for word in ("zebra", '"zebra"', "zèbre", "\\slash", "nothing", "absent"):
        got = look(journal, find=word)
        assert got["rows"] == [r for r in every if word.casefold() in r["text"].casefold()]
        assert got["looked"] == len(texts)


@pytest.mark.parametrize("text", [KEY[0], KEY[-1], '"password":', "eyJ-" * 1000, BODY[0], "-----BEGIN " * 300])
def test_a_log_made_to_be_slow_is_not(text):
    """Anybody who can sign in may write lines into the log: a whole look of them stays quick."""
    units = list(journal_log.UNITS.values())
    rows = [entry(NOW - n, text, _PID=str(n % 3 + 7), unit=units[n % 7]) for n in range(3000)]
    began = time.perf_counter()
    look(Journal(*rows))
    assert time.perf_counter() - began < 5  # well under a second


def test_half_a_megabyte_made_to_be_slow_is_not():
    began = time.perf_counter()
    sanitize_string("eyJ-" * 131_072 + "\x01")
    assert time.perf_counter() - began < 5  # a second at most


@pytest.mark.parametrize("problem", [ValueError, RuntimeError, OSError])
def test_reader_errors_stay_out_of_the_log_and_download(client, auth_headers, os_machine, monkeypatch, problem):
    os_machine(entry(NOW, "hello"))
    warnings = []

    def broken(*args, **kwargs):
        raise problem("private journal reader details")

    monkeypatch.setattr(journal_log, "read", broken)
    monkeypatch.setattr(services_page.logger, "warning", lambda msg, *args, **kw: warnings.append(msg % args))
    page = client.get("/api/system/machine/log", headers=auth_headers)
    assert page.status_code == (400 if problem is ValueError else 502)
    file = client.get("/api/system/machine/log/file", headers=auth_headers)
    assert "The rest could not be read" in file.text
    assert warnings and "private journal reader details" not in page.text + file.text + str(warnings)


@pytest.mark.parametrize("reply", ["internal failure", {"rows": [{"text": "private detail"}]}, None])
def test_file_stops_on_malformed_journal_replies(monkeypatch, reply):
    row = {"at": NOW, "level": 3, "who": "x", "text": "safe", "extra": "private detail"}
    valid = {"rows": [row], "ended": False, "before": NOW - S, "skip": 1}
    pages = iter([valid, reply if reply is not None else {**valid, "rows": [{**row, "at": 10**30}]}])
    monkeypatch.setattr(journal_log, "read", lambda **_asked: next(pages))
    text = "".join(services_page.as_file(level="all", **FILE))
    assert "safe" in text and "The rest could not be read" in text
    assert "private detail" not in text and "internal failure" not in text
