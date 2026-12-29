"""Help and repair on the machine's own screen: room on a full system disk. With a password, downloaded update packages
and old system logs go, by the clean-up's own rules, and nothing else."""

import errno
import json
import os
import subprocess
import sys

import pytest

from backend.machine_screen import help_pages
from backend.services import boot_environments, native_update, package_work
from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from backend.services import system_disk_clean as sdc
from tests.test_help_password import RIGHT, WRONG, Desk, Made, places  # noqa: F401
from tests.test_help_repair import _no_process_left_behind, facts  # noqa: F401
from tests.test_osdisk1_clean import EXT4, NOW, OK, _deb, _run, _status, machine  # noqa: F401

SAID = {
    "waits": "",
    "bytes": 14 * 10**8,
    "items": [{"id": "packages", "count": 9, "bytes": 11 * 10**8}, {"id": "logs", "count": 2, "bytes": 3 * 10**8}],
}
NONE = {"waits": "", "bytes": 0, "items": [{"id": "packages", "count": 0, "bytes": 0}]}


# --- what goes -----------------------------------------------------------------------------------
def _room(tmp_path, **more):
    where = {"prefix": str(tmp_path / "opt"), "data_dir": str(tmp_path / "data")}
    return sdc.make_room(layout=EXT4, run=_run, now=NOW, **where, **more)


@pytest.fixture
def full(machine, monkeypatch):  # noqa: F811
    """A package that is done with, an old log, and an old version of each kind."""
    _status(machine, ("same", "1.0", OK))
    _deb(machine, "same_1.0_amd64.deb")
    log = machine / "log/dpkg.log.1"
    log.write_text("old")
    os.utime(log, (NOW - 90 * 86400,) * 2)
    (machine / "opt/releases/old").mkdir()

    def never(*_a, **_k):
        raise AssertionError("old versions are not looked at from here")

    monkeypatch.setattr(sdc, "_clean_versions", never)
    return machine


def test_packages_and_logs_go_and_no_version(full):
    said = _room(full)
    assert [(i["id"], i["count"]) for i in said["items"]] == [("packages", 1), ("logs", 1)]
    assert not list(full.glob("archives/*.deb")) and not (full / "log/dpkg.log.1").exists()
    assert (full / "opt/releases/old").is_dir()


def test_the_page_still_cleans_all_three(full, monkeypatch):
    monkeypatch.setattr(sdc, "_clean_versions", lambda *_a: {"id": "versions", "count": 0, "bytes": 0})
    said = sdc.clean(EXT4, _run, str(full / "opt"), str(full / "data"), NOW)
    assert [i["id"] for i in said["items"]] == ["packages", "logs", "versions"]


@pytest.mark.parametrize("why", [errno.ENOSPC, errno.EDQUOT, errno.EROFS])
def test_a_disk_that_takes_no_lock_file(full, monkeypatch, why):
    """A machine that never had an update has none yet."""

    def no_file(_prefix):
        raise native_update.UpdateFailed("no lock") from OSError(why, "no")

    monkeypatch.setattr(native_update, "_open_lock", no_file)
    said = _room(full)
    if why == errno.EROFS:
        assert said == {"waits": "kiboto"} and list(full.glob("archives/*.deb"))
    else:
        assert [i["count"] for i in said["items"]] == [1, 1]
        assert sdc.clean(EXT4, _run, str(full / "opt"), str(full / "data"), NOW) == {"waits": "kiboto"}
        monkeypatch.setattr(package_work, "update_running", lambda _p="": True)  # without the lock it is looked for
        assert _room(full) == {"waits": "kiboto"}


@pytest.mark.parametrize(
    ("count", "copies", "said"), [(3, True, "still held"), (0, True, "Nothing more"), (3, False, "Nothing more")]
)
def test_why_no_room_came(count, copies, said):
    """Room is held by a copy of the system only where something went."""
    f = facts(disk="full", copies=copies)
    page = help_pages.still_full(f, NOW, {"items": [{"id": "logs", "count": count}], "bytes": 0})
    assert said in str(page)


