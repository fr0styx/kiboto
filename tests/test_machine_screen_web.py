"""Kiboto OS: what Kiboto tells the machine's own screen (backend/services/machine_screen)."""

import contextlib
import json
import logging
import os
import socket
import tempfile
import threading
import time

import pytest

from backend import config, first_run
from backend.api.system import screen_power
from backend.services import machine_screen, screen_unit

RESTART_NOW = machine_screen._restart_now  # conftest.py keeps every other test from it

NOW = time.mktime((2026, 12, 28, 14, 0, 0, 0, 0, -1))
POOL = {"key": "tank", "name": "tank", "used": 3.1e12, "total": 16e12, "healthy": True}
PRIVATE = ("anna", "Family photos", "WD-SERIAL", "sda", "my-server.example", "Media")


@pytest.fixture
def parts(monkeypatch, tmp_path):
    """A Kiboto where everything is fine; each test changes what it is about."""
    from backend import machine_key
    from backend.services import backup_verdict, nas_name, pool_alerts, pool_numbers, status_summary

    p = {
        "pools": [dict(POOL)],
        "problems": [],
        "summary": {"items": [], "unchecked": []},
        "verdict": {"level": "fine", "newest": {"name": "Family photos", "when": NOW - 11 * 3600}},
        "copy": None,
        "key": 0.0,
    }
    monkeypatch.setattr(pool_numbers, "pool_numbers", lambda: p["pools"])
    monkeypatch.setattr(pool_alerts, "current", lambda: p["problems"])
    monkeypatch.setattr(status_summary, "summary", lambda: p["summary"])
    monkeypatch.setattr(backup_verdict, "verdict", lambda now: p["verdict"])
    monkeypatch.setattr(machine_key, "recovery_changed_at", lambda: p["key"])
    monkeypatch.setattr(machine_screen, "_started_from", lambda: p["copy"])
    monkeypatch.setattr(machine_screen, "bays", lambda: [["8 TB", "drive"]])
    monkeypatch.setattr(machine_screen.here, "uptime", lambda: 12 * 86400.0)
    monkeypatch.setattr(nas_name, "answers", lambda: {"answers": ["kiboto-2"], "taken": [], "asking": []})
    monkeypatch.setattr(nas_name, "config", lambda: {"enabled": True, "held": False, "name": "kiboto"})
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(first_run, "waiting", lambda: False)
    monkeypatch.setitem(machine_screen.RESTART, "failed_at", 0.0)
    return p


def note_check(tmp_path, **note):
    (tmp_path / "console-updates.json").write_text(json.dumps({"checked_at": NOW - 60, **note}))


def test_everything_is_fine(parts, tmp_path):
    note_check(tmp_path, update_available=False)
    st = machine_screen.state(NOW)
    assert (st["title"], st["sub"]) == ("Everything is fine.", "Running for 12 days, up to date.")
    assert st["rows"] == [
        ["disk", "Storage “tank”", "3.1 of 16 TB used, healthy"],
        ["shield", "Last backup", "Today at 03:00"],
    ]
    assert (st["mood"], st["light"], st["boxes"], st["stay_lit"], st["note"]) == ("happy", "g", [], False, "")
    assert st["address"] == "kiboto-2.local"  # what it really answers to
    note_check(tmp_path, update_available=True)
    assert machine_screen.state(NOW)["sub"] == "Running for 12 days, an update is ready."
    assert machine_screen.state(NOW + 4 * 86400)["sub"] == "Running for 12 days."  # an old check says nothing


@pytest.mark.parametrize("error", ["", "   ", "private upstream details", "release_unavailable"])
def test_failed_update_note_is_private_and_both_screens_recover(parts, tmp_path, error):
    from backend.services import console_screen

    path = tmp_path / console_screen.UPDATES_NOTE
    console_screen.note_update_check({"update_available": False, "error": error})
    assert "check failed" in console_screen.updates_line(str(tmp_path))
    assert machine_screen.state(time.time())["sub"] == "Running for 12 days."
    assert json.loads(path.read_text())["failed"] is True
    assert "private upstream details" not in path.read_text()

    console_screen.note_update_check({"update_available": False, "error": None})
    assert "up to date" in console_screen.updates_line(str(tmp_path))
    assert machine_screen.state(time.time())["sub"] == "Running for 12 days, up to date."
    assert not json.loads(path.read_text()).get("failed")


