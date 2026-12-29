"""Help and repair on the machine's own screen: going back to the version before the last update."""

import json
import os
import subprocess
import time

import pytest

from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from backend.services import native_update, package_work, signin_carry
from tests.test_help_password import RIGHT, WRONG, Desk, Made, places  # noqa: F401 (the fixture)
from tests.test_help_repair import _no_process_left_behind, facts  # noqa: F401 (the fixture, for every test)

NEW, OLD = "2.2.0-0a1b2c3-20261228101500", "2.1.6-4d5e6f7-20261224090000"
DAY = time.mktime((2026, 12, 14, 9, 0, 0, 0, 0, -1))


# --- which version, and how far it is ------------------------------------------------------------
class Machine:
    """/opt/kiboto and the data folder, as an update leaves them."""

    def __init__(self, tmp_path):
        self.prefix, self.data = tmp_path / "opt", tmp_path / "data"
        for name in (NEW, OLD):
            self.release(name)
        self.link(NEW)
        self.keep("20261214T090000", OLD)
        (self.prefix / "previous").write_text(f"{self.prefix}/releases/{OLD}\n")

    def release(self, name, helps=True, carries=True):
        rel = self.prefix / "releases" / name
        (rel / "venv/bin").mkdir(parents=True, exist_ok=True)
        (rel / "venv/bin/python").touch(0o755)
        code = rel / "backend/services"
        code.mkdir(parents=True, exist_ok=True)
        (code / "native_update.py").write_text('"back-latest"')
        (code / "data_snapshot.py").write_text("signin_carry" if carries else "")
        (code / "help_program.py").unlink(missing_ok=True)
        if helps:
            (code / "help_program.py").touch()

    def link(self, name):
        (self.prefix / "current").unlink(missing_ok=True)
        (self.prefix / "current").symlink_to(self.prefix / "releases" / name)

    def keep(self, name, release, kind="update", at=DAY):
        shot = self.data / "backups/pre-update" / name
        shot.mkdir(parents=True, exist_ok=True)
        (shot / "manifest.json").write_text(json.dumps({"kind": kind, "from_release": release, "created_at": at}))

    def mark(self, **more):
        (self.prefix / package_work.SWITCHING).write_text(json.dumps({"kind": "back", **more}))

    def look(self):
        f = checks.Facts()
        checks.look_at_way_back(f)
        return f


@pytest.fixture
def machine(tmp_path, monkeypatch):
    m = Machine(tmp_path)
    monkeypatch.setattr(checks, "PREFIX", str(m.prefix))
    monkeypatch.setattr(checks, "DATA", str(m.data))
    m.busy = False
    monkeypatch.setattr(package_work, "update_at_work", lambda _p="": m.busy)
    return m


def test_the_version_it_names_is_the_one_kiboto_revert_takes(machine):
    """Newest first, never the current one, and only one whose folder is still here."""
    data, prefix = str(machine.data), str(machine.prefix)

    def takes():
        kept = native_update.versions_to_go_back_to(data, prefix)
        return next((v["tag"] for v in kept if v["image_available"]), "")

    f = machine.look()
    assert f.before == takes() == OLD and (f.before_version, f.version, f.back) == ("2.1.6", "2.2.0", "keeps")
    machine.keep("20261220T090000", "2.1.9-1111111-20261215090000")  # its folder went
    machine.keep("20261227T090000", NEW)
    machine.release("2.1.8-3333333-20261216090000")  # a copy made before going back is no version to go back to
    machine.keep("20261228T090000", "2.1.8-3333333-20261216090000", kind="revert")
    assert machine.look().before == takes() == OLD
    machine.release("2.2.0-7777777-20261227090000")
    machine.keep("20261228T100000", "2.2.0-7777777-20261227090000")
    f = machine.look()
    assert f.before == takes() and f.before_version == "2.2.0 (7777777)"  # two builds of one version
    machine.link(OLD)
    machine.release(NEW)
    machine.keep("20261228T110000", OLD)
    assert machine.look().before == takes() != OLD


