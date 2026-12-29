"""Help and repair on the machine's own screen: Kiboto's page past the firewall. With a password, that page alone is
let in from the network the machine is on, until the next restart. The mark is root's and lies in memory."""

import os
import signal
import subprocess

import pytest

from backend import door
from backend.machine_screen import help_pages
from backend.services import firewall, host_door
from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from tests.test_firewall_own_networks import Ip, _link, image  # noqa: F401
from tests.test_help_password import RIGHT, WRONG, Desk, Made, places  # noqa: F401
from tests.test_help_repair import OUTSIDE, _no_process_left_behind, facts, rules  # noqa: F401

NET = "203.0.113.0/28"
REAL_OUTSIDE = guard._outside
WEB = ("ip saddr { 203.0.113.0/28 } tcp dport", "this page only")


class Machine(Ip):
    """`ip` and `nft`, and the rules as last loaded."""

    def __init__(self):
        super().__init__()
        self.loaded, self.fails = [], False

    def __call__(self, cmd, **kw):
        if cmd[0] == "ip":
            return super().__call__(cmd, **kw)
        if self.fails:
            raise subprocess.TimeoutExpired("nft", 15)
        self.loaded.append(kw["input"])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def page_only(self):
        return [line for line in self.loaded[-1].splitlines() if all(w in line for w in WEB)]


@pytest.fixture
def machine(image, monkeypatch):  # noqa: F811
    monkeypatch.setattr(firewall, "LET_IN_FILE", str(image / "run" / "let-in"))
    one, read = Machine(), firewall.own_networks
    monkeypatch.setattr(firewall, "own_networks", lambda run=one: read(one if run is subprocess.run else run))
    return one


@pytest.fixture
def command(machine, monkeypatch):
    """The command itself, as it runs on the machine; one that hangs fails after five seconds."""

    def hangs(*_):
        raise AssertionError("it hangs")

    monkeypatch.setenv(door.IN_DOOR, "0")
    monkeypatch.setattr(firewall, "_nft", lambda: "nft")
    monkeypatch.setattr(firewall.subprocess, "run", machine)
    for name in ("let_page_in", "close_page_again", "load_at_boot", "back_from_trial"):  # their runner is a default
        real = getattr(firewall, name)
        monkeypatch.setattr(firewall, name, lambda *a, real=real, **kw: real(*a, run=machine, **kw))
    was = signal.getsignal(signal.SIGTERM), signal.signal(signal.SIGALRM, hangs)
    signal.alarm(5)
    yield lambda *words: firewall.main(["x", *words])
    signal.alarm(0)
    signal.signal(signal.SIGTERM, was[0])
    signal.signal(signal.SIGALRM, was[1])


# --- the firewall --------------------------------------------------------------------------------
def test_only_the_page_only_from_that_network_only_until_a_restart(machine):
    before = firewall.ruleset(firewall.state(), onlink=())
    firewall.let_page_in(NET, machine)
    assert firewall.let_in() == (NET,) and len(machine.page_only()) == 1
    st, now = firewall.state(), firewall.ruleset(firewall.state(), onlink=())
    assert not any(st["outside"].values()) and not os.path.exists(firewall.STATE_FILE)  # no setting is changed
    assert [x for x in now.splitlines() if x not in before.splitlines()] == machine.page_only()
    assert not firewall.is_home("203.0.113.9", onlink=())
    os.remove(firewall.LET_IN_FILE)  # what a restart does: /run is empty
    assert firewall.ruleset(firewall.state(), onlink=()) == before


def test_the_root_service_keeps_it_when_it_loads_the_rules_again(machine):
    """Whatever the web process sends: the mark is read where the rules are written."""
    firewall.let_page_in(NET, machine)
    firewall._load(firewall.cleaned({"enabled": True, "let_in": ["0.0.0.0/0"]}), machine)
    assert len(machine.page_only()) == 1 and "0.0.0.0/0" not in machine.loaded[-1]