def test_what_needs_attention_is_a_number_and_general_words(parts):
    parts["summary"] = {
        "items": [
            {"kind": "drive_failing", "subject": "sda", "serial": "WD-SERIAL"},
            {"kind": "backup_overdue", "subject": "Family photos to my-server.example by anna"},
            {"kind": "default_password", "subject": ""},
        ],
        "unchecked": [],
    }
    parts["problems"] = [{"kind": "disk_disabled", "subject": "sda (tank)", "serial": "WD-SERIAL"}]
    parts["verdict"]["level"] = "failed"
    parts["key"] = NOW - 86400
    st = machine_screen.state(NOW)
    assert (st["title"], st["sub"]) == ("2 things need you.", "Open Kiboto to see them.")
    assert st["rows"][0] == ["warn", "Storage “tank”", "3.1 of 16 TB used, a drive has failed"]
    assert st["rows"][1] == ["warn", "Last backup", "Today at 03:00, the newest try failed"]
    assert st["boxes"][0]["lines"][0][0] == "The recovery key was changed on 27 December."
    assert not [w for w in PRIVATE if w in json.dumps(st)]
    parts["summary"]["items"] = parts["summary"]["items"][:1]
    assert machine_screen.state(NOW)["title"] == "1 thing needs you."


def test_storage_in_one_line(parts):
    row = machine_screen.storage_row
    assert row([], []) == ["disk", "Storage", "Not set up yet"]
    assert row([], [{"kind": "pool_missing", "subject": "Media"}]) == ["warn", "Storage", "A pool is missing"]
    two = [POOL, {**POOL, "name": "Media", "healthy": False}]
    assert row(two, []) == ["warn", "Storage, 2 pools", "6.2 of 32 TB used, needs a look"]
    assert "\033" not in row([{**POOL, "name": "a\033[2Jb"}], [])[1]


def test_no_backup_yet(parts):
    parts["verdict"] = {"level": "none", "newest": None}
    assert machine_screen.state(NOW)["rows"][1] == ["shield", "Last backup", "None yet"]


def test_the_first_sign_in(parts, monkeypatch, caplog):
    monkeypatch.setattr(first_run, "waiting", lambda: True)
    monkeypatch.setattr(first_run, "read_code", lambda: "ABCD-EFGH-JKLM")
    # the system disk's entries in the list of pools: they are no storage
    monkeypatch.setattr(machine_screen.here, "system_device", lambda: "/dev/mapper/kiboto--vg-root")
    parts["pools"] = [{**POOL, "key": k} for k in ("system_flash", "kiboto_vg_root")]
    with caplog.at_level(logging.DEBUG):
        st = machine_screen.state(NOW)
    assert st["title"] == "Kiboto is ready to be set up." and st["stay_lit"]
    assert st["boxes"][0]["lines"][1] == ["ABCD-EFGH-JKLM", "code"]
    assert st["rows"] == [["disk", "Storage", "Not set up yet"]]  # no backup row before there is anything to back up
    assert "ABCD" not in caplog.text
    monkeypatch.setattr(first_run, "waiting", lambda: False)  # it was used
    st = machine_screen.state(NOW)
    assert "ABCD" not in json.dumps(st) and not st["stay_lit"]


def test_a_start_from_a_saved_copy(parts):
    parts["copy"] = {"before": "2.2.0", "made_at": NOW - 8 * 86400}
    st = machine_screen.state(NOW)
    assert st["title"] == "Started from a saved copy."
    assert [line[0] for line in st["boxes"][0]["lines"]] == [
        "Kiboto as it was before the update to 2.2.0",
        "Saved 20 December 2026. Restart to return to the current system.",
    ]
    parts["copy"] = {"before": "", "made_at": 0}
    assert machine_screen.state(NOW)["boxes"][0]["lines"] == [
        ["Kiboto as it was before an update", "notice"],
        ["Restart to return to the current system.", "plain"],
    ]


def test_a_part_that_cannot_be_read_leaves_the_rest(parts, monkeypatch):
    from backend.services import nas_name, pool_numbers, status_summary

    def broken(*_a):
        raise OSError("x")

    for module, name in ((pool_numbers, "pool_numbers"), (status_summary, "summary"), (nas_name, "answers")):
        monkeypatch.setattr(module, name, broken)
    st = machine_screen.state(NOW)
    assert st["title"] == "Kiboto is running."  # never "fine" without having looked
    assert st["rows"][1][2] == "Today at 03:00" and st["address"] == ""