@pytest.mark.parametrize(
    "name", ["", "..", "../../etc", ".hidden", "a/b", "x\033[2J", "2.1.6 now", 7, None, ["2.1.6"], "2" * 200]
)
def test_a_made_up_note_names_no_version(machine, name):
    """The web process can write the notes."""
    machine.keep("20261214T090000", name)
    assert machine.look().back == "" == machine.look().before


@pytest.mark.parametrize("at", [None, "soon", float("nan"), 1e30, [], {}])
def test_a_day_that_cannot_be_read(machine, at):
    machine.keep("20261214T090000", OLD, at=at)
    f = machine.look()
    assert f.back and f.before_day == "that day"


def test_the_year_only_when_it_is_another(machine):
    now = time.localtime()
    machine.keep("20261214T090000", OLD, at=time.mktime((now.tm_year, 1, 2, 9, 0, 0, 0, 0, -1)))
    assert machine.look().before_day == "2 January"
    machine.keep("20261214T090000", OLD, at=time.mktime((now.tm_year - 1, 12, 14, 9, 0, 0, 0, 0, -1)))
    assert machine.look().before_day == f"14 December {now.tm_year - 1}"


def test_a_version_without_this_menu_and_one_cut_off(machine):
    assert machine.look().before_helps and not machine.look().cut
    machine.release(OLD, helps=False, carries=False)
    machine.mark()
    f = machine.look()
    assert (f.before_helps, f.back, f.cut) == (False, "all", True)
    machine.busy = True  # it is at work, and not cut off
    assert not machine.look().cut


def test_how_far_it_is_by_roots_own_files(machine):
    assert checks.switch() == {"busy": False, "marked": False, "current": NEW, "people": False}
    machine.busy = True
    machine.mark(sign_ins=signin_carry.WHY.format(why="x"))
    machine.link(OLD)
    assert checks.switch() == {"busy": True, "marked": True, "current": OLD, "people": True}
    (machine.prefix / package_work.SWITCHING).unlink()
    (machine.data / "update_result.json").write_text(json.dumps({"reason": f"ok; {signin_carry.WHY}"}))
    assert checks.switch()["people"]


# --- the half that checks and acts ---------------------------------------------------------------
@pytest.fixture
def half(places):  # noqa: F811
    went, wrote = [], []

    def make(why=""):
        one = guard.Guard(
            lambda p: guard.Who("u1", "alex") if p == RIGHT else None,
            Made(),
            write=lambda *line: wrote.append(line),
            go_back=lambda shown: went.append(shown) or why,
        )
        one.went, one.wrote = went, wrote
        return one

    return make


def test_only_the_right_password_goes_back(half):
    one = half()
    assert one.answer({"do": "version", "password": WRONG, "shown": OLD}) == {"left": 4} and one.went == []
    assert one.answer({"do": "version", "shown": OLD}) == {"left": 4} and one.went == []
    assert one.answer({"do": "version", "password": RIGHT, "shown": OLD}) == {"why": ""} and one.went == [OLD]
    assert one.wrote == [("version", "", "wrong password"), ("version", "alex", f"begun: back to {OLD}")]
    for why, said in (("failed", "refused"), ("unknown", "no answer")):
        assert half(why).answer({"do": "version", "password": RIGHT, "shown": OLD}) == {"why": why}
        assert one.wrote[-1][2] == f"{said}: back to {OLD}"
    for _ in range(4):
        one.answer({"do": "version", "password": WRONG})
    assert "wait" in one.answer({"do": "version", "password": RIGHT, "shown": OLD}) and len(one.went) == 3


def test_a_password_for_a_reset_does_not_go_back(half):
    """The minute after a right password is for one reset, and for nothing else."""
    one = half()
    one.accounts = lambda _r: {"u1": []}
    one.answer({"do": "forgot", "password": RIGHT})
    assert one.answer({"do": "version", "shown": OLD}) == {"left": 5} and one.went == []