def test_the_mark_is_roots_and_in_memory(machine):
    folder = os.path.dirname(firewall.LET_IN_FILE)
    for _ in range(2):  # the second time over the first one's
        firewall.let_page_in(NET, machine)
        assert os.stat(folder).st_mode & 0o022 == 0
        assert os.stat(firewall.LET_IN_FILE).st_mode & 0o777 == 0o644 and os.listdir(folder) == ["let-in"]
        assert os.stat(firewall.LET_IN_FILE).st_uid == os.geteuid()


def test_it_is_in_memory():
    assert firewall.LET_IN_FILE == checks.LET_IN and checks.LET_IN.startswith("/run/")
    assert (checks.WIDEST, checks.NARROWEST) == (firewall.WIDEST_HOME, firewall.NARROWEST)


@pytest.mark.parametrize(
    "network", ["0.0.0.0/0", "198.51.100.0/24", "198.18.0.0/15", "203.0.113.9/28", "203.0.113.0/24", "", "x", "::/0"]
)
def test_only_a_network_of_this_machines_own(machine, network):
    with pytest.raises(ValueError):
        firewall.let_page_in(network, machine)
    assert firewall.let_in() == () and machine.loaded == []


def test_not_from_an_address_with_nobody_beside_it(machine):
    machine.links = [_link("enp1s0", "203.0.113.9/32")]
    with pytest.raises(ValueError):
        firewall.let_page_in("203.0.113.9/32", machine)


def test_not_while_the_firewall_is_off_or_only_tried(machine, monkeypatch):
    """The settings say off while turning it on is tried: loading them would turn it off."""
    monkeypatch.setattr(firewall, "state", lambda: firewall.cleaned({"enabled": False}))
    for does in (lambda: firewall.let_page_in(NET, machine), lambda: firewall.close_page_again(machine)):
        with pytest.raises(ValueError):
            does()
    assert machine.loaded == [] and firewall.let_in() == ()


def test_closed_again_and_a_failure_leaves_it_as_it_was(machine):
    machine.fails = True
    with pytest.raises(subprocess.TimeoutExpired):
        firewall.let_page_in(NET, machine)
    assert firewall.let_in() == ()
    machine.fails = False
    firewall.let_page_in(NET, machine)
    machine.fails = True
    with pytest.raises(subprocess.TimeoutExpired):
        firewall.close_page_again(machine)
    assert firewall.let_in() == (NET,)
    machine.fails = False
    firewall.close_page_again(machine)
    assert firewall.let_in() == () and machine.page_only() == []


@pytest.mark.parametrize("said", ["", "0.0.0.0/0", "192.168.1.0/24", "203.0.113.9/32", "203.0.113.0/28 x", "\xff"])
def test_a_mark_that_is_no_such_network_opens_nothing(machine, said):
    os.makedirs(os.path.dirname(firewall.LET_IN_FILE))
    with open(firewall.LET_IN_FILE, "w", encoding="latin-1") as f:
        f.write(said)
    assert firewall.let_in() == ()


def test_the_owner_is_asked_then_whatever_they_chose_before(machine):
    firewall.set_home([], run=lambda *a, **kw: None)
    assert firewall.home_question()["ask"] is False
    firewall.let_page_in(NET, machine)
    q = firewall.home_question()
    assert q["ask"] and q["let_in"] == q["seen"] == [NET] and q["chosen"]
    firewall.set_home([NET], run=lambda *a, **kw: None)
    q = firewall.home_question()
    assert not q["ask"] and q["let_in"] == []


def test_the_command(machine, command):
    assert command("load") == 0 and machine.page_only() == [] and machine.calls == []
    assert command("let-in", NET) == 0 and len(machine.page_only()) == 1 and firewall.let_in() == (NET,)
    assert command("close") == 0 and machine.page_only() == [] and firewall.let_in() == ()
    assert command("let-in") == command("let-in", NET, NET) == 2 and len(machine.loaded) == 3
    firewall.atomic_write_json(firewall._trial_file(), {"started": 1.0, "timeout": 60, "st": {"enabled": True}})
    assert command("back") == 0 and machine.loaded[-1].endswith("delete table inet kiboto\n")


