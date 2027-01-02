"""Help and repair on the machine's own screen: going back to the version before the last update."""

import json
import os
import shutil
import subprocess
import time

import pytest

from backend import machine_key
from backend.machine_screen import help_pages
from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from backend.services import native_update, package_work, records_carry, release_floor, signin_carry
from tests.test_help_password import RIGHT, WRONG, Desk, Made, places  # noqa: F401 (the fixture)
from tests.test_help_repair import _no_process_left_behind, facts  # noqa: F401 (the fixture, for every test)

NEW, OLD = "2.2.0-0a1b2c3-20261228101500", "2.1.6-4d5e6f7-20261224090000"
OTHER = "2.0.4-7a8b9c0-20261101090000"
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
        (rel / "backend/__init__.py").write_text(f'__version__ = "{name.split("-")[0]}"\n')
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
    monkeypatch.setattr(checks, "COMMAND", str(tmp_path / "kiboto"))
    m.busy, m.command = False, tmp_path / "kiboto"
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
    machine.release("2.1.9-1111111-20261215090000")  # cut off before it was whole
    half = machine.prefix / "releases/2.1.9-1111111-20261215090000"
    (half / checks.UNFINISHED).touch()
    assert machine.look().before == OLD and checks.UNFINISHED == native_update.UNFINISHED
    (half / checks.UNFINISHED).unlink()
    shutil.rmtree(half / "venv")
    assert machine.look().before == OLD
    shutil.rmtree(half)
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


@pytest.mark.parametrize(
    ("said", "old"),
    [
        ('__version__ = "2.1.5"\n', True),
        ('__version__ = "2.1.6"\n', False),
        ('__version__ = "2.2.0-beta"\n', False),
        ("", True),  # it does not say: root's own check takes it for an old one too
        (None, True),
    ],
)
def test_a_version_below_the_lowest_allowed_one(machine, monkeypatch, said, old):
    """The page says so before the password: `kiboto revert` does not ask about it on this way."""
    monkeypatch.setattr(release_floor, "LOWEST_VERSION", "2.1.6")
    monkeypatch.setattr(release_floor, "running", lambda: (2, 2, 0))
    text = machine.prefix / "releases" / OLD / "backend/__init__.py"
    text.write_text(said) if said is not None else text.unlink()
    assert machine.look().old is old
    assert release_floor.below_floor(native_update.version_of(str(text.parents[1]))) is old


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


INSTALLED = "prev=$(cat /opt/kiboto/previous 2>/dev/null || true)"


@pytest.mark.parametrize(
    ("installed", "line"),
    [
        (INSTALLED, "kiboto revert"),
        ("exec python -m backend.services.native_update back-latest", "long"),  # it runs the version in use alone
        ("usage: kiboto reset-admin", "long"),
        (None, "long"),
    ],
)
def test_the_line_to_type_is_one_that_works_there(machine, tmp_path, monkeypatch, installed, line):
    """The installed command is as old as the machine's first version: an update did not renew it."""
    command = tmp_path / "kiboto"
    command.write_text(installed) if installed else None
    monkeypatch.setattr(checks, "COMMAND", str(command))
    monkeypatch.setattr(checks, "PREFIX", "/opt/kiboto") if installed == INSTALLED else None
    own = machine.prefix / "releases" / NEW / "packaging/kiboto-cli.sh"
    own.parent.mkdir()
    own.write_text("kiboto revert")
    long = f"sh {machine.prefix}/current/packaging/kiboto-cli.sh revert"
    assert checks.typed_line(NEW) == (long if line == "long" else line)
    if line == "long":
        assert machine.look().typed == long
        assert long in str(help_pages.version_not_begun(machine.look())) + str(
            help_pages.version_no_answer(machine.look())
        )
        own.write_text("reset-admin")
        assert checks.typed_line(NEW) == ""  # no line at all rather than one that does nothing