def test_what_is_run(machine, monkeypatch, capfd):
    """`kiboto revert` of this release, with no name in it, and only for the version the page showed."""
    ran = []
    said = {"it": (0, "Going back to 2.1.6 (4d5e6f7): Kiboto restarts in a moment.\n", "")}

    def outside(cmd, given, limit):
        ran.append((cmd, given))
        if isinstance(said["it"], Exception):
            raise said["it"]
        return said["it"]

    monkeypatch.setattr(guard, "_outside", outside)
    assert guard.back_a_version(OLD) == ""
    assert ran == [(["/bin/sh", f"{guard.RELEASE}/packaging/kiboto-cli.sh", "revert"], b"")]
    assert os.path.exists(guard.REVERT[1])
    said["it"] = (1, "Going back could not start: \033[2Jbusy", "")
    assert guard.back_a_version(OLD) == "failed" and "could not start: [2Jbusy" in capfd.readouterr().err
    said["it"] = subprocess.TimeoutExpired("x", 1)
    assert guard.back_a_version(OLD) == "unknown"
    ran.clear()
    assert guard.back_a_version("") == guard.back_a_version(NEW) == "failed" and ran == []
    machine.mark()  # an update that was cut off is finished or undone first
    assert guard.back_a_version(OLD) == "failed" and ran == []
    (machine.prefix / package_work.SWITCHING).unlink()
    machine.keep("20261214T090000", "")
    assert guard.back_a_version(OLD) == guard.back_a_version("") == "failed" and ran == []


# --- the pages and the keys ----------------------------------------------------------------------
class Back(Desk):
    def __init__(self):
        self.kept = {"back": "keeps", "before": OLD, "before_version": "2.1.6", "before_day": "14 December"}
        self.is_ = {"busy": True, "marked": True, "current": NEW, "people": False}
        super().__init__()
        self.said["version"] = {"why": ""}
        self.menu.before = lambda f: vars(f).update(vars(checks.Facts(**self.kept)) | {"version": "2.2.0"})
        self.menu.switch = lambda: self.is_ and dict(self.is_)
        self.menu.where = ""
        self.menu.menu()

    def guard(self, what, _limit, password="", **more):
        self.more = more
        return super().guard(what, _limit, password)

    def finish(self, **is_):
        self.is_.update(busy=False, marked=False, **is_)
        return self.pass_(5)


@pytest.fixture
def back():
    return Back()


@pytest.fixture
def at_it(back):
    assert back.press(b"5") == "Go back to Kiboto 2.1.6?" and back.asked == []
    assert back.press(b"\r") == "Type a password" and back.shown[-1]["foot"]["button"] == ["Enter", "Go back"]
    assert back.type_("x\r") == "Going back to Kiboto 2.1.6" and back.asked[-1] == ("version", "x")
    assert back.more == {"shown": OLD}
    return back


def said(rig):
    return json.dumps(rig.shown[-1], ensure_ascii=False)


def test_the_line_is_there_only_with_a_version_to_go_back_to(back):
    last = back.shown[-1]["blocks"][-1]
    assert (last["name"], last["words"], last["key"]) == (
        "Go back to the version before", "Kiboto 2.1.6, with its settings of 14 December", "5"
    )  # fmt: skip
    back.press(main.UP)
    assert back.shown[-1]["blocks"][4]["kind"] == "sel" and back.press(b"\r") == "Go back to Kiboto 2.1.6?"
    back.kept = {}
    back.press(main.ESC)
    assert len(back.shown[-1]["blocks"]) == 4 and back.shown[-1]["blocks"][3]["kind"] == "sel"
    assert back.press(b"5") == "Help and repair" and back.asked == []