def _pipe(path):
    os.mkfifo(path)


def _link_to_a_pipe(path):
    os.mkfifo(f"{path}.pipe")
    os.symlink(f"{path}.pipe", path)


def _damaged(path):
    with open(path, "w", encoding="utf-8") as f:
        f.write("{")


@pytest.mark.parametrize("instead", [_pipe, _link_to_a_pipe, _damaged])
def test_no_file_of_the_web_process_holds_the_command_up(machine, command, instead, tmp_path):
    """It counts as no settings: on, as the install image starts it. Nothing is opened later, and nothing is moved."""
    instead(firewall.STATE_FILE)
    there = sorted(os.listdir(tmp_path))
    assert command("load") == 0 and machine.page_only() == []
    assert command("let-in", NET) == 0 and len(machine.page_only()) == 1
    assert command("close") == 0 and machine.page_only() == [] and firewall.let_in() == ()
    assert [n for n in sorted(os.listdir(tmp_path)) if n != "run"] == there


def test_ended_halfway_nothing_is_open_later(machine, command, monkeypatch):
    def ended(*_):
        assert firewall._marked() == NET
        os.kill(os.getpid(), signal.SIGTERM)
        signal.pause()

    monkeypatch.setattr(firewall, "_load", ended)
    with pytest.raises(SystemExit) as code:
        command("let-in", NET)
    assert code.value.code == 1 and not os.path.exists(firewall.LET_IN_FILE)


# --- it ends -------------------------------------------------------------------------------------
@pytest.fixture
def kept(machine, monkeypatch):
    """As the web process has it: rules it loaded itself, before the machine's own screen let the page in."""
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setitem(firewall._loaded, "text", "")
    assert firewall.keep_current(machine) and not firewall.keep_current(machine)
    firewall.let_page_in(NET, machine)
    return machine


def test_on_another_network_it_is_closed(kept):
    kept.links = [_link("enp1s0", "198.51.100.20/24")]
    assert firewall.let_in() == () and firewall.home_question()["let_in"] == []  # what Kiboto's page says
    assert len(kept.page_only()) == 1  # still loaded: the next look at the networks closes it
    assert firewall.keep_current(kept) and kept.page_only() == [] and not firewall.keep_current(kept)
    kept.links = [_link("enp1s0", "203.0.113.9/28")]
    assert firewall.let_in() == () and not firewall.keep_current(kept)  # back there: asked for anew


@pytest.mark.parametrize("why", ["no_network", "cannot_be_read"])
def test_without_a_network_nothing_is_forgotten(kept, why):
    was = kept.links
    kept.links, kept.rc = ([], 0) if why == "no_network" else (was, 1)
    assert firewall.let_in() == ()
    firewall.keep_current(kept)
    kept.links, kept.rc = was, 0
    assert firewall.let_in() == (NET,)
    firewall.keep_current(kept)
    assert len(kept.page_only()) == 1


@pytest.mark.parametrize("before", [None, []])
def test_the_owners_answer_ends_it(kept, before):
    """Also the same answer as before. Through the root service, which takes only what it knows."""
    if before is not None:
        firewall.atomic_write_json(firewall.STATE_FILE, {"enabled": True, "home_set": True, "home": before})
    assert firewall.home_question()["ask"]
    firewall.set_home([], run=kept)
    q = firewall.home_question()
    assert kept.page_only() == [] and not os.path.exists(firewall.LET_IN_FILE) and not q["ask"] and q["let_in"] == []
    assert "answered" not in firewall.read_json(firewall.STATE_FILE)


def test_the_root_service_is_told_of_the_answer(monkeypatch):
    got = []
    monkeypatch.setattr(firewall, "apply", got.append)
    monkeypatch.setattr(host_door, "_forwarding", lambda: None)
    for said in (True, "yes", None):
        host_door._firewall_apply({"enabled": True, "answered": said, "x": 1})
    assert [set(st) - {"enabled", "outside"} for st in got] == [{"answered"}, set(), set()]


