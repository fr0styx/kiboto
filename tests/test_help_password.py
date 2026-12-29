"""Help and repair on the machine's own screen: a password typed there, and the network back to automatic."""

import json
import os
import shlex
import stat
import subprocess
import sys
import time

import pytest

from backend import passwords
from backend.hardware.net import automatic, managed
from backend.machine_screen import help_pages
from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from tests.test_help_repair import Rig, _no_process_left_behind, facts  # noqa: F401 (the fixture, for every test)
from tests.test_managed_network import box  # noqa: F401 (the fixture)

RIGHT, WRONG = "a right one", "a wrong one"
ALEX = guard.Who("u1", "alex")
FIXED = "[Match]\nName=enp1s0\n\n[Network]\nAddress=198.51.100.8/24\nGateway=198.51.100.1\nDNS=192.0.2.53\n"


# --- whose password ------------------------------------------------------------------------------
@pytest.fixture
def places(tmp_path, monkeypatch):
    for name in ("door", "run"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(guard, "TRIES_DIRS", (str(tmp_path / "door"), str(tmp_path / "run")))
    monkeypatch.setattr(guard, "VERIFIERS", str(tmp_path / "verifiers.json"))
    monkeypatch.setattr(guard, "AUDIT", str(tmp_path / "audit.log"))
    program = tmp_path / "chkpwd"  # as PAM's own: the password on its input, ended by a zero byte
    program.write_text(
        f'#!/bin/sh\nprintf "%s|" "$@" >> {tmp_path}/asked\nfor f in /dev/fd/*; do [ -S "$f" ] && echo "$f"; done > {tmp_path}/open\n'
        f'[ "$2" = chkexpiry ] && exit $(cat {tmp_path}/expiry)\n[ "$(tr "\\0" "$")" = "roots own$" ] && exit 0\nexit 7\n'
    )
    program.chmod(0o755)
    (tmp_path / "expiry").write_text("0")
    monkeypatch.setattr(guard, "CHKPWD", str(program))
    monkeypatch.setattr(guard, "_outside", lambda *_a: (1, "", ""))  # no systemd is asked by a test
    return tmp_path


def admins(tmp_path, **them):
    doc = {"admins": {n: {"username": n, "hash": passwords.hash_password(p)} for n, p in them.items()}}
    (tmp_path / "verifiers.json").write_text(json.dumps(doc))


def test_whose_password_it_is(places):
    admins(places, alex="sesame", sam="öffne dich")
    assert guard.whose("sesame") == ("alex", "alex") and guard.whose("öffne dich") == ("sam", "sam")
    assert guard.whose("roots own") == ("", "root") and (places / "asked").read_text() == "root|nonull|root|chkexpiry|"
    assert guard.whose("nobody's") is guard.whose("") is guard.whose("sesame\0") is None


@pytest.mark.parametrize("said", [12, 13, 27])  # to be changed first, account expired, password expired
def test_roots_password_that_no_longer_counts(places, said):
    (places / "expiry").write_text(str(said))
    assert guard.whose("roots own") is None


def test_without_the_administrators_copy_root_still_can(places, monkeypatch):
    assert guard.whose("roots own") == ("", "root")
    (places / "verifiers.json").write_text('{"admins": {"x": null, "y": {"hash": ""}, "z": {"hash": "sesame"}}}')
    assert guard.whose("sesame") is None
    monkeypatch.setattr(guard, "CHKPWD", str(places / "gone"))
    assert guard.whose("roots own") is None


class Made(guard.Network):
    def __init__(self):
        super().__init__(lambda: None)
        self.did, self.why = [], ""

    def begin(self):
        self.did.append("begin")
        return self.why

    def end(self, keep):
        self.did.append("keep" if keep else "back")
        return True


@pytest.fixture
def door(places):
    """The half that checks and acts, with a clock of its own."""
    out = guard.Guard(lambda p: ALEX if p == RIGHT else None, Made())
    out.at, out.wrote = 5000.0, []
    out.now, out.write = lambda: out.at, lambda *line: out.wrote.append(line)
    return out


def test_only_the_right_password_begins_it(door):
    assert door.answer({"do": "network", "password": WRONG}) == {"left": 4} and door.network.did == []
    assert door.answer({"do": "network"}) == {"left": 4}  # nothing typed is not a try
    assert door.answer({"do": "network", "password": "x" * 1025}) == {"left": 4}
    assert door.answer({"do": "network", "password": RIGHT}) == {"why": ""} and door.network.did == ["begin"]
    assert door.answer({"do": "network"}) == {"left": 4} and door.network.did == ["begin"]  # once each
    for other in ({"do": "reboot", "password": RIGHT}, {"do": "begin"}, {}, {"do": None}):
        assert door.answer(other) is None
    assert door.wrote == [("network", "", "wrong password"), ("network", "alex", "begun")]


def test_five_wrong_ones_and_it_waits(door):
    for left in (4, 3, 2, 1):
        assert door.answer({"do": "network", "password": WRONG}) == {"left": left}
        door.at += 60
    assert door.answer({"do": "network", "password": WRONG}) == {"wait": 660.0}
    assert door.answer({"do": "network", "password": RIGHT}) == {"wait": 660.0} and door.network.did == []
    again = guard.Guard(lambda _p: ALEX, Made(), lambda: door.at, lambda *_line: None)  # the menu opened anew
    assert again.answer({"do": "network", "password": RIGHT}) == {"wait": 660.0}
    door.at -= 300  # a clock set back
    assert door.waits() > 0
    door.at += 300 + 661  # never locked for good
    assert door.waits() == 0 and door.answer({"do": "network", "password": RIGHT}) == {"why": ""}
    assert guard.tries(door.at) == []


def test_a_right_one_does_not_free_the_wrong_ones_before_it(door):
    """With a password somebody saw, the codes behind it could otherwise be guessed without end."""
    for left in (4, 3):
        door.answer({"do": "network", "password": WRONG})
        assert door.answer({"do": "network", "password": RIGHT}) == {"why": ""}
        assert door.answer({"do": "network"}) == {"left": left}
    door.at += 901
    assert door.answer({"do": "network"}) == {"left": 5}


@pytest.mark.parametrize("back", [600, 890, 905, 3600, 10**9])
def test_a_clock_set_back_frees_no_try_and_holds_none_for_longer(door, back):
    door.at = 2e9
    for _ in range(5):
        door.answer({"do": "network", "password": WRONG})
        door.at += 1
    door.at -= back  # or it was far ahead, and is right now
    assert door.waits() == 900 and door.answer({"do": "network", "password": RIGHT}) == {"wait": 900}
    door.at += 899
    assert door.waits() == 1 and door.network.did == []
    door.at += 1
    assert door.waits() == 0 and door.answer({"do": "network", "password": RIGHT}) == {"why": ""}


def test_a_try_counts_before_it_is_checked(door):
    """Pulling the plug during the check gains nothing."""
    seen = []
    door.whose = lambda _p: seen.append(len(guard.tries(door.at)))
    door.answer({"do": "network", "password": WRONG})
    assert seen == [1]
    for folder in guard.TRIES_DIRS:  # when, and nothing else
        path = os.path.join(folder, guard.TRIES_FILE)
        with open(path, encoding="utf-8") as f:
            assert json.load(f) == {"at": [door.at]}
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_tries_on_a_disk_that_takes_nothing(door, places):
    (places / "door").rmdir()  # full or read-only: then they are kept in memory only
    assert door.answer({"do": "network", "password": WRONG}) == {"left": 4} and len(guard.tries(door.at)) == 1
    (places / "run/help-tries.json").unlink()
    (places / "run").rmdir()
    with pytest.raises(OSError, match="written down"):  # nowhere: then no password is checked at all
        door.answer({"do": "network", "password": RIGHT})
    assert door.network.did == []


def test_what_is_written_down(places, capfd):
    log = places / "audit.log"
    guard.record("network", "alex", "begun")
    assert not log.exists()  # the root service makes it
    log.touch()
    guard.record("network", "al\nex", "begun")
    line = json.loads(log.read_text())
    del line["at"]
    assert line == {"uid": 0, "op": "help.network", "outcome": "begun", "why": "alex"}
    assert capfd.readouterr().err.splitlines()[-1] == "network: begun, with the password of alex"
    other = places / "other"
    other.write_text("")
    log.unlink()
    log.symlink_to(other)  # the web process owns that folder
    guard.record("network", "alex", "begun")
    log.unlink()
    os.link(other, log)
    guard.record("network", "alex", "begun")
    assert other.read_text() == ""


def test_a_password_is_never_written_down(places, capfd):
    admins(places, alex="sesame")
    (places / "audit.log").touch()
    one = guard.Guard(network=Made())
    for text in ("Blaubeere-7", "sesame"):
        one.answer({"do": "network", "password": text})
    kept = "".join(p.read_text() for p in places.rglob("*") if p.is_file())
    said = "".join(capfd.readouterr()) + kept
    assert "help.network" in said and "Blaubeere" not in said and "sesame" not in said


# --- between the two halves ----------------------------------------------------------------------
@pytest.mark.single_thread
def test_the_two_halves(places):
    limits = []
    one = guard.Guard(lambda p: ALEX if p == RIGHT else None, Made(), write=lambda *_line: None)
    line = guard.Line(one, limits.append)
    try:
        assert limits == [checks.CAP_DAC_READ_SEARCH]  # the menu can't change the network from here on
        assert line.ask("network", 20, WRONG) == {"left": 4} and line.ask("network", 20, RIGHT) == {"why": ""}
        assert line.ask("keep", 20) is True and line.ask("something", 20) is None
    finally:
        line.line.close()
        assert os.waitstatus_to_exitcode(os.waitpid(line.pid, 0)[1]) == 0
    assert line.ask("network", 5, RIGHT) is None and line.read() == (127, "")


@pytest.mark.single_thread
def test_what_it_starts_does_not_get_the_line(places):
    """The pair of sockets has no name, and it closes in every program either half starts."""

    class Starts:
        def answer(self, _asked):
            return guard.whose("roots own")

    line = guard.Line(Starts(), lambda _c: None)
    try:
        assert not line.line.get_inheritable() and line.line.getsockname() == line.line.getpeername() == ""
        assert line.ask("start", 20) == ["", "root"]
        assert (places / "open").read_text() == ""
        assert guard.whose("roots own") == ("", "root") and (places / "open").read_text() == ""  # the menu's own side
    finally:
        line.line.close()
        os.waitpid(line.pid, 0)


def test_what_was_typed_is_gone_after_the_answer(monkeypatch):
    held, asked = [], iter([{"do": "network", "password": "sesame"}, {"do": "waits"}])

    def read(_line):
        held.append(sys._getframe(1).f_locals.get("asked"))
        try:
            return next(asked)
        except StopIteration:
            raise ConnectionResetError from None

    monkeypatch.setattr(guard, "_read", read)
    monkeypatch.setattr(guard, "_send", lambda *_said: None)
    guard.serve(None, type("G", (), {"answer": lambda _self, _asked: None})())
    assert held == [None, None, None]


@pytest.mark.single_thread
def test_a_late_answer_is_not_taken_for_the_next():
    class Slow:
        def answer(self, asked):
            if asked["do"] == "slow":
                time.sleep(0.6)
            return asked["do"]

    line = guard.Line(Slow(), lambda _c: None)
    try:
        assert line.ask("slow", 0.1) is None and line.ask("quick", 10) == "quick"
    finally:
        line.line.close()
        os.waitpid(line.pid, 0)


def test_settings_are_loaded_with_a_key_made_up(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert guard._managed() is managed and "SECRET_KEY" not in os.environ


# --- the network ---------------------------------------------------------------------------------
@pytest.fixture
def net(box, tmp_path, monkeypatch):  # noqa: F811
    folder, sys_net = tmp_path / "network", tmp_path / "sys"
    monkeypatch.setattr(automatic, "DIR", str(folder))
    monkeypatch.setattr(automatic, "OTHERS", (str(folder), str(tmp_path / "netplan")))
    monkeypatch.setattr(automatic, "SYS_NET", str(sys_net))
    monkeypatch.setattr(automatic, "LEASES", str(tmp_path / "leases"))
    monkeypatch.setattr(automatic, "KEPT", str(tmp_path / "before.json"))
    monkeypatch.setattr(managed, "run", box)
    for port, cable in (("enp1s0", "1"), ("enp2s0", "1"), ("enp3s0", "0"), ("wlp1s0", "1"), ("bond0", "1")):
        (sys_net / port).mkdir(exist_ok=True)
        (sys_net / port / "carrier").write_text(f"{cable}\n")
        if port != "bond0":
            (sys_net / port / "device").mkdir()
            (sys_net / port / "address").write_text("02:00:00:00:00:01\n")
    (sys_net / "wlp1s0/wireless").mkdir()
    box.folder, box.net = folder, guard.Network(lambda: managed)
    return box


def write(net, files):
    for name, text in files.items():
        (net.folder / name).write_text(text)


BOND = {
    "05-kiboto-enp1s0.network": "[Match]\nName=enp1s0\n\n[Network]\nBond=bond0\n",
    "05-kiboto-enp2s0.network": "[Match]\nName=enp2s0\n\n[Network]\nBond=bond0\n",
    "05-kiboto-bond0.netdev": "[NetDev]\nName=bond0\nKind=bond\n",
    "05-kiboto-bond0.network": "[Match]\nName=bond0\n\n[Network]\nBridge=br0\nVLAN=lan.20\n",
    "05-kiboto-lan.20.netdev": "[NetDev]\nName=lan.20\nKind=vlan\n\n[VLAN]\nId=20\n",
    "05-kiboto-br0.netdev": "[NetDev]\nName=br0\nKind=bridge\n",
    "05-kiboto-br0.network": "[Match]\nName=br0\n\n[Network]\nAddress=198.51.100.8/24\nDNS=192.0.2.53\n"
    "\n[Route]\nDestination=203.0.113.0/24\nGateway=198.51.100.2\n",
}
ONE = {"05-kiboto-enp1s0.network": FIXED}
NOT_OURS = {"10-kiboto-enp1s0.link": "[Link]\nName=enp1s0\n", "20-wifi.network": "[Network]\nDHCP=yes\n"}


def names(net):
    return {n: (net.folder / n).read_text() for n in sorted(os.listdir(net.folder))}


def test_everything_set_by_hand_goes_and_comes_back(net):
    write(net, {**BOND, **NOT_OURS})
    before = names(net)
    once = dict.fromkeys(("addresses", "bonds", "vlans", "bridges", "routes", "dns"), 1)
    assert net.net.plan() == {"why": "", "address": "198.51.100.8", **once, "sizes": 0, "v6": 0}
    assert net.net.begin() == ""
    now = names(net)
    assert set(now) == {*NOT_OURS, "05-kiboto-enp1s0.network", "05-kiboto-enp2s0.network"}  # not the third: no cable
    for port in ("enp1s0", "enp2s0"):
        assert "DHCP=yes" in now[f"05-kiboto-{port}.network"] and "Bond=" not in now[f"05-kiboto-{port}.network"]
    assert sorted(c[-1] for c in net.asked("ip", "link", "delete")) == ["bond0", "br0", "lan.20"]
    assert "--on-active=122" in net.asked("systemd-run")[0]
    with open(automatic.KEPT, encoding="utf-8") as f:
        assert json.load(f)["files"] == BOND
    assert stat.S_IMODE(os.stat(automatic.KEPT).st_mode) == 0o600
    assert net.net.end(keep=False) and names(net) == before and not net.asked("update-initramfs")
    assert not os.path.exists(automatic.KEPT)  # they are in place again
    assert not net.net.end(keep=False)  # there is nothing more to end


def test_it_stays_when_a_router_answers(net):
    write(net, ONE)
    assert net.net.begin() == "" and net.net.end(keep=True)
    assert "Address=" not in names(net)["05-kiboto-enp1s0.network"] and not net.timer
    assert managed.trial_status() is None and net.net.plan() == {"why": "automatic"}
    with open(automatic.KEPT, encoding="utf-8") as f:
        assert json.load(f)["files"] == ONE  # to make them again by hand


def test_no_port_gets_a_name_nailed_to_it(net):
    """A .link file is not among what this may write."""
    write(net, ONE)
    net.net.begin()
    net.net.end(keep=False)
    assert not [n for n in names(net) if n.endswith(".link")]
    net.net.begin()
    managed.go_back(None, stop_timer=False)  # and the machine's own way back leaves names alone too
    assert not [n for n in names(net) if n.endswith(".link")]


def test_when_there_is_nothing_to_begin(net, tmp_path):
    assert net.net.plan() == {"why": "automatic"} and net.net.begin() == "automatic"
    write(net, {"05-kiboto-enp1s0.network": managed.network_file({"iface": "enp1s0", "mode": "dhcp", "dns": []})})
    assert net.net.plan() == {"why": "automatic"}
    (tmp_path / "netplan").mkdir()
    (tmp_path / "netplan/10-netplan-enp1s0.network").write_text("[Network]\nAddress=198.51.100.8/24\n")
    assert net.net.plan()["why"] == "" and net.net.plan()["addresses"] == 1
    for port in ("enp1s0", "enp2s0"):
        (tmp_path / f"sys/{port}/carrier").write_text("0\n")
    assert net.net.begin() == "no_cable"
    net.networkd = False
    assert net.net.begin() == "other"
    assert not net.asked("systemd-run") and not os.path.exists(automatic.KEPT)


def test_somebody_elses_trial_is_left_alone(net, monkeypatch):
    write(net, ONE)
    managed.start_trial({"interface": "enp1s0", "mode": "dhcp"}, net, net.later)
    assert net.net.plan() == {"why": "trial"}
    assert net.net.begin() == "trial" and managed.trial_status() and names(net) == ONE
    monkeypatch.setattr(net.net, "plan", lambda: {"why": ""})  # begun after the look at it
    assert net.net.begin() == "trial" and managed.trial_status() and names(net) == ONE


def older(by):
    """The trial's record, as if it had begun so many seconds before."""
    with open(managed._record(), encoding="utf-8") as f:
        trial = json.load(f)
    managed.atomic_write_json(managed._record(), {**trial, "started": trial["started"] - by})


@pytest.mark.parametrize("by", [86400, 0, -86400])  # over long ago; only the timer is gone; the clock was set back
def test_a_trial_that_a_power_cut_ended(net, by):
    """Kiboto and its root service do not start, so nobody has put it back. What it had put away goes with it."""
    write(net, BOND)
    assert net.net.begin() == "" and "05-kiboto-bond0.netdev" not in names(net)
    older(by)
    net.timer = False
    plan = net.net.plan()
    assert plan["why"] == "" and plan["address"] == "198.51.100.8" and plan["bonds"] == 1
    assert net.net.begin() == "" and set(names(net)) == {"05-kiboto-enp1s0.network", "05-kiboto-enp2s0.network"}
    with open(automatic.KEPT, encoding="utf-8") as f:
        assert json.load(f)["files"] == BOND
    assert net.net.end(keep=False) and names(net) == BOND


def test_a_fixed_address_that_a_power_cut_ended(net):
    managed.start_trial({"interface": "enp1s0", "mode": "static", "ip_address": "198.51.100.8",
                         "netmask": "255.255.255.0", "gateway": ""}, net, net.later)  # fmt: skip
    net.a_moment_passes()
    assert net.net.plan() == {"why": "trial"}
    older(86400)
    net.timer = False
    assert net.net.plan()["why"] == "" and net.net.plan()["address"] == "198.51.100.8"
    assert net.net.begin() == "" and "198.51.100.8" not in "".join(names(net).values())


# --- the machine's own way back, when the key cannot be read --------------------------------------
@pytest.fixture
def no_key(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir(exist_ok=True)
    (folder / "secret.key").write_text("a" * 5000)  # not a key, for root neither
    monkeypatch.setattr(managed, "DATA_DIR", str(folder))
    return folder


def started(cmd, **more):
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "DATA_DIR")}
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.run(cmd, env={**env, **more}, cwd=here, capture_output=True, text=True, timeout=60, check=False)


def test_the_way_back_without_the_key(net, no_key, tmp_path):
    write(net, ONE)
    assert net.net.begin() == "" and names(net) != ONE
    cmd = net.asked("systemd-run")[0]
    given = dict(cmd[i + 1].split("=", 1) for i, word in enumerate(cmd) if word == "--setenv")
    program = cmd[cmd.index(sys.executable) :]
    assert program[1:] == ["-m", "backend.hardware.net.managed", "revert"]
    without = started(program, DATA_DIR=given["DATA_DIR"])
    assert without.returncode != 0 and "Cannot read" in without.stderr  # so it needs one
    done = started(program, **given)
    assert done.returncode == 0, done.stderr
    # the same run, with this test's folders in place of the machine's
    (no_key / "network_trial.json").write_text((tmp_path / managed._record()).read_text())
    places = f"m.DIR, m.SYS_NET, m.run = {str(net.folder)!r}, {managed.SYS_NET!r}, lambda *_a: (0, '')"
    where = f"m._record = lambda: {str(no_key / 'network_trial.json')!r}"
    code = f"from backend.hardware.net import managed as m; {places}; {where}; raise SystemExit(m.main(['', 'revert']))"
    done = started([sys.executable, "-c", code], **given)
    assert done.returncode == 0, done.stderr
    assert names(net) == ONE and not (no_key / "network_trial.json").exists()
    assert (no_key / "secret.key").read_text() == "a" * 5000


def test_at_a_start_it_is_put_back_before_the_root_service(net, no_key, tmp_path):
    """The root service does not start without the key, so its unit does it first, and only when there is a trial."""
    with open("packaging/kiboto-door.service", encoding="utf-8") as f:
        line = next(x for x in f if "managed settle" in x).strip()
    record = "/var/lib/kiboto-door/network_trial.json"
    python = "/opt/kiboto/current/venv/bin/python"
    assert line.startswith("ExecStartPre=-/bin/sh -c ") and record in line and python in line
    shell = shlex.split(line.removeprefix("ExecStartPre=-"))
    trial, ran = tmp_path / "trial", tmp_path / "ran"
    fake = tmp_path / "python"
    fake.write_text(f'#!/bin/sh\necho "$SECRET_KEY|$*" > {ran}\n')
    fake.chmod(0o755)
    key = tmp_path / "uuid"
    key.write_text("made-up\n")
    text = shell[2].replace(record, str(trial)).replace(python, str(fake)).replace("$$", "$")
    text = text.replace("/proc/sys/kernel/random/uuid", str(key))
    assert started(["/bin/sh", "-c", text]).returncode == 0 and not ran.exists()
    trial.write_text("{}")
    started(["/bin/sh", "-c", text])
    assert ran.read_text() == "made-up|-m backend.hardware.net.managed settle\n"
    write(net, ONE)
    net.net.begin()
    assert managed.main(["", "settle"]) == 0 and names(net) != ONE  # it still runs
    net.timer = False
    assert managed.main(["", "settle"]) == 0 and names(net) == ONE and managed.trial_status() is None
    assert managed.main(["", "else"]) == 2


def test_a_port_or_a_file_that_cannot_be_used(net, tmp_path):
    write(net, ONE)
    odd = tmp_path / "sys/eth0:odd name"
    (odd / "device").mkdir(parents=True)
    (odd / "carrier").write_text("1\n")
    assert net.net.begin() == "" and net.net.end(keep=True)  # that port gets no file, the others do
    assert set(names(net)) == {"05-kiboto-enp1s0.network", "05-kiboto-enp2s0.network"}
    with open(automatic.KEPT, encoding="utf-8") as f:
        kept = f.read()
    write(net, ONE)
    (net.folder / "05-kiboto-x.network").write_bytes(b"# \xe9\n[Match]\nName=x\n")
    assert net.net.plan()["why"] == "" and net.net.begin() == "failed"  # not "somebody else is trying a change"
    with open(automatic.KEPT, encoding="utf-8") as f:
        assert f.read() == kept
    assert managed.trial_status() is None and not net.timer


@pytest.mark.parametrize("fails", ["systemd-run", "keeping", "half"])
def test_what_does_not_begin_leaves_everything_as_it_was(net, tmp_path, monkeypatch, fails):
    write(net, ONE)
    if fails == "systemd-run":
        net.refuse = ("systemd-run",)
    elif fails == "keeping":
        (tmp_path / "a file").write_text("")  # where the folder should be: root cannot write there either
        monkeypatch.setattr(automatic, "KEPT", str(tmp_path / "a file/before.json"))
    else:
        real, calls = managed.atomic_write_text, []

        def full(path, text, mode=0o644):
            calls.append(path)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            real(path, text, mode=mode)

        monkeypatch.setattr(managed, "atomic_write_text", full)
    assert net.net.begin() == "failed"
    assert names(net) == ONE and managed.trial_status() is None and not net.timer
    assert not os.path.exists(automatic.KEPT)


def test_an_address_the_router_gave(net, tmp_path):
    assert not automatic.leased("192.0.2.20")
    (tmp_path / "leases").mkdir()
    (tmp_path / "leases/2").write_text("# private\nADDRESS=192.0.2.20\nROUTER=192.0.2.1\n")
    assert automatic.leased("192.0.2.20") and not automatic.leased("192.0.2.2") and not automatic.leased("")


@pytest.mark.parametrize(("answers", "net_is"), [(True, "ok"), (False, "silent")])
def test_near_sees_the_address_and_the_router(tmp_path, answers, net_is):
    # The console forks to keep a network check from hanging the menu. Do that in
    # a fresh interpreter, as the console does, away from the test worker's threads.
    (tmp_path / "leases").mkdir()
    (tmp_path / "leases/2").write_text("ADDRESS=192.0.2.20\n")
    code = """
import json
import sys
from backend.hardware.net import automatic
from backend.services import help_checks as checks, help_program as main

automatic.LEASES = sys.argv[1]
checks.here.net = lambda: ("enp1s0", "192.0.2.20", "192.0.2.0/24", "192.0.2.1")
checks.here.plugged = lambda: True
checks.router_answers = lambda _router: sys.argv[2] == "True"
f = checks.Facts(net="no_address")
print(json.dumps([main.near(f), f.net, f.address]))
"""
    done = started([sys.executable, "-c", code, str(tmp_path / "leases"), str(answers)])
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [True, net_is, "192.0.2.20"]


def test_near_reports_no_lease_when_the_check_expires(monkeypatch):
    monkeypatch.setattr(checks, "within", lambda _limit, _work: None)
    f = facts(net="ok")
    assert not main.near(f) and f.net == "unknown"


# --- the pages and the keys ----------------------------------------------------------------------
PLAN = {"why": "", "address": "198.51.100.8", "addresses": 1, "bridges": 1}


class Desk(Rig):
    """The menu, with the other half played by the test."""

    def __init__(self):
        super().__init__()
        self.said = {"plan": PLAN, "waits": 0.0, "network": {"why": ""}, "keep": True, "back": True}
        self.asked, self.leased = [], False
        self.menu.guard = self.guard
        self.menu.near = lambda _f: self.leased
        self.menu.keyboard = "German"

    def guard(self, what, _limit, password="", **_more):
        self.asked.append((what, password) if password else what)
        return self.said[what]

    @property
    def field(self):
        return next(b for b in self.shown[-1]["blocks"] if b["is"] == "field")

    def type_(self, text):
        self.now += 1
        self.menu.typed(text if isinstance(text, bytes) else text.encode())
        return self.shown[-1]["head"]


@pytest.fixture
def desk():
    return Desk()


@pytest.fixture
def at_field(desk):
    assert desk.press(b"3") == "Put the network back to automatic?"
    assert desk.press(b"\r") == "Type a password" and desk.asked == ["plan", "waits"]
    return desk


def test_from_the_menu_to_a_new_address(at_field):
    goes = at_field.shown[-2]["blocks"][0]["lines"]
    assert goes[0] == "The fixed address 198.51.100.8 and the bridge for virtual machines."
    assert goes[1].startswith("Virtual machines on the bridge")
    at_field.type_("Blau")
    assert at_field.type_("beere-7\r") == "Putting the network back"
    assert at_field.asked[-1] == ("network", "Blaubeere-7") and "Blaubeere" not in json.dumps(at_field.shown)
    assert at_field.press(main.ESC, b"\r", b"r") == "Putting the network back"
    assert at_field.pass_(3) == "Putting the network back" and at_field.asked[-1] != "keep"
    at_field.leased = True
    assert at_field.pass_(3) == "The network is automatic" and at_field.asked[-1] == "keep"


def test_no_router_answers(at_field):
    at_field.type_("x\r")
    assert at_field.pass_(89) == "Putting the network back"
    assert at_field.pass_(3) == "The settings from before are back" and at_field.asked[-1] == "back"


def test_an_address_without_a_router_that_answers_is_not_kept(at_field):
    at_field.type_("x\r")
    at_field.leased, at_field.menu.facts = True, facts(net="silent")
    at_field.pass_(3)
    assert at_field.shown[-1]["blocks"][1]["name"] == "Seeing whether the router answers"
    assert at_field.pass_(90) == "The settings from before are back"


def test_it_worked_and_something_else_is_wrong(at_field):
    at_field.type_("x\r")
    at_field.leased, at_field.facts = True, facts(kiboto="stopped")
    assert at_field.pass_(3) == help_pages.WHY


def test_a_wrong_password(at_field):
    at_field.said["network"] = {"left": 4}
    assert at_field.type_("no\r") == "Type a password" and at_field.field["dots"] == 0
    assert at_field.shown[-1]["blocks"][0]["words"].startswith("Four tries left.")
    at_field.said["network"] = {"left": 1}
    at_field.type_("no\r")
    assert at_field.shown[-1]["blocks"][0]["words"].startswith("One try left.")
    at_field.said["network"] = {"wait": 700.0}
    assert at_field.type_("no\r") == "Too many wrong passwords"
    assert at_field.shown[-1]["blocks"][0]["name"] == "The next try is in 12 minutes"
    at_field.said["waits"] = 30.0
    at_field.press(main.ESC, b"3", b"\r")
    assert at_field.shown[-1]["blocks"][0]["name"] == "The next try is in one minute"


@pytest.mark.parametrize(
    ("said", "head"),
    [
        ({"why": "failed"}, "The network is as it was"),
        ({"why": "trial"}, "Not now"),
        ({"why": "no_cable"}, "First a network cable"),
        (None, "The network is as it was"),
    ],
)
def test_what_else_can_come_of_it(at_field, said, head):
    at_field.said["network"] = said
    assert at_field.type_("x\r") == head and (at_field.asked[-1] == "back") == (said is None)


@pytest.mark.parametrize("why", ["automatic", "other", "no_cable", "trial", "unknown"])
def test_no_password_is_asked_for_nothing(desk, why):
    desk.said["plan"] = {"why": why} if why != "unknown" else None
    desk.press(b"3", b"\r")
    assert desk.shown[-1]["title"] == "Nothing was changed." and "waits" not in desk.asked


def test_not_while_software_is_being_changed(desk):
    desk.busy = "update"
    assert desk.press(b"3") == "Not now" and desk.asked == []
    assert desk.shown[-1]["title"] == "Nothing was changed." and "The network can’t" in json.dumps(
        desk.shown[-1], ensure_ascii=False
    )
    desk.busy = ""
    assert desk.press(b"\r") == "Put the network back to automatic?"


def test_from_the_fault_to_the_question(desk):
    desk.facts = facts(net="silent", network_set=True)
    desk.press(b"1")
    assert desk.shown[-1]["foot"]["button"] == ["Enter", "Put it back"]
    assert desk.press(b"\r") == "Put the network back to automatic?" and desk.press(b"\r") == "Type a password"


def test_what_is_typed_and_taken_back(at_field):
    at_field.type_("aé1")
    assert at_field.field["dots"] == 3 and at_field.field["shown"] == ""
    at_field.type_(b"\t")
    assert at_field.field["shown"] == "aé1"
    at_field.type_(b"\x7f\x7f\x1b[A\x1b[3~\x01")  # arrows and the like are no letters
    assert at_field.field["shown"] == "a"
    at_field.type_("ü".encode("latin-1"))  # a console that does not send UTF-8
    assert at_field.field["shown"] == "aü"
    at_field.type_(b"\x15")
    assert at_field.field["dots"] == 0 and at_field.field["shown"] == ""
    assert at_field.type_(b"\r") == "Type a password" and at_field.asked == ["plan", "waits"]  # nothing to check
    at_field.type_("T1r")  # letters, not what these keys do elsewhere, and not made small
    at_field.type_(b"\r")
    assert at_field.asked[-1] == ("network", "T1r") and at_field.went == []


def test_a_letter_in_two_parts(at_field):
    at_field.type_(b"\xc3")
    at_field.type_(b"\xa4\r")
    assert at_field.asked[-1] == ("network", "ä")


def test_nothing_typed_stays(at_field):
    at_field.type_("abc")
    assert at_field.type_(main.ESC) == "Help and repair" and at_field.menu.secret == b""
    at_field.press(b"3", b"\r")
    at_field.type_("abc\t")
    at_field.pass_(60)  # a minute without a key
    assert at_field.menu.secret == b"" and at_field.field["shown"] == "" and at_field.field["dots"] == 0
    assert not at_field.menu.ended
    at_field.now += 121
    at_field.menu.tick()
    assert at_field.menu.ended


def test_going_to_another_console_wipes_the_field(at_field):
    at_field.type_("abc")
    at_field.menu.away()
    assert at_field.menu.secret == b"" and at_field.menu.st["blocks"][0]["dots"] == 0


def test_a_held_enter_does_not_send_twice(at_field):
    at_field.said["network"] = {"left": 4}
    at_field.type_("x\r")
    at_field.menu.typed(b"y\r")  # the same press, still down
    assert at_field.asked.count(("network", "x")) == 1 and ("network", "y") not in at_field.asked


@pytest.mark.single_thread
def test_a_drawing_that_fails_does_not_say_what_was_typed(monkeypatch, capfd):
    def picture(st, _console):
        raise ValueError(st["blocks"][0]["shown"])

    monkeypatch.setattr(main.screen_program, "picture", picture)
    assert not main.painted(help_pages.password("Put it back", 6, "", "sesame"), main.CONSOLE)
    assert capfd.readouterr().err == "the picture was not drawn: ValueError\n"


def test_the_keyboards_name(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "KEYBOARD", str(tmp_path / "keyboard"))
    assert main.layout() == ""
    for text, name in (('XKBLAYOUT="de"\n', "German"), ("# x\nXKBLAYOUT=us,de\n", "US"), ('XKBLAYOUT="xx"\n', "")):
        (tmp_path / "keyboard").write_text(text)
        assert main.layout() == name


def test_what_goes_in_one_sentence():
    assert help_pages._gone({"addresses": 1, "address": ""}) == "The fixed address."
    assert help_pages._gone({"vlans": 2, "dns": 1, "v6": 1}) == "Two VLANs, the DNS servers and the IPv6 setting."