def test_what_is_lost_comes_first(back):
    back.press(b"5")
    first = back.shown[-1]["blocks"][0]
    assert first["kind"] == "warn" and first["name"] == "What was added since 14 December is gone"
    for what in (
        "Settings",
        "shared folders",
        "virtual machines",
        "calendar",
        "contacts",
        "photo albums",
        "chats with Kib",
    ):
        assert what in first["words"]
    assert "All files and photos, people and passwords." in said(back) and "does not have this menu" not in said(back)
    back.kept |= {"back": "all", "before_helps": False}
    back.press(main.ESC, b"5")
    blocks = back.shown[-1]["blocks"]
    assert [b.get("kind") for b in blocks] == ["warn", "warn", None, None] and blocks[0]["name"] == first["name"]
    assert "All files and photos. Apps" in said(back) and "2.1.6 does not have this menu" in said(back)


def test_it_goes_back_and_the_menu_with_it(at_it):
    assert at_it.shown[-1]["blocks"][0]["name"] == "Putting back the settings of 14 December"
    assert "kept" not in said(at_it)
    at_it.is_["current"] = OLD
    at_it.pass_(5)
    at_it.pass_(40)
    assert at_it.shown[-1]["blocks"][1]["words"] == "40 seconds so far"
    assert at_it.finish() == "Kiboto 2.1.6 runs again"
    assert "Kiboto does not update itself" in said(at_it) and "since 14 December" in said(at_it)
    assert "passwords" not in said(at_it) and at_it.shown[-1]["title"] == "It worked."
    at_it.press(main.ESC)
    assert at_it.menu.ended and at_it.went == [main.FIRST]  # not this version's menu again


@pytest.mark.parametrize("how", ["before", "found"])
def test_that_days_passwords(back, how):
    if how == "before":
        back.kept["back"] = "all"
    back.press(b"5", b"\r")
    back.type_("x\r")
    back.is_ |= {"current": OLD, "people": how == "found"}
    back.pass_(5)
    back.is_["people"] = False  # the record went with the end
    assert back.finish() == "Kiboto 2.1.6 runs again" and "Sign in with the password of that day" in said(back)


def test_a_made_up_result_is_not_believed(back, machine, monkeypatch):
    """The web process can write the recorded result. The current version decides, and that is root's link."""
    back.menu.switch = checks.switch
    result = machine.data / "update_result.json"
    result.write_text(json.dumps({"result": "reverted", "reason": "ok", "at": time.time() + 60, "reported": False}))
    back.press(b"5", b"\r")
    machine.busy = True
    assert back.type_("x\r") == back.pass_(5) == "Going back to Kiboto 2.1.6"
    machine.busy = False
    assert back.pass_(5) == "Going back did not work" and "2.2.0 as before" in said(back)
    back.press(main.ESC, b"5", b"\r")
    machine.busy = True
    back.type_("x\r")
    back.pass_(5)
    result.write_text(json.dumps({"result": "not_reverted", "reason": "no"}))
    machine.link(OLD)
    machine.busy = False
    assert back.pass_(5) == "Kiboto 2.1.6 runs again"  # nor when it says it did not work


def test_it_is_not_said_before_the_end(at_it):
    """That version is the current one while it starts, and is left again when it does not."""
    at_it.is_["current"] = OLD
    assert at_it.pass_(5) == at_it.pass_(200) == "Going back to Kiboto 2.1.6"
    at_it.is_["current"] = NEW
    assert at_it.pass_(5) == "Going back to Kiboto 2.1.6"
    assert at_it.finish() == "Going back did not work" and at_it.shown[-1]["title"] == "It did not work."
    assert at_it.press(main.ESC) == "Help and repair" and not at_it.menu.ended


def test_it_stops_halfway(at_it):
    at_it.is_["busy"] = False
    assert at_it.pass_(5) == "This stopped halfway"


def test_that_version_runs_and_its_page_does_not_open(at_it):
    at_it.facts = facts(kiboto="stopped")
    assert at_it.finish(current=OLD) == "Why the page does not open"
    at_it.press(main.ESC)
    assert at_it.menu.ended


def test_it_takes_long_and_the_disk_is_silent(at_it):
    at_it.is_ = None
    assert at_it.pass_(5) == "Going back to Kiboto 2.1.6" and "longer than usual" not in said(at_it)
    assert at_it.pass_(900) == "Going back to Kiboto 2.1.6" and "Ctrl+Alt+Del" in said(at_it)