def test_an_answer_that_could_not_be_loaded_leaves_it(kept):
    kept.fails = True
    with pytest.raises(subprocess.TimeoutExpired):
        firewall.set_home([], run=kept)
    assert firewall.let_in() == (NET,) and firewall.home_question()["ask"]


def test_with_the_firewall_off_it_is_gone(kept):
    firewall.save(False, {}, run=kept)
    firewall.save(True, {}, run=kept)
    assert firewall.let_in() == () and kept.page_only() == []


# --- what the check says -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("network", "said", "mark", "is_"),
    [
        ("203.0.113.0/24", rules(), "", ("closed", False, True)),
        ("203.0.113.9/32", rules(), "", ("closed", False, False)),
        ("203.0.0.0/8", rules(), "", ("closed", False, False)),
        ("203.0.113.0/24", rules(OUTSIDE), "", ("open", False, False)),
        ("203.0.113.0/24", rules(OUTSIDE), "203.0.113.0/24", ("open", True, False)),
        ("192.168.1.0/24", rules(), "203.0.113.0/24", ("open", False, False)),  # the machine moved meanwhile
        ("203.0.113.0/24", rules(), "203.0.113.0/24", ("closed", False, True)),  # the rules count, not the mark
    ],
)
def test_what_is_offered(monkeypatch, tmp_path, network, said, mark, is_):
    (tmp_path / "let-in").write_text(f"{mark}\n")
    monkeypatch.setattr(checks, "LET_IN", str(tmp_path / "let-in"))
    f = facts(network=network, card="enp1s0")
    checks.look_at_wall(f, type("W", (), {"read": lambda self: (0, said)})())
    assert (f.wall, f.let_in, f.may_let_in) == is_
    page = help_pages.found(f, 1798466520.0)
    assert page["enter"] == (
        "close" if f.let_in else "let_in" if f.may_let_in else "look" if f.wall == "closed" else ""
    )


# --- the half that checks and acts ---------------------------------------------------------------
@pytest.fixture
def half(places):  # noqa: F811
    did, wrote = [], []

    def make(why=""):
        return guard.Guard(
            lambda p: guard.Who("u1", "alex") if p == RIGHT else None,
            Made(),
            write=lambda *line: wrote.append(line),
            page_in=lambda net: did.append(net) or why,
        )

    make.did, make.wrote = did, wrote
    return make


def test_only_the_right_password_changes_it(half):
    one = half()
    for what in ("let_in", "close"):
        assert "left" in one.answer({"do": what, "password": WRONG, "network": NET}) and half.did == []
        assert "left" in one.answer({"do": what, "network": NET}) and half.did == []
    assert one.answer({"do": "let_in", "password": RIGHT, "network": NET}) == {"why": ""}
    assert one.answer({"do": "close", "password": RIGHT, "network": NET}) == {"why": ""} and half.did == [NET, ""]
    assert half("failed").answer({"do": "let_in", "password": RIGHT, "network": NET}) == {"why": "failed"}
    assert half.wrote[2:] == [
        ("firewall", "alex", f"Kiboto's page let in from {NET}: done"),
        ("firewall", "alex", "Kiboto's page closed again: done"),
        ("firewall", "alex", f"Kiboto's page let in from {NET}: failed"),
    ]


def test_no_network_named_does_not_close_it(half):
    assert half().answer({"do": "let_in", "password": RIGHT}) == {"why": "failed"} and half.did == []