def test_a_network_name_that_is_off(parts, monkeypatch):
    from backend.services import nas_name

    monkeypatch.setattr(nas_name, "config", lambda: {"enabled": False, "held": False, "name": "kiboto"})
    assert machine_screen.state(NOW)["address"] == ""


def test_the_copy_is_looked_up_once(monkeypatch):
    from backend.services import boot_environments

    calls = []
    monkeypatch.setattr(boot_environments, "detect_root_layout", lambda: calls.append(1) or {})
    monkeypatch.setattr(machine_screen, "_COPY", {})
    assert machine_screen._started_from() is None and machine_screen._started_from() is None and len(calls) == 1


@pytest.mark.parametrize(("known", "free"), [(True, 2), (False, 0)])
def test_free_bays_only_where_their_number_is_known(monkeypatch, known, free):
    from types import SimpleNamespace

    from backend.hardware.chassis import ChassisEngine
    from backend.hardware.hal import DiskDiscoveryHAL

    disk = {"size_bytes": 8001563222016, "role": "data", "serial": "WD-SERIAL"}
    status = {
        "chassis_known": known,
        "bays": [{"disk": disk}, {"disk": None}, {"disk": None}],
        "nvme_slots": [{"disk": {"size_bytes": 1e12, "role": "cache"}}, {"disk": {"size_bytes": 2e12, "role": "os"}}],
    }
    monkeypatch.setattr(ChassisEngine, "get_chassis_status", lambda: status)
    monkeypatch.setattr(ChassisEngine, "load_bay_mapping_config", lambda: {"mappings": []})
    monkeypatch.setattr(DiskDiscoveryHAL, "discover_physical_disks", lambda: [SimpleNamespace(role="os")])
    drives = [["8 TB", "drive"], ["1 TB", "drive"]]
    assert machine_screen.bays() == drives[:1] + [["Free", "free"]] * free + drives[1:] + [["Kiboto", "sys"]]


# --- restart -------------------------------------------------------------------------------------
@pytest.fixture
def power(monkeypatch):
    from backend.api import system
    from backend.services import host_power

    did = []
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": True})
    monkeypatch.setattr(system, "_package_work_now", lambda whole=True: False)
    monkeypatch.setattr(system, "busy_work", lambda: [])
    monkeypatch.setattr(system, "machines_first", lambda: did.append("machines"))
    monkeypatch.setattr(system, "trigger_power_action", lambda action: did.append(action) or True)
    monkeypatch.setattr("backend.state.add_event", lambda *a: did.append(a[2]))
    monkeypatch.setattr(machine_screen, "_restart_now", RESTART_NOW)
    return did


def finish():
    for t in threading.enumerate():
        if t.name == "ScreenRestart":
            t.join(10)


def test_a_restart_goes_the_normal_way(power):
    assert machine_screen.restart(screen_power()) == {"ok": True, "why": ""}
    finish()
    assert power == ["Restart asked for at the machine's own screen", "machines", "reboot"]


def test_a_restart_is_refused_with_a_reason_that_names_nothing(power, monkeypatch):
    from backend.api import system
    from backend.services import host_power

    monkeypatch.setattr(system, "busy_work", lambda: ["Copy of Family photos by anna"])
    said = machine_screen.restart(screen_power())
    assert not said["ok"] and "Open Kiboto" in said["why"] and not [w for w in PRIVATE if w in said["why"]]
    monkeypatch.setattr(system, "_package_work_now", lambda whole=True: True)
    assert "updates are being installed" in machine_screen.restart(screen_power())["why"]
    monkeypatch.setattr(host_power, "can", lambda action: {"ok": False, "why": "x"})
    assert "cannot restart itself" in machine_screen.restart(screen_power())["why"]
    assert power == []


def test_a_restart_that_does_not_start_is_said_for_a_while(power, parts, monkeypatch):
    from backend.api import system

    monkeypatch.setattr(system, "trigger_power_action", lambda action: False)
    assert machine_screen.restart(screen_power())["ok"]
    finish()
    assert "did not start" in machine_screen.state()["note"]
    assert machine_screen.state(time.time() + 200)["note"] == ""