def test_leaving_leaves_it_at_work(at_it):
    at_it.press(b"\r", b"5", b"r")
    assert at_it.shown[-1]["head"] == "Going back to Kiboto 2.1.6" and at_it.did == []
    at_it.press(main.ESC)
    assert at_it.menu.ended and at_it.went == [main.FIRST] and "back" not in at_it.asked


def test_no_word_from_what_begins_it(back):
    """It may have begun: a minute long it is looked for."""
    back.said["version"], back.is_ = None, {"busy": False, "marked": False, "current": NEW, "people": False}
    back.press(b"5", b"\r")
    assert back.type_("x\r") == back.pass_(30) == "Going back to Kiboto 2.1.6"
    assert back.pass_(31) == "Going back could not start"
    back.press(main.ESC, b"5", b"\r")
    back.type_("x\r")
    back.is_["busy"] = True
    assert back.pass_(5) == "Going back to Kiboto 2.1.6" and back.finish(current=OLD) == "Kiboto 2.1.6 runs again"
    again = Back()
    again.press(b"5")
    again.said["waits"] = None
    assert again.press(b"\r") == "Going back could not start"  # no password was typed yet


def test_a_password_that_is_not_right(back):
    back.said["version"] = {"left": 4}
    back.press(b"5", b"\r")
    assert back.type_("x\r") == "Type a password" and back.shown[-1]["blocks"][0]["words"].startswith("Four tries left")
    back.said["version"] = {"wait": 600}
    assert back.type_("x\r") == "Too many wrong passwords"


@pytest.mark.parametrize("busy", ["update", "packages"])
def test_not_while_software_is_changed(back, busy):
    back.busy = busy
    assert back.press(b"5") == "Not now" and "You can’t go back a version" in said(back)
    back.busy = ""
    assert back.press(b"\r") == "Go back to Kiboto 2.1.6?" and back.press(b"\r") == "Type a password"
    back.said["version"], back.busy = {"why": "failed"}, busy  # it began while the password was typed
    assert back.type_("x\r") == "Not now"


@pytest.mark.parametrize("disk", ["full", "readonly", "unreadable", "silent"])
def test_not_on_a_disk_that_takes_nothing(back, disk):
    """It would stop halfway, with Kiboto closed: no password is asked for."""
    back.menu.room = lambda f: setattr(f, "disk", disk)
    assert back.press(b"5") == "Not now" and back.shown[-1]["blocks"][0]["kind"] == "warn"
    assert "Use 1 in the menu" in said(back) and ("make room" in said(back)) == (disk == "full")
    back.menu.room = lambda _f: None
    assert back.asked == [] and back.press(main.ESC, b"5") == "Go back to Kiboto 2.1.6?"


def test_a_disk_that_does_not_answer_is_not_taken_for_a_good_one(monkeypatch):
    f = facts()
    monkeypatch.setattr(checks, "look_at_disk", lambda _f: time.sleep(5))
    monkeypatch.setattr(checks, "DISK_SECS", 0.2)
    main.room(f)
    assert f.disk == "silent"
    monkeypatch.setattr(checks, "look_at_disk", lambda f: setattr(f, "disk", "full"))
    monkeypatch.setattr(checks, "DISK_SECS", 30.0)
    main.room(f)
    assert f.disk == "full"


def test_what_else_keeps_it_from_beginning(back):
    back.said["version"] = {"why": "failed"}
    back.press(b"5", b"\r")
    assert back.type_("x\r") == "Going back could not start" and "as it was" in said(back)
    back.press(main.ESC)
    back.kept["cut"] = True
    assert back.press(b"5") == "Not now" and "An update or going back was cut off" in said(back)
    back.press(main.ESC)
    back.kept = {}
    assert back.press(b"5") == "No version to go back to" and back.asked[-1] != "waits"