def test_what_is_run(monkeypatch, capfd):
    ran, said = [], {"it": (0, "", "")}

    def outside(cmd, given, limit, settings=False, ends=0):
        assert 0 < ends < limit  # over before the screen says that nothing was changed
        ran.append((cmd[1:], given, settings))
        return said["it"]

    with monkeypatch.context() as m:
        m.setattr(guard, "_run", lambda cmd, *_: ran.append(cmd) or (0, "", ""))
        REAL_OUTSIDE(["x"], b"", 40, settings=True, ends=35)
        REAL_OUTSIDE(["x"], b"", 150)  # a reset or an update is never cut short
    first, second = ran
    assert first.index("--property=RuntimeMaxSec=35") < first.index("x") and "RuntimeMaxSec" not in " ".join(second)
    ran.clear()
    monkeypatch.setattr(guard, "_outside", outside)
    me = ["-m", "backend.services.help_aside"]
    assert guard.let_page_in(NET) == guard.let_page_in("") == ""
    assert ran == [([*me, "let-in", NET], b"", True), ([*me, "close"], b"", True)]
    ran.clear()
    for odd in ("--help", "203.0.113.0/28; reboot", "x", "::/0"):
        assert guard.let_page_in(odd) == "failed" and ran == []
    said["it"] = (1, "", "no \033[2Jrules")
    assert guard.let_page_in(NET) == "failed" and "no [2Jrules" in capfd.readouterr().err


# --- the pages and the keys ----------------------------------------------------------------------
class Wall(Desk):
    def __init__(self):
        super().__init__()
        self.facts = facts(wall="closed", may_let_in=True, network=NET)
        self.said |= {"let_in": {"why": ""}, "close": {"why": ""}}

    def guard(self, what, _limit, password="", **more):
        self.more = more
        got = super().guard(what, _limit, password)
        if what in ("let_in", "close") and got == {"why": ""}:
            opened = what == "let_in"
            self.facts = facts(network=NET, let_in=opened, may_let_in=not opened, wall="open" if opened else "closed")
        return got


@pytest.fixture
def wall():
    one = Wall()
    assert one.press(b"1") == help_pages.WHY
    return one


def test_let_in_and_closed_again(wall):
    assert wall.press(b"\r") == "Type a password" and wall.shown[-1]["foot"]["button"][1] == "Let it in"
    assert wall.type_("secret\r") == "The firewall lets Kiboto’s page in"
    assert ("let_in", "secret") in wall.asked and wall.more == {"network": NET}
    assert wall.shown[-1]["blocks"][1]["name"] == "Only until the next restart"
    wall.press(main.ESC)
    assert wall.press(b"1") == "Kiboto answers on this machine"
    assert wall.shown[-1]["blocks"][-1]["name"] == "The firewall lets Kiboto’s page in"
    assert wall.press(b"\r") == "Type a password" and wall.shown[-1]["foot"]["button"][1] == "Close it again"
    assert wall.type_("secret\r") == "The firewall is closed again" and wall.more == {}


@pytest.mark.parametrize("said", [{"why": "failed"}, {"why": ""}, None])
def test_the_page_says_what_the_rules_are_now(wall, said):
    """Not what was asked for, and not what the other half said of it."""
    wall.press(b"\r")
    wall.said["let_in"], keep = said, wall.facts
    wall.menu.look = lambda f, step: vars(f).update(vars(keep)) or True
    assert wall.type_("secret\r") == "The firewall was not changed"
    assert "Try it once more. If another device still opens Kiboto" in str(wall.shown[-1])


def test_closing_it_did_not_work(wall):
    wall.press(b"\r")
    wall.type_("secret\r")
    wall.press(main.ESC, b"1", b"\r")
    keep = wall.facts
    wall.said["close"] = {"why": "failed"}
    wall.menu.look = lambda f, step: vars(f).update(vars(keep)) or True
    assert wall.type_("secret\r") == "The firewall was not changed"
    assert "restart the machine with 4" in str(wall.shown[-1]) and "router" not in str(wall.shown[-1])


def test_a_wrong_password(wall):
    wall.press(b"\r")
    wall.said["let_in"] = {"left": 3}
    assert wall.type_("secret\r") == "Type a password" and wall.facts.wall == "closed"


def test_not_while_software_is_changed(wall):
    wall.busy = "update"
    assert wall.press(b"\r") == "Not now" and "let_in" not in str(wall.asked)
    assert "The firewall can’t be changed" in str(wall.shown[-1])
    wall.busy = ""
    assert wall.press(b"\r") == "Type a password"