def test_not_where_a_copy_becomes_the_main_system_or_nobody_can_tell(full, monkeypatch):
    """Whether one is to is read from the disk's top level. Unread it may be so: nothing goes."""

    def unread(_layout):
        raise OSError(errno.EIO, "no")

    where = {"prefix": str(full / "opt"), "data_dir": str(full / "data"), "now": NOW, "run": _run}
    for chosen, waits in ((unread, "disk"), (lambda _l: "kiboto-pre-x", "promote")):
        monkeypatch.setattr(boot_environments, "chosen_main_on", chosen)
        assert sdc.make_room(layout={"root_fs": "btrfs", "root_source": "/dev/none"}, **where) == {"waits": waits}
    assert list(full.glob("archives/*.deb"))


def test_not_while_an_update_runs(full):
    with native_update._update_lock(str(full / "opt")):
        assert _room(full) == {"waits": "kiboto"}
    (full / "opt" / native_update.SWITCHING).write_text("{}")
    assert _room(full) == {"waits": "kiboto"} and list(full.glob("archives/*.deb"))


def test_the_command(monkeypatch, capsys):
    monkeypatch.setattr(sdc, "make_room", lambda: SAID)
    assert sdc.main(["x", "room"]) == 0 and json.loads(capsys.readouterr().out) == SAID
    assert sdc.main(["x"]) == sdc.main(["x", "room", "versions"]) == sdc.main(["x", "clean"]) == 2

    def no():
        raise PermissionError("no")

    monkeypatch.setattr(sdc, "make_room", no)
    assert sdc.main(["x", "room"]) == 1 and capsys.readouterr().out == ""


# --- the half that checks and acts ---------------------------------------------------------------
def started(text, code=0):
    """Popen, with a program of the test's own in place of systemd-run."""
    asked = []

    def start(cmd, **how):
        asked.append(cmd)
        return subprocess.Popen([sys.executable, "-c", f"print({text!r}); raise SystemExit({code})"], **how)

    start.asked = asked
    return start


def _end(room):
    while (said := room.answer()) is None:
        pass
    return said


@pytest.mark.parametrize(
    ("text", "code", "is_"),
    [(json.dumps(SAID), 0, SAID), (json.dumps(SAID), 1, {}), ("odd", 0, {}), ("[1]", 0, {}), ("", 0, {})],
)
def test_what_it_said(text, code, is_):
    start = started(text, code)
    room = guard.Room(start)
    assert room.answer() == {}  # nothing was begun
    assert room.begin() == room.begin() == "" and len(start.asked) == 1  # one at a time
    assert _end(room) == is_ and room.answer() == {}


def test_what_is_run():
    start = started("")
    room = guard.Room(start)
    room.begin()
    cmd = start.asked[0]
    assert cmd[0] == "systemd-run" and cmd[-3:] == ["-m", "backend.services.system_disk_clean", "room"]
    assert f"--property=EnvironmentFile=-{checks.ENV_FILE}" in cmd
    _end(room)


def test_it_could_not_be_started():
    def no(*_a, **_k):
        raise FileNotFoundError("systemd-run")

    assert guard.Room(no).begin() == "failed"


def test_only_the_right_password_begins_it(places):  # noqa: F811
    wrote, start = [], started(json.dumps(SAID))
    one = guard.Guard(
        lambda p: guard.Who("u1", "alex") if p == RIGHT else None,
        Made(),
        write=lambda *line: wrote.append(line),
        room=guard.Room(start),
    )
    assert "left" in one.answer({"do": "room", "password": WRONG}) and "left" in one.answer({"do": "room"})
    assert start.asked == []
    assert one.answer({"do": "room", "password": RIGHT}) == {"why": ""} and len(start.asked) == 1
    while (said := one.answer({"do": "cleaned"})) is None:
        pass
    assert said == SAID and wrote[1:] == [
        ("room", "alex", "begun"),
        ("room", "alex", "removed 9 packages, 2 logs, 1400 MB came free"),
    ]


@pytest.mark.parametrize(
    ("said", "line"), [({"waits": "copy"}, "nothing removed: copy"), ({}, "no answer"), ([], "no answer")]
)
def test_what_is_written_when_nothing_went(places, said, line):  # noqa: F811
    wrote = []
    one = guard.Guard(
        lambda _p: guard.Who("", "root"),
        Made(),
        write=lambda *w: wrote.append(w),
        room=guard.Room(started(json.dumps(said))),
    )
    one.answer({"do": "room", "password": RIGHT})
    while one.answer({"do": "cleaned"}) is None:
        pass
    assert wrote[-1] == ("room", "root", line)