def test_legacy_installed_command_is_superseded_by_the_checked_one(machine):
    machine.command.write_text(f"{machine.prefix}/previous")
    own = machine.prefix / "releases" / NEW / "packaging/kiboto-cli.sh"
    own.parent.mkdir()
    own.write_text(checks.small(guard.REVERT[1]))
    assert machine.look().typed == f"sh {machine.prefix}/current/packaging/kiboto-cli.sh revert"
    machine.command.write_text(f"{machine.prefix}/previous records_carry")
    assert machine.look().typed == "kiboto revert"


def test_the_line_and_this_release_and_its_own_command():
    """What typed_line counts on, in the command this release brings."""
    command = checks.small(guard.REVERT[1])
    assert "/opt/kiboto/previous" in command and "revert" in command


@pytest.mark.parametrize(
    "odd", ["[", "5", "null", '"x"', "[" * 200000, "\x00", '{"shares": 5, "folders": [3]}', '{"kind": 3}']
)
def test_a_damaged_file_does_not_hide_the_way_back(machine, odd):
    for name in ("vms", "encrypted_shares", "encrypted_shares_zfs", "encrypted_folders", "update_result"):
        for folder in (machine.data, machine.data / "backups/pre-update/20261214T090000"):
            (folder / f"{name}.json").write_text(odd)
    newer = machine.data / "backups/pre-update/20261222T090000"
    newer.mkdir()
    (newer / "manifest.json").write_text(odd)
    assert machine.look().before == OLD


def test_nothing_of_an_earlier_look_is_left(machine, monkeypatch):
    """The disk does not answer: no version is offered, with nothing said about it."""
    f = machine.look()
    f.old = f.sealed = f.cut = f.machines = f.unlisted = True
    f.typed = "x"

    class Silent:
        def answer(self):
            return None

    monkeypatch.setattr(checks, "aside", lambda *_a: Silent())
    main.before(f)
    assert vars(f) == vars(checks.Facts(version=f.version))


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

    class Disk:
        found = {"free": 10**9}

        def __call__(self, _f, check, _limit):
            assert check is checks.look_at_disk
            return self

        def answer(self):
            return self.found

    disk = Disk()
    monkeypatch.setattr(checks, "aside", disk)
    monkeypatch.setattr(guard, "_outside", outside)
    assert guard.back_a_version(OLD) == ""
    assert ran == [(["/bin/sh", f"{guard.RELEASE}/packaging/kiboto-cli.sh", "revert", f"--shown={OLD}"], b"")]
    assert os.path.exists(guard.REVERT[1])
    said["it"] = (guard.NOT_BEGUN, "one line\nno: \033[2Jbusy\n", "")
    assert guard.back_a_version(OLD) == "failed" and "no: [2Jbusy" in capfd.readouterr().err
    for why, line in (("chip", machine_key.CHIP_WAITS), ("key", machine_key.LOCKED)):
        said["it"] = (guard.NOT_BEGUN, f"one line\n{line}\n", "")
        assert guard.back_a_version(OLD) == why
    for code in (1, 2, 124):  # no word that nothing was changed: it may have begun
        said["it"] = (code, machine_key.LOCKED, "")
        assert guard.back_a_version(OLD) == "unknown"
    said["it"] = subprocess.TimeoutExpired("x", 1)
    assert guard.back_a_version(OLD) == "unknown"
    ran.clear()
    for full in ({"disk": "full"}, None):  # looked at once more, right before it begins
        monkeypatch.setattr(disk, "found", full)
        assert guard.back_a_version(OLD) == "disk" and ran == []
    monkeypatch.setattr(disk, "found", {"free": 1})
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
        self.kept["current"] = NEW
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
    assert first["kind"] == "warn" and first["name"] == "Changes since 14 December can be lost"
    for what in (
        "Settings",
        "shared folders",
        "virtual machines’ settings",
        "New settings may stay.",
        "calendar",
        "contacts",
        "photo albums",
        "chats with Kib",
    ):
        assert what in first["words"]
    assert "All files and photos, people, passwords and new virtual machines." in said(
        back
    ) and "does not have this menu" not in said(back)
    back.kept |= {"back": "all", "before_helps": False}
    back.press(main.ESC, b"5")
    blocks = back.shown[-1]["blocks"]
    assert [b.get("kind") for b in blocks] == ["warn", None, None] and blocks[0] == first  # this version's code does it
    assert "passwords and new virtual machines. Apps" in said(back) and "2.1.6 does not have this menu" in said(back)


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


