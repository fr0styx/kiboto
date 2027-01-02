"""SET-31, Power stage 4: one checked way to restart or switch off the host (Power finding A11)."""

import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

from backend.services import host_power as hp

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def host(tmp_path, monkeypatch):
    """No test mode, and the command lists point at files the test makes."""
    monkeypatch.setattr(hp, "test_mode", lambda: False)
    monkeypatch.setattr(
        hp, "HOST_COMMANDS", {"reboot": (str(tmp_path / "reboot"),), "shutdown": (str(tmp_path / "powerdown"),)}
    )
    monkeypatch.setattr(hp, "CONTAINER_MARK", str(tmp_path / ".dockerenv"))
    monkeypatch.setattr(hp.shutil, "which", lambda name: None)
    (tmp_path / ".dockerenv").write_text("")
    return tmp_path


def _script(path, body):
    path.write_text("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)


def test_in_a_container_without_a_host_command_nothing_can_and_says_why(host):
    assert hp.commands("reboot") == []
    c = hp.can("shutdown")
    assert c["ok"] is False and "/host/powerdown" in c["why"]
    r = hp.run("reboot")
    assert r["started"] is False and "/host/reboot" in r["error"]


@pytest.mark.parametrize(("action", "name"), [("shutdown", "powerdown"), ("reboot", "reboot")])
def test_host_command_must_be_an_executable_file(host, action, name):
    path = host / name
    path.mkdir()
    assert os.access(path, os.X_OK)
    assert hp.commands(action) == []
    assert not hp.can(action)["ok"]
    path.rmdir()
    path.touch(mode=0o644)
    assert hp.commands(action) == []
    path.chmod(0o755)
    assert hp.commands(action) == [str(path)]


def test_the_host_command_runs_and_its_answer_is_read(host):
    _script(host / "powerdown", "exit 0")
    assert hp.can("shutdown") == {"ok": True, "how": str(host / "powerdown"), "why": ""}
    assert hp.run("shutdown") == {"started": True, "how": str(host / "powerdown"), "error": ""}
    _script(host / "powerdown", "exit 3")
    r = hp.run("shutdown")
    assert r["started"] is False and "exit 3" in r["error"]


def test_a_command_still_running_is_the_host_going_down(host, monkeypatch):
    _script(host / "reboot", "exit 0")

    def slow(*a, **k):
        raise subprocess.TimeoutExpired(a[0], hp.WAIT_SECS)

    monkeypatch.setattr(hp.subprocess, "run", slow)
    assert hp.run("reboot")["started"] is True


def test_a_command_that_cannot_run_is_said(host, monkeypatch):
    _script(host / "reboot", "exit 0")

    def broken(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(hp.subprocess, "run", broken)
    r = hp.run("reboot")
    assert r["started"] is False and "could not be run" in r["error"]


def test_on_the_host_itself_the_system_command_counts(host, monkeypatch):
    os.remove(host / ".dockerenv")
    monkeypatch.setattr(hp.shutil, "which", lambda name: f"/sbin/{name}")
    assert hp.commands("shutdown") == ["/sbin/poweroff"]
    assert hp.can("reboot")["ok"] is True
    (host / "x").write_text("")
    monkeypatch.setattr(hp.shutil, "which", lambda name: None)
    assert hp.can("reboot")["why"] == "No restart or shut-down command was found on this system."


def test_test_mode_never_switches_anything_and_bad_actions_are_refused(monkeypatch):
    monkeypatch.setattr(hp, "test_mode", lambda: True)
    assert hp.run("shutdown")["how"] == "test"
    assert hp.can("reboot") == {"ok": True, "how": "test", "why": ""}
    with pytest.raises(ValueError):
        hp.commands("hibernate")


def test_the_ups_shutdown_uses_the_same_list(host):
    from backend.services import ups_watchdog

    _script(host / "powerdown", "exit 0")
    assert ups_watchdog.host_shutdown_paths() == [str(host / "powerdown")]
    assert ups_watchdog.signal_host_powerdown() is True


APT_LOCK = ["shutdown", "APT", "APT is installing or removing packages", "block", 0, 2781]
UPDATER_WAITS = ["shutdown", "Unattended Upgrades Shutdown", "Stop ongoing upgrades", "delay", 0, 1210]


@pytest.fixture
def own(host, monkeypatch, tmp_path):
    """A machine Kiboto runs itself, with systemd: poweroff answers as `off` says, and what holds a
    power-off is `locks`. Nothing real runs; the commands asked for are in `ran`."""

    class Machine:
        off = 1  # refused, as while a lock is held
        locks = [UPDATER_WAITS, APT_LOCK]
        list_code = 0
        target = 0
        ran: list = []

    m = Machine()
    m.ran = []

    def command(argv):
        m.ran.append(tuple(argv))
        if argv == hp.LOCKS:
            said = json.dumps({"type": "a(ssssuu)", "data": [m.locks]})
            return subprocess.CompletedProcess(argv, m.list_code, said, "")
        return subprocess.CompletedProcess(argv, m.target if argv == hp.OFF_TARGET else m.off, "", "Zugriff verweigert")

    os.remove(host / ".dockerenv")
    monkeypatch.setattr(hp.shutil, "which", lambda name: f"/sbin/{name}")
    monkeypatch.setattr(hp, "SYSTEMD_RUNS", str(tmp_path))
    monkeypatch.setattr(hp, "_command", command)
    return m


OFF, PAST = ("/sbin/poweroff",), hp.OFF_TARGET


def test_what_cannot_wait_goes_past_updates_and_says_so_first(own):
    said = []
    done = hp.switch_off_now("ups", told=lambda: said.append(list(own.ran)))
    assert done == {"started": True, "how": " ".join(PAST), "error": "", "cut_updates": True}
    assert own.ran[0] == OFF and own.ran[-1] == PAST and own.ran.count(PAST) == 1
    assert len(said) == 1 and PAST not in said[0]  # written before the machine goes


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("trouble", ["full disk", "hangs"])
def test_the_machine_goes_off_though_the_reason_could_not_be_written(own, monkeypatch, trouble):
    monkeypatch.setattr(hp, "NOTE_SECS", 0.05)
    held = threading.Event()

    def note():
        if trouble == "hangs":
            held.wait(20)
        else:
            raise OSError(28, "No space left on device")

    try:
        assert hp.switch_off_now("ups", told=note)["cut_updates"] and own.ran[-1] == PAST
    finally:
        held.set()


def test_the_normal_way_is_all_when_it_works(own):
    own.off = 0
    assert hp.switch_off_now("heat", told=lambda: pytest.fail("nothing was cut")) == hp.run("shutdown")
    assert own.ran == [OFF, OFF]


@pytest.mark.parametrize(
    "locks",
    [
        [],
        [UPDATER_WAITS],
        [["shutdown", "Backup", "APT is installing or removing packages", "block", 0, 5]],
        [["shutdown", "APT", "APT is installing or removing packages", "block", 1000, 5]],
        [["sleep:idle", "APT", "APT is installing or removing packages", "block", 0, 5]],
        [["odd"]],
    ],
)
def test_any_other_refusal_stays_one(own, locks):
    own.locks = locks
    done = hp.switch_off_now("ups", told=lambda: pytest.fail("nothing was cut"))
    assert done["started"] is False and PAST not in own.ran
    assert hp.off_past_updates("ups")["started"] is False and PAST not in own.ran


def test_an_unreadable_list_is_not_apt(own):
    own.list_code = 1
    assert hp.switch_off_now("ups")["started"] is False and PAST not in own.ran


def test_a_refused_target_is_a_failure(own):
    own.target = 4
    done = hp.switch_off_now("ups")
    assert done["started"] is False and "exit 4" in done["error"]


def test_only_the_two_reasons(own):
    for ask in (hp.switch_off_now, hp.off_past_updates):
        with pytest.raises(ValueError):
            ask("schedule")
    assert own.ran == []


@pytest.mark.parametrize("where", ["container", "host_command", "no_systemd"])
def test_only_where_kiboto_runs_the_machine_itself(own, host, monkeypatch, where):
    if where == "container":
        (host / ".dockerenv").write_text("")
    elif where == "host_command":
        _script(host / "powerdown", "exit 0")
    else:
        monkeypatch.setattr(hp, "SYSTEMD_RUNS", str(host / "none"))
    hp.switch_off_now("ups")
    hp.off_past_updates("ups")
    assert PAST not in own.ran and hp.LOCKS not in own.ran


def test_the_ups_goes_past_updates_and_leaves_a_note(own, monkeypatch):
    from backend.services import ups_watchdog

    notes = []
    monkeypatch.setattr(ups_watchdog, "add_event", lambda *a: notes.append(a[3]["title_key"]))
    assert ups_watchdog.signal_host_powerdown() is True
    assert own.ran[-1] == PAST and notes == ["ev.ups_updates_cut.title"]


def test_everything_else_waits_for_updates(own):
    """The buttons, the schedule and another box: refused while apt works, and nothing goes past it."""
    from backend.api.system import trigger_power_action

    assert trigger_power_action("shutdown") is False and trigger_power_action("reboot") is False
    assert PAST not in own.ran
    users = {
        str(p.relative_to(ROOT))
        for p in (ROOT / "backend").rglob("*.py")
        if re.search(r"switch_off_now|off_past_updates", p.read_text(encoding="utf-8"))
    }
    services = "backend/services/"
    assert users == {services + f for f in ("host_power.py", "host_door.py", "ups_watchdog.py", "heat_guard.py")}


def test_routes_refuse_before_anything_is_stopped(client, auth_headers, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        "backend.api.system.machines_first",
        lambda come_back=True, keep_own_units=False, **_kw: stopped.append(come_back),
    )
    monkeypatch.setattr(hp, "can", lambda action: {"ok": False, "how": "", "why": "No host command is mounted."})
    r = client.post("/api/system/reboot", headers=auth_headers)
    assert r.status_code == 409 and "No host command" in r.text and stopped == []
    assert client.get("/api/system/power-actions", headers=auth_headers).json()["shutdown"]["ok"] is False
    monkeypatch.setattr(hp, "can", lambda action: {"ok": True, "how": "/host/x", "why": ""})
    monkeypatch.setattr(hp, "run", lambda action: {"started": False, "how": "", "error": "exit 1"})
    r = client.post("/api/system/shutdown", headers=auth_headers)
    assert r.status_code == 502 and stopped == [False]
    monkeypatch.setattr(hp, "run", lambda action: {"started": True, "how": "/host/x", "error": ""})
    assert client.post("/api/system/reboot", headers=auth_headers).json()["action_dispatched"] is True