# --- the socket ----------------------------------------------------------------------------------
@pytest.fixture
def served(monkeypatch):
    with tempfile.TemporaryDirectory(dir="/tmp") as data:
        old, folder = os.path.join(data, "screen"), os.path.join(data, "run")
        os.mkdir(old)  # where an earlier version answered
        open(os.path.join(old, "ask.sock"), "w").close()
        os.mkdir(folder, 0o750)  # root makes it (web_user.ensure_screen_user)
        monkeypatch.setattr(config, "DATA_DIR", data)
        monkeypatch.setattr(machine_screen, "FOLDER", folder)
        monkeypatch.setattr(machine_screen, "_screen_uid", lambda: 4242)
        monkeypatch.setattr(machine_screen, "_peer", lambda conn: 4242)
        monkeypatch.setattr(machine_screen, "answer", lambda asked, power: {"asked": asked.decode()})
        path = os.path.join(folder, "ask.sock")
        threading.Thread(target=machine_screen.serve, args=(None,), daemon=True).start()
        for _ in range(1500):  # the file is there a moment before anyone listens
            with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX) as s:
                s.connect(path)
                break
            time.sleep(0.02)
        assert os.stat(path).st_mode & 0o777 == 0o660
        assert not os.path.exists(old)
        yield path


def talk(path, *parts):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(30)
        s.connect(path)
        for part in parts:
            s.sendall(part)
        with contextlib.suppress(OSError):  # turned away already
            s.shutdown(socket.SHUT_WR)
        return s.recv(4096)


def test_only_the_screens_own_user_is_answered(served, monkeypatch):
    assert json.loads(talk(served, b"sta", b"te\n")) == {"asked": "state\n"}
    assert talk(served, b"no line") == b""  # and the next one is answered all the same
    for other in (os.geteuid(), 0, 1000):  # the web process's own user, a shell of its, root
        monkeypatch.setattr(machine_screen, "_peer", lambda conn, uid=other: uid)
        assert talk(served) == b""
    monkeypatch.setattr(machine_screen, "_screen_uid", lambda: None)  # no such user: nobody
    assert talk(served) == b""
    monkeypatch.setattr(machine_screen, "_screen_uid", lambda: 4242)
    monkeypatch.setattr(machine_screen, "_peer", lambda conn: 4242)
    assert json.loads(talk(served, b"x" * 300)) == {"asked": "x" * 256}  # read no further


def test_it_answers_only_in_the_folder_root_made_for_it(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError):
        machine_screen.listen(str(tmp_path / "none"))  # it makes none itself
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(PermissionError):
        machine_screen.listen(str(tmp_path / "link"))
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(tmp_path).st_uid + 1)
    with pytest.raises(PermissionError):
        machine_screen.listen(str(tmp_path / "real"))  # another user's
    assert not os.listdir(tmp_path / "real")


def test_two_questions_and_no_more(monkeypatch):
    monkeypatch.setattr(machine_screen, "state", lambda: {"title": "a"})
    monkeypatch.setattr(machine_screen, "restart", lambda power: {"ok": True, "why": ""})
    monkeypatch.setattr(machine_screen, "page_opens", lambda: True)
    assert machine_screen.answer(b"state\n", None) == {"title": "a"}
    assert machine_screen.answer(b"restart\n", None) == {"ok": True, "why": ""}
    assert machine_screen.answer(b"shutdown\n", None) == {"ok": False, "why": "unknown"}
    monkeypatch.setattr(machine_screen, "page_opens", lambda: False)
    assert machine_screen.answer(b"state\n", None) == {"away": True}


@pytest.mark.parametrize(("status", "opens"), [(200, True), (503, True), (500, False)])
def test_whether_kibotos_page_opens(monkeypatch, status, opens):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from types import SimpleNamespace

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(status if self.path == "/api/health" else 404)
            self.end_headers()

        def log_message(self, *_a):
            """Quiet."""

    with HTTPServer(("127.0.0.1", 0), Page) as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        monkeypatch.setattr(config, "SETTINGS", SimpleNamespace(port=web.server_address[1]))
        assert machine_screen.page_opens() is opens
        web.shutdown()
    assert machine_screen.page_opens() is False  # nobody there


def test_nothing_of_it_is_a_page_of_kibotos():
    """No address of the web server leads to it: what stands on the machine's screen stays there."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for folder, _dirs, files in os.walk(os.path.join(root, "backend", "api")):
        for name in files:
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    text = f.read().replace("from backend.services.machine_screen import Power\n", "")
                assert "machine_screen" not in text, name  # the power routes only lend it their steps


def test_only_where_the_screen_is(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(screen_unit, "for_this_machine", lambda: False)
    assert not machine_screen.wanted()
    monkeypatch.setattr(screen_unit, "for_this_machine", lambda: True)
    assert machine_screen.wanted()