@pytest.mark.parametrize("kept", [True, False])
def test_that_days_passwords(back, kept):
    """Today's stay; where that could not be done the switch's record says so, and then this page."""
    back.kept["back"] = "all"  # what the typed command would do does not matter here
    back.press(b"5", b"\r")
    back.type_("x\r")
    back.is_ |= {"current": OLD, "people": not kept}
    back.pass_(5)
    back.is_["people"] = False  # the record went with the end
    assert back.finish() == "Kiboto 2.1.6 runs again"
    assert ("Sign in with the password of that day" in said(back)) != kept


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


@pytest.mark.parametrize(("name", "key"), [("encrypted_shares", "shares"), ("encrypted_shares_zfs", "folders")])
def test_the_typed_line_and_folders_encrypted_since(machine, name, key):
    """An older version puts that day's list back. A command that knows of it asks before it does."""
    machine.command.write_text(f"{machine.prefix}/previous")
    record, then = machine.data / f"{name}.json", machine.data / "backups/pre-update/20261214T090000" / f"{name}.json"
    record.write_text(json.dumps({key: {"private": {"id": "a1"}}}))
    assert not machine.look().unlisted and machine.look().machines  # that day had no list: today's stays
    then.write_text(json.dumps({key: {}}))
    old = machine.prefix / "releases" / OLD / "backend/services/data_snapshot.py"
    for keeps, back, words in (
        (
            "",
            "all",
            "puts back that day’s people, passwords, virtual machines and list of encrypted folders: one encrypted since",
        ),
        (
            "signin_carry",
            "keeps",
            "puts back that day’s virtual machines and list of encrypted folders: one encrypted since",
        ),
        ("signin_carry records_carry", "keeps", ""),
    ):
        old.write_text(keeps)
        f = machine.look()
        assert (f.back, f.machines, f.unlisted) == (back, bool(words), bool(words))
        for page in (help_pages.version_not_begun(f), help_pages.version_no_answer(f)):
            assert words in str(page) and ("can’t be opened any more" in str(page)) == bool(words)
    old.write_text("")
    machine.command.write_text(f"{machine.prefix}/previous records_carry")
    f = machine.look()
    assert (f.back, f.machines, f.unlisted) == ("keeps", False, False)
    machine.command.unlink()  # then it is the command of the version in use
    own = machine.prefix / "releases" / NEW / "packaging/kiboto-cli.sh"
    own.parent.mkdir()
    for text, unlisted in (("revert", True), ("revert records_carry", False)):
        own.write_text(text)
        assert machine.look().unlisted == unlisted
    own.write_text("revert")
    record.write_text(json.dumps({key: {}}))
    assert not machine.look().unlisted  # nothing is encrypted


def test_no_line_where_none_works():
    for page in (help_pages.version_not_begun, help_pages.version_no_answer):
        said = page(facts(version="2.2.0", before_version="2.1.6", back="all", typed="", unlisted=True))
        assert "restart the machine and try once more." in str(said) and not said["blocks"][-1]["typed"]
        assert (
            "sign in" not in str(said)
            and "type " not in str(said)
            and "Write" not in str(said)
            and "Alt+F6" not in str(said)
        )
        assert ["T", "Command line"] not in said["foot"].get("left", [])