# --- the pages and the keys ----------------------------------------------------------------------
class Full(Desk):
    def __init__(self):
        super().__init__()
        self.facts = facts(disk="full", free=2 * 10**7, kiboto="stops", stops=14)
        self.said |= {"room": {"why": ""}, "cleaned": None}
        self.after = {"disk": "ok", "free": 1_400_000_000}
        self.menu.room = lambda f: vars(f).update(self.after)


@pytest.fixture
def desk():
    one = Full()
    assert one.press(b"1") == help_pages.WHY
    return one


def _made(desk, said=SAID):
    assert desk.press(b"\r") == "Type a password" and desk.shown[-1]["foot"]["button"][1] == "Make room"
    assert desk.type_("secret\r") == "Making room" and ("room", "secret") in desk.asked
    assert desk.pass_(main.STEP_SECS) == "Making room" and "5 seconds so far" in str(desk.shown[-1])
    desk.said["cleaned"] = said
    desk.pass_(main.STEP_SECS)
    return desk.shown[-1]


def test_room_is_made(desk):
    page = _made(desk)
    assert page["head"] == "1.4 GB came free" and page["title"] == "It worked."
    assert [(b["name"], b["words"]) for b in page["blocks"][:3]] == [
        ("Update packages", "1.1 GB"),
        ("Old system logs", "0.3 GB"),
        ("The system disk has room", "1.4 GB free"),
    ]
    desk.facts = facts(kiboto="stopped")
    assert desk.press(b"\r") == help_pages.WHY and "Restart Kiboto?" in str(desk.shown[-1])


@pytest.mark.parametrize(
    ("said", "copies", "words"),
    [
        ({**SAID, "bytes": 10**8}, False, "0.1 GB came free"),
        (NONE, False, "Nothing more could be removed from here"),
        ({**SAID, "bytes": 0}, True, "What was removed is still held"),
        ({"waits": "copy"}, False, "This start is from a copy of the system"),
        ({"waits": "promote"}, False, "A copy becomes the main system at the next start"),
        ({"waits": "offline"}, False, "The packages from the installation are still needed"),
        ({"waits": "disk"}, False, "The system disk could not be read just now"),
        ({"waits": "kiboto"}, False, help_pages.CHANGING),
        ({"waits": "debian"}, False, "Debian is installing packages"),
        ({}, False, "Kiboto could not make room"),
    ],
)
def test_the_disk_decides_whether_it_worked(desk, said, copies, words):
    desk.after = {"disk": "full", "free": 10**8, "copies": copies}
    page = _made(desk, said)
    assert page["blocks"][0]["name"] == words and page["title"] != "It worked."
    assert ("the copies hold room too" in str(page)) == copies


def test_room_that_came_from_elsewhere(desk):
    page = _made(desk, {"waits": "kiboto"})
    assert page["head"] == "The system disk has room again" and len(page["blocks"]) == 2


def test_a_disk_that_fails_meanwhile(desk):
    desk.after = {"disk": "readonly"}
    desk.facts = facts(disk="readonly", kiboto="stops", stops=14)
    assert "probably failing" in str(_made(desk))


def test_no_word_ever_comes(desk):
    desk.press(b"\r")
    desk.type_("secret\r")
    desk.after = {"disk": "full"}
    assert desk.pass_(main.ROOM_SECS) == "Making room did not work"


def test_no_key_counts_while_it_is_at_work(desk):
    desk.press(b"\r")
    desk.type_("secret\r")
    for key in (b"\r", b"r", b"t", main.ESC):
        assert desk.press(key) == "Making room"
    assert not desk.menu.ended


def test_a_wrong_password_and_software_at_work(desk):
    desk.press(b"\r")
    desk.said["room"] = {"left": 3}
    assert desk.type_("secret\r") == "Type a password"
    desk.press(main.ESC)
    desk.press(b"1")
    desk.busy = "packages"
    assert desk.press(b"\r") == "Not now" and "No room can be made" in str(desk.shown[-1])
    desk.busy = ""
    assert desk.press(b"\r") == "Type a password"
