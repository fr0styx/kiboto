"""The log of Services and logs: what the root service reads, refuses, hides and how long it looks."""

import collections
import json
import logging
import os
import sys
import threading
import time

import pytest

from backend import door, helper_access, journal_level, log_secrets, logging_config
from backend.logging_config import sanitize_string
from backend.services import host_door, host_services, journal_log, services_page
from tests.test_oslogs1_mask import HIDDEN, JWT

S = 1_000_000
NOW = 1_767_000_000 * S
EVERYTHING = {"service": "", "level": "all", "since": 0, "before": NOW, "skip": 0, "find": ""}


def entry(at, text, unit="smbd.service", priority=6, **more):
    return {"__REALTIME_TIMESTAMP": str(at), "MESSAGE": text, "_SYSTEMD_UNIT": unit, "PRIORITY": str(priority), **more}


class Journal:
    """journalctl as it answers: newest first, from --until back to --since, --lines at most."""

    def __init__(self, *entries, failed=()):
        self.entries, self.failed, self.asked = list(entries), failed, []

    def __call__(self, cmd):
        self.asked.append(cmd)
        if cmd[0] == "systemctl":
            return (0, "failed\n" if cmd[-1] in self.failed else "active\n", "")
        given = dict(a.lstrip("-").split("=", 1) for a in cmd[1:] if a.startswith("--") and "=" in a)
        since, until = (int(given[k][1:].replace(".", "")) for k in ("since", "until"))
        rows = [e for e in self.entries if since <= int(e["__REALTIME_TIMESTAMP"]) <= until]
        units = {a.split("=", 1)[1] for a in cmd if a.startswith("--unit=")}
        if units:  # several are joined with "or"
            rows = [e for e in rows if units & {e["_SYSTEMD_UNIT"], e.get("UNIT")}]
        if given.get("priority"):
            rows = [e for e in rows if int(e["PRIORITY"]) <= 4]
        elif "PRIORITY=0" in cmd:
            own = [a.split("=", 1)[1] for a in cmd if a.startswith("_SYSTEMD_UNIT=")]
            rows = [e for e in rows if int(e["PRIORITY"]) <= 4 or e["_SYSTEMD_UNIT"] in own]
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
    allowed = {"quiet", "reverse", "no-pager", "output", "output-fields", "since", "until", "lines", "unit"}
    for cmd in journal.asked:
        assert cmd[0] == "journalctl" and cmd[-1] == "--unit=smbd.service"
        assert {part.lstrip("-").split("=")[0] for part in cmd[1:]} <= allowed
        assert not any("reboot" in part or "shadow" in part for part in cmd)


def test_the_log_of_the_whole_machine_can_be_left_out_in_one_place(monkeypatch, record):
    monkeypatch.setattr(journal_log, "WHOLE_LOG", False)
    said = through_the_door(service="kernel")
    assert said["ok"] is False and said["error"] == journal_log.NO_SERVICE
    for level in ("problems", "all"):
        journal = Journal(
            entry(NOW - 5, "x", priority=3), entry(NOW - 6, "off the list", unit="cron.service", priority=3)
        )
        assert [r["text"] for r in look(journal, level=level)["rows"]] == ["x"]
        picked = [a for a in journal.asked[0] if a.startswith(("--unit", "_", "PRIORITY", "--priority"))]
        assert picked == [f"--unit={meta['unit']}" for meta in host_services.CORE_SERVICES.values()]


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


def test_a_look_ends_after_three_seconds_and_says_how_far_it_came(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(journal_log.time, "monotonic", lambda: clock[0])

    class Slow(Journal):
        def __call__(self, cmd):
            clock[0] += 1.1
            return super().__call__(cmd)

    journal = Slow(*[entry(NOW - i * S, "nothing of note") for i in range(9000)])
    seen = look(journal, find="zebra")
    assert len(journal.asked) == 3 and seen["ended"] is False and seen["rows"] == []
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
            entry(NOW, "Started", unit="init.scope", UNIT="smbd.service"),
            entry(NOW - 1, "not me", unit="evil.service", UNIT="kiboto.service"),
            entry(NOW - 2, "usb", unit="", _TRANSPORT="kernel", SYSLOG_IDENTIFIER="kernel"),
            entry(NOW - 3, "hello", unit="", SYSLOG_IDENTIFIER="sam"),
        )
    )["rows"]
    want = [("smbd", "smbd"), ("", "evil.service"), ("kernel", "kernel"), ("", "sam")]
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
    assert "are replaced by [REDACTED]" in head and "Names of people, addresses, file names" in head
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


@pytest.mark.parametrize("name", ['"password":', "'token':", "passphrase:", "DB_PASSWORD=", '"client_secret" :'])
def test_a_value_on_the_line_below_its_name_is_hidden(name):
    journal = Journal(*_printed(["{", name, '"Hunter2 is-long"', "}", "ready"]))
    said = json.dumps(look(journal))
    assert "Hunter2" not in said and "ready" in said
    assert look(journal, find="Hunter2")["rows"] == []
    value = next(int(e["__REALTIME_TIMESTAMP"]) for e in journal.entries if "Hunter2" in e["MESSAGE"])
    assert "Hunter2" not in json.dumps(look(journal, since=value))  # its name is older than what was asked for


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
    rows = look(Journal(*_printed([plain[0], plain[1], plain[2], *KEY, plain[3]], unit="ssh.service")))["rows"]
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
    rows = [entry(NOW - n, text, _PID=str(n % 3), unit=f"u{n % 7}.service") for n in range(3000)]
    began = time.perf_counter()
    look(Journal(*rows))
    assert time.perf_counter() - began < 5  # well under a second


def test_half_a_megabyte_made_to_be_slow_is_not():
    began = time.perf_counter()
    sanitize_string("eyJ-" * 131_072 + "\x01")
    assert time.perf_counter() - began < 5  # a second at most