def test_a_version_that_takes_this_menu_away():
    one = facts(version="2.2.0", before_version="2.1.6", before_helps=False)
    said = str(help_pages.version_no_answer(one))
    assert "If this menu closes by itself, Kiboto 2.1.6 is taking over. If it still says 2.2.0 beside" in said
    assert "then says" not in said
    one.before_version = "2.2.0 (0a1b2c3)"
    assert "If nothing has changed in a few minutes" in str(help_pages.version_no_answer(one))


def test_many_newer_empty_folders_do_not_hide_the_way_back(machine):
    for n in range(200):
        (machine.data / f"backups/pre-update/20261228T{n:06}").mkdir()
    assert machine.look().before == OLD


def test_the_link_to_the_version_in_use_is_gone(machine, back):
    for broken in (None, machine.prefix / "releases/none"):
        (machine.prefix / "current").unlink(missing_ok=True)
        if broken:
            (machine.prefix / "current").symlink_to(broken)
        assert checks.switch()["current"] == ""
    back.press(b"5", b"\r")
    back.type_("x\r")
    assert back.finish(current="") == "Going back did not work"
    assert "It is not known which version" in said(back) and "Restart the machine with 4" in said(back)
    back.press(main.ESC)
    assert not back.menu.ended


def test_how_a_person_sees_whether_it_happened():
    """By the version beside the date, unless both builds have the same one there."""
    one = facts(version="2.2.0", before_version="2.1.6")
    assert "then says 2.1.6. If it still says 2.2.0" in str(help_pages.version_no_answer(one))
    for same in (facts(version="2.2.0", before_version="2.2.0 (0a1b2c3)"), facts(version="", before_version="2.1.6")):
        said = str(help_pages.version_no_answer(same))
        assert "If nothing has changed by then" in said and "beside the date" not in said


def test_the_line_is_to_be_written_down_where_it_goes_away():
    another = str(help_pages.another_version(facts(before_version="2.1.6"), 0, "2.0.4", False, "a line"))
    assert "write this line down: it is not shown again" in another
    assert "Write the line below down." in str(help_pages.version_no_answer(facts(before_version="2.1.6")))
    assert "down" not in str(help_pages.another_version(facts(before_version="2.1.6"), 0, "2.0.4", False))


def test_a_right_password_takes_its_time_here(back):
    back.press(b"5", b"\r")
    back.type_("x\r")
    checking = [st for st in back.shown if "Checking it." in str(st)]
    assert checking and all("This can take a few minutes." in str(st) for st in checking)
    assert "few minutes" not in str(help_pages.password("Go on", 3, "", busy=True))


@pytest.mark.parametrize("page", [help_pages.version_not_begun, help_pages.version_no_answer])
def test_what_the_typed_line_puts_back(page):
    """The version before runs it, and an older one puts that day's back: what stays when the menu does it."""
    for on, words in (
        ({"back": "keeps"}, ""),
        ({"back": "keeps", "machines": True}, "It puts back that day’s virtual machines."),
        ({"back": "all", "machines": True}, "It puts back that day’s people, passwords and virtual machines."),
    ):
        said = str(page(facts(**on)))
        assert words in said and ("puts back" in said) == bool(words) and "encrypted" not in said


def test_no_word_from_what_begins_it(back):
    """It may have begun: a minute long it is looked for."""
    back.said["version"], back.is_ = None, {"busy": False, "marked": False, "current": NEW, "people": False}
    back.press(b"5", b"\r")
    assert back.type_("x\r") == back.pass_(30) == "Going back to Kiboto 2.1.6"
    assert back.pass_(31) == "No answer" and "in a few minutes" in said(back)  # not that nothing was changed
    assert "then says 2.1.6. If it still says 2.2.0" in said(back) and "Kiboto 2.2.0" in help_pages.stamp(
        back.menu.facts, 0
    )
    assert "as it was" not in said(back) and back.press(b"\r") == "Kiboto answers on this machine"
    back.press(main.ESC, b"5", b"\r")
    back.type_("x\r")
    back.is_["busy"] = True
    assert back.pass_(5) == "Going back to Kiboto 2.1.6" and back.finish(current=OLD) == "Kiboto 2.1.6 runs again"
    again = Back()
    again.press(b"5")
    again.said["waits"] = None
    assert again.press(b"\r") == "Going back could not start"  # no password was typed yet


