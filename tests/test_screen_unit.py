"""Kiboto OS: the machine's own screen is put in place by the host door, with narrow rights, only where it
belongs, and the login prompt comes back whenever it stops."""

import configparser
import os
import re
import subprocess

import pytest

from backend import runtime
from backend.hardware import screen
from backend.services import boot_look, screen_unit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "packaging")


def unit(name):
    """The unit's settings, a name given several times as a list."""
    out: dict[str, list[str]] = {}
    with open(os.path.join(PACKAGING, name), encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.startswith("#"):
                key, _, value = line.strip().partition("=")
                out.setdefault(key, []).append(value)
    return out


def test_it_never_runs_as_root_and_opens_two_devices():
    u = unit(screen_unit.UNIT)
    assert u["User"] == u["Group"] == ["kiboto"]
    assert not [v for k, vs in u.items() if k.startswith("Exec") for v in vs if v[0] in "+!-@:"]  # no root step
    assert u["SupplementaryGroups"] == ["video"] and u["DevicePolicy"] == ["closed"]
    assert u["DeviceAllow"] == ["/dev/fb0 rw", "/dev/tty1 rw"]
    assert u["CapabilityBoundingSet"] == u["AmbientCapabilities"] == [""]
    assert u["RestrictAddressFamilies"] == ["AF_UNIX"] and u["IPAddressDeny"] == ["any"]
    assert u["NoNewPrivileges"] == ["yes"] and u["ProtectSystem"] == ["strict"] and "ReadWritePaths" not in u
    assert u["BindReadOnlyPaths"] == ["-/var/lib/kiboto/screen"] and u["TemporaryFileSystem"] == ["/var/lib/kiboto:ro"]
    assert {"MemoryMax", "CPUQuota", "TasksMax", "WatchdogSec"} <= u.keys()


def test_the_login_prompt_comes_back_when_it_ends():
    u = unit(screen_unit.UNIT)
    assert u["OnFailure"] == u["OnSuccess"] == ["getty@tty1.service"]
    assert u["OnSuccessJobMode"] == u["OnFailureJobMode"] == ["fail"]  # never against turning off
    # a condition that is not met would leave the console without either: the timer and the program look
    assert not [k for k in u if k.startswith(("Condition", "Assert")) or k == "ExecCondition"]
    # five hangs, each ended by the watchdog, are within the limit that gives the screen up
    burst, within = int(u["StartLimitBurst"][0]), int(u["StartLimitIntervalSec"][0])
    assert burst * (int(u["WatchdogSec"][0]) + int(u["RestartSec"][0]) + int(u["TimeoutStopSec"][0])) < within
    # not part of the machine's start: with the prompt in the same step systemd would drop one of them
    with open(os.path.join(PACKAGING, screen_unit.UNIT), encoding="utf-8") as f:
        assert "[Install]" not in f.read()
    assert unit(screen_unit.TIMER)["WantedBy"] == ["multi-user.target"]  # not in recovery mode


def test_the_program_and_its_unit_agree():
    from backend.services import machine_screen
    from backend.services import screen_program as main

    u = unit(screen_unit.UNIT)
    assert u["ExecStart"] == ["/opt/kiboto/current/venv/bin/python -s -m backend.services.screen_program"]
    assert u["RestartForceExitStatus"] == [str(main.OTHER_VERSION)] and main.CURRENT == "/opt/kiboto/current"
    assert u["TTYPath"] == [f"/dev/{main.CONSOLE}"]
    assert f"/var/lib/kiboto/{machine_screen.FOLDER}/{machine_screen.SOCKET}" == main.ASK
    assert int(u["WatchdogSec"][0]) >= 2 * main.MINUTE


class Machine:
    def __init__(self, tmp_path, monkeypatch):
        self.did: list[str] = []
        self.units, self.rules = tmp_path / "units", tmp_path / "rules"
        self.units.mkdir()
        self.rules.mkdir()
        mark = tmp_path / "from-install-image"
        mark.touch()
        self.mark, self.lcd = mark, False
        monkeypatch.setattr(screen_unit, "UNIT_DIR", str(self.units))
        monkeypatch.setattr(screen_unit, "RULES_DIR", str(self.rules))
        monkeypatch.setattr(boot_look, "FROM_IMAGE", str(mark))
        monkeypatch.setattr(runtime, "managed_host", lambda: True)
        monkeypatch.setattr(screen, "is_auxiliary_lcd_present", lambda: self.lcd)

    def keep(self, rel=ROOT):
        self.did.clear()
        return screen_unit.keep_current(rel, lambda cmd: self.did.append(" ".join(cmd)) or 0)

    def files(self):
        return sorted(os.listdir(self.units) + os.listdir(self.rules))


@pytest.fixture
def machine(tmp_path, monkeypatch):
    return Machine(tmp_path, monkeypatch)


OURS = [screen_unit.RULE, screen_unit.UNIT, screen_unit.TIMER]


def test_an_update_brings_it(machine):
    assert machine.keep() == "written" and machine.files() == OURS
    assert "systemctl enable -q kiboto-screen.timer" in machine.did
    assert machine.did[-1] == f"/bin/sh {PACKAGING}/kiboto-screen.sh door"  # at once, without a restart
    assert machine.keep() == "kept" and len(machine.did) == 1
    (machine.units / screen_unit.UNIT).write_text("[Unit]\n")  # an older version's
    assert machine.keep() == "written" and "systemctl daemon-reload" in machine.did
    assert not [x for x in machine.did if "enable" in x]  # turned off by hand, it stays off


@pytest.mark.parametrize("why", ["desktop", "panel", "plain debian", "older version"])
def test_where_it_does_not_belong_it_goes(machine, tmp_path, why):
    machine.keep()
    rel = ROOT
    if why == "desktop":
        (machine.units / screen_unit.DESKTOP).symlink_to("/nowhere/gdm.service")
    elif why == "panel":
        machine.lcd = True
    elif why == "plain debian":
        machine.mark.unlink()
    else:
        rel = str(tmp_path)
    assert machine.keep(rel) == "removed"
    assert not set(OURS) & set(machine.files())
    assert "systemctl stop kiboto-screen.service" in machine.did  # which brings the prompt back
    assert machine.keep(rel) == "" and machine.did == []


def test_the_uninstall_takes_it_away_first():
    with open(os.path.join(PACKAGING, "install.sh"), encoding="utf-8") as f:
        body = f.read().split("\nuninstall() {", 1)[1].split("\n}\n", 1)[0]
    for name in OURS:
        assert name in body
    assert body.index("systemctl stop kiboto-screen.service") < body.index('rm -rf "$PREFIX"')


# --- the script that starts it -------------------------------------------------------------------
@pytest.fixture
def start(tmp_path):
    """packaging/kiboto-screen.sh with its paths in a folder and stand-ins for the programs it asks."""
    root, tools = tmp_path / "root", tmp_path / "bin"
    tools.mkdir()
    for name in ("opt/kiboto/current/backend/services/screen_program.py", "etc/systemd/system/kiboto-screen.service"):
        (root / name).parent.mkdir(parents=True)
        (root / name).touch()
    (root / "dev").mkdir()
    (root / "dev/fb0").touch()
    with open(os.path.join(PACKAGING, "kiboto-screen.sh"), encoding="utf-8") as f:
        script = re.sub(r"(?<= )/(opt|etc|dev)/(?!null)", rf"{root}/\1/", f.read())
    (tmp_path / "start.sh").write_text(script)
    fake = {
        "systemctl": 'case "$*" in "is-active kiboto-screen.service") echo "${STATE:-inactive}" ;; '
        f'"-q is-active multi-user.target") exit "${{BOOT:-0}}" ;; "-q is-enabled kiboto-screen.timer") exit "${{OFF:-0}}" ;; *) echo "$*" >> {tmp_path}/did ;; esac',
        "ps": f'echo "$*" > {tmp_path}/asked; printf "${{ON_IT:-agetty}}"',
    }
    for name, text in fake.items():
        (tools / name).write_text(f"#!/bin/sh\n{text}\n")
        (tools / name).chmod(0o755)

    def run(*words, **env):
        (tmp_path / "did").unlink(missing_ok=True)
        path = f"{tools}:{os.environ['PATH']}"
        done = subprocess.run(
            ["sh", str(tmp_path / "start.sh"), *words], env={"PATH": path, **env}, capture_output=True
        )
        assert (done.returncode, done.stderr) == (0, b"")
        return (tmp_path / "did").read_text().strip() if (tmp_path / "did").exists() else ""

    run.root, run.asked = root, tmp_path / "asked"
    return run


GO = "reset-failed kiboto-screen.service\n--no-block start kiboto-screen.service"


def test_it_starts_the_screen(start):
    assert start() == GO
    assert start.asked.read_text().strip() == "-t tty1 -o comm="


@pytest.mark.parametrize(
    "env",
    [
        {"ON_IT": "login"},
        {"ON_IT": "bash\\nvim"},
        {"STATE": "active"},
        {"STATE": "activating"},
        {"STATE": "failed"},
        {"BOOT": "3"},
        {"OFF": "1"},
    ],
)
def test_it_never_takes_the_console_from_someone_or_out_of_turn(start, env):
    assert start(**env) == ""


@pytest.mark.parametrize(
    "gone",
    ["dev/fb0", "opt/kiboto/current/backend/services/screen_program.py", "etc/systemd/system/kiboto-screen.service"],
)
def test_it_does_nothing_without_its_parts(start, gone):
    (start.root / gone).unlink()
    assert start() == ""


def test_the_machines_first_start_leaves_it_to_the_timer(start):
    assert start("door", BOOT="3") == "--no-block start kiboto-screen.timer"
    assert start("door") == GO
    assert start("door", STATE="failed") == start("door", ON_IT="sh") == ""


def test_it_leaves_a_desktop_alone(start):
    (start.root / "etc/systemd/system/display-manager.service").touch()
    assert start() == ""


def test_the_door_keeps_it_at_every_start(monkeypatch):
    with open(os.path.join(ROOT, "backend", "services", "host_door.py"), encoding="utf-8") as f:
        assert "screen_unit.keep_current(current)" in f.read()
    rules = os.path.join(PACKAGING, screen_unit.RULE)
    with open(rules, encoding="utf-8") as f:
        lines = [line for line in f.read().splitlines() if line and line[0] != "#"]
    assert len(lines) == 2 and not [x for x in lines if "GROUP" in x or "MODE" in x or "TAG" in x]  # no rights


def test_the_units_parse():
    for name in (screen_unit.UNIT, screen_unit.TIMER):
        parser = configparser.RawConfigParser(strict=False)
        parser.optionxform = str
        parser.read(os.path.join(PACKAGING, name))
        assert parser.sections()[0] == "Unit"