@pytest.mark.parametrize("begun", [{"why": ""}, None])
@pytest.mark.parametrize("menu", [True, False])
def test_another_version_than_the_one_named(back, begun, menu, monkeypatch):
    """Neither the one asked for nor the one from before: "as before, with today's settings" would be untrue twice."""
    monkeypatch.setattr(checks, "has_menu", lambda release: release == OTHER and menu)
    monkeypatch.setattr(checks, "typed_line", lambda release: "a line" if release == OTHER else "")
    back.said["version"] = begun
    back.press(b"5", b"\r")
    back.type_("x\r")
    assert back.finish(current=OTHER) == "Another version runs now" and back.shown[-1]["title"] != "It worked."
    assert "Kiboto 2.0.4 (7a8b9c0), not 2.1.6" in said(back) and "today’s settings" not in said(back)
    assert ("press H on the first screen" in said(back)) == menu != ("a line" in said(back))
    back.press(main.ESC)
    assert back.menu.ended  # this menu is not that version's


def test_the_disk_filled_up_while_the_password_was_typed(back):
    back.said["version"] = {"why": "disk"}
    back.press(b"5", b"\r")
    back.menu.room = lambda f: setattr(f, "disk", "full")
    assert back.type_("x\r") == "Not now" and "The system disk is full" in said(back)
    back.menu.room = lambda f: setattr(f, "disk", "ok")  # it has room again: it was not begun all the same
    back.press(main.ESC, b"5", b"\r")
    assert back.type_("x\r") == "Going back could not start"


# --- an old version ------------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "key"), [("encrypted_shares", "shares"), ("encrypted_shares_zfs", "folders")])
def test_encrypted_folders_and_a_version_from_before_them(machine, name, key):
    """Their record stays today's (records_carry), so an update opens them again."""
    assert checks.FIRST_WITH_ENCRYPTED == records_carry.FIRST_WITH_ENCRYPTED and f"{name}.json" in records_carry.KEEP
    older = "2.1.5-1111111-20261201090000"
    machine.release(older)
    record = machine.data / f"{name}.json"
    record.write_text(json.dumps({key: {"private": {"id": "a1"}}}))
    assert not machine.look().sealed  # 2.1.6 knows them
    machine.keep("20261214T090000", older)
    assert machine.look().before == older and machine.look().sealed
    for none in (json.dumps({key: {}}), "[", None):
        record.write_text(none) if none else record.unlink()
        assert not machine.look().sealed


@pytest.mark.parametrize(
    ("on", "words"),
    [
        ((), None),
        (("old",), "It may have security faults that were fixed since."),
        (("sealed",), "It can’t open encrypted folders until the next update."),
        (
            ("old", "sealed"),
            "It can’t open encrypted folders until the next update, and may have security faults that were fixed since.",
        ),
    ],
)
def test_one_warning_of_an_old_version(back, on, words):
    back.kept |= dict.fromkeys(on, True)
    back.press(b"5")
    warned = [(b["name"], b["words"]) for b in back.shown[-1]["blocks"] if b.get("kind") == "warn"]
    assert warned[0][0] == "Changes since 14 December can be lost"
    assert warned[1:] == ([("Kiboto 2.1.6 is an old version", words)] if words else [])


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


@pytest.mark.single_thread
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


@pytest.mark.parametrize(("why", "way"), [("chip", "opens by itself"), ("key", "the recovery key")])
def test_the_key_does_not_open(back, why, way):
    back.said["version"] = {"why": why}
    back.press(b"5", b"\r")
    assert back.type_("x\r") == "Going back could not start" and way in said(back)
    assert "as it was" in said(back) and "kiboto revert" not in said(back)  # that one could not save the chats either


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
